"""Xác thực bằng chứng đối với đầu ra của model trước khi nó hiển thị lên giao diện."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping
from urllib.parse import urlparse

from src.config.settings import settings

from .evidence import EvidenceBundle
from .query_semantics import (
    enrollment_request,
    excluded_fee_items,
    excludes_optional_english_test,
    is_fee_table_page_text,
    is_semester_fee_total_question,
    is_tuition_increase_question,
    mentions_optional_english_test,
    normalize_semantic_text,
    should_include_optional_english_fee,
)
from .year_semantics import extract_requested_year


FALLBACK_ANSWER = (
    "Mình chưa có thông tin chính xác để trả lời câu này. "
    "Bạn có thể hỏi bộ phận tuyển sinh DHV để được hướng dẫn cụ thể nhé."
)
OUT_OF_SCOPE_ANSWER = (
    "Tôi không thể trả lời câu hỏi này vì nội dung không nằm trong phạm vi tuyển sinh "
    "của Trường Đại học Hùng Vương TP.HCM. Tôi chỉ hỗ trợ các câu hỏi liên quan đến "
    "tuyển sinh của trường."
)
EXTERNAL_SCHOOL_ANSWER = (
    "Mình hỗ trợ tuyển sinh Trường Đại học Hùng Vương TP.HCM, "
    "nên chưa thể trả lời chính xác về trường khác. "
    "Mình có thể hỗ trợ bạn về điểm chuẩn, học phí, học bổng, hồ sơ hoặc "
    "ngành đào tạo của Trường Đại học Hùng Vương TP.HCM."
)
MIXED_SCHOOL_ANSWER = (
    "Mình có thể hỗ trợ bạn về DHV, nhưng chưa đủ thông tin về trường còn lại "
    "để so sánh chính xác."
)
AMBIGUOUS_SCHOOL_ANSWER = (
    "Bạn đang hỏi Trường Đại học Hùng Vương TP.HCM phải không? "
    "Vui lòng nêu rõ TP.HCM hoặc DHV để mình tra cứu chính xác."
)
CLARIFICATION_ANSWER = (
    "Bạn muốn biết điểm sàn (ngưỡng đầu vào), điểm trúng tuyển hay điểm của đợt "
    "xét tuyển bổ sung?"
)
OLLAMA_OFFLINE_ANSWER = (
    "Hiện mình chưa thể trả lời được. Bạn thử lại sau một chút nhé."
)
OLLAMA_TIMEOUT_ANSWER = "Mình chưa trả lời kịp phần này. Bạn thử lại sau nhé."
VECTOR_DB_ERROR_ANSWER = (
    "Hiện mình chưa tra cứu được thông tin tuyển sinh. Bạn thử lại sau một chút nhé."
)
ERROR_ANSWER = "Mình gặp trục trặc khi trả lời câu này. Bạn thử lại sau nhé."

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s)>]+", re.IGNORECASE)

# Model đôi khi chép lại tên thẻ/biến trong prompt ("Theo thông tin từ CONTEXT, ...").
# Đó là chi tiết nội bộ, không được hiển thị cho người dùng.
_PROMPT_TAG_RE = re.compile(
    r"</?\s*(?:CONTEXT|ENTITIES|INTENT|QUESTION|EVIDENCE|ANSWER_PLAN)\s*>",
    re.IGNORECASE,
)
_PROMPT_REFERENCE_CLAUSE_RE = re.compile(
    r"(?:^|(?<=[.!?\n]))[ \t]*"
    r"(?:(?:theo|dựa\s+(?:trên|vào)|căn\s+cứ\s+(?:vào|theo)|từ|như\s+trong|như)\s+)"
    r"(?:(?:các\s+)?(?:thông\s+tin|dữ\s+liệu|nội\s+dung|tài\s+liệu)\s+)?"
    r"(?:(?:trong|từ|ở|của)\s+)?(?:the\s+)?(?:CONTEXT|ngữ\s+cảnh(?:\s+được\s+cung\s+cấp)?)"
    r"\s*[,:;-]?\s*",
    re.IGNORECASE,
)
_PROMPT_LEAK_RE = re.compile(r"\bCONTEXT\b|ngữ\s+cảnh\s+được\s+cung\s+cấp", re.IGNORECASE)
_PROMPT_INSTRUCTION_LEAK_MARKERS = (
    "ban dap an truoc da bo sot noi dung bat buoc",
    "o lan tra loi nay hay bao gom day du cac cum/tieu de sau",
    "khong bo bat ky muc nao",
    "ban dap an moi",
    "ban nhap can kiem tra",
    "cau tra loi moi",
    "checklist mapping bat buoc",
)


def _strip_prompt_references(text: str) -> str:
    """Bỏ phần dẫn nguồn kiểu 'Theo CONTEXT,' và viết hoa lại đầu câu."""

    cleaned = _PROMPT_TAG_RE.sub("", text)

    def _drop_clause(match: re.Match[str]) -> str:
        return match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip(" \t"))]

    previous = None
    while previous != cleaned:
        previous = cleaned
        cleaned = _PROMPT_REFERENCE_CLAUSE_RE.sub(_drop_clause, cleaned, count=1)
    # Viết hoa chữ cái đầu của câu vừa bị cắt tiền tố.
    cleaned = re.sub(
        r"(^|[.!?]\s+|\n)([a-zà-ỹ])",
        lambda m: m.group(1) + m.group(2).upper(),
        cleaned,
    )
    return cleaned


def has_prompt_leak(answer: str) -> bool:
    """True nếu câu trả lời vẫn nhắc tới tên thẻ/biến nội bộ của prompt."""

    if not isinstance(answer, str):
        return False
    if _PROMPT_LEAK_RE.search(answer):
        return True
    normalized = normalize_semantic_text(answer)
    return any(marker in normalized for marker in _PROMPT_INSTRUCTION_LEAK_MARKERS)
_MARKDOWN_LINK_RE = re.compile(
    r"\[([^\]]+)\]\(\s*.*?\)(?=[.,!?;:\s]|$)", re.IGNORECASE
)
_TOKEN_RE = re.compile(r"\d[\d.,]*|[A-Za-zÀ-ỹĐđ]+", re.UNICODE)
_LABELED_AMOUNT_RE = re.compile(
    r"(?:học phí|hoc phi)[^\n]{0,100}?(?:[:=]|\blà\b|\bla\b)\s*(\d[\d.,]*)",
    re.IGNORECASE,
)
_METHOD_LABELS = {
    "thpt": r"(?:tốt nghiệp|tot nghiep|thi thpt|thi tn thpt)",
    "hoc_ba": r"(?:học bạ|hoc ba|học tập thpt)",
    "dgnl": r"(?:đánh giá năng lực|danh gia nang luc|đgnl|dgnl)",
}
_SUPPLEMENTARY_DATE_RE = re.compile(
    r"(?:đến hết ngày|den het ngay|đến ngày|den ngay)\s*(\d{1,2}/\d{1,2}/\d{4})",
    re.IGNORECASE,
)
_DATE_LITERAL_RE = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]20\d{2}\b")
_YEAR_LITERAL_RE = re.compile(r"\b20\d{2}\b")
_CONTACT_NUMBER_RE = re.compile(
    r"(?<!\d)(?:\+?\d)(?:[\s().-]?\d){7,14}(?!\d)"
)
_EMAIL_LITERAL_RE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE
)
_ENTITY_CLAIM_RE = re.compile(
    r"(?:^|[;,]\s*|[—-]\s*)"
    r"(?P<entity>[^,.;:\n]{1,90}?)\s+"
    r"(?:có|là|thuộc|gồm|nhận|được tuyển|từ)\b",
    re.IGNORECASE,
)
_ORGANIZATION_RE = re.compile(
    # Run against _fold_text() output so institution names are recognized in
    # both Vietnamese and unaccented model drafts (e.g. "Dai hoc FPT").
    r"\b(?:truong\s+dai hoc|dai hoc)\s+[^,.;:\n]{2,90}",
)
_TRUSTED_SCHOOL_NAMES = frozenset(
    {
        "truong dai hoc hung vuong tphcm",
        "truong dai hoc hung vuong tp hcm",
        "truong dai hoc hung vuong tp",
        "dai hoc hung vuong tphcm",
        "dai hoc hung vuong tp hcm",
        "dai hoc hung vuong tp",
    }
)
_SCORE_TYPE_MARKERS = {
    "application_threshold": ("điểm sàn", "ngưỡng đầu vào", "điểm đầu vào"),
    "admission_score": ("điểm trúng tuyển", "điểm chuẩn"),
    "supplementary_threshold": ("xét tuyển bổ sung", "tuyển sinh bổ sung"),
}
_STOPWORDS = frozenset(
    {
        "va", "la", "cua", "cho", "toi", "ban", "mot", "nhung", "duoc",
        "theo", "trong", "nam", "nay", "co", "den", "tu", "voi", "cac",
        "tien", "diem",
    }
)


def validate_model_answer(
    raw_answer: str,
    evidence: EvidenceBundle,
    *,
    question: str = "",
    analysis: Mapping[str, object] | Any | None = None,
    target_year: int | None = None,
) -> dict[str, object]:
    """Chỉ chấp nhận câu trả lời có cơ sở với ánh xạ điểm số có cấu trúc chính xác.

    Hàm này không bao giờ tự tạo ra câu trả lời thay thế từ bằng chứng. Nếu
    xác thực thất bại sẽ trả về ``no_data``; lớp điều phối (orchestration) có thể
    yêu cầu LLM trả lời lại một lần nữa kèm hướng dẫn sửa lỗi và xác thực lại.
    """

    scope_failure = _school_scope_boundary_failure(analysis)
    if scope_failure:
        # The validator is a second line of defence.  It must not accept DHV
        # evidence when upstream analysis has already classified the question
        # as external, mixed, or unresolved school scope.
        return _failed(scope_failure)
    if not evidence.is_usable:
        return _failed("evidence_empty")
    expected_year = settings.target_year if target_year is None else int(target_year)
    evidence_failure = _evidence_contract_failure(evidence, target_year=expected_year)
    if evidence_failure:
        return _failed(evidence_failure)
    answer = sanitize_answer(
        raw_answer,
        allowed_urls=_verified_contact_channel_urls(evidence),
    )
    if _is_model_fallback(answer) or not answer:
        return _failed("model_fallback")
    if has_prompt_leak(answer):
        # Phần dẫn nguồn đơn giản đã được cắt ở sanitize_answer; còn sót nghĩa là
        # câu trả lời đang nói về prompt thay vì nội dung tuyển sinh.
        return _failed("prompt_leak")
    contract_failure = _answer_contract_failure(answer, evidence, question, analysis)
    if contract_failure:
        return _failed(contract_failure)
    contact_channel_failure = _unsupported_contact_channel_claim(answer, evidence)
    if contact_channel_failure:
        return _failed(contact_channel_failure)
    fee_total_failure = _optional_fee_total_failure(
        answer, evidence, question, target_year=expected_year
    )
    if fee_total_failure:
        return _failed(fee_total_failure)
    if not _is_supported_by_evidence(answer, evidence) and not _supports_optional_fee_sum(
        answer, evidence, question, target_year=expected_year
    ):
        return _failed("ungrounded")
    relation_failure = _program_relation_failure(answer, evidence, analysis)
    if relation_failure:
        return _failed(relation_failure)
    catalog_failure = _program_catalog_failure(answer, evidence, question, analysis)
    if catalog_failure:
        return _failed(catalog_failure)
    major_catalog_failure = _major_catalog_failure(answer, evidence, analysis)
    if major_catalog_failure:
        return _failed(major_catalog_failure)
    advisory_choice_failure = _advisory_choice_failure(answer, analysis)
    if advisory_choice_failure:
        return _failed(advisory_choice_failure)
    advisory_fit_failure = _advisory_fit_failure(answer, evidence, analysis)
    if advisory_fit_failure:
        return _failed(advisory_fit_failure)
    if _has_unsupported_named_entity(answer, evidence, analysis):
        return _failed("ungrounded_entity")
    literal_failure = _unsupported_contact_or_date_literal(answer, evidence, analysis)
    if literal_failure:
        return _failed(literal_failure)
    if _contains_forbidden_admission_claim(answer):
        return _failed("personal_admission_claim")

    if not _has_required_labeled_amount(answer, evidence, question):
        return _failed("tuition_label_or_value")
    score_failure = _score_mapping_failure(answer, evidence, question, analysis)
    if score_failure:
        return _failed(score_failure)
    score_semantics_failure = _score_semantics_failure(answer, evidence, question, analysis)
    if score_semantics_failure:
        return _failed(score_semantics_failure)
    if not _has_required_supplementary_date(answer, evidence, question):
        return _failed("supplementary_date")

    return {
        "answer": answer,
        "sources": [dict(source) for source in evidence.sources],
        "status": "ok",
    }


def _failed(reason: str) -> dict[str, object]:
    return {
        "answer": FALLBACK_ANSWER,
        "sources": [],
        "status": "no_data",
        "_validation_reason": reason,
    }


def _school_scope_boundary_failure(analysis: Mapping[str, object] | Any | None) -> str:
    """Reject factual DHV output for a non-DHV school target."""

    entities = _analysis_entities(analysis)
    target_school = str(entities.get("target_school") or "").upper()
    scope_reason = str(entities.get("scope_reason") or "").casefold()
    if target_school in {"OTHER_SCHOOL", "MIXED", "AMBIGUOUS"}:
        return "school_scope_boundary"
    if scope_reason in {"external_school", "mixed_school", "ambiguous_school"}:
        return "school_scope_boundary"
    return ""


def sanitize_answer(answer: str, *, allowed_urls: tuple[str, ...] = ()) -> str:
    """Strip unverified URLs while preserving exact verified contact links."""

    if not isinstance(answer, str):
        return ""
    cleaned = _strip_prompt_references(answer)
    preserved: list[tuple[str, str]] = []
    for index, url in enumerate(sorted(set(allowed_urls), key=len, reverse=True)):
        if not url:
            continue
        link_index = 0
        verified_markdown_link = re.compile(
            r"\[[^\]]+\]\(\s*" + re.escape(url) + r"\s*\)",
            re.IGNORECASE,
        )

        def protect_verified_link(match: re.Match[str]) -> str:
            nonlocal link_index
            token = f"DHVCONTACTURLTOKEN{index}LINK{link_index}END"
            link_index += 1
            preserved.append((token, match.group(0)))
            return token

        cleaned = verified_markdown_link.sub(protect_verified_link, cleaned)
        if url in cleaned:
            plain_token = f"DHVCONTACTPLAINURLTOKEN{index}END"
            cleaned = cleaned.replace(url, plain_token)
            preserved.append((plain_token, url))
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    for token, url in preserved:
        cleaned = cleaned.replace(token, url)
    return cleaned.strip()


def _verified_contact_channel_urls(evidence: EvidenceBundle) -> tuple[str, ...]:
    """Return official homepage and social URLs present in verified contact evidence."""
    channel_line = re.compile(
        r"^\s*(?:TikTok|Zalo|YouTube|Facebook)\s*:\s*(https?://\S+)\s*$",
        re.IGNORECASE,
    )
    urls: list[str] = []
    for chunk in evidence.chunks:
        if chunk.metadata.get("category") != "co_so_lien_he":
            continue
        source_url = str(chunk.metadata.get("source_url") or "").strip()
        if not _official_dhv_url(source_url):
            continue
        parsed_source = urlparse(source_url)
        source_host = (parsed_source.hostname or "").lower().rstrip(".")
        if (
            parsed_source.scheme.lower() == "https"
            and source_host in {"dhv.edu.vn", "www.dhv.edu.vn"}
            and parsed_source.path in {"", "/"}
            and parsed_source.username is None
            and parsed_source.password is None
            and source_url not in urls
        ):
            urls.append(source_url)
        for line in chunk.text.splitlines():
            match = channel_line.match(line)
            if match:
                url = match.group(1).rstrip(".,;")
                if url not in urls:
                    urls.append(url)
    return tuple(urls)


def _official_dhv_url(value: object) -> bool:
    try:
        parsed = urlparse(str(value or "").strip())
        hostname = (parsed.hostname or "").lower().rstrip(".")
        _ = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and parsed.username is None
        and parsed.password is None
        and (
            hostname in {"dhv.edu.vn", "www.dhv.edu.vn"}
            or hostname.endswith(".dhv.edu.vn")
        )
    )


def _evidence_contract_failure(
    evidence: EvidenceBundle,
    *,
    target_year: int = settings.target_year,
) -> str:
    """Kiểm tra metadata ở ngay boundary validator, kể cả khi bundle được tạo thủ công."""

    for chunk in evidence.chunks:
        metadata = chunk.metadata or {}
        if metadata.get("status") != "verified":
            return "evidence_status_not_verified"
        try:
            if int(metadata.get("year")) != target_year:
                return "evidence_year_mismatch"
        except (TypeError, ValueError, OverflowError):
            return "evidence_year_mismatch"
        if str(metadata.get("school_code") or "").upper() != "DHV":
            return "evidence_institution_mismatch"
        if not _official_dhv_url(metadata.get("source_url")):
            return "evidence_source_not_official"
    return ""


def _answer_contract_failure(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Kiểm tra các contract không nên giao cho LLM tự quyết định."""

    if _claims_official_status(answer):
        return "official_status_claim"

    # Trust the analysed request: re-reading the raw text mistakes ``nhận hồ sơ`` for paperwork.
    analysed = _analysis_entities(analysis)
    request = analysed["request_type"] if "request_type" in analysed else enrollment_request(question)
    folded_answer = _fold_text(answer)
    if request in {"documents", "reception_hours"} and re.search(
        r"(?:hoc phi|hoc bong|ho tro nhap hoc)[^\n]{0,70}\d[\d.,]*\s*(?:dong|vnd)\b", folded_answer
    ):
        return "requested_information_mismatch"
    if request == "documents" and not any(x in folded_answer for x in (
        "hoc ba", "can cuoc", "cccd", "giay chung nhan", "thu moi nhap hoc", "giay to",
    )):
        return "requested_information_mismatch"
    if request == "reception_hours":
        weekend = any(x in _fold_text(question) for x in ("thu bay", "chu nhat", "ngay le"))
        if not re.search(r"\b\d{1,2}(?::\d{2}|\s*gio)\b", folded_answer) and not (
            weekend and any(x in folded_answer for x in ("thu bay", "chu nhat", "ngay le"))
        ):
            return "requested_information_mismatch"

    entities = _analysis_entities(analysis)
    evidence_text = _fold_text(" ".join(chunk.text for chunk in evidence.chunks))
    expected_major = str(entities.get("major_name") or "").strip()
    expected_program = str(entities.get("program_name") or "").strip()
    if expected_program and _fold_text(expected_program) in evidence_text:
        if _fold_text(expected_program) not in _fold_text(answer):
            return "entity_mismatch"

    # Do not require every explanatory answer to repeat the major name: a
    # verified generic rule can be a valid response for a named major. Still
    # reject a different canonical major when the selected evidence exposes a
    # concrete major binding.
    if expected_major:
        expected_folded = _fold_text(expected_major)
        known_major_names = {
            _fold_text(str(fact.get("major_name") or ""))
            for fact in evidence.score_facts
            if fact.get("major_name")
        }
        known_major_names.update(
            _fold_text(str(relation.get("parent_major") or ""))
            for relation in evidence.entity_relations
            if relation.get("parent_major")
        )
        candidate_names = {
            _fold_text(value)
            for value in _candidate_strings(entities.get("candidate_majors"))
        }
        answer_folded = _fold_text(answer)
        if expected_folded in evidence_text:
            for other in known_major_names - {expected_folded} - candidate_names:
                if other and other in answer_folded:
                    return "entity_mismatch"

    answer_years = {int(value) for value in _YEAR_LITERAL_RE.findall(answer)}
    evidence_years = {
        int(chunk.metadata.get("year"))
        for chunk in evidence.chunks
        if str(chunk.metadata.get("year") or "").isdigit()
    }
    # Verified DHV material may contain legitimate historical dates (for
    # example the school's founding year) inside a 2026 document. Those
    # literals are allowed only when they are present in the selected chunk;
    # an unrelated year such as 2027 remains rejected below.
    evidence_text_years = {
        int(value) for value in _YEAR_LITERAL_RE.findall(" ".join(chunk.text for chunk in evidence.chunks))
    }
    requested_year = _requested_year(question, entities)
    allowed_years = evidence_years | evidence_text_years | ({requested_year} if requested_year else set())
    if answer_years and allowed_years and not answer_years.issubset(allowed_years):
        return "year_mismatch"

    institution_failure = _target_institution_failure(answer, evidence)
    if institution_failure:
        return institution_failure

    return ""


