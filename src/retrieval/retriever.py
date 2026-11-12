"""Trình truy xuất (retriever) Chroma dành cho cơ sở tri thức tuyển sinh DHV đã xác thực."""

from __future__ import annotations

import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass
from math import log
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlparse

from langchain_chroma import Chroma
from langchain_core.documents import Document

from src.config.settings import Settings, settings
from src.ingestion.chroma_lifecycle import close_chroma_store
from src.ingestion.embeddings import (
    create_embeddings,
    resolve_embedding_config,
    validate_embedding_metadata,
)
from .structured_lookup import lookup_structured_documents


class RetrieverError(RuntimeError):
    """Lỗi cơ sở khi quá trình truy xuất từ vector-store thất bại."""


class VectorDatabaseError(RetrieverError):
    """Cơ sở dữ liệu hoặc collection Chroma đã cấu hình không thể đọc được."""


class RetrieverEmbeddingError(RetrieverError):
    """Service embedding đã cấu hình bị lỗi khi mã hóa một truy vấn."""


_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_MAJOR_CODE_RE = re.compile(r"\b\d{7}\b")
_TOKEN_RE = re.compile(r"\d{7}|[a-zA-ZÀ-ỹĐđ]+", re.UNICODE)
_RETRIEVAL_STOPWORDS = frozenset(
    {"va", "la", "cua", "cho", "toi", "ban", "dhv", "nam", "co", "ve", "diem"}
)
_RRF_K = 60


@dataclass(frozen=True)
class RetrievalAudit:
    """Thông tin kiểm toán (audit) có thể tuần tự hóa dùng để đánh giá độc lập phần truy xuất."""

    query: str
    normalized_query: str
    metadata_filter: dict[str, object]
    top_k: int
    hits: tuple[dict[str, object], ...]
    candidates: tuple[dict[str, object], ...] = ()
    filtered_candidates: tuple[dict[str, object], ...] = ()
    fusion_method: str = "bm25+dense+rrf"
    rrf_k: int = _RRF_K

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "normalized_query": self.normalized_query,
            "metadata_filter": self.metadata_filter,
            "top_k": self.top_k,
            "hits": [dict(hit) for hit in self.hits],
            "candidates": [dict(candidate) for candidate in self.candidates],
            "filtered_candidates": [
                dict(candidate) for candidate in self.filtered_candidates
            ],
            "fusion_method": self.fusion_method,
            "rrf_k": self.rrf_k,
        }


@dataclass(frozen=True)
class RetrievalResult:
    """Các tài liệu kèm theo dấu vết kiểm toán (audit trace); chức năng sinh văn bản cố tình bị loại bỏ."""

    documents: tuple[Document, ...]
    audit: RetrievalAudit


def _normalise_token_list(value: str) -> list[str]:
    folded = _normalize(value)
    return [
        token
        for token in _TOKEN_RE.findall(folded)
        if token not in _RETRIEVAL_STOPWORDS and (len(token) >= 3 or token.isdigit())
    ]


def _normalise_tokens(value: str) -> set[str]:
    return set(_normalise_token_list(value))


def _document_identity(document: Document) -> str:
    metadata = document.metadata or {}
    return str(metadata.get("chunk_id") or metadata.get("source_file") or id(document))

#thuật toán điểm số dựa trên từ khóa (keyword scoring algorithm)
def _keyword_score(query: str, document: Document) -> float:
    query_tokens = _normalise_tokens(query)
    content = _normalize(document.page_content)
    content_tokens = _normalise_tokens(document.page_content)
    if not query_tokens:
        return 0.0
    overlap = len(query_tokens & content_tokens)
    score = float(overlap)
    if _normalize(query).strip() and _normalize(query).strip() in content:
        score += 5.0
    for token in query_tokens:
        if len(token) >= 7 and token in content:
            score += 1.5
    return score

#thuật toán BM25 chuẩn hóa (BM25 algorithm)
def _bm25_scores(query: str, documents: Iterable[Document]) -> dict[str, float]:
    """Tính BM25 trên candidate pool hiện có, không ghi thêm dữ liệu vào Chroma."""

    materialized = list(documents)
    if not materialized:
        return {}
    query_terms = set(_normalise_token_list(query))
    if not query_terms:
        return {_document_identity(document): 0.0 for document in materialized}

    tokenized = {
        _document_identity(document): _normalise_token_list(document.page_content)
        for document in materialized
    }
    document_count = len(materialized)
    document_frequency: Counter[str] = Counter()
    for tokens in tokenized.values():
        document_frequency.update(set(tokens))
    average_length = sum(len(tokens) for tokens in tokenized.values()) / document_count
    average_length = max(average_length, 1.0)
    k1 = 1.2
    b = 0.75
    scores: dict[str, float] = {}
    for document in materialized:
        identity = _document_identity(document)
        tokens = tokenized[identity]
        term_frequency = Counter(tokens)
        length = len(tokens)
        score = 0.0
        for term in query_terms:
            frequency = term_frequency.get(term, 0)
            if not frequency:
                continue
            df = document_frequency[term]
            inverse_frequency = log(
                1.0 + (document_count - df + 0.5) / (df + 0.5)
            )
            normalization = k1 * (1.0 - b + b * length / average_length)
            score += inverse_frequency * (
                frequency * (k1 + 1.0) / (frequency + normalization)
            )
        # Keep exact identifiers and phrases useful even when the term IDF is
        # small in a compact corpus.
        normalized_query = _normalize(query).strip()
        if normalized_query and normalized_query in _normalize(document.page_content):
            score += 1.0
        scores[identity] = score
    return scores