def _unbulleted(organization: str) -> str:
    """Join a name a PDF line break turned into a list bullet ("đại học\n- hùng vương").

    Only used against the trusted DHV names, so another school's name is never widened.
    """
    return " ".join(re.sub(r"\s[-–•]\s", " ", organization).split())


def _target_institution_failure(answer: str, evidence: EvidenceBundle) -> str:
    evidence_text = _fold_text(" ".join(chunk.text for chunk in evidence.chunks))
    folded_answer = _fold_text(answer)
    for match in _ORGANIZATION_RE.finditer(folded_answer):
        organization = match.group(0)
        unbulleted = _unbulleted(organization)
        # Institution support is checked as a complete normalized name, not
        # as token overlap; the fact that evidence mentions "university" or
        # "cooperation" cannot support a claim about a specific partner.
        if (
            organization in _TRUSTED_SCHOOL_NAMES
            or any(name.startswith(trusted) for name in (organization, unbulleted) for trusted in _TRUSTED_SCHOOL_NAMES)
            or organization in evidence_text
            or organization.startswith(("dai hoc chinh quy", "dai hoc he chinh quy"))
        ):
            continue
        return "institution_mismatch"
    return ""


def _claims_official_status(answer: str) -> bool:
    normalized = _fold_text(answer)
    return any(
        re.search(pattern, normalized)
        for pattern in (
            r"\b(?:toi|minh)\b[^.!?\n]{0,20}\b(?:la|dai dien|cua)\b[^.!?\n]{0,25}\bchinh thuc\b",
            r"\b(?:chatbot|tro ly)(?: nay)?\b[^.!?\n]{0,30}\bchinh thuc\b",
        )
    )