def requested_year(question: str) -> int | None:
    """Trả năm dữ liệu được hỏi, bỏ qua năm tốt nghiệp chỉ làm điều kiện."""
    from src.chatbot.year_semantics import extract_requested_year

    return extract_requested_year(question)


def topic_category(question: str) -> str | None:
    """Suy luận danh mục corpus bao quát từ các từ khóa chủ đề, không sử dụng dữ kiện thực tế."""

    normalized = _normalize(question)
    if (
        "thong tin truong" in normalized
        or "thong tin ve truong" in normalized
        or "thong tin ve dhv" in normalized
        or "gioi thieu truong" in normalized
        or "gioi thieu ve dhv" in normalized
        or "dhv la truong" in normalized
        or "truong dhv la" in normalized
        or "truong dai hoc hung vuong la" in normalized
        or "truong thanh lap" in normalized
        or "thanh lap khi nao" in normalized
        or "thanh lap nam" in normalized
        or "lich su" in normalized
        or "qua trinh hinh thanh" in normalized
        or "triet ly" in normalized
        or "su menh" in normalized
        or "tam nhin" in normalized
        or "gia tri cot loi" in normalized
        or "ban giam hieu" in normalized
        or "hieu truong" in normalized
        or "hoi dong truong" in normalized
        or "ngay truyen thong" in normalized
        or "logo" in normalized
    ):
        return "thong_tin_truong"
    if (
        ("website" in normalized or "trang web" in normalized or re.search(r"\bweb\b", normalized))
        and ("dhv" in normalized or "truong" in normalized or "tuyen sinh" in normalized)
    ):
        return "thong_tin_truong"
    if "xac nhan nhap hoc" in normalized:
        return "lich_tuyen_sinh"
    if (
        "hoc phi" in normalized
        or "hoc ky" in normalized
        or "hoc ki" in normalized
        or "tin chi" in normalized
        or "1 nam" in normalized
        or "mot nam" in normalized
        or "dong tien" in normalized
        or "thanh toan" in normalized
    ):
        return "hoc_phi"
    if (
        "thoi gian dao tao" in normalized
        or "dao tao may nam" in normalized
        or "hoc may nam" in normalized
    ):
        return "thong_tin_truong"
    if "hoc bong" in normalized:
        return "hoc_bong"
    if (
        "xet tuyen bo sung" in normalized
        or "tuyen sinh bo sung" in normalized
        or "xet bo sung" in normalized
    ):
        return "xet_tuyen_bo_sung"
    if "ho so" in normalized or "giay to" in normalized:
        return "ho_so"
    if "thu tuc nhap hoc" in normalized:
        return "ho_so"
    if "nhap hoc" in normalized:
        return "nhap_hoc"
    if "lich tuyen sinh" in normalized or "lich xet tuyen" in normalized or "han xet tuyen" in normalized:
        return "lich_tuyen_sinh"
    if "diem trung tuyen" in normalized or "diem chuan" in normalized:
        return "diem_trung_tuyen"
    if (
        "diem san" in normalized
        or "nguong dau vao" in normalized
        or "nguong dam bao chat luong" in normalized
    ):
        return "nguong_dau_vao"
    # Các dấu hiệu chủ đề cụ thể phải được ưu tiên hơn cách nhắc chung chung về "ngành" hoặc
    # "chương trình", nếu không thì ví dụ như "phương thức xét tuyển của ngành CNTT"
    # sẽ bị gửi vào danh mục chương trình.
    if (
        "phuong thuc" in normalized
        or "hinh thuc xet tuyen" in normalized
        or "to hop xet tuyen" in normalized
        or "to hop mon" in normalized
        or "to hop" in normalized
    ):
        return "phuong_thuc_xet_tuyen"
    if (
        "cach tinh diem" in normalized
        or "cong thuc diem" in normalized
        or "quy doi diem" in normalized
        or "tinh diem the nao" in normalized
        or "tinh diem ra sao" in normalized
        or "tinh nhu the nao" in normalized
    ):
        # The approved 2026 corpus stores score-calculation rules alongside
        # the admission methods, not under a separate calculation category.
        return "phuong_thuc_xet_tuyen"
    if (
        ("hoc ba" in normalized and re.search(r"\b(?:bao nhieu|may|lay)\b", normalized))
        or "diem nhan ho so" in normalized
        or "diem dau vao" in normalized
    ):
        return "nguong_dau_vao"
    if (
        ("dang ky" in normalized or "cong dang ky" in normalized or "cong thong tin xet tuyen" in normalized or "nop nguyen vong" in normalized or "nguyen vong" in normalized)
        and "nhap hoc" not in normalized
        and "lich " not in normalized
        and "han xet tuyen" not in normalized
    ):
        return "dang_ky_xet_tuyen"
    if (
        "co so" in normalized
        or "hotline" in normalized
        or "lien he" in normalized
        or "dia chi" in normalized
        or "so dien thoai" in normalized
        or "dien thoai" in normalized
        or "email" in normalized
    ):
        return "co_so_lien_he"
    if "nganh" in normalized or "chuong trinh" in normalized:
        return "nganh_dao_tao"
    return None