def _unsupported_contact_channel_claim(answer: str, evidence: EvidenceBundle) -> str:
    """Do not let generation invent an official contact channel or profile."""

    folded_answer = _fold_text(answer)
    folded_evidence = _fold_text(" ".join(chunk.text for chunk in evidence.chunks))
    for marker in ("fanpage", "hotline", "facebook", "zalo", "tiktok", "youtube"):
        if re.search(rf"\b{re.escape(marker)}\b", folded_answer) and not re.search(
            rf"\b{re.escape(marker)}\b", folded_evidence
        ):
            return "unsupported_contact_channel"
    return ""


def _requested_year(question: str, entities: Mapping[str, object]) -> int | None:
    value = entities.get("year")
    try:
        if value is not None:
            return int(value)
    except (TypeError, ValueError, OverflowError):
        pass
    return extract_requested_year(question)


def _is_supported_by_evidence(answer: str, evidence: EvidenceBundle) -> bool:
    answer_tokens = _meaningful_tokens(answer)
    evidence_tokens = _meaningful_tokens(" ".join(chunk.text for chunk in evidence.chunks))
    if not answer_tokens or not evidence_tokens:
        return False
    overlap = answer_tokens & evidence_tokens
    if not overlap:
        return False
    if len(answer_tokens) <= 6:
        return len(overlap) >= 2 or (len(overlap) >= 1 and any(token[0].isdigit() for token in overlap))
    overlap_ratio = len(overlap) / len(answer_tokens)
    return len(overlap) >= 3 and (overlap_ratio >= 0.18 or any(token[0].isdigit() for token in overlap))