def _normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value or "")
    folded = "".join(character for character in folded if not unicodedata.combining(character))
    return folded.lower().replace("đ", "d")


def _categories_from_question(question: str) -> tuple[str, ...]:
    category = topic_category(question)
    if category == "nhap_hoc":
        # The current verified 2026 corpus uses ``ho_so`` for enrollment
        # documents, while ``nhap_hoc`` remains a valid legacy/future label.
        # Apply the same semantic alias when callers use the retriever
        # directly instead of going through QueryPlan routing.
        return ("ho_so", "nhap_hoc")
    return (category,) if category else ()

#Bộ lọc dữ liệu và rào chắn an toàn (Metadata Filtering & Guardrails)
def _metadata_filter(
    target_year: int,
    categories: tuple[str, ...],
    data_roles: tuple[str, ...] = (),
) -> dict[str, object]:
    clauses: list[dict[str, object]] = [{"year": target_year}]
    if data_roles:
        # ``data_role`` comes from the reviewed document manifest and is the
        # authoritative routing label. A few structured records have a
        # fact-level category (for example tuition) that differs from their
        # containing file's category (scholarship/UniBridge); applying both
        # filters would silently drop valid chunks from that approved file.
        if len(data_roles) == 1:
            clauses.append({"data_role": data_roles[0]})
        else:
            clauses.append({"$or": [{"data_role": role} for role in data_roles]})
    elif len(categories) == 1:
        clauses.append({"category": categories[0]})
    elif categories:
        clauses.append({"$or": [{"category": category} for category in categories]})
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}

#Kiểm tra đường dẫn nguồn của tài liệu.
def _official_dhv_url(value: object) -> bool:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        has_credentials = parsed.username is not None or parsed.password is not None
    except ValueError:
        return False
    return bool(
        parsed.scheme.lower() == "https"
        and not has_credentials
        and (
            hostname in {"dhv.edu.vn", "www.dhv.edu.vn"}
            or hostname.endswith(".dhv.edu.vn")
        )
    )


def _filter_reason(
    document: Document,
    target_year: int,
    categories: tuple[str, ...],
    data_roles: tuple[str, ...] = (),
) -> str | None:
    metadata = document.metadata or {}
    if metadata.get("status") != "verified": #trạng thái tai liệu phải là "verified" để được chấp nhận
        return "status_not_verified"
    year = metadata.get("year")
    if isinstance(year, bool) or not isinstance(year, int) or year != target_year: #tài liệu phải có năm trùng với năm được yêu cầu
        return "year_mismatch"
    if str(metadata.get("school_code") or "").upper() != "DHV": #mã trường
        return "target_institution_mismatch"
    if not _official_dhv_url(metadata.get("source_url")): #nguồn tài liệu phải là trang chính thức
        return "source_not_official_dhv"
    if data_roles:
        if str(metadata.get("data_role") or "") not in data_roles:
            return "data_role_not_requested"
    elif categories and str(metadata.get("category") or "") not in categories:
        return "category_not_requested"
    if not str(document.page_content or "").strip():
        return "empty_content"
    return None


def _entity_terms(entity_filters: Mapping[str, object] | None) -> tuple[str, ...]:
    if not entity_filters:
        return ()
    values: list[str] = []
    for key in (
        "major_name",
        "major_code",
        "program_name",
        "parent_major",
        "candidate_majors",
        "candidate_programs",
    ):
        value = entity_filters.get(key)
        items = value if isinstance(value, (list, tuple, set)) else (value,)
        for item in items:
            folded = " ".join(_normalize(str(item or "").replace("&", " va ")).split())
            if folded and folded not in values:
                values.append(folded)
    return tuple(values)


def _entity_matches(
    document: Document,
    entity_filters: Mapping[str, object] | None,
    categories: Iterable[str] = (),
) -> bool:
    terms = _entity_terms(entity_filters)
    if not terms:
        return True
    metadata = document.metadata or {}
    category_values = {str(category) for category in categories}
    record_type = str(metadata.get("record_type") or "")
    has_specific_major = bool(metadata.get("major_name") or metadata.get("major_code"))

    # A major-specific query still needs verified general thresholds: the
    # published THPT floor and ĐGNL floor apply across majors, while the
    # catalogue row itself carries no threshold values. Keep these typed,
    # category-scoped rules in the candidate pool so the answer layer can
    # combine them with a major-specific exception when one exists.
    if not has_specific_major and (
        (
            "nguong_dau_vao" in category_values
            and metadata.get("category") == "nguong_dau_vao"
            and record_type == "application_threshold"
        )
        or (
            "xet_tuyen_bo_sung" in category_values
            and metadata.get("category") == "xet_tuyen_bo_sung"
            and record_type == "supplementary_threshold"
            and str(metadata.get("scope") or "").casefold()
            in {"most_programs", "all", "toàn bộ", "phần lớn chương trình"}
        )
        # The verified tuition rule applies to every major; year, school and
        # status are already enforced by ``_filter_reason``.
        or (
            "hoc_phi" in category_values
            and metadata.get("category") == "hoc_phi"
            and record_type == "tuition"
        )
        # Typed admission-method records can be matched at the school level.
        # Untyped page text is broader, so only let it pass when routing has
        # established that the user explicitly asked about admission methods.
        or (
            "phuong_thuc_xet_tuyen" in category_values
            and metadata.get("category") == "phuong_thuc_xet_tuyen"
            and (
                record_type == "admission_method"
                or (
                    record_type == "page_text"
                    and bool(entity_filters.get("schoolwide_admission_method_request"))
                )
            )
        )
    ):
        return True
    content = " ".join(_normalize(document.page_content.replace("&", " va ")).split())
    return any(term in content for term in terms)


def _inferred_entity_filters(query: str) -> dict[str, object]:
    """Giữ entity annotation khỏi bị prose mô tả che khuất.

    Khi caller không truyền filter riêng, chỉ đọc mã ngành hoặc các
    annotation do QueryPlan serialize sau ``intent:``; không suy đoán entity
    từ ngôn ngữ tự nhiên.
    """

    match = _MAJOR_CODE_RE.search(query or "")
    filters: dict[str, object] = {"major_code": match.group(0)} if match else {}

    # QueryPlan serializes canonical entities after the ``intent:`` marker.
    # Read those annotations when a caller only supplies ``retrieval_query``
    # (for example a Chroma audit/retrieval adapter), without guessing names
    # from arbitrary prose.
    annotation = (query or "").partition("intent:")[2]
    if annotation:
        fields = {
            "major_name",
            "major_code",
            "program_name",
            "parent_major",
            "candidate_majors",
            "candidate_programs",
        }
        for part in re.split(r"\s+(?=[a-z_]+:)", annotation):
            key, separator, value = part.partition(":")
            value = value.strip()
            if separator != ":" or key not in fields or not value:
                continue
            if key in {"candidate_majors", "candidate_programs"}:
                current = filters.get(key)
                values = list(current) if isinstance(current, list) else []
                if value not in values:
                    values.append(value)
                filters[key] = values
            else:
                filters[key] = value
    return filters