def _supports_optional_fee_sum(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    *,
    target_year: int | None = None,
) -> bool:
    """Allow only the exact arithmetic explicitly requested from the sourced fee row."""

    expected_total = _optional_fee_total_from_evidence(
        evidence, question, target_year=target_year
    )
    if expected_total is None:
        return False
    folded_answer = _fold_text(answer)
    if not any(marker in folded_answer for marker in ("tong chi phi", "tong cong", "tong cac khoan")):
        return False
    formatted = f"{expected_total:,}".replace(",", ".")
    return _contains_numeric_literal(answer, formatted)


def _optional_fee_total_from_evidence(
    evidence: EvidenceBundle,
    question: str,
    *,
    target_year: int | None = None,
) -> int | None:
    # A total that excludes a named fee is not the published table total; the fee
    # formatter derives it from the verified rows, so this whole-table check does not apply.
    if not is_semester_fee_total_question(question) or excluded_fee_items(question):
        return None
    expected_year = settings.target_year if target_year is None else int(target_year)
    for chunk in evidence.chunks:
        metadata = chunk.metadata or {}
        if not is_fee_table_page_text(dict(metadata)):
            continue
        try:
            if int(metadata.get("year", 0)) != expected_year:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        source_url = str(metadata.get("source_url") or "").strip()
        if not _official_dhv_url(source_url):
            continue
        parsed_source = urlparse(source_url)
        source_host = (parsed_source.hostname or "").lower().rstrip(".")
        if (
            parsed_source.scheme.lower() != "https"
            or not source_host
            or not (source_host == "dhv.edu.vn" or source_host.endswith(".dhv.edu.vn"))
        ):
            continue
        text = re.sub(r"\s+", " ", chunk.text or "")
        match = re.search(
            r"TỔNG\s+CHI\s+PHÍ\s+HỌC\s+KỲ\s+I\s*"
            r"(\d{1,3}(?:\.\d{3})+)\s+đồng\s*\+\s*"
            r"(\d{1,3}(?:\.\d{3})+)\s+đồng",
            text,
            re.IGNORECASE,
        )
        if not match:
            continue
        amounts = [int(value.replace(".", "")) for value in match.groups()]
        if all(amount > 0 for amount in amounts):
            if mentions_optional_english_test(question) and not mentions_optional_english_test(text):
                continue
            if excludes_optional_english_test(question) and not any(
                marker in _fold_text(text)
                for marker in ("neu co", "neu ap dung", "tuy truong hop", "chi ap dung")
            ):
                continue
            return sum(amounts) if should_include_optional_english_fee(question) else amounts[0]
    return None


def _optional_fee_total_failure(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    *,
    target_year: int | None = None,
) -> str:
    expected_total = _optional_fee_total_from_evidence(
        evidence, question, target_year=target_year
    )
    if expected_total is None:
        if (
            is_semester_fee_total_question(question)
            and not excluded_fee_items(question)
            and re.search(r"\d{1,3}(?:\.\d{3})+", answer)
        ):
            return "optional_fee_total_unverified"
        return ""
    folded_answer = _fold_text(answer)
    if not any(marker in folded_answer for marker in ("tong chi phi", "tong cong", "tong cac khoan")):
        return "optional_fee_total_missing"
    formatted = f"{expected_total:,}".replace(",", ".")
    if not _contains_numeric_literal(answer, formatted):
        return "optional_fee_total_mismatch"
    if excludes_optional_english_test(question):
        # A response can repeat the correct base subtotal and still contradict
        # an exclusion by adding the optional fee afterward. Reject any larger
        # grouped currency amount in an excluded-total answer, even when the
        # expected subtotal also appears elsewhere in the sentence.
        for literal in re.findall(r"(?<!\d)(\d{1,3}(?:\.\d{3})+)(?!\d)", answer):
            if int(literal.replace(".", "")) > expected_total:
                return "optional_fee_total_mismatch"
    return ""


def _has_unsupported_named_entity(
    answer: str,
    evidence: EvidenceBundle,
    analysis: Mapping[str, object] | Any | None,
) -> bool:
    """Từ chối các thực thể tuyển sinh được nhắc tên nhưng không có trong văn bản truy xuất.

    Chỉ dựa vào việc trùng lặp từ khóa (token overlap) là quá lỏng lẻo: một câu trả lời có thể
    nhắc đến một ngành hoặc trường đại học không liên quan trong khi vẫn dùng lại một điểm số hợp lệ như 600.
    Lớp bảo vệ này kiểm tra các khẳng định dạng thực thể đối với văn bản bằng chứng thực tế và
    các mối quan hệ ngành/chương trình được suy ra từ bằng chứng. Các nhãn câu thông thường
    được bỏ qua, nhưng các ứng viên và tổ chức được nhắc tên phải xuất hiện nguyên văn
    sau khi chuẩn hóa.
    """

    evidence_text = _fold_text(" ".join(chunk.text for chunk in evidence.chunks))
    for match in _ORGANIZATION_RE.finditer(_fold_text(answer)):
        organization = match.group(0)
        if organization in _TRUSTED_SCHOOL_NAMES or _unbulleted(organization) in _TRUSTED_SCHOOL_NAMES:
            continue
        if organization not in evidence_text:
            return True

    entities = _analysis_entities(analysis)
    intent = str(analysis.get("intent")) if isinstance(analysis, Mapping) else str(getattr(analysis, "intent", ""))
    if intent not in {"TU_VAN_CHON_NGANH", "HOI_NGANH", "DANH_SACH_NGANH", "HOI_CHUONG_TRINH", "DANH_SACH_CHUONG_TRINH"}:
        return False
    allowed_names = {
        _fold_text(str(relation.get("program_name")))
        for relation in evidence.entity_relations
        if relation.get("program_name")
    }
    allowed_names.update(
        _fold_text(str(relation.get("parent_major")))
        for relation in evidence.entity_relations
        if relation.get("parent_major")
    )
    allowed_names.update(
        _fold_text(str(fact.get("major_name")))
        for fact in evidence.score_facts
        if fact.get("major_name")
    )
    # A candidate is allowed if it occurs in retrieved evidence, or was explicitly asked in a comparison query.
    user_query = _fold_text(
        str(
            analysis.get("normalized_question")
            if isinstance(analysis, Mapping)
            else getattr(analysis, "normalized_question", "")
        )
    )
    is_comparison = any(marker in user_query for marker in ("so sanh", "khac nhau", "khac biet", "giua"))
    for key in ("candidate_majors", "candidate_programs"):
        values = entities.get(key) if isinstance(entities, Mapping) else None
        if isinstance(values, (list, tuple)):
            for value in values:
                normalized = _fold_text(value)
                if normalized and (normalized in evidence_text or (is_comparison and normalized in user_query)):
                    allowed_names.add(normalized)

    generic_prefixes = (
        "diem ",
        "nguong ",
        "du lieu ",
        "voi ",
        "theo ",
        "so thich ",
        "chuyen nganh ",
        "cac nganh ",
        "cac lua chon ",
        "nhom nganh ",
        "nganh phu hop ",
        "danh sach ",
        "cao hon ",
        "thap hon ",
        "cao hon hoac bang ",
        "thap hon hoac bang ",
    )
    for match in _ENTITY_CLAIM_RE.finditer(answer):
        candidate = _fold_text(match.group("entity"))
        candidate = re.sub(r"^(?:nganh|chuong trinh)\s+", "", candidate).strip()
        residual = candidate
        for allowed in sorted(allowed_names, key=len, reverse=True):
            residual = residual.replace(allowed, " ")
        residual = re.sub(
            r"\b(?:va|hoac|cung|hai|ba|bon|nam|ban|toi|co|the|tham|khao|chuong|trinh|cac|nganh|phu|hop|"
            r"lua|chon|dang|can|nhac|den|voi|so|thich|la|thuoc|nam|trong|"
            r"nganh|cha|duoc|goi|y|nhu|mot|nhom|cac|van)\b",
            " ",
            residual,
        )
        if (
            not candidate
            or candidate.startswith(generic_prefixes)
            or any(term in candidate for term in ("diem ", "nguong ", "ho so", "so voi"))
        ):
            continue
        if residual.strip():
            return True

    return False