#Thuật toán Dynamic Top-K
def _catalog_list_query(query: str, categories: tuple[str, ...], entity_filters: Mapping[str, object]) -> bool:
    """Nhận diện truy vấn liệt kê để ưu tiên nguồn catalog có cấu trúc.

    Đây là một policy về dạng truy vấn, không phụ thuộc tên ngành. Tài liệu
    ``description`` vẫn được truy xuất cho câu hỏi mô tả/tư vấn; chỉ các yêu
    cầu liệt kê thuần catalog mới bỏ prose khỏi candidate pool và mở rộng hết
    danh mục thay vì giới hạn ở top-k semantic.
    """

    normalized = _normalize(query)
    if "diem_trung_tuyen" in categories:
        asks_for_all_major_scores = any(
            marker in normalized
            for marker in (
                "tat ca cac nganh",
                "toan bo cac nganh",
                "cac nganh tren",
                "cac nganh neu tren",
                "cac nganh vua ke",
                "cac nganh vua neu",
                "nhung nganh tren",
                "nhung nganh vua ke",
            )
        ) and any(
            marker in normalized
            for marker in ("diem san", "diem trung tuyen", "diem chuan", "diem dau vao", "nguong")
        )
        has_major_list_scope = not entity_filters or bool(
            entity_filters.get("candidate_majors")
        )
        if asks_for_all_major_scores and has_major_list_scope:
            # A multi-major score table is only complete when every verified
            # score row in the requested category reaches evidence selection.
            # Top-k ranking had previously kept one or two rows and the LLM
            # filled the gap with a generic threshold from another source.
            return True
    if entity_filters:
        return False
    if "nganh_dao_tao" in categories:
        return any(
            marker in normalized
            for marker in (
                "danh sach",
                "liet ke",
                "bao nhieu nganh",
                "nhieu nganh",
                "bao nhiu nganh",
                "nhiu nganh",
                "may nganh",
                "so luong nganh",
                "tat ca cac nganh",
                "co nhung nganh",
                "cac nganh",
                "nganh gi",
                "nganh nao",
                "nhung nganh",
                "chuong trinh nao",
                "chuong trinh gi",
                "co may chuong trinh",
                "intent:danh_sach_nganh",
                "intent:danh_sach_chuong_trinh",
                "intent:tu_van_chon_nganh",
            )
        )
    if (
        "phuong_thuc_xet_tuyen" in categories
        and "intent:hoi_phuong_thuc_xet_tuyen" in normalized
    ):
        return any(
            marker in normalized
            for marker in (
                "cac phuong thuc",
                "nhung phuong thuc",
                "liet ke",
                "liet ra",
                "moi phuong thuc",
                "tung phuong thuc",
            )
        )
    return False

#Tri-Hybrid Ranking Algorithm
def _rank_hybrid_candidates_with_audit(
    query: str,
    candidates: Iterable[Document],
    vector_documents: list[Document],
    vector_scores: dict[str, float],
    target_year: int,
    top_k: int,
    *,
    categories: Iterable[str] = (),
    entity_filters: Mapping[str, object] | None = None,
    data_roles: Iterable[str] = (),
) -> tuple[list[Document], dict[str, dict[str, object]]]:
    category_values = tuple(str(category) for category in categories if str(category))
    data_role_values = tuple(str(role) for role in data_roles if str(role))
    unique: dict[str, Document] = {}
    seen_contents: set[str] = set()
    for document in candidates: #lọc các tài liệu dựa trên năm, danh mục, vai trò dữ liệu và thực thể
        if _filter_reason(document, target_year, category_values, data_role_values) is not None:
            continue
        if not _entity_matches(document, entity_filters, category_values):
            continue
        # Index có vài chunk trùng nội dung dưới chunk_id khác nhau; chỉ giữ bản đầu.
        content_key = " ".join(str(document.page_content or "").split())
        if content_key in seen_contents:
            continue
        seen_contents.add(content_key)
        unique.setdefault(_document_identity(document), document)

    if _catalog_list_query(query, category_values, entity_filters or {}):
        top_k = len(unique)

    dense_rank = { #lấy thứ hạng của các tài liệu vector dựa trên điểm số vector
        _document_identity(document): rank
        for rank, document in enumerate(vector_documents, start=1)
        if _document_identity(document) in unique
    }
    structured_documents = lookup_structured_documents(query, unique.values(), entity_filters)
    structured_rank = {
        _document_identity(document): rank
        for rank, document in enumerate(structured_documents, start=1)
    }
    bm25_scores = _bm25_scores(query, unique.values())
    bm25_ranked = [ #lấy các tài liệu được xếp hạng theo BM25
        identity
        for identity in sorted(
            unique,
            key=lambda identity: (-bm25_scores.get(identity, 0.0), identity),
        )
        if bm25_scores.get(identity, 0.0) > 0.0
    ]
    bm25_rank = {identity: rank for rank, identity in enumerate(bm25_ranked, start=1)}
    rrf_scores: dict[str, float] = {identity: 0.0 for identity in unique}# 1. Khởi tạo điểm RRF ban đầu cho tất cả tài liệu bằng 0.0
    for rank, identity in enumerate(bm25_ranked, start=1): # 2. Cộng điểm từ công cụ Từ khóa BM25: 1.0 / (60 + rank_bm25)
        rrf_scores[identity] += 1.0 / (_RRF_K + rank)
    for rank, document in enumerate(vector_documents, start=1):# 3. Cộng điểm từ công cụ Ngữ nghĩa Vector: 1.0 / (60 + rank_dense)
        identity = _document_identity(document)
        if identity in rrf_scores:
            rrf_scores[identity] += 1.0 / (_RRF_K + rank)
    # 4. Cộng điểm từ Bảng biểu SQLite với TRỌNG SỐ 2.0 (nhân đôi lá phiếu bầu):
    #    2.0 / (60 + rank_structured)
    for identity, rank in structured_rank.items():
        rrf_scores[identity] += 2.0 / (_RRF_K + rank)
    # A dense search can miss an exact structured record while the collection
    # keyword pass recovers it. Give that lexical vote a second, bounded
    # contribution only when no dense vote exists for the same document.
    # This keeps hybrid retrieval useful for dates/codes without replacing the
    # normal BM25+dense fusion for documents found by both paths.
    for identity, rank in bm25_rank.items():
        if identity not in dense_rank and identity not in structured_rank:
            rrf_scores[identity] += 1.0 / (_RRF_K + rank)

    ranking = sorted( #sắp xếp ds tài liệu theo RRF
        unique,
        key=lambda identity: (
            -rrf_scores[identity],# Tiêu chí 1: Điểm RRF cao nhất xếp đầu (dấu trừ để đảo thành giảm dần)
            structured_rank.get(identity, 10**6), # Tiêu chí phụ 1: Ưu tiên ai có thứ hạng Bảng biểu SQLite tốt hơn
            bm25_rank.get(identity, 10**6),# Tiêu chí phụ 2: Ưu tiên ai có thứ hạng Từ khóa BM25 tốt hơn
            dense_rank.get(identity, 10**6),# Tiêu chí phụ 3: Ưu tiên ai có thứ hạng Vector tốt hơn
            vector_scores.get(identity, 10**6), # Tiêu chí phụ 4: Khoảng cách vector chi tiết
            identity,# Tiêu chí phụ 5: Xếp theo mã ID bảng chữ cái (chống ngẫu nhiên)
        ),
    )
    fusion = {
        identity: {
            "bm25_rank": bm25_rank.get(identity),
            "bm25_score": bm25_scores.get(identity, 0.0),
            "dense_rank": dense_rank.get(identity),
            "dense_score": vector_scores.get(identity),
            "structured_rank": structured_rank.get(identity),
            "structured_weight": 2.0 if identity in structured_rank else 0.0,
            "rrf_score": rrf_scores[identity],
        }
        for identity in unique
    }
    return [unique[identity] for identity in ranking[:top_k]], fusion