def _is_model_fallback(answer: str) -> bool:
    normalized = _fold_text(answer)
    if normalized.startswith(("minh chua co thong tin", "minh chua du thong tin", "minh chua xac nhan duoc")):
        return True
    return any(
        marker in normalized
        for marker in (
            "chua tim thay thong tin",
            "khong tim thay thong tin",
            "khong biet",
            "khong co thong tin",
            "khong the tra loi",
            "khong co trong bang chung",
            "khong co trong du lieu",
            "khong duoc de cap trong bang chung",
        )
    )


def _contains_forbidden_admission_claim(answer: str) -> bool:
    normalized = _fold_text(answer)
    return any(
        phrase in normalized
        for phrase in (
            "chac chan dau",
            "ban se dau",
            "du dieu kien trung tuyen",
            "dam bao trung tuyen",
            "chac chan trung tuyen",
            "du dieu kien xet tuyen",
            "dau chac",
        )
    )


def _program_relation_failure(
    answer: str,
    evidence: EvidenceBundle,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Từ chối một mã hoặc mối quan hệ mà corpus truy xuất không có ánh xạ."""

    entities = _analysis_entities(analysis)
    programs = list(_candidate_strings(entities.get("candidate_programs")))
    program = str(entities.get("program_name") or "")
    if program and program not in programs:
        programs.insert(0, program)
    if not programs:
        return ""
    answer_folded = _fold_text(answer)
    for program in programs:
        folded_program = _fold_text(program)
        if folded_program not in answer_folded:
            continue
        relations = [
            relation
            for relation in evidence.entity_relations
            if _fold_text(str(relation.get("program_name") or "")) == folded_program
        ]
        if not relations:
            if any(
                _fold_text(str(fact.get("major_name") or "")) == folded_program
                for fact in evidence.score_facts
            ):
                # Dòng điểm đã kiểm chứng nêu đúng tên chương trình này.
                continue
            return "program_relation_missing"
        # A program may be discussed as an option, but it must not be relabeled
        # as a standalone major in the model's answer.
        if re.search(rf"{re.escape(folded_program)}\s+la\s+nganh\b", answer_folded) or re.search(
            rf"\bnganh\s+{re.escape(folded_program)}\b", answer_folded
        ):
            return "program_relation_wrong"
        expected_parents = {
            _fold_text(str(relation.get("parent_major") or ""))
            for relation in relations
            if relation.get("parent_major")
        }
        relation_patterns = (
            rf"{re.escape(folded_program)}\s+thuoc\s+nganh\s+([^,.;]+)",
            rf"{re.escape(folded_program)}\s+la\s+chuong trinh\s+thuoc\s+nganh\s+([^,.;]+)",
            rf"{re.escape(folded_program)}\s+nam trong nganh(?:\s+cha)?\s+([^,.;]+)",
        )
        for pattern in relation_patterns:
            for parent_match in re.finditer(pattern, answer_folded):
                mentioned_parent = parent_match.group(1).strip()
                if expected_parents and not any(
                    mentioned_parent == parent
                    or mentioned_parent.startswith(parent + " ")
                    or parent.startswith(mentioned_parent + " ")
                    for parent in expected_parents
                ):
                    return "program_relation_wrong"
        if expected_parents and not any(parent in answer_folded for parent in expected_parents):
            return "program_relation_missing"
        expected_parent_codes = {
            str(fact.get("major_code"))
            for fact in evidence.score_facts
            if _fold_text(str(fact.get("major_name") or "")) in expected_parents
            and fact.get("major_code")
        }
        candidate_major_names = set(_candidate_strings(entities.get("candidate_majors")))
        allowed_codes = set(expected_parent_codes)
        allowed_codes.update(
            str(fact.get("major_code"))
            for fact in evidence.score_facts
            if str(fact.get("major_name") or "") in candidate_major_names
            and fact.get("major_code")
        )
        answer_codes = set(re.findall(r"\b\d{7}\b", answer))
        if answer_codes and not answer_codes.issubset(allowed_codes):
            return "program_relation_wrong"
        for pattern in relation_patterns:
            for parent_match in re.finditer(pattern, answer_folded):
                mentioned_parent = parent_match.group(1).strip()
                mentioned_codes = set(re.findall(r"\b\d{7}\b", mentioned_parent))
                if mentioned_codes and expected_parent_codes and not mentioned_codes.issubset(expected_parent_codes):
                    return "program_relation_wrong"
    return ""


def _candidate_strings(value: object) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value if str(item).strip())


def _program_catalog_failure(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Xác thực phạm vi danh mục, độ bao phủ mối quan hệ và các bộ đếm tất định."""

    entities = _analysis_entities(analysis)
    if isinstance(analysis, Mapping):
        intent = str(analysis.get("intent") or "")
    else:
        intent = str(getattr(analysis, "intent", "") or "")
    if intent != "DANH_SACH_CHUONG_TRINH":
        return ""

    normalized_question = _fold_text(question)
    operation = str(entities.get("catalog_operation") or "")
    if not operation:
        count_requested = bool(
            re.search(r"\b(?:bao nhieu|may|so luong)\b.{0,32}\b(?:chuong trinh|chuyen nganh)\b", normalized_question)
            or re.search(r"\b(?:chuong trinh|chuyen nganh)\b.{0,32}\b(?:bao nhieu|may|so luong)\b", normalized_question)
        )
        list_requested = any(
            marker in normalized_question
            for marker in ("danh sach", "liet ke", "liet ra", "co nhung", "nhung", "cac", "gom", "nao")
        )
        operation = (
            "LIST_AND_COUNT" if count_requested and list_requested
            else "COUNT" if count_requested
            else "LIST"
        )

    requested_major = _fold_text(str(entities.get("major_name") or ""))
    rows: list[tuple[str, str]] = []
    all_rows: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for relation in evidence.entity_relations:
        program = _fold_text(str(relation.get("program_name") or ""))
        parent = _fold_text(str(relation.get("parent_major") or ""))
        if not program or not parent:
            continue
        identity = (parent, program)
        if identity in seen:
            continue
        seen.add(identity)
        all_rows.append(identity)
        if not requested_major or parent == requested_major:
            rows.append(identity)

    if not rows:
        return "program_catalog_missing"

    # Even for a count-only request, a named child from another parent must not
    # leak into the answer as part of a model-generated explanation.
    if requested_major:
        for parent, program in all_rows:
            if parent != requested_major and program in _fold_text(answer):
                return "program_catalog_parent_mismatch"

    if operation in {"COUNT", "LIST_AND_COUNT"}:
        counts = {
            int(match.group(1))
            for match in re.finditer(r"\b(\d+)\s+(?:chuong trinh|chuyen nganh)\b", _fold_text(answer))
        }
        if len(rows) not in counts:
            return "program_catalog_count_mismatch"

    if operation in {"LIST", "LIST_AND_COUNT"}:
        folded_answer = _fold_text(answer)
        for parent, program in rows:
            if program not in folded_answer or parent not in folded_answer:
                return "program_catalog_missing"
    return ""


def _major_catalog_failure(
    answer: str,
    evidence: EvidenceBundle,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Check that an LLM-composed major catalogue keeps every verified row/code."""

    if isinstance(analysis, Mapping):
        intent = str(analysis.get("intent") or "")
        entities = analysis.get("entities") if isinstance(analysis.get("entities"), Mapping) else analysis
    else:
        intent = str(getattr(analysis, "intent", "") or "")
        raw_entities = getattr(analysis, "entities", {})
        entities = raw_entities if isinstance(raw_entities, Mapping) else {}
    if intent != "DANH_SACH_NGANH":
        return ""

    rows: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for fact in evidence.score_facts:
        if (
            str(fact.get("category") or "") != "nganh_dao_tao"
            or not _is_verified_score_fact(fact)
        ):
            continue
        major = str(fact.get("major_name") or "").strip()
        code = str(fact.get("major_code") or "").strip()
        identity = (_fold_text(major), code)
        if major and code and identity not in seen:
            seen.add(identity)
            rows.append((major, code))
    # Some older catalog sources have no score-fact adapter yet; the existing
    # source-validated deterministic formatter remains their authority.
    if not rows:
        return ""

    operation = str(entities.get("query_mode") or entities.get("catalog_operation") or "LIST")
    folded = _fold_text(answer)
    if operation in {"COUNT", "LIST_AND_COUNT"}:
        count_pattern = re.compile(r"\b(\d+)\s+nganh\b")
        counts = {int(match.group(1)) for match in count_pattern.finditer(folded)}
        if len(rows) not in counts:
            return "major_catalog_count_mismatch"
    if operation not in {"LIST", "LIST_AND_COUNT"}:
        return ""

    lines = [_fold_text(line) for line in answer.splitlines() if line.strip()]
    missing_rows = [
        (major, code)
        for major, code in rows
        if not any(_fold_text(major) in line and re.search(rf"(?<!\d){re.escape(code)}(?!\d)", line) for line in lines)
    ]
    if missing_rows:
        return "major_catalog_missing"
    allowed_codes = {code for _major, code in rows}
    for line in lines:
        if re.match(r"^\d+[.)]\s+", line):
            codes = re.findall(r"(?<!\d)\d{7}(?!\d)", line)
            if codes and any(code not in allowed_codes for code in codes):
                return "major_catalog_code_mismatch"
    return ""


def _advisory_choice_failure(
    answer: str,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Từ chối câu trả lời chọn một lựa chọn một cách chắc chắn cho một phép so sánh chưa được giải quyết."""

    entities = _analysis_entities(analysis)
    intent = str(analysis.get("intent")) if isinstance(analysis, Mapping) else str(getattr(analysis, "intent", ""))
    if intent != "TU_VAN_CHON_NGANH":
        return ""
    candidates: list[str] = []
    for key in ("candidate_majors", "candidate_programs"):
        for value in _candidate_strings(entities.get(key)):
            if value not in candidates:
                candidates.append(value)
    if len(candidates) < 2:
        return ""
    folded_answer = _fold_text(answer)
    mentioned = [candidate for candidate in candidates if _fold_text(candidate) in folded_answer]
    if not mentioned or len(mentioned) == len(candidates):
        return ""
    selector_markers = (
        "tu van cho ban theo nganh",
        "tu van cho ban theo chuong trinh",
        "nen chon",
        "nen hoc",
        "lua chon phu hop nhat",
        "phu hop nhat la",
        "chon nganh",
    )
    if any(marker in folded_answer for marker in selector_markers):
        return "advisory_choices_incomplete"
    return ""


def _advisory_fit_failure(
    answer: str,
    evidence: EvidenceBundle,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Require source evidence for a personal-interest-to-program fit claim."""

    entities = _analysis_entities(analysis)
    intent = str(analysis.get("intent") or "") if isinstance(analysis, Mapping) else str(
        getattr(analysis, "intent", "") or ""
    )
    interest = str(entities.get("interest") or "").strip()
    if intent != "TU_VAN_CHON_NGANH" or not interest:
        return ""

    folded_answer = _fold_text(answer)
    selector_patterns = (
        r"\bnghieng ve\b",
        r"\b(?:nen|hay) chon\b",
        r"\b(?:nen|hay) hoc\b",
        r"\bgoi y\b[^.!?\n]{0,50}\b(?:chon|hoc)\b",
    )
    if any(re.search(pattern, folded_answer) for pattern in selector_patterns):
        makes_personal_choice = True
    else:
        makes_personal_choice = False

    fit_claim = any(
        re.search(pattern, folded_answer)
        for pattern in (
            r"\bphu hop(?: nhat)? voi (?:ban|em|so thich|nang luc|hoan canh)\b",
            r"\bthich hop voi (?:ban|em|so thich|nang luc|hoan canh)\b",
            r"\b(?:nganh|chuong trinh|lua chon)\b[^.!?\n]{0,80}\bphu hop(?: nhat)?\b",
            r"\bvoi so thich\b[^.!?\n]{0,100}\b(?:phu hop|thich hop|nen chon|nen hoc|nghieng ve)\b",
            r"\bvoi so thich\b[^.!?\n]{0,100}\b(?:la chuong trinh|thuoc nganh|la nganh)\b",
        )
    )
    if not makes_personal_choice and not fit_claim:
        return ""

    # A clearly negative answer can state that the corpus does not establish
    # suitability. It is not itself a recommendation claim.
    negative_fit = re.search(
        r"\b(?:khong|chua)\b[^.!?\n]{0,100}"
        r"\b(?:can cu|co thong tin|the ket luan|xac dinh)\b"
        r"[^.!?\n]{0,80}\b(?:phu hop|thich hop|nen chon|nen hoc)\b",
        folded_answer,
    )
    if negative_fit and not makes_personal_choice:
        return ""

    folded_interest = _fold_text(interest)
    target_names: set[str] = set()
    for key in ("major_name", "program_name", "parent_major", "candidate_majors", "candidate_programs"):
        target_names.update(_fold_text(name) for name in _candidate_strings(entities.get(key)))
    for relation in evidence.entity_relations:
        for key in ("program_name", "parent_major"):
            value = _fold_text(str(relation.get(key) or ""))
            if value:
                target_names.add(value)
    for fact in evidence.score_facts:
        value = _fold_text(str(fact.get("major_name") or ""))
        if value:
            target_names.add(value)

    source_fit_markers = (
        "phu hop voi",
        "thich hop voi",
        "phu hop cho",
        "dinh huong phu hop",
    )
    for chunk in evidence.chunks:
        folded_chunk = _fold_text(chunk.text)
        if folded_interest not in folded_chunk:
            continue
        named_target_supported = any(
            name in folded_answer and name in folded_chunk
            for name in target_names
            if name
        )
        if named_target_supported and any(marker in folded_chunk for marker in source_fit_markers):
            return ""
    return "unsupported_advisory_fit"


def _has_required_labeled_amount(answer: str, evidence: EvidenceBundle, question: str) -> bool:
    folded_q = _fold_text(question)
    if "hoc phi" not in folded_q:
        return True
    if is_tuition_increase_question(folded_q):
        return True
    if any(marker in folded_q for marker in (
        "ngan hang", "chuyen khoan", "thanh toan", "dong o dau", "phuong thuc", "tai khoan",
        "cam ket", "on dinh", "tang khong", "co tang khong", "hoc ky", "hoc ki", "1 nam", "mot nam",
    )):
        return True
    evidence_amounts = {
        match.group(1)
        for chunk in evidence.chunks
        for match in _LABELED_AMOUNT_RE.finditer(chunk.text)
    }
    if not evidence_amounts:
        return True
    answer_has_tuition_label = bool(
        re.search(r"(?:học phí|hoc phi)[^\n]{0,100}(?:[:=]|\blà\b|\bla\b)", answer, re.IGNORECASE)
    )
    return answer_has_tuition_label and any(
        _contains_numeric_literal(answer, amount) for amount in evidence_amounts
    )


def _score_mapping_failure(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    normalized_question = _fold_text(question)
    all_facts = list(evidence.score_facts)
    facts = [fact for fact in all_facts if _is_verified_score_fact(fact)]
    if not facts:
        if all_facts:
            return "unverified_score_rule"
        return ""
    entities = _analysis_entities(analysis)
    major = _fold_text(str(entities.get("major_name") or ""))
    code = str(entities.get("major_code") or "")
    score_type = entities.get("score_type")
    if not score_type:
        if "diem san" in normalized_question or "nguong dau vao" in normalized_question or "diem dau vao" in normalized_question:
            score_type = "application_threshold"
        elif "diem trung tuyen" in normalized_question or "diem chuan" in normalized_question:
            score_type = "admission_score"
        elif "xet tuyen bo sung" in normalized_question:
            score_type = "supplementary_threshold"
    if not score_type:
        return ""

    # Counselling turns may carry a student score as context while the
    # requested output is a grounded comparison/recommendation, not a closed
    # multi-method score lookup. Deterministic comparison/fallback paths still
    # own the numeric mapping; do not reject a useful counselling draft merely
    # because it does not enumerate every published method.
    intent = str(analysis.get("intent") or "") if isinstance(analysis, Mapping) else str(
        getattr(analysis, "intent", "") or ""
    )
    if intent == "TU_VAN_CHON_NGANH" and entities.get("student_scores"):
        return ""
    if (
        intent in {"HOI_NGUONG_DAU_VAO", "HOI_DANG_KY_XET_TUYEN"}
        and any(marker in normalized_question for marker in ("hoc luc", "lop 12"))
        and "dong thoi" in _fold_text(answer)
    ):
        # A combined eligibility rule (grade-12 standing AND exam total) is
        # quoted from the admission rules; it is not a per-method score lookup.
        return ""
    if (
        score_type == "supplementary_threshold"
        and intent == "HOI_XET_TUYEN_BO_SUNG"
        and not any(
            marker in normalized_question
            for marker in (
                "diem", "nguong", "muc diem", "diem nhan ho so", "bao nhieu diem",
            )
        )
    ):
        # A question about the supplementary round's deadline or submission
        # route can retrieve threshold records from the same PDF. Do not force
        # those unasked numbers into the answer; validate their date/source
        # requirements separately below.
        return ""
    if (
        score_type == "supplementary_threshold"
        and intent == "HOI_XET_TUYEN_BO_SUNG"
        and str(entities.get("query_mode") or "") in {"LIST", "LIST_AND_COUNT"}
        and any(marker in normalized_question for marker in ("nganh nao", "nhung nganh", "chuong trinh nao", "nhung chuong trinh"))
    ):
        # A request for the supplementary-admission major catalogue does not
        # ask for each method's threshold. Do not reject the verified list for
        # omitting score mappings the user never requested.
        return ""

    typed_facts = [fact for fact in facts if fact.get("score_type") == score_type]
    if not typed_facts:
        return ""
    if major or code:
        specific = [
            fact
            for fact in typed_facts
            if (major and _fold_text(str(fact.get("major_name") or "")) == major)
            or (code and str(fact.get("major_code") or "") == code)
        ]
        typed_facts = specific or [fact for fact in typed_facts if not fact.get("major_name")]
    else:
        typed_facts = [fact for fact in typed_facts if not fact.get("major_name")] or typed_facts

    # A method-specific score question is a closed lookup for that method;
    # requiring the answer to enumerate every other method creates a false
    # rejection (for example, a THPT query whose selected evidence also contains
    # the generic ĐGNL threshold). Keep the requested-method evidence mapping
    # strict, and do not silently fall back to a different method.
    requested_method = str(entities.get("admission_method") or "").strip()
    if requested_method in {"thpt", "hoc_ba", "dgnl"}:
        requested_facts = [
            fact for fact in typed_facts if str(fact.get("method") or "") == requested_method
        ]
        if not requested_facts:
            return "missing_admission_score" if score_type == "admission_score" else "missing_threshold_mapping"
        typed_facts = requested_facts

    expected_by_method: dict[str, set[str]] = {}
    for fact in typed_facts:
        expected_by_method.setdefault(str(fact.get("method")), set()).add(str(fact.get("raw_value")))
    if score_type == "application_threshold":
        for method in ("thpt", "hoc_ba", "dgnl"):
            expected = expected_by_method.get(method, set())
            if not expected:
                continue
            actual_raw = _extract_method_value(answer, method)
            if actual_raw is None:
                return "missing_threshold_mapping"
            actual = _number_token(actual_raw)
            allowed = {_number_token(value) for value in expected if value != "-"}
            if "-" in expected:
                if actual is not None or "-" not in answer:
                    return "wrong_threshold_mapping"
            elif actual is None or actual not in allowed:
                return "wrong_threshold_mapping"
        return ""
    if score_type == "admission_score":
        if requested_method in {"thpt", "hoc_ba", "dgnl"}:
            actual = _extract_method_value(answer, requested_method)
            allowed = {_number_token(value) for value in expected_by_method.get(requested_method, set())}
            if actual is None:
                return "missing_admission_mapping"
            if _number_token(actual) not in allowed:
                return "wrong_admission_mapping"
            return ""
        values = {str(fact.get("raw_value")) for fact in typed_facts}
        if not any(_contains_numeric_literal(answer, value) for value in values):
            return "missing_admission_score"
    if score_type == "supplementary_threshold":
        for method, expected in expected_by_method.items():
            if method == "deadline":
                continue
            actual = _extract_method_value(answer, method)
            if actual is None or not any(_number_token(value) == _number_token(actual) for value in expected):
                return "wrong_supplementary_mapping"
    return ""


def _score_semantics_failure(
    answer: str,
    evidence: EvidenceBundle,
    question: str,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Không cho phép câu trả lời đổi loại điểm hoặc đổi phương thức đang hỏi."""

    entities = _analysis_entities(analysis)
    score_type = str(entities.get("score_type") or "")
    normalized_question = _fold_text(question)
    if not score_type:
        if any(marker in normalized_question for marker in ("diem san", "nguong dau vao", "diem dau vao")):
            score_type = "application_threshold"
        elif any(marker in normalized_question for marker in ("diem trung tuyen", "diem chuan")):
            score_type = "admission_score"
        elif "xet tuyen bo sung" in normalized_question:
            score_type = "supplementary_threshold"
    if not score_type:
        return ""

    normalized_answer = _fold_text(answer)
    numeric_answer = bool(re.search(r"\b\d+(?:[.,]\d+)?\b", answer))
    if score_type == "application_threshold" and numeric_answer and any(
        re.search(rf"{re.escape(marker)}[^.!?\n]{{0,40}}(?:la|:|=|\d)", normalized_answer)
        for marker in _SCORE_TYPE_MARKERS["admission_score"]
    ):
        return "score_type_mismatch"
    if score_type == "admission_score" and numeric_answer and any(
        re.search(rf"{re.escape(marker)}[^.!?\n]{{0,40}}(?:la|:|=|\d)", normalized_answer)
        for marker in _SCORE_TYPE_MARKERS["application_threshold"]
    ):
        return "score_type_mismatch"
    if score_type == "supplementary_threshold" and numeric_answer and re.search(
        r"diem san[^.!?\n]{0,40}(?:la|:|=|\d)", normalized_answer
    ) and "bo sung" not in normalized_answer:
        return "score_type_mismatch"

    requested_method = str(entities.get("admission_method") or "")
    if requested_method and score_type in {"application_threshold", "supplementary_threshold"}:
        labels = {
            "thpt": _METHOD_LABELS["thpt"],
            "hoc_ba": _METHOD_LABELS["hoc_ba"],
            "dgnl": _METHOD_LABELS["dgnl"],
        }
        label = labels.get(requested_method)
        facts = [
            fact
            for fact in evidence.score_facts
            if _is_verified_score_fact(fact)
            and fact.get("score_type") == score_type
            and fact.get("method") == requested_method
        ]
        if label and facts and not re.search(label, answer, re.IGNORECASE):
            return "method_mismatch"
    return ""


def _analysis_entities(analysis: Mapping[str, object] | Any | None) -> Mapping[str, object]:
    if analysis is None:
        return {}
    if isinstance(analysis, Mapping):
        entities = analysis.get("entities")
        return entities if isinstance(entities, Mapping) else analysis
    entities = getattr(analysis, "entities", {})
    return entities if isinstance(entities, Mapping) else {}


def _is_verified_score_fact(fact: Mapping[str, object]) -> bool:
    return fact.get("status") == "verified" or fact.get("source_status") == "verified" or fact.get("verified") is True


def _has_required_supplementary_date(answer: str, evidence: EvidenceBundle, question: str) -> bool:
    normalized_question = _fold_text(question)
    if "xet tuyen bo sung" not in normalized_question and "tuyen sinh bo sung" not in normalized_question:
        return True
    # A deadline is mandatory only when the user asks about timing. Requiring
    # the date on every supplementary-admission answer wrongly rejects a
    # verified catalogue/list of majors that was never asked to include dates.
    # Match complete words/phrases. A substring check for "han" also matches
    # "nhan" in the phrase "diem nhan ho so", which is a score-threshold
    # question rather than a deadline question.
    if not re.search(
        r"\b(?:han|deadline|khi nao|thoi gian|den ngay|ket thuc|cuoi cung)\b",
        normalized_question,
    ):
        return True
    required_dates = {
        str(fact.get("raw_value"))
        for fact in evidence.score_facts
        if _is_verified_score_fact(fact)
        and fact.get("score_type") == "supplementary_threshold" and fact.get("method") == "deadline"
    }
    if not required_dates:
        required_dates = {
            match.group(1)
            for chunk in evidence.chunks
            for match in _SUPPLEMENTARY_DATE_RE.finditer(_fold_text(chunk.text))
        }
    return not required_dates or any(date in answer for date in required_dates)


_FACT_ONLY_INTENTS = frozenset(
    {
        "HOI_PHUONG_THUC_XET_TUYEN",
        "HOI_CACH_TINH_DIEM",
        "HOI_DANG_KY_XET_TUYEN",
        "HOI_CO_SO_LIEN_HE",
        "HOI_LICH_TUYEN_SINH",
        "HOI_NHAP_HOC",
        "HOI_HOC_PHI",
        "HOI_HOC_BONG",
        "HOI_HO_SO",
        "HOI_XET_TUYEN_BO_SUNG",
        "SCHOOL_INFO",
    }
)


def _unsupported_contact_or_date_literal(
    answer: str,
    evidence: EvidenceBundle,
    analysis: Mapping[str, object] | Any | None,
) -> str:
    """Từ chối các giá trị liên hệ/ngày tháng bịa đặt trong các chủ đề thuần dữ kiện."""

    if isinstance(analysis, Mapping):
        intent = str(analysis.get("intent") or "")
    else:
        intent = str(getattr(analysis, "intent", "") or "")
    if intent not in _FACT_ONLY_INTENTS:
        return ""

    evidence_text = " ".join(chunk.text for chunk in evidence.chunks)
    # Only contact values that literally occur in the retrieved PDF evidence
    # are allowed; no hardcoded "trusted" values.
    evidence_phones = {
        re.sub(r"\D", "", value)
        for value in _CONTACT_NUMBER_RE.findall(evidence_text)
    }
    for value in _CONTACT_NUMBER_RE.findall(answer):
        norm_phone = re.sub(r"\D", "", value)
        if len(norm_phone) >= 9 and norm_phone not in evidence_phones:
            return "unsupported_contact_value"

    evidence_emails = {
        value.casefold() for value in _EMAIL_LITERAL_RE.findall(evidence_text)
    }
    for value in _EMAIL_LITERAL_RE.findall(answer):
        if value.casefold() not in evidence_emails:
            return "unsupported_contact_value"

    evidence_dates = {
        "".join(character for character in value if character.isdigit())
        for value in _DATE_LITERAL_RE.findall(evidence_text)
    }
    for value in _DATE_LITERAL_RE.findall(answer):
        normalized = "".join(character for character in value if character.isdigit())
        if normalized not in evidence_dates:
            return "unsupported_date"
    return ""


def _number_token(value: str) -> float | None:
    try:
        return float(value.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def _contains_numeric_literal(text: str, value: str) -> bool:
    """Match a complete number, not a shorter value inside a larger one."""

    return bool(
        value
        and re.search(
            # Dấu chấm/phẩy chỉ thuộc về số khi có chữ số liền kề ("600." kết thúc câu).
            rf"(?<!\d)(?<!\d[.,]){re.escape(value)}(?!\d|[.,]\d)",
            text,
        )
    )


def _extract_method_value(answer: str, method: str) -> str | None:
    """Đọc một giá trị từ cùng một phân đoạn ánh xạ với nhãn phương thức.

    Câu trả lời có thể viết là ``THPT: 15`` hoặc ``15 điểm theo ... THPT``.
    Việc phân đoạn dựa trên dấu câu giúp ngăn giá trị của phương thức tiếp theo
    bị gán nhầm cho nhãn hiện tại.
    """

    label = _METHOD_LABELS[method]
    # Decimal punctuation belongs to the value: 22,5 must not become 22
    # (or 5 when the number precedes the method label).
    boundaries = [match.start() for match in re.finditer(r"[;\n]|(?<!\d)[,.]|[,.](?!\d)", answer)]
    for label_match in re.finditer(label, answer, re.IGNORECASE):
        left = max((position for position in boundaries if position < label_match.start()), default=-1)
        right = min((position for position in boundaries if position >= label_match.end()), default=len(answer))
        segment_start = left + 1
        segment = answer[segment_start:right]
        label_start = max(0, label_match.start() - segment_start)
        before = _usable_value_tokens(segment[:label_start])
        after = _usable_value_tokens(segment[label_match.end() - segment_start :])
        numeric_before = [candidate for candidate in before if candidate != "-"]
        if numeric_before:
            return numeric_before[-1]
        if after:
            return after[0]
        if before:
            return before[-1]
    return None


def _usable_value_tokens(text: str) -> list[str]:
    values: list[str] = []
    for candidate in re.findall(r"\d[\d.,]*|-", text):
        compact = candidate.replace(".", "").replace(",", "")
        if compact == "2026" or len(compact) == 7:
            continue
        values.append(candidate)
    return values


def _fold_text(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "")
    folded = "".join(character for character in folded if not unicodedata.combining(character))
    folded = folded.lower().replace("đ", "d").replace("&", " va ")
    folded = folded.translate(str.maketrans({char: " " for char in '"“”‘’\'`'}))
    return re.sub(r"\s+", " ", folded).strip()


def _meaningful_tokens(text: str) -> set[str]:
    folded = _fold_text(text)
    return {
        token
        for token in _TOKEN_RE.findall(folded)
        if token not in _STOPWORDS and (len(token) >= 3 or token[0].isdigit())
    }


__all__ = [
    "AMBIGUOUS_SCHOOL_ANSWER",
    "CLARIFICATION_ANSWER",
    "ERROR_ANSWER",
    "EXTERNAL_SCHOOL_ANSWER",
    "FALLBACK_ANSWER",
    "OLLAMA_OFFLINE_ANSWER",
    "OUT_OF_SCOPE_ANSWER",
    "MIXED_SCHOOL_ANSWER",
    "VECTOR_DB_ERROR_ANSWER",
    "sanitize_answer",
    "validate_model_answer",
]