def _audit_hit(
    document: Document,
    rank: int,
    query: str,
    vector_documents: list[Document],
    fusion: Mapping[str, object] | None = None,
) -> dict[str, object]:
    metadata = document.metadata or {}
    keyword_score = _keyword_score(query, document)
    vector_rank = next(
        (
            position
            for position, candidate in enumerate(vector_documents, start=1)
            if _document_identity(candidate) == _document_identity(document)
        ),
        None,
    )
    return {
        "rank": rank,
        "score": keyword_score,
        "keyword_score": keyword_score,
        "vector_rank": vector_rank,
        **dict(fusion or {}),
        "category": metadata.get("category"),
        "year": metadata.get("year"),
        "status": metadata.get("status"),
        "title": metadata.get("title"),
        "source_file": metadata.get("source_file"),
        "data_role": metadata.get("data_role"),
        "chunk_id": metadata.get("chunk_id"),
        "content_preview": document.page_content[:220].replace("\n", " | "),
    }


class DHVRetriever:
    """Trình truy xuất Chroma kết hợp (hybrid) tải trễ, sử dụng hợp đồng embedding của Task B.

    Chroma vẫn là nguồn dữ liệu gốc. BM25, vector và lookup SQLite trên metadata
    bản ghi JSON cùng truy hồi từ collection đã xác minh; không ghi vào
    collection, tạo dữ kiện mới hay thay đổi embedding.
    """

    def __init__( #khởi tạo với cơ chế nạp trễ (Lazy Loading)
        self,
        *,
        settings_obj: Settings = settings,
        store_factory: Callable[..., Any] = Chroma,
        embedding_factory: Callable[..., Any] = create_embeddings,
    ) -> None:
        self.settings = settings_obj
        self._store_factory = store_factory
        self._embedding_factory = embedding_factory
        self._embedding_cache: dict[tuple[str, str, str | None], Any] = {}
        self._lock = threading.Lock() #bảo vệ truy cập đồng thời vào bộ nhớ cache embedding

    def retrieve(self, question: str) -> list[Document]:
        """Truy xuất các tài liệu đã xác thực cho năm cơ sở tri thức được cấu hình.

        Một yêu cầu rõ ràng về năm khác sẽ được coi là không có dữ liệu. Điều này rất
        quan trọng vì nếu không, truy xuất vector (dense retrieval) sẽ trả về các đoạn (chunks)
        năm 2026 gần đúng cho một câu hỏi về năm 2027.
        """

        return list(self.retrieve_with_audit(question).documents)

    def retrieve_with_audit( #Hàm điều phối truy xuất với kiểm toán, trả về kết quả và dấu vết kiểm toán
        self,
        question: str,
        *,
        categories: Iterable[str] | None = None,
        data_roles: Iterable[str] | None = None,
        retrieval_query: str | None = None,
        entity_filters: Mapping[str, object] | None = None,
        top_k: int | None = None,
    ) -> RetrievalResult:
        """Truy xuất top-k chunk đã xác thực và trả về bản kiểm toán không kèm phần sinh văn bản."""

        original_query = (question or "").strip()
        query = (retrieval_query or "").strip() or original_query
        effective_top_k = max(1, int(top_k or self.settings.retriever_top_k))
        effective_entity_filters = (
            dict(entity_filters)
            if entity_filters is not None
            else _inferred_entity_filters(query)
        )
        empty_audit = RetrievalAudit(
            query=original_query,
            normalized_query=_normalize(query),
            metadata_filter={"year": self.settings.target_year},
            top_k=effective_top_k,
            hits=(),
        )
        if not query:
            return RetrievalResult((), empty_audit)
        year = requested_year(original_query) or requested_year(query)
        if year is not None and year != self.settings.target_year:
            return RetrievalResult((), empty_audit)

        persist_directory = Path(self.settings.chroma_persist_dir)
        if not persist_directory.exists() or not persist_directory.is_dir():
            raise VectorDatabaseError(
                f"Chroma persist directory is missing: {persist_directory}"
            )

        embedding_config = resolve_embedding_config(settings_obj=self.settings)
        emb_key = (
            embedding_config.backend,
            embedding_config.model,
            embedding_config.base_url,
        )
        with self._lock:
            embedding_function = self._embedding_cache.get(emb_key)
            if embedding_function is None:
                try:
                    embedding_function = self._embedding_factory(
                        backend=embedding_config.backend,
                        model=embedding_config.model,
                        ollama_base_url=embedding_config.base_url,
                        settings_obj=self.settings,
                    )
                    self._embedding_cache[emb_key] = embedding_function
                except Exception as exc:
                    if embedding_config.backend == "ollama":
                        raise RetrieverEmbeddingError("query embedding service failed") from exc
                    raise VectorDatabaseError("query embedding backend could not be created") from exc

        try:
            vector_store = self._store_factory(
                collection_name=self.settings.chroma_collection,
                persist_directory=str(persist_directory),
                embedding_function=embedding_function,
            )
        except Exception as exc:
            raise VectorDatabaseError("ChromaDB could not be opened") from exc

        requested_categories = tuple(
            str(category)
            for category in (categories if categories is not None else _categories_from_question(original_query))
            if str(category)
        )
        requested_data_roles = tuple(str(role) for role in (data_roles or ()) if str(role))
        metadata_filter = _metadata_filter(
            self.settings.target_year,
            requested_categories,
            requested_data_roles,
        )
        candidates: list[Document] = []
        vector_documents: list[Document] = []
        vector_scores: dict[str, float] = {}
        fusion: dict[str, dict[str, object]] = {}
        try:
            collection_metadata = getattr(vector_store._collection, "metadata", None)
            try:
                validate_embedding_metadata(collection_metadata, embedding_config)
            except ValueError as exc:
                raise VectorDatabaseError(str(exc)) from exc
            embed_query = getattr(embedding_function, "embed_query", None)
            if not callable(embed_query):
                raise VectorDatabaseError(
                    "configured embedding backend does not provide embed_query()"
                )
            query_vector = list(embed_query(query))
            try:
                validate_embedding_metadata(
                    collection_metadata,
                    embedding_config,
                    query_dimension=len(query_vector),
                )
            except ValueError as exc:
                raise VectorDatabaseError(str(exc)) from exc
            count = vector_store._collection.count()
            if count <= 0:
                raise VectorDatabaseError("Chroma collection is empty")

            vector_documents, vector_scores = self._vector_search(
                vector_store,
                query,
                metadata_filter,
                effective_top_k,
                query_vector=query_vector,
            )
            candidates = self._collection_candidates(vector_store, metadata_filter)
            if not candidates:
                candidates = list(vector_documents)
            expand_catalog_results = _catalog_list_query(
                query,
                requested_categories,
                effective_entity_filters,
            )
            if expand_catalog_results:
                candidates = [
                    candidate
                    for candidate in candidates
                    if str((candidate.metadata or {}).get("data_role") or "").strip().casefold()
                    != "description"
                ]
            ranking_limit = len(candidates) if expand_catalog_results else effective_top_k
            documents, fusion = _rank_hybrid_candidates_with_audit(
                query,
                candidates,
                vector_documents,
                vector_scores,
                self.settings.target_year,
                ranking_limit,
                categories=requested_categories,
                entity_filters=effective_entity_filters,
                data_roles=requested_data_roles,
            )
        except RetrieverEmbeddingError:
            raise
        except VectorDatabaseError:
            raise
        except Exception as exc:
            if embedding_config.backend == "ollama":
                raise RetrieverEmbeddingError("query embedding service failed") from exc
            raise VectorDatabaseError("Chroma similarity search failed") from exc
        finally:
            close_chroma_store(vector_store)

        candidate_audits: list[dict[str, object]] = []
        filtered_audits: list[dict[str, object]] = []
        selected_ids = {_document_identity(document) for document in documents}
        for position, candidate in enumerate(candidates, start=1):
            identity = _document_identity(candidate)
            reason = _filter_reason(
                candidate,
                self.settings.target_year,
                requested_categories,
                requested_data_roles,
            )
            if reason is None and effective_entity_filters and not _entity_matches(
                candidate, effective_entity_filters, requested_categories
            ):
                reason = "entity_not_in_document"
            item = {
                "candidate_rank": position,
                "chunk_id": (candidate.metadata or {}).get("chunk_id"),
                "category": (candidate.metadata or {}).get("category"),
                "data_role": (candidate.metadata or {}).get("data_role"),
                "year": (candidate.metadata or {}).get("year"),
                "status": (candidate.metadata or {}).get("status"),
                "selected": identity in selected_ids,
                "filter_reason": reason,
                "content_preview": candidate.page_content[:220].replace("\n", " | "),
            }
            if reason is None:
                item.update(fusion.get(identity, {}))
                candidate_audits.append(item)
            else:
                filtered_audits.append(item)
        hits = tuple(
            _audit_hit(document, rank, query, vector_documents, fusion.get(_document_identity(document)))
            for rank, document in enumerate(documents, start=1)
        )
        audit = RetrievalAudit(
            query=original_query,
            normalized_query=_normalize(query),
            metadata_filter=metadata_filter,
            top_k=effective_top_k,
            hits=hits,
            candidates=tuple(candidate_audits),
            filtered_candidates=tuple(filtered_audits),
            fusion_method="bm25+dense+structured+rrf" if any(
                item.get("structured_rank") is not None for item in fusion.values()
            ) else "bm25+dense+rrf",
        )
        return RetrievalResult(tuple(documents), audit)

    def _vector_search( #tìm kiếm Vector ngữ nghĩa
        self,
        vector_store: Any,
        query: str,
        metadata_filter: dict[str, object],
        top_k: int,
        *,
        query_vector: list[float] | None = None,
    ) -> tuple[list[Document], dict[str, float]]:
        try:
            by_vector = getattr(vector_store, "similarity_search_by_vector", None)
            if query_vector is not None and callable(by_vector):
                return list(by_vector(query_vector, k=top_k, filter=metadata_filter)), {}
            if hasattr(vector_store, "similarity_search_with_score"):
                pairs = vector_store.similarity_search_with_score(
                    query,
                    k=top_k,
                    filter=metadata_filter,
                )
                documents = [pair[0] for pair in pairs]
                scores = {
                    _document_identity(document): float(pair[1])
                    for document, pair in zip(documents, pairs)
                }
                return documents, scores
            documents = vector_store.similarity_search(
                query,
                k=top_k,
                filter=metadata_filter,
            )
            return list(documents), {}
        except Exception as exc:
            if self.settings.embedding_backend == "ollama":
                raise RetrieverEmbeddingError("query embedding service failed") from exc
            raise VectorDatabaseError("Chroma similarity search failed") from exc

    @staticmethod
    def _collection_candidates( #
        vector_store: Any,
        metadata_filter: dict[str, object],
    ) -> list[Document]:
        """Đọc collection hiện có để xếp hạng lại bằng từ khóa, tuyệt đối không thay đổi collection."""

        getter = getattr(vector_store, "get", None)
        if not callable(getter):
            return []
        try:
            payload = getter(
                where=metadata_filter,
                include=["documents", "metadatas"],
            )
        except Exception:
            return []
        if not isinstance(payload, Mapping):
            return []
        documents = payload.get("documents") or []
        metadatas = payload.get("metadatas") or []
        if not isinstance(documents, (list, tuple)) or not isinstance(metadatas, (list, tuple)):
            return []
        return [
            Document(
                page_content=str(content or ""),
                metadata=dict(metadata) if isinstance(metadata, Mapping) else {},
            )
            for content, metadata in zip(documents, metadatas)
            if content
        ]


def retrieve_documents(question: str) -> list[Document]:
    """Hàm tiện ích cho các nơi gọi sử dụng cài đặt mặc định."""

    return DHVRetriever().retrieve(question)


__all__ = [
    "DHVRetriever",
    "RetrievalAudit",
    "RetrieverEmbeddingError",
    "RetrieverError",
    "RetrievalResult",
    "VectorDatabaseError",
    "requested_year",
    "topic_category",
    "retrieve_documents",
]
