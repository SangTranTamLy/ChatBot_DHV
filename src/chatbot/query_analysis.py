"""Chuẩn hóa câu hỏi, trích xuất ý định/thực thể và các biến (slots) hội thoại.

Module này cố tình không chứa các dữ kiện tuyển sinh hay nội dung câu trả lời. Nó chỉ
chuyển đổi đầu vào ngôn ngữ tự nhiên thành một cấu trúc giới hạn, nhỏ gọn để
router và RAG prompt có thể sử dụng.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from .intent_classifier import IntentPrediction, predict_intent
from .query_semantics import (
    analyze_fee_request,
    correct_domain_typos,
    enrollment_request,
    is_cash_payment_request,
    is_semester_fee_total_question,
    is_tuition_increase_question,
    mentions_optional_english_test,
)
from .scope_guard import (
    SCOPE_REASON_GENERAL_OUT_OF_SCOPE,
    SCOPE_REASON_IN_SCOPE_DHV,
    TARGET_SCHOOL_AMBIGUOUS,
    TARGET_SCHOOL_DHV,
    TARGET_SCHOOL_MIXED,
    TARGET_SCHOOL_OTHER,
    TARGET_SCHOOL_UNSPECIFIED,
    detect_target_school,
    is_personal_life_advice,
    scope_reason,
)
from .year_semantics import extract_requested_year


INTENTS = (
    "HOI_NGANH",
    "HOI_CHUONG_TRINH",
    "HOI_NGUONG_DAU_VAO",
    "HOI_DIEM_TRUNG_TUYEN",
    "HOI_XET_TUYEN_BO_SUNG",
    "HOI_HOC_PHI",
    "HOI_HOC_BONG",
    "HOI_HO_SO",
    "HOI_LICH_TUYEN_SINH",
    "HOI_NHAP_HOC",
    "HOI_PHUONG_THUC_XET_TUYEN",
    "HOI_CACH_TINH_DIEM",
    "HOI_DANG_KY_XET_TUYEN",
    "HOI_CO_SO_LIEN_HE",
    "TU_VAN_CHON_NGANH",
    "DANH_SACH_NGANH",
    "DANH_SACH_CHUONG_TRINH",
    "OUT_OF_SCOPE",
)

# These intents are handled by the router itself.  They intentionally are not
# added to the trained-intent dataset: a greeting, a system question, or a
# structural multi-issue decision must not depend on model weights.  Keeping
# the existing INTENTS tuple stable also preserves the classifier's existing
# 80/20 model contract for callers that use it as the RAG-intent vocabulary.
SYSTEM_INTENTS = (
    "GREETING",
    "THANKS",
    "SYSTEM_IDENTITY",
    "SYSTEM_SCOPE",
)
ROUTER_ONLY_INTENTS = frozenset((*SYSTEM_INTENTS, "MULTI_ISSUE"))
# A major/score carried by a previous comparison turn must not narrow a later
# tuition lookup.  Tuition is published as a generic verified rule in the
# corpus, not as one row per major.  Keep the current slots in conversation
# state for later turns, but do not inject them into this query's entities or
# retrieval filters.
CONTEXT_INHERIT_EXCLUDED = frozenset((*ROUTER_ONLY_INTENTS, "SCHOOL_INFO", "HOI_HOC_PHI"))

APPLICATION_THRESHOLD = "application_threshold"
ADMISSION_SCORE = "admission_score"
SUPPLEMENTARY_THRESHOLD = "supplementary_threshold"
ADMISSION_SCORE_LOOKUP = "admission_score_lookup"
APPLICATION_THRESHOLD_LOOKUP = "application_threshold_lookup"
SUPPLEMENTARY_THRESHOLD_LOOKUP = "supplementary_threshold_lookup"
PERSONAL_SCORE_COMPARISON = "personal_score_comparison"
SCORE_ENGINE_OK = "ok"
SCORE_ENGINE_INSUFFICIENT_DATA = "insufficient-data"

CATALOG_LIST = "LIST"
CATALOG_COUNT = "COUNT"
CATALOG_LIST_AND_COUNT = "LIST_AND_COUNT"

# The verified 2026 corpus stores enrollment instructions under ``ho_so``.
# Keep ``nhap_hoc`` as a forward-compatible alias because older manifests and
# callers use that semantic label for the same enrollment domain.  Routing to
# both categories prevents the intent label from becoming an empty Chroma
# filter while retaining compatibility with a future verified ``nhap_hoc``
# document.
ENROLLMENT_CATEGORIES = ("ho_so", "nhap_hoc")

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_CODE_RE = re.compile(r"\b(\d{7})\b")
_DECIMAL_RE = r"\d+(?:[.,]\d+)?"
_SCORE_RE = re.compile(rf"(?<!\w)({_DECIMAL_RE})\s*(?:điểm|diem|đ|d)\b", re.IGNORECASE)
_SUBJECT_SCORE_RE = re.compile(
    rf"\b(toán|toan|văn|van|ngữ văn|ngu van|anh|tiếng anh|tieng anh)\s*[:=]?\s*({_DECIMAL_RE})",
    re.IGNORECASE,
)
_DGNL_SCORE_RE = re.compile(
    rf"(?:đgnl|dgnl|đánh giá năng lực|danh gia nang luc)[^\d]{{0,12}}({_DECIMAL_RE})",
    re.IGNORECASE,
)
_DGNL_SCORE_BEFORE_RE = re.compile(
    rf"(?<!\w)({_DECIMAL_RE})\s*(?:(?:điểm|diem)\s*)?(?:đgnl|dgnl|đánh giá năng lực|danh gia nang luc)\b",
    re.IGNORECASE,
)
_ADMISSION_COMBINATION_RE = re.compile(r"\b([A-D]\d{2})\b", re.IGNORECASE)

_MAJOR_ALIASES = (
    ("quan tri kinh doanh", "Quản trị kinh doanh"),
    ("qtkd", "Quản trị kinh doanh"),
    ("kinh te quoc te", "Kinh tế quốc tế"),
    ("marketing", "Marketing"),
    ("thuong mai dien tu", "Thương mại điện tử"),
    ("tmdt", "Thương mại điện tử"),
    ("tai chinh ngan hang", "Tài chính ngân hàng"),
    ("tai chinh - ngan hang", "Tài chính ngân hàng"),
    ("tcnh", "Tài chính ngân hàng"),
    ("ke toan", "Kế toán"),
    ("cong nghe tai chinh", "Công nghệ tài chính"),
    ("luat kinh te", "Luật Kinh tế"),
    ("cong nghe thong tin", "Công nghệ thông tin"),
    ("cntt", "Công nghệ thông tin"),
    ("ky thuat may tinh", "Kỹ thuật máy tính"),
    ("ktmt", "Kỹ thuật máy tính"),
    ("tri tue nhan tao", "Trí tuệ nhân tạo"),
    ("ngon ngu anh", "Ngôn ngữ Anh"),
    ("ngon ngu nhat", "Ngôn ngữ Nhật"),
    ("ngon ngu trung quoc", "Ngôn ngữ Trung Quốc"),
    ("ngon ngu trung", "Ngôn ngữ Trung Quốc"),
    ("ngon ngu han quoc", "Ngôn ngữ Hàn Quốc"),
    ("ngon ngu han", "Ngôn ngữ Hàn Quốc"),
    ("quan tri khach san", "Quản trị Khách sạn"),
    ("quan tri dich vu du lich & lu hanh", "Quản trị Dịch vụ Du lịch & Lữ hành"),
    ("quan tri dich vu du lich va lu hanh", "Quản trị Dịch vụ Du lịch & Lữ hành"),
    ("quan tri du lich lu hanh", "Quản trị Dịch vụ Du lịch & Lữ hành"),
    ("qlbv", "Quản lý bệnh viện"),
    ("quan ly benh vien", "Quản lý bệnh viện"),
    ("tam ly hoc", "Tâm lý học"),
    ("luat", "Luật"),
)
_PROGRAM_ALIASES = (
    ("cong nghe tai chinh", "Công nghệ tài chính"),
    ("quan tri khach san", "Quản trị khách sạn"),
    ("quan tri kinh doanh tong hop", "Quản trị Kinh doanh tổng hợp"),
    # Accept common truncated user spellings, but resolve them to the
    # canonical program labels present in verified corpus evidence.
    ("quan tri nhan luc", "Quản trị Nhân lực"),
    ("quan tri marketin", "Quản trị Marketing"),
    ("phan tich du lieu kinh doan", "Phân tích dữ liệu kinh doanh"),
    # Users often say "nguồn nhân lực"; the verified catalogue name is "Quản trị Nhân lực".
    ("quan tri nguon nhan luc", "Quản trị Nhân lực"),
    ("quan tri logistics", "Quản trị Logistics"),
    ("logistics", "Quản trị Logistics"),
    ("khoi nghiep va phat trien ben vung", "Khởi nghiệp và Phát triển bền vững"),
    ("quan tri cong nghe va doi moi sang tao", "Quản trị công nghệ và Đổi mới sáng tạo"),
    ("quan tri marketing", "Quản trị Marketing"),
    ("digital marketing", "Digital Marketing"),
    ("truyen thong va quan he cong chung", "Truyền thông và quan hệ công chúng"),
    ("truyen thong so", "Truyền thông số"),
    ("quan tri thuong mai dien tu", "Quản trị thương mại điện tử"),
    ("kinh doanh so", "Kinh doanh số"),
    ("phan tich du lieu kinh doanh", "Phân tích dữ liệu kinh doanh"),
    ("ngan hang so", "Ngân hàng số"),
    ("tai chinh doanh nghiep", "Tài chính doanh nghiệp"),
    ("ke toan doanh nghiep", "Kế toán doanh nghiệp"),
    ("ke toan so", "Kế toán số"),
    ("khai pha du lieu tai chinh", "Khai phá dữ liệu tài chính"),
    ("he thong nhung thong minh", "Hệ thống nhúng thông minh"),
    ("ai va iot ung dung", "AI và IoT ứng dụng"),
    ("truyen thong da phuong tien", "Truyền thông đa phương tiện"),
    ("cong nghe phan mem", "Công nghệ phần mềm"),
    ("lap trinh ai", "Lập trình AI"),
    ("an ninh mang va he thong", "An ninh mạng và hệ thống"),
    ("phan tich du lieu lon", "Phân tích dữ liệu lớn"),
    ("giang day tieng anh", "Giảng dạy Tiếng Anh"),
    ("tieng anh thuong mai", "Tiếng Anh thương mại"),
    ("tieng nhat thuong mai", "Tiếng Nhật thương mại"),
    ("ngon ngu", "Ngôn ngữ"),
    ("van hoa nhat ban", "Văn hóa Nhật Bản"),
    ("tieng trung thuong mai", "Tiếng Trung thương mại"),
    ("tieng trung hanh chinh van phong", "Tiếng Trung hành chính văn phòng"),
    ("giang day tieng trung", "Giảng dạy Tiếng Trung"),
    ("tieng trung van hoa", "Tiếng Trung văn hóa"),
    ("du lich", "Du lịch"),
    ("giang day tieng han", "Giảng dạy Tiếng Hàn"),
    ("tieng han thuong mai", "Tiếng Hàn thương mại"),
    ("quan tri nha hang va dich vu am thuc", "Quản trị nhà hàng và dịch vụ ẩm thực"),
    ("quan tri lu hanh", "Quản trị lữ hành"),
    ("quan ly giai tri", "Quản lý giải trí"),
    ("quan tri su kien", "Quản trị sự kiện"),
    ("quan ly chat luong benh vien", "Quản lý chất lượng bệnh viện"),
    ("quan ly tai chinh benh vien", "Quản lý tài chính bệnh viện"),
    ("quan ly trang thiet bi y te", "Quản lý trang thiết bị y tế"),
    ("tam ly hoc duong", "Tâm lý học đường"),
    ("tam ly lam sang", "Tâm lý lâm sàng"),
    ("tam ly to chuc", "Tâm lý tổ chức"),
    ("nhan su", "Nhân sự"),
    ("ung dung ai trong tam ly", "Ứng dụng AI trong tâm lý"),
)
_MAX_CANDIDATES = 8
_MAX_LISTED_MAJORS = 24
_MAX_LISTED_ENTITIES = 32
_PROGRAM_CATALOG_TERMS = ("chuong trinh", "chuyen nganh")
_WEBSITE_REQUEST_MARKERS = (
    " website ",
    " web ",
    "trang web",
    "link website",
    "duong dan website",
    "cong thong tin dao tao",
    " cong tuyen sinh ",
)
_SUPPLEMENTARY_MARKERS = (
    "xet tuyen bo sung",
    "tuyen bo sung",
    "tuyen sinh bo sung",
    "xet bo sung",
    "dot bo sung",
    "nhan ho so bo sung",
    "diem nhan ho so bo sung",
    "diem bo sung",
    "nguong xet tuyen bo sung",
    "nguong bo sung",
)
_METHOD_PATTERNS = (
    (
        "thpt",
        re.compile(
            r"\b(?:thi\s+tot\s+nghiep(?!\s+xong\b)(?:\s+thpt)?|thi\s+thpt(?:\s+quoc\s+gia)?|"
            r"(?:ky\s+thi\s+)?trung\s+hoc\s+pho\s+thong\s+quoc\s+gia|"
            r"phuong\s+thuc(?:\s+xet\s+tuyen)?(?:\s+ket\s+qua\s+ky\s+thi)?\s+tot\s+nghiep\s+thpt)\b"
        ),
    ),
    ("hoc_ba", re.compile(r"\b(?:hoc\s+ba|hoc\s+tap\s+thpt)\b")),
    ("dgnl", re.compile(r"\b(?:dgnl|danh\s+gia\s+nang\s+luc)\b")),
    ("h_sca", re.compile(r"\b(?:h\s*[- ]?\s*sca|danh\s+gia\s+nang\s+luc\s+chuyen\s+biet)\b")),
    ("trung_cap", re.compile(r"\b(?:trung\s+cap(?:\s+nghe)?|tot\s+nghiep\s+trung\s+cap)\b")),
)
_REFERENCE_LIST_MARKERS = (
    "tat ca cac nganh",
    "toan bo cac nganh",
    "cac nganh tren",
    "cac nganh neu tren",
    "nhung nganh tren",
    "nhung nganh vua ke",
    "cac nganh vua ke",
    "cac chuong trinh tren",
    "cac chuong trinh vua ke",
    "nhung chuong trinh vua ke",
    "nhung chuong trinh tren",
    "cac phuong thuc tren",
    "cac phuong thuc vua ke",
    "cac phuong thuc do",
    "nhung phuong thuc do",
    "cac phuong thuc vua neu",
    "nhung phuong thuc vua neu",
    "nhung phuong thuc vua ke",
)
_ORDINAL_WORDS = {
    "mot": 1,
    "nhat": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "tu": 4,
    "nam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
    "chin": 9,
    "muoi": 10,
}
_FORMULA_MARKERS = (
    "cach tinh diem",
    "cong thuc diem",
    "quy doi diem",
    "tinh diem the nao",
    "tinh diem ra sao",
    "tinh nhu the nao",
    "xet diem nhu nao",
    "diem nhu nao",
    "diem tinh nhu nao",
    "diem duoc tinh nhu nao",
    "tinh the nao",
    "tinh ra sao",
)


def normalize_question(value: str) -> str:
    """Chuẩn hóa khoảng trắng và dấu để so khớp mà không lưu giữ lịch sử."""

    folded = unicodedata.normalize("NFKD", value or "")
    folded = "".join(character for character in folded if not unicodedata.combining(character))
    folded = folded.lower().replace("đ", "d")
    return re.sub(r"\s+", " ", folded).strip()


def normalize_entity_name(value: str) -> str:
    """Normalize equivalent punctuation in entity labels, notably ``&`` and ``và``."""

    return re.sub(r"\s+", " ", normalize_question(value).replace("&", " va ")).strip()


def _number(value: str) -> int | float:
    parsed = float(value.replace(",", "."))
    return int(parsed) if parsed.is_integer() else parsed


@dataclass(frozen=True)
class ConversationState:
    """Các biến (slots) giới hạn cho mỗi phiên; không lưu trữ lịch sử tin nhắn vô hạn ở đây."""

    current_year: int = 2026
    current_major: str | None = None
    current_program: str | None = None
    current_method: str | None = None
    current_score_type: str | None = None
    student_scores: dict[str, object] = field(default_factory=dict)
    interest: str | None = None
    candidate_majors: tuple[str, ...] = ()
    candidate_programs: tuple[str, ...] = ()
    candidate_methods: tuple[str, ...] = ()
    last_listed_majors: tuple[str, ...] = ()
    last_listed_programs: tuple[str, ...] = ()
    last_listed_program_parents: tuple[str, ...] = ()
    last_listed_methods: tuple[str, ...] = ()
    last_list_count: int = 0
    previous_intent: str | None = None
    current_school: str | None = None
    school_scope: str = TARGET_SCHOOL_UNSPECIFIED
    school_mentions: tuple[str, ...] = ()
    turn_count: int = 0

    @property
    def user_scores(self) -> dict[str, object]:
        """Backward-compatible alias for the bounded per-session score slot."""

        return self.student_scores

    @property
    def interests(self) -> str | None:
        """Backward-compatible plural alias used by the architecture plan."""

        return self.interest

    @classmethod
    def from_value(cls, value: object, *, default_year: int = 2026) -> "ConversationState":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            return cls(current_year=default_year)
        scores = value.get("student_scores")
        if not isinstance(scores, Mapping):
            scores = value.get("user_scores")
        interest = value.get("interest")
        if interest in (None, ""):
            interest = value.get("interests")
        return cls(
            current_year=_safe_int(value.get("current_year"), default_year),
            current_major=_safe_str(value.get("current_major")),
            current_program=_safe_str(value.get("current_program")),
            current_method=_safe_str(value.get("current_method")),
            current_score_type=_safe_str(value.get("current_score_type")),
            student_scores=dict(scores) if isinstance(scores, Mapping) else {},
            interest=_safe_str(interest),
            candidate_majors=_safe_str_tuple(value.get("candidate_majors")),
            candidate_programs=_safe_str_tuple(value.get("candidate_programs")),
            candidate_methods=_safe_str_tuple(value.get("candidate_methods")),
            last_listed_majors=_safe_str_tuple(
                value.get("last_listed_majors"), limit=_MAX_LISTED_MAJORS
            ),
            last_listed_programs=_safe_str_tuple(
                value.get("last_listed_programs"), limit=_MAX_LISTED_ENTITIES
            ),
            last_listed_program_parents=_safe_str_tuple(
                value.get("last_listed_program_parents"), limit=_MAX_LISTED_ENTITIES
            ),
            last_listed_methods=_safe_str_tuple(
                value.get("last_listed_methods"), limit=5
            ),
            last_list_count=max(0, _safe_int(value.get("last_list_count"), 0)),
            previous_intent=_safe_str(value.get("previous_intent")),
            current_school=_safe_str(value.get("current_school")),
            school_scope=_safe_str(value.get("school_scope")) or TARGET_SCHOOL_UNSPECIFIED,
            school_mentions=_safe_str_tuple(value.get("school_mentions"), limit=4),
            turn_count=max(0, _safe_int(value.get("turn_count"), 0)),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "current_year": self.current_year,
            "current_major": self.current_major,
            "current_program": self.current_program,
            "current_method": self.current_method,
            "current_score_type": self.current_score_type,
            "student_scores": dict(self.student_scores),
            "user_scores": dict(self.student_scores),
            "interest": self.interest,
            "interests": self.interest,
            "candidate_majors": list(self.candidate_majors),
            "candidate_programs": list(self.candidate_programs),
            "candidate_methods": list(self.candidate_methods),
            "last_listed_majors": list(self.last_listed_majors),
            "last_listed_programs": list(self.last_listed_programs),
            "last_listed_program_parents": list(self.last_listed_program_parents),
            "last_listed_methods": list(self.last_listed_methods),
            "last_list_count": self.last_list_count,
            "previous_intent": self.previous_intent,
            "current_school": self.current_school,
            "school_scope": self.school_scope,
            "school_mentions": list(self.school_mentions),
            "turn_count": self.turn_count,
        }


@dataclass(frozen=True)
class QueryAnalysis:
    """Bản diễn giải có cấu trúc của một lượt hỏi từ người dùng đã được chuẩn hóa."""

    question: str
    normalized_question: str
    intent: str
    entities: dict[str, object]
    needs_clarification: bool = False
    clarification_reason: str = ""
    intent_confidence: float | None = None
    intent_source: str = "trained_intent_model"

    @property
    def primary_intent(self) -> str:
        return self.intent

    @property
    def sub_intents(self) -> tuple[str, ...]:
        values = self.entities.get("issue_intents", ())
        if not isinstance(values, Sequence) or isinstance(values, str):
            return ()
        return tuple(str(value) for value in values if value)

    @property
    def requested_scope(self) -> str | None:
        value = self.entities.get("requested_scope")
        return str(value) if value else None

    @property
    def requested_detail(self) -> dict[str, object]:
        value = self.entities.get("requested_detail")
        if isinstance(value, Mapping):
            return dict(value)
        requested_information = self.entities.get("requested_information", ())
        if isinstance(requested_information, Sequence) and not isinstance(requested_information, str):
            return {"information": list(requested_information)}
        return {}

    @property
    def is_follow_up(self) -> bool:
        return bool(self.entities.get("is_follow_up"))

    def to_dict(self) -> dict[str, object]:
        return {
            "question": self.question,
            "normalized_question": self.normalized_question,
            "intent": self.intent,
            "primary_intent": self.primary_intent,
            "sub_intents": list(self.sub_intents),
            "entities": dict(self.entities),
            "requested_scope": self.requested_scope,
            "requested_detail": self.requested_detail,
            "is_follow_up": self.is_follow_up,
            "needs_clarification": self.needs_clarification,
            "clarification_reason": self.clarification_reason,
            "intent_confidence": self.intent_confidence,
            "intent_source": self.intent_source,
        }


@dataclass(frozen=True)
class QueryPlan:
    """Đầu ra của router được sử dụng cho quá trình truy xuất (retrieval) và sinh văn bản (generation)."""

    intent: str
    categories: tuple[str, ...]
    retrieval_query: str
    metadata_filter: dict[str, object]
    needs_clarification: bool = False
    clarification_reason: str = ""
    subplans: tuple["QueryPlan", ...] = ()
    entity_filters: dict[str, object] = field(default_factory=dict)
    query_mode: str = "SINGLE_FACT"
    pre_rag_decomposition: dict[str, object] | None = None
    issue_question: str = ""
    issue_entities: dict[str, object] = field(default_factory=dict)
    data_roles: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        result = {
            "intent": self.intent,
            "categories": list(self.categories),
            "retrieval_query": self.retrieval_query,
            "metadata_filter": self.metadata_filter,
            "needs_clarification": self.needs_clarification,
            "clarification_reason": self.clarification_reason,
            "subplans": [subplan.to_dict() for subplan in self.subplans],
            "entity_filters": dict(self.entity_filters),
            "query_mode": self.query_mode,
            "data_roles": list(self.data_roles),
        }
        if self.pre_rag_decomposition is not None:
            result["pre_rag_decomposition"] = dict(self.pre_rag_decomposition)
        if self.issue_question:
            result["issue_question"] = self.issue_question
        return result


def _safe_int(value: object, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_str(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _safe_str_tuple(value: object, *, limit: int = _MAX_CANDIDATES) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        return ()
    result: list[str] = []
    for item in value:
        text = _safe_str(item)
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return tuple(result)


def _has_multiple_candidates(entities: Mapping[str, object]) -> bool:
    values: list[str] = []
    for key in ("candidate_majors", "candidate_programs"):
        candidates = entities.get(key)
        if not isinstance(candidates, Sequence) or isinstance(candidates, str):
            continue
        for candidate in candidates:
            text = str(candidate).strip()
            if text and text not in values:
                values.append(text)
    return len(values) > 1


def _has_explicit_choice(normalized: str) -> bool:
    """Trả về xem một lượt tư vấn có cam kết rõ ràng với một lựa chọn hay không."""

    return bool(
        re.search(
            r"\b(?:toi|minh)\s+(?:da\s+)?(?:chon|quyet dinh chon)\b"
            r"|\bchon\s+(?:nganh|chuong trinh)\s+[^,.;]+$",
            normalized,
        )
    )


def _clear_ambiguous_advisory_entities(
    entities: dict[str, object],
    normalized: str,
    intent: str,
) -> None:
    """Giữ các đề cập dưới dạng ứng viên (candidates) thay vì đưa ngay vào một biến (slot) đã chốt."""

    if intent != "TU_VAN_CHON_NGANH" or _has_explicit_choice(normalized):
        return
    if not _has_multiple_candidates(entities):
        return
    entities["major_name"] = None
    entities["major_code"] = None
    entities["program_name"] = None
    entities["parent_major"] = None
    entities["entity_type"] = "ambiguous"


def _extract_interest(normalized: str) -> str | None:
    match = re.search(
        r"\b(?:dam me|so thich|thich|quan tam|yeu thich)\s*(?::|la)?\s*"
        r"(.+?)(?=\s*(?:,|\.|nhung|chua|va chua|va dang|thi\s+(?:nen|chon)|"
        r"nen chon|chon nganh|nganh nao|nganh gi|chuong trinh nao|$))",
        normalized,
    )
    if not match:
        return None
    value = match.group(1).strip(" ,")
    return value or None


def _extract_scores(normalized: str) -> tuple[dict[str, object], dict[str, object] | None]:
    scores: dict[str, object] = {}
    subjects: dict[str, object] = {}
    for match in _SUBJECT_SCORE_RE.finditer(normalized):
        label = match.group(1).replace(" ", "_")
        label = {"toan": "toan", "van": "van", "ngu_van": "van", "anh": "anh", "tieng_anh": "anh"}.get(label, label)
        subjects[label] = _number(match.group(2))
    if subjects:
        scores["thpt_subjects"] = subjects

    # A nearby admission year ("ĐGNL năm 2026") is not a student score.
    # Preserve real score expressions elsewhere in the same question.
    dgnl = next((match for match in _DGNL_SCORE_RE.finditer(normalized)
                 if not _YEAR_RE.fullmatch(match.group(1))), None)
    dgnl_before = next((match for match in _DGNL_SCORE_BEFORE_RE.finditer(normalized)
                        if not _YEAR_RE.fullmatch(match.group(1))), None)
    if dgnl:
        scores["dgnl"] = _number(dgnl.group(1))
    elif dgnl_before:
        scores["dgnl"] = _number(dgnl_before.group(1))

    standalone = [
        _number(match.group(1))
        for match in _SCORE_RE.finditer(normalized)
        if not (match.start() > 0 and normalized[match.start() - 1].isalnum())
    ]
    if standalone and not subjects and "dgnl" not in scores:
        scores["unspecified"] = standalone[0]

    return scores, (dict(scores) if scores else None)


def _catalog_operation(normalized: str) -> str | None:
    """Nhận diện ngôn ngữ thuộc về danh mục chương trình, bao gồm cả từ đồng nghĩa phổ biến ``chuyên ngành``.

    Bộ phân loại cố tình yêu cầu phải có dấu hiệu danh mục/yêu cầu, nhờ vậy một câu hỏi
    như ``chương trình thuộc ngành nào`` vẫn được xem là câu hỏi về thực thể
    thay vì bị chuyển thành dạng liệt kê danh mục.
    """

    if not any(term in normalized for term in _PROGRAM_CATALOG_TERMS):
        return None

    count_requested = bool(
        re.search(
            r"\b(?:bao nhieu|may|so luong)\b.{0,32}\b(?:chuong trinh|chuyen nganh)\b",
            normalized,
        )
        or re.search(
            r"\b(?:chuong trinh|chuyen nganh)\b.{0,32}\b(?:bao nhieu|may|so luong)\b",
            normalized,
        )
    )
    list_requested = any(
        marker in normalized
        for marker in (
            "danh sach", "danh muc",
            "liet ke",
            "liet ra",
            "co nhung",
            "nhung",
            "cac",
            "gom",
            "chuong trinh cua",
            "chuyen nganh cua",
        )
    )
    if count_requested and list_requested:
        return CATALOG_LIST_AND_COUNT
    if count_requested:
        return CATALOG_COUNT
    if list_requested:
        return CATALOG_LIST
    return None


def _is_greeting(normalized: str) -> bool:
    """Nhận diện lời chào ngắn, không kéo theo một câu hỏi nghiệp vụ."""

    cleaned = normalized.strip(" !?,.;:")
    return cleaned in {
        "alo",
        "chao",
        "chao ban",
        "chao chatbot",
        "hello",
        "hello ban",
        "hey",
        "hi",
        "hi ban",
        "xin chao",
        "xin chao ban",
    }


def _is_thanks(normalized: str) -> bool:
    cleaned = normalized.strip(" !?,.;:")
    return cleaned in {
        "cam on",
        "cam on ban",
        "cam on chatbot",
        "thanks",
        "thank you",
        "tks",
    }


def _is_system_identity_request(normalized: str) -> bool:
    """Nhận diện câu hỏi về danh tính/vai trò của trợ lý, không dùng RAG."""

    markers = (
        "ban la ai",
        "ban ten gi",
        "ten ban la gi",
        "ban la chatbot gi",
        "ban la tro ly gi",
        "ai tao ra ban",
        "ai phat trien ban",
        "chatbot chinh thuc",
        "bot chinh thuc",
        "kenh chinh thuc",
        "co phai chatbot chinh thuc",
        "co phai la chatbot chinh thuc",
        "chatbot tuyen sinh",
        "tro ly tuyen sinh",
        "day co phai chatbot",
        "day co phai la chatbot",
        "co phai chatbot cua truong",
        "co phai la chatbot cua truong",
    )
    return any(marker in normalized for marker in markers)


def _is_system_scope_request(normalized: str) -> bool:
    """Nhận diện câu hỏi về ranh giới hỗ trợ của chatbot."""

    markers = (
        "ban ho tro duoc gi",
        "ban ho tro gi",
        "ban lam duoc gi",
        "co the hoi gi",
        "ho tro nhung gi",
        "pham vi",
        "toan bo thong tin truong",
        "tat ca thong tin truong",
        "co phai toan bo thong tin",
        "co phai tat ca thong tin",
    )
    return any(marker in normalized for marker in markers) or bool(
        re.search(
            r"^\s*(?:ban|chatbot|tro ly)\b.*\bho tro(?: duoc)?\b.*\b(?:gi|nhung gi)\b",
            normalized,
        )
    ) or bool(
        re.search(
            r"\b(?:toan bo|tat ca)\b.*\bthong tin\b.*\btruong\b",
            normalized,
        )
    )


def _is_school_info_request(normalized: str) -> bool:
    """Nhận diện câu hỏi thông tin khái quát về DHV, không phải danh tính bot."""

    # A named unit in a website question identifies the requested directory
    # entry; it is not, by itself, a request for a general school overview.
    # Explicit overview wording is preserved so compound questions can still
    # ask for both the overview and the unit website.
    if _is_specific_school_unit_website_request(normalized):
        return False

    markers = (
        "thong tin truong",
        "thong tin ve truong",
        "thong tin ve dhv",
        "gioi thieu ve truong",
        "gioi thieu truong",
        "gioi thieu ve dhv",
        "dhv la truong",
        "truong dhv la",
        "truong dai hoc hung vuong la",
        "truong thanh lap",
        "thanh lap khi nao",
        "thanh lap nam",
        "thanh lap chinh thuc",
        "moc thanh lap",
        "doi ten thanh",
        "lich su",
        "lich su truong",
        "lich su cua truong",
        "lich su hinh thanh",
        "lich su phat trien",
        "qua trinh hinh thanh",
        "ngay truyen thong",
        "triet ly",
        "triet ly giao duc",
        "su menh",
        "tam nhin",
        "gia tri cot loi",
        "ban giam hieu",
        "hieu truong",
        "hoi dong truong",
        "chu tich hoi dong truong",
        "lanh dao truong",
        "logo",
        "y nghia logo",
        "bieu tuong",
        "vien dao tao sau dai hoc",
        "vien lien ket giao duc va dao tao tu xa",
        "dao tao tu xa",
        "bao nhieu khoa",
        "may khoa",
        "co may khoa",
        "cac khoa vien",
        "khoa vien",
        "khoa dao tao",
        "danh sach khoa",
        "nhung khoa nao",
        "co nhung khoa",
    )
    if any(marker in normalized for marker in markers):
        return True
    return bool(re.search(r"\bcac khoa\b", normalized))


def _is_verified_school_info_request(
    normalized: str,
    entities: Mapping[str, object] | None = None,
) -> bool:
    """Allow only school-information topics covered by the verified overview source.

    This is intentionally narrower than all school-life questions: event dates,
    major-specific career advice, and detailed student-life claims remain out of
    scope unless their approved corpus is added separately.
    """

    if _is_specific_school_unit_website_request(normalized):
        return False


    known_partner_names = (
        "chosun", "hyogo", "glenn college", "chivast", "studydiy", "daiso", "khai nam"
    )
    if any(marker in normalized for marker in ("cong ty", "tap doan")) and not any(
        partner in normalized for partner in known_partner_names
    ):
        # Do not broaden the school overview route to a company-specific
        # partnership claim that is not represented by a known source entity.
        return False

    known_school_units = (
        "vien dao tao sau dai hoc",
        "vien lien ket giao duc va dao tao tu xa",
        "khoa ngon ngu",
        "khoa du lich nha hang khach san",
        "khoa quan tri kinh doanh marketing",
        "khoa luat",
        "khoa ky thuat cong nghe",
    )
    has_unit_noun = bool(
        re.search(r"(?<!sinh )(?<!tu )\b(?:vien|khoa)\s+\w+", normalized)
    )
    generic_unit_group = (
        bool(re.search(r"\bcac khoa\b", normalized))
        or any(
            marker in normalized for marker in (
                "cac vien", "cac khoa vien", "co cau to chuc",
                "bao nhieu khoa", "may khoa", "co may khoa", "nhung khoa nao",
                "danh sach khoa", "khoa dao tao",
            )
        )
    )
    if (
        has_unit_noun
        and not generic_unit_group
        and not any(unit in normalized for unit in known_school_units)
    ):
        # Do not answer facts about an institute/faculty absent from the
        # verified overview (for example, a separately documented institute).
        return False

    # Detailed career questions tied to an academic entity are not answered by
    # the general overview document.
    if entities and any(entities.get(key) for key in ("major_name", "program_name")):
        if any(
            marker in normalized
            for marker in (
                "nghe nghiep",
                "viec lam",
                "huong den nghe",
                "sau khi ra truong",
                "huong viec lam",
                "vi tri cong viec",
                "lam nghe gi",
            )
        ):
            return False

    unsupported_event_markers = (
        "khoi nghiep cung sinh vien",
        "phong thi nghiem",
        "scff26",
        "iaaa",
    )
    if any(marker in normalized for marker in unsupported_event_markers):
        return False

    overview_markers = (
        "thong tin truong",
        "thong tin ve truong",
        "thong tin ve dhv",
        "gioi thieu ve truong",
        "gioi thieu truong",
        "gioi thieu ve dhv",
        "tong quan ve truong",
        "dhv la truong",
        "truong dhv la",
        "triet ly",
        "triet ly giao duc",
        "tam nhin",
        "su menh",
        "gia tri cot loi",
        "lich su",
        "lich su truong",
        "lich su cua truong",
        "lich su hinh thanh",
        "lich su phat trien",
        "qua trinh hinh thanh",
        "truong thanh lap",
        "thanh lap khi nao",
        "thanh lap nam",
        "thanh lap chinh thuc",
        "moc thanh lap",
        "doi ten thanh",
        "duoc phep doi ten",
        "ngay truyen thong",
        "ban giam hieu",
        "hieu truong",
        "hoi dong truong",
        "chu tich hoi dong truong",
        "lanh dao truong",
        "logo",
        "y nghia logo",
        "bieu tuong",
        "co cau to chuc",
        "co cau lanh dao",
        "moi truong hoc tap",
        "co hoi nghe nghiep",
        "co hoi thuc tap",
        "thong diep tuyen sinh",
        "gia tri that",
        "quy vuon uom",
        "moi truong doanh nghiep",
        "vien dao tao sau dai hoc",
        "vien lien ket giao duc va dao tao tu xa",
        "dao tao tu xa",
        "hoat dong sinh vien",
        "cau lac bo",
        "bao nhieu khoa",
        "may khoa",
        "co may khoa",
        "cac khoa vien",
        "khoa dao tao",
        "danh sach khoa",
        "nhung khoa nao",
        "co nhung khoa",
    )
    partnership_markers = (
        "doi tac",
        "hop tac",
        "giao luu",
        "ket noi voi cac truong",
        "bien ban ghi nho",
        "ky ket",
        "chosun",
        "hyogo",
        "glenn college",
        "chivast",
        "studydiy",
        "daiso",
        "khai nam",
    )
    general_internship_markers = (
        "ket noi doanh nghiep",
        "ho tro thuc tap",
        "thuc tap sinh vien",
        "kien tap va thuc tap",
        "visa j-1",
        "visa j1",
        "j-1",
        "j1",
        "thuc tap quoc te",
        "thuc tap hoa ky",
        "thuc tap my",
        "co hoi viec lam",
        "co hoi nghe nghiep",
        "doanh nghiep",
    )
    has_overview_or_partnership = any(
        marker in normalized for marker in (*overview_markers, *partnership_markers)
    )
    has_generic_internship = (
        not (entities and any(entities.get(key) for key in ("major_name", "program_name")))
        and (
            any(marker in normalized for marker in general_internship_markers)
            or (
                "thuc tap" in normalized
                and any(marker in normalized for marker in ("ho tro", "ket noi", "gioi thieu"))
                and "doanh nghiep" in normalized
            )
        )
    )
    return (
        has_overview_or_partnership
        or has_generic_internship
        or _is_school_wide_practice_question(normalized)
    )


# Internship and business-exposure facts in the verified learning-environment
# and partnership documents apply to every DHV student, so naming a major does
# not change the answer. Major-specific career outcomes stay excluded above.
_SCHOOL_WIDE_PRACTICE_MARKERS = (
    "thuc tap",
    "kien tap",
    "tiep can moi truong doanh nghiep",
    "lam viec truc tiep voi doanh nghiep",
    "tiep can doanh nghiep",
    "gan voi doanh nghiep",
    "gan voi moi truong doanh nghiep",
    "thuc hanh nghe nghiep",
    "da van hoa",
)


def _is_school_wide_practice_question(normalized: str) -> bool:
    return (
        any(marker in normalized for marker in _SCHOOL_WIDE_PRACTICE_MARKERS)
        and not _is_event_date_question(normalized)
    )


def _has_supplementary_marker(normalized: str) -> bool:
    return any(marker in normalized for marker in _SUPPLEMENTARY_MARKERS)


def _has_minimum_score_phrase(normalized: str) -> bool:
    """Recognize score-minimum wording even when a short descriptor intervenes."""
    return bool(re.search(r"\bdiem(?:\s+\w+){0,4}\s+toi thieu\b", normalized))


def _without_threshold_intake(normalized: str) -> str:
    """``điểm/ngưỡng nhận hồ sơ`` names the score threshold; its ``hồ sơ`` is not a paperwork request."""
    if _has_supplementary_marker(normalized):
        return normalized  # supplementary wording keeps its own route
    return re.sub(r"\b(?:muc diem|diem|nguong)\s+(?:tiep\s+)?nhan\s+ho\s+so\b", "nguong dau vao", normalized)


def _supplementary_request(normalized: str) -> str:
    """Name the non-score detail asked about a supplementary round, if any."""
    if not _has_supplementary_marker(normalized) or re.search(
        r"\bo dau\b|\bnop tai\b|\bonline\b|\btruc tuyen\b|\bhinh thuc\b|\bcach dang ky\b", normalized
    ):
        # Route questions keep the registration answer, which already carries the deadline.
        return ""
    if re.search(r"\bchi tieu\b", normalized):
        return "supplementary_quota"
    if any(
        re.search(r"\b(?:bao nhieu|may|so luong)\b.{0,20}\bchuong trinh\b", clause)
        and _has_supplementary_marker(clause)
        for clause in re.split(r"[,;]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized)
    ):
        return "supplementary_program_count"
    asks_fee = bool(re.search(r"\ble phi\b|\bphi xet tuyen\b|\bphi dang ky\b|\b(?:mat|ton|mien|thu) phi\b", normalized))
    asks_deadline = bool(re.search(
        r"\bhan (?:nop|nhan|chot|cuoi)\b|\bthoi han\b|\bkhi nao\b|\bbao gio\b|\bden ngay nao\b|\bden khi nao\b",
        normalized,
    ))
    if asks_fee and asks_deadline:
        return "supplementary_deadline_fee"
    if asks_fee:
        return "supplementary_fee"
    if asks_deadline:
        return "supplementary_deadline"
    if re.search(r"\b(?:nhung|cac)\s+(?:nganh|chuong trinh)\b|\b(?:nganh|chuong trinh) nao\b|\bdanh sach\b", normalized):
        return "supplementary_programs"
    if re.search(
        r"\bphuong thuc\b|\bxet bang\b|\bdung (?:dgnl|diem dgnl|danh gia nang luc)\b|\bchi co\b|\b(?:dgnl|danh gia nang luc)\b.{0,30}\bduoc khong\b",
        normalized,
    ):
        return "supplementary_methods"
    if re.search(r"\btai sao\b|\bvi sao\b|\bloi ich\b|\buu diem\b|\bco nen\b|\bnen nop\b", normalized):
        return "supplementary_benefits"
    return ""


def _is_formula_request(normalized: str) -> bool:
    return any(marker in normalized for marker in _FORMULA_MARKERS) or bool(
        re.search(r"\bcach\s+(?:lay|chon)\b.{0,80}\bcong\b", normalized)
    )


def _is_admission_combination_structure_question(normalized: str) -> bool:
    """Recognize a semantic question about the published subject-combination rule."""

    has_math_base = bool(re.search(r"\btoan\b", normalized))
    has_two_subjects = bool(re.search(r"\b(?:2|hai)\s+mon\b", normalized))
    has_highest_scores = "diem cao nhat" in normalized
    has_admissions_context = any(
        marker in normalized
        for marker in (
            "dhv", "xet tuyen", "phuong thuc", "cach lay", "cach chon",
            "thi tot nghiep", "thi thpt", "diem thi",
        )
    )
    explicit_three_subject_question = bool(
        re.search(r"\b(?:3|03|ba)\s+mon\b", normalized)
        and any(
            marker in normalized
            for marker in ("chon", "gom", "lua chon", "cau truc", "thanh phan", "nhu the nao")
        )
    )
    return has_admissions_context and (
        has_math_base and has_two_subjects and has_highest_scores
        or explicit_three_subject_question
    )


def _is_admissions_bonus_request(normalized: str) -> bool:
    has_bonus_language = any(
        marker in normalized
        for marker in (
            "cong diem",
            "diem khuyen khich",
            "diem uu tien",
            "uu tien thanh tich",
        )
    )
    award_context = any(
        marker in normalized
        for marker in (
            "giai nhat",
            "giai nhi",
            "giai ba",
            "giai khuyen khich",
            "hoc sinh gioi",
            "cap quoc gia",
            "cap tinh",
            "cap thanh pho",
            "cap truong",
        )
    ) and any(marker in normalized for marker in ("cong", "tinh diem", "bao nhieu diem", "may diem"))
    certificate_context = any(marker in normalized for marker in ("mos", "icdl", "ic3"))
    return has_bonus_language or award_context or (certificate_context and "xet tuyen" in normalized)


def _is_applicant_support_question(normalized: str) -> bool:
    return any(marker in normalized for marker in ("thi sinh khuyet tat", "thi sinh khuyet", "khuyet tat")) and any(
        marker in normalized for marker in ("chinh sach", "ho tro", "tao dieu kien", "duoc dang ky")
    )


def _is_admission_eligibility_question(normalized: str) -> bool:
    asks_eligibility = any(
        marker in normalized
        for marker in (
            "duoc tham gia xet tuyen",
            "du dieu kien xet tuyen",
            "duoc dang ky xet tuyen",
            "co duoc xet tuyen",
            "co nhan xet tuyen",
            "dieu kien",
            "yeu cau xet tuyen",
            "tieu chi xet tuyen",
            "can dap ung",
            "phai dap ung",
            "dap ung nhung gi",
            "can gi de xet tuyen",
            "xet hoc ba can gi",
            "co xet duoc khong",
            "xet duoc khong",
            "dau vao can gi",
            "tieu chuan dau vao",
            "can hoc luc",
            "hoc luc can",
            "hoc luc the nao",
            "duoc xet",
        )
    )
    if not asks_eligibility:
        return False

    scholarship_context = any(
        marker in normalized
        for marker in ("hoc bong", "mien giam hoc phi", "ho tro hoc phi")
    )
    explicit_admission_condition = any(
        marker in normalized
        for marker in (
            "dieu kien xet tuyen",
            "dieu kien tham gia xet tuyen",
            "yeu cau xet tuyen",
            "tieu chi xet tuyen",
            "can gi de xet tuyen",
        )
    )
    # Do not steal scholarship-eligibility questions merely because they use
    # the word "điều kiện". Explicit admission-condition wording can still be
    # one part of a compound admission + scholarship question.
    if scholarship_context and not explicit_admission_condition:
        return False

    has_admission_context = any(
        marker in normalized
        for marker in (
            "xet tuyen",
            "tuyen sinh",
            "hoc ba",
            "hoc tap thpt",
            "danh gia nang luc",
            "dgnl",
            "h-sca",
            "h sca",
            "danh gia nang luc chuyen biet",
            "thi tot nghiep",
            "thi thpt",
            "tot nghiep",
            "thi sinh",
            "phuong thuc",
            "nganh ",
            "luat",
            "hoc luc",
            "lop 12",
            "vao hoc",
            "vao dhv",
            "vao truong",
        )
    )
    return has_admission_context


def _is_admission_subject_count_question(normalized: str) -> bool:
    """Separate a method/formula question about subject count from score thresholds."""

    asks_subject_count = any(
        marker in normalized
        for marker in (
            "lay may mon",
            "xet may mon",
            "bao nhieu mon",
            "may mon thi",
            "tong diem may mon",
        )
    )
    has_admission_method = any(
        marker in normalized
        for marker in (
            "thi tot nghiep",
            "thi thpt",
            "diem thi",
            "phuong thuc",
            "xet tuyen",
        )
    )
    return asks_subject_count and has_admission_method


_UNSUPPORTED_SCHOOL_EVENT_MARKERS = (
    "toa dam",
    "workshop",
    "hoi thao",
    "su kien",
    "chien dich",
    "le ra quan",
    "company tour",
    "chuyen tham quan",
    "cuoc thi",
    "ngay hoi",
    "khoi nghiep cung sinh vien",
    "bien ban ghi nho",
    "ky ket",
    "talent administrator",
    "unihackfest",
    "scff26",
    "iaaa",
)


def _has_unsupported_school_event_topic(normalized: str) -> bool:
    return any(marker in normalized for marker in _UNSUPPORTED_SCHOOL_EVENT_MARKERS)


def _is_event_date_question(normalized: str) -> bool:
    asks_when = any(
        marker in normalized
        for marker in ("khi nao", "bao gio", "thoi diem nao", "vao thoi gian nao", "ngay nao")
    )
    event_context = any(
        marker in normalized
        for marker in (
            "toa dam",
            "workshop",
            "hoi thao",
            "su kien",
            "chien dich",
            "le ra quan",
            "company tour",
            "chuyen tham quan",
            "cuoc thi",
            "ngay hoi",
            "khoi nghiep cung sinh vien",
            "bien ban ghi nho",
            "ky ket",
            "talent administrator",
            "unihackfest",
        )
    )
    return asks_when and event_context


def _is_broader_school_contract_question(normalized: str) -> bool:
    """Keep school-life, career, research and event facts outside admissions routing.

    The sweep's expected answers include these broader topics, but the active
    approved Chroma categories do not contain the corresponding verified
    evidence. This boundary prevents a recognized major from reopening RAG for
    unsupported career or activity claims.
    """

    return any(
        marker in normalized
        for marker in (
            "gioi thieu ve truong",
            "gioi thieu truong",
            "triet ly giao duc",
            "tam nhin phat trien",
            "gia tri cot loi",
            "thong diep tuyen sinh",
            "ngay truyen thong",
            "co cau to chuc",
            "quy vuon uom",
            "nghe nghiep",
            "viec lam",
            "huong den nghe",
            "sau khi ra truong",
            "huong viec lam",
            "moi truong da van hoa",
            "moi truong lam viec",
            "moi truong doanh nghiep",
            "co hoi thuc tap",
            "thuc tap",
            "hoc ky doanh nghiep",
            "nghien cuu khoa hoc",
            "de tai nghien cuu",
            "phong lab",
            "phong thi nghiem",
            "aero space lab",
            "doi tac",
            "hop tac",
            "bien ban ghi nho",
            "ky ket",
            "workshop",
            "toa dam",
            "hoi thao",
            "chien dich",
            "company tour",
            "chuyen tham quan",
            "cuoc thi",
            "unihackfest",
            "talent administrator",
            "scff26",
            "iaaa",
            "dong phuc",
            "bai do xe",
            "tai khoan edu",
            "phong cho sinh vien",
            "quyen loi sinh vien",
        )
    )


def _is_major_eligibility_context(normalized: str, major_name: str | None) -> bool:
    return bool(
        major_name
        and normalize_question(major_name) in {"luat", "luat kinh te"}
        and any(marker in normalized for marker in ("hoc luc", "lop 12"))
        and any(marker in normalized for marker in ("co xet", "du dieu kien", "dieu kien", "xet duoc khong"))
    )


def _is_score_amount_request(normalized: str) -> bool:
    """Nhận diện câu hỏi xin một con số, không nhầm với câu hỏi công thức."""

    quantity = bool(re.search(r"\b(?:bao nhieu|may|lay)\b", normalized))
    if not quantity:
        return False
    if "diem" in normalized or "hoc ba" in normalized:
        return True
    # Colloquial paraphrases sometimes omit the word "điểm":
    # "kết quả ĐGNL tối thiểu ... là mấy?" still asks for a numeric floor.
    has_named_method = any(
        marker in normalized
        for marker in (
            "dgnl", "danh gia nang luc", "h-sca", "h sca", "thi thpt",
            "thi tot nghiep", "hoc ba",
        )
    )
    has_threshold_cue = any(
        marker in normalized for marker in ("toi thieu", "nguong", "muc toi thieu", "muc san")
    )
    return has_named_method and has_threshold_cue


def _is_subject_minimum_request(normalized: str) -> bool:
    """Nhận diện câu hỏi về điểm tối thiểu của môn trong một tổ hợp xét tuyển."""

    return bool(
        _is_score_amount_request(normalized)
        and any(marker in normalized for marker in ("toi thieu", "it nhat", "phai dat"))
        and any(marker in normalized for marker in ("to hop", "mon do", "mon nao", "ngu van", "toan"))
    )


def _is_major_specific_score_lookup(
    normalized: str,
    *,
    major_name: str | None,
    admission_method: str | None,
) -> bool:
    """Prefer the published major/method row over a global application rule."""

    return bool(
        major_name
        and admission_method
        and _is_score_amount_request(normalized)
        and any(
            marker in normalized
            for marker in (
                "nguong",
                "toi thieu",
                "it nhat",
                "can dat",
                "bang diem",
                "diem san",
                "diem nhan ho so",
                "lay bao nhieu diem",
                "lay may diem",
            )
        )
    )


_MAJOR_MENTION_RE = re.compile(r"\bng[aà]nh\s+((?:[^\W\d_]+[ \t]*){1,5})", re.IGNORECASE)
# Từ đứng sau "ngành" nhưng không thuộc tên ngành ("ngành nào", "ngành này là...").
_MAJOR_MENTION_STOPWORDS = frozenset(
    """là la bao năm nam có co không khong thì thi tại tai ở o của cua dhv trường truong lấy lay
    cần can học hoc điểm diem nào nao gì gi này nay đó do khác khac và va hay hoặc hoac được sẽ se
    đang dang theo với voi cho mà ma như nhu mình minh em bạn ban tôi toi đào dao nghề nghe hot
    mới moi ạ a nhé nhe vậy vay thế the ra sao mấy may những nhung các cac đấy ấy kia nữa nua phải
    phai muốn muon thích thich chọn chon xét xet tuyển tuyen đăng nộp nop kỳ ky một mot hai trên
    tren dưới duoi từ tu đến den trong ngoài ngoai nên nen vì vi nếu neu khi đều deu cũng cung
    chung riêng rieng tổng tong phù phu thuộc thuoc đã da chưa chua bị bi hệ he bậc bac
    đại dai chính chinh quy thi""".split()
)


def unrecognized_major_mention(question: str) -> str | None:
    """Tên đứng sau "ngành" nếu nó không khớp ngành/chương trình nào của DHV.

    Chỉ trả về khi câu hỏi không nhắc ngành/chương trình nào đã biết, để một tên
    lạ ("ngành Y khoa") không bị trả lời bằng số liệu chung của trường.
    """

    normalized = normalize_question(question)
    known = [alias for alias, _ in (*_MAJOR_ALIASES, *_PROGRAM_ALIASES)]
    known += [normalize_question(canonical) for _, canonical in (*_MAJOR_ALIASES, *_PROGRAM_ALIASES)]
    if any(re.search(rf"\b{re.escape(name)}\b", normalized) for name in known):
        return None
    match = _MAJOR_MENTION_RE.search(unicodedata.normalize("NFC", str(question or "")))
    if not match:
        return None
    words: list[str] = []
    for word in match.group(1).split():
        if word.lower() in _MAJOR_MENTION_STOPWORDS:
            break
        words.append(word)
    phrase = normalize_question(" ".join(words))
    if not phrase or any(f" {phrase} " in f" {name} " for name in known):
        # Tên chưa đủ rõ ("ngành Công nghệ", "ngành Ngôn ngữ") không phải ngành lạ.
        return None
    return " ".join(words)


def _extract_major_group(normalized: str) -> str | None:
    """Resolve an explicit catalogue group without treating a single major as a group."""

    groups = (
        ("economics", ("nhom kinh te", "khoi kinh te", "linh vuc kinh te")),
        ("languages", ("nhom ngon ngu", "khoi ngon ngu", "linh vuc ngon ngu")),
        ("technology", ("nhom cong nghe", "khoi cong nghe", "linh vuc cong nghe")),
    )
    return next(
        (group for group, markers in groups if any(marker in normalized for marker in markers)),
        None,
    )


def _is_personal_score_comparison_request(
    normalized: str,
    student_scores: Mapping[str, object] | None,
) -> bool:
    """Nhận diện yêu cầu so sánh điểm cá nhân với một ngưỡng công bố."""

    if not student_scores:
        return False
    return any(
        marker in normalized
        for marker in (
            "co dau",
            "dau khong",
            "chac chan dau",
            "trung tuyen khong",
            "du dieu kien",
            "nop ho so",
            "du diem",
        )
    )


def _is_score_context_followup(
    normalized: str,
    *,
    major_name: str | None,
    program_name: str | None,
    state: ConversationState,
) -> bool:
    """Whether a short entity follow-up should reuse the bounded score slot."""

    if not state.student_scores or not major_name:
        return False
    if any(
        marker in normalized
        for marker in (
            "hoc phi",
            "hoc bong",
            "ho so",
            "giay to",
            "phuong thuc",
            "chuong trinh",
            "lich tuyen sinh",
            "nhap hoc",
        )
    ):
        return False
    return any(
        marker in normalized
        for marker in (
            "thi sao",
            "con",
            "vay",
            "co dau",
            "du diem",
            "nguong",
            "diem",
        )
    )


def _is_admission_method_question(normalized: str) -> bool:
    """Nhận diện câu hỏi về việc trường có nhận một phương thức hay không."""

    return any(
        marker in normalized
        for marker in (
            "xet hoc ba",
            "hoc ba",
            "danh gia nang luc",
            "dgnl",
            "thi tot nghiep thpt",
            "thi tot nghiep",
            "thi thpt",
            "cach xet tuyen",
            "cach thuc xet tuyen",
            "xet tuyen the nao",
            "xet tuyen nhu the nao",
            "xet tuyen ra sao",
            "hinh thuc tuyen sinh",
            "hinh thuc xet tuyen",
            "phuong an tuyen sinh",
            "cac cach tuyen sinh",
            "nhung cach tuyen sinh",
            "tuyen sinh nhu the nao",
            "tuyen sinh bang cach nao",
            "tuyen sinh theo cach nao",
            "lay may mon",
            "tot nghiep trung cap",
        )
    )


def _is_admission_date_comparison(normalized: str) -> bool:
    has_two_dates = len(re.findall(r"\b\d{1,2}/\d{1,2}\b", normalized)) >= 2
    has_deadline_reference = any(marker in normalized for marker in ("moc", "han", "xac nhan", "huong dan"))
    has_admission_anchor = any(
        marker in normalized
        for marker in ("nhap hoc", "xet tuyen", "tuyen sinh", "tan sinh vien", "uu dai", "ho so")
    )
    guide_milestones = "huong dan" in normalized and "moc" in normalized
    return has_two_dates and has_deadline_reference and (has_admission_anchor or guide_milestones)


def _is_social_channel_question(normalized: str) -> bool:
    """Recognize direct requests for DHV's official social channels."""

    text = normalize_question(normalized)
    explicit_markers = (
        "mang xa hoi",
        "kenh theo doi",
        "kenh truyen thong",
        "fanpage",
        "facebook",
        "tiktok",
        "zalo",
        "youtube",
    )
    if any(marker in text for marker in explicit_markers):
        return True
    return (
        "theo doi" in text
        and "o dau" in text
        and any(
            marker in text
            for marker in ("biet them thong tin", "cap nhat thong tin", "tin tuc", "hoat dong")
        )
    )


_FEE_WORDS = ("hoc phi", "phi nhap hoc", "khoan", "dong tien", "phai dong", "dong them", "chi phi", "tien hoc", "so tien")
_ENROLLMENT_PROCEDURE_WORDS = (
    "ho so", "giay to", "thu tuc", "can mang", "cac buoc", "o dau", "khi nao", "thoi gian",
    "hinh thuc nhap hoc", "truc tuyen", "truc tiep", "xac nhan", "dia diem", "unizone",
    # "chưa đóng học phí thì có được nhập học không" asks about the procedure.
    "duoc nhap hoc", "co duoc", "chua dong", "neu khong dong",
)
_TUITION_PAYMENT_WORDS = (
    "thanh toan", "chuyen khoan", "so tai khoan", "tai khoan ngan hang", "ngan hang", "unizone",
)
_SCHOLARSHIP_ADJUSTED_FEE_WORDS = (
    "dong bao nhieu", "phai dong", "con dong", "can dong", "con lai", "tru hoc bong", "da tru",
    "chua tru", "truoc hoc bong", "lam thay doi", "thay doi muc hoc phi", "da giam", "chua giam",
)


_OTHER_TOPIC_WORDS = ("chuong trinh", "nganh", "hoc phi", "hoc bong", "diem", "ho so", "phuong thuc")


def _has_other_topic_clause(normalized: str) -> bool:
    """A clause without the supplementary marker that asks about another topic."""
    clauses = re.split(r"[,;]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized)
    return any(
        clause.strip()
        and not _has_supplementary_marker(clause)
        and any(word in clause for word in _OTHER_TOPIC_WORDS)
        for clause in clauses
    )


def _has_standalone_tuition_clause(normalized: str) -> bool:
    """A separate clause must ask about tuition, not just mention its base for a scholarship."""
    clauses = re.split(r"[,;?]|\b(?:va|ngoai ra|dong thoi)\b", normalized)
    return any(
        "hoc phi" in clause
        and "hoc bong" not in clause
        and any(
            marker in clause
            for marker in ("bao nhieu", "don gia", "tin chi", "hoc ky", "tien hoc", "phai dong", "can dong")
        )
        for clause in clauses
    )


def _is_result_notification_request(normalized: str) -> bool:
    """Questions asking where/how admission results are announced."""
    return "trung tuyen" in normalized and any(
        marker in normalized for marker in ("thong bao", "vao dau", "bao ket qua", "nhan ket qua")
    )


def _is_single_fee_question(normalized: str) -> bool:
    """One fee question even though it also says ``nhập học`` or ``học bổng``.

    "Các khoản phải đóng khi nhập học" asks about the fee table, not the
    enrollment procedure; "học bổng 70% thì phải đóng bao nhiêu" asks for the
    amount payable, not a separate scholarship overview.
    """

    if not any(word in normalized for word in _FEE_WORDS) and not analyze_fee_request(normalized).is_fee_request:
        return False
    if is_cash_payment_request(normalized):
        # Paying in person is an enrollment-procedure question (where/when).
        return False
    if "hoc phi" in normalized and _has_supplementary_marker(normalized) and not _has_other_topic_clause(normalized):
        # Tuition for a supplementary intake is not the application fee.
        return True
    if "hoc phi" in normalized and any(word in normalized for word in _TUITION_PAYMENT_WORDS):
        # Paying tuition (channel, bank account) is one fee question, even if
        # "tài khoản" or "chuyển khoản" also look like contact words.
        return not any(word in normalized for word in ("ho so", "giay to", "hoc bong"))
    if "nhap hoc" in normalized and "hoc bong" not in normalized:
        return not any(word in normalized for word in _ENROLLMENT_PROCEDURE_WORDS)
    if "hoc bong" in normalized and "hoc phi" in normalized and "nhap hoc" not in normalized:
        return any(word in normalized for word in _SCHOLARSHIP_ADJUSTED_FEE_WORDS) and not any(
            word in normalized for word in ("nhung loai", "co nhung", "dieu kien", "bao nhieu loai")
        )
    return False


def _multi_issue_intents(normalized: str, entities: Mapping[str, object]) -> tuple[str, ...]:
    """Tách các chủ đề nghiệp vụ độc lập có mặt trong một lượt hỏi.

    Đây chỉ là decomposition tín hiệu; mỗi subplan sau đó được route và
    retrieve riêng. Không dùng từ ``và`` đơn lẻ làm bằng chứng của multi-issue
    để tránh tách nhầm câu hỏi mô tả một chủ đề duy nhất.
    """

    normalized = _without_threshold_intake(normalized)

    if _is_single_fee_question(normalized):
        return ("HOI_HOC_PHI",)
    if is_cash_payment_request(normalized):
        return ("HOI_NHAP_HOC",)
    if _supplementary_request(normalized) and not _has_other_topic_clause(normalized):
        # "Phí đăng ký xét tuyển bổ sung", "hạn nộp đợt bổ sung"... are one
        # detail of the supplementary round, not a second registration topic.
        return ("HOI_XET_TUYEN_BO_SUNG",)

    # ``nhập học`` describes the advisor being contacted here, not a separate
    # request about enrollment procedures. Keep advisor phone questions on
    # the contact route so the verified-phone formatter can answer them.
    if (
        "tu van vien" in normalized
        and any(marker in normalized for marker in ("so dien thoai", "dien thoai", "hotline", "tong dai"))
    ):
        return ("HOI_CO_SO_LIEN_HE",)

    enrollment_parts = [p.strip() for p in re.split(r"[,;?]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized) if p.strip()]
    if (
        len(enrollment_parts) == 1
        and "nhap hoc" in normalized
        and enrollment_request(normalized) == "enrollment_location"
        and not any(marker in normalized for marker in ("hotline", "dien thoai", "email", "lien he"))
    ):
        # "Cơ sở 2 nhận hồ sơ nhập học ở đâu" hỏi địa điểm nhập học; danh bạ cơ sở
        # đánh số cơ sở khác với hướng dẫn nhập học nên không được trộn vào.
        return ("HOI_NHAP_HOC",)
    if "nop ho so" in normalized and "dang ky xet tuyen" in normalized and len(enrollment_parts) == 1 and not any(
        x in normalized for x in ("can gi", "giay to", "bao gom", "nhung gi", "can chuan bi")
    ):
        return ("HOI_DANG_KY_XET_TUYEN",)
    if "ho so" in normalized and "xet tuyen" not in normalized and not _has_supplementary_marker(normalized) and 2 <= len(enrollment_parts) <= 4:
        requests = []
        for part in enrollment_parts:
            contextual = not any(term in part for term in ("ho so", "giay to", "nhap hoc"))
            request = enrollment_request("ho so nhap hoc " + part if contextual else part)
            requests.append("" if contextual and request == "documents" else request)
        roles = {"documents": "HOI_HO_SO", "enrollment_location": "HOI_NHAP_HOC",
                 "reception_hours": "HOI_NHAP_HOC", "reception_dates": "HOI_LICH_TUYEN_SINH",
                 "deadline": "HOI_LICH_TUYEN_SINH", "submission_mode": "HOI_NHAP_HOC"}
        if all(request in roles for request in requests) and len(set(requests)) == len(requests):
            return tuple(roles[request] for request in requests)
    # The campus is the destination of this action, not a second request
    # for general contact information.
    if (
        "nop ho so" in normalized
        and "xet tuyen" not in normalized
        and not _has_supplementary_marker(normalized)
        and any(marker in normalized for marker in ("co so nao", "o dau", "dia chi nao"))
        and len(enrollment_parts) == 1
    ):
        return ("HOI_NHAP_HOC",)
    intents: list[str] = []
    admission_condition_request = _is_admission_eligibility_question(normalized)

    def add(intent: str) -> None:
        if intent not in intents:
            intents.append(intent)

    # "18 điểm có đậu không và có học bổng không": the score check is its own issue,
    # otherwise the scholarship clause takes the whole turn (live, 22/11/2026).
    # A clause naming the scholarship ("đủ điều kiện nhận học bổng") stays scholarship only.
    if any(
        "hoc bong" not in clause
        and _is_personal_score_comparison_request(clause, entities.get("student_scores"))
        for clause in re.split(r"[,;]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized)
    ):
        add("HOI_NGUONG_DAU_VAO")
    if "hoc phi" in normalized:
        add("HOI_HOC_PHI")
    if "hoc bong" in normalized:
        add("HOI_HOC_BONG")
    if admission_condition_request:
        add("HOI_DANG_KY_XET_TUYEN")
    if entities.get("catalog_operation"):
        add("DANH_SACH_CHUONG_TRINH")
    elif "chuong trinh" in normalized and any(
        marker in normalized for marker in ("danh sach", "liet ke", "co nhung", "nhung", "cac")
    ):
        add("DANH_SACH_CHUONG_TRINH")
    # "Điểm sàn xét tuyển bổ sung" là ngưỡng của đợt bổ sung, không phải chủ đề thứ hai.
    if any(
        any(term in clause for term in ("diem san", "nguong dau vao", "diem dau vao"))
        and not _has_supplementary_marker(clause)
        for clause in re.split(r"[,;]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized)
    ):
        add("HOI_NGUONG_DAU_VAO")
    if "diem trung tuyen" in normalized or "diem chuan" in normalized:
        add("HOI_DIEM_TRUNG_TUYEN")
    supplementary = _has_supplementary_marker(normalized)
    if supplementary:
        add("HOI_XET_TUYEN_BO_SUNG")
    scholarship_context = "hoc bong" in normalized
    threshold_method_scope = (
        "HOI_NGUONG_DAU_VAO" in intents
        and bool(entities.get("admission_method"))
        and bool(re.search(r"\btheo phuong thuc\b", normalized))
        and _is_score_amount_request(normalized)
    )
    if (
        not admission_condition_request
        and not threshold_method_scope
        and (
            "phuong thuc" in normalized
            or any(
                marker in normalized
                for marker in (
                    "hinh thuc tuyen sinh",
                    "hinh thuc xet tuyen",
                    "phuong an tuyen sinh",
                    "cac cach tuyen sinh",
                    "nhung cach tuyen sinh",
                    "tuyen sinh nhu the nao",
                    "tuyen sinh bang cach nao",
                    "tuyen sinh theo cach nao",
                )
            )
            or ("to hop" in normalized and not scholarship_context)
        )
    ):
        add("HOI_PHUONG_THUC_XET_TUYEN")
    if "cach tinh diem" in normalized or "quy doi diem" in normalized:
        add("HOI_CACH_TINH_DIEM")
    score_eligibility = bool(entities.get("student_scores")) and any(
        marker in normalized
        for marker in ("nop ho so", "du dieu kien", "nguong", "diem san")
    )
    has_documents = (
        (enrollment_request(normalized) == "documents" or any(term in normalized for term in ("ho so", "giay to")) or ("thu tuc" in normalized and (
            "nhap hoc" not in normalized or any(x in normalized for x in ("can chuan bi", "can gi", "gom"))
        )))
        and not score_eligibility
        and not supplementary
    )
    clauses = re.split(r"[,;]|\b(?:va|con|dong thoi|ngoai ra)\b", normalized)
    submission_clauses = [
        clause for clause in clauses
        if "nop ho so" in clause and "xet tuyen" not in clause
        and any(marker in clause for marker in ("co so nao", "o dau", "dia chi nao"))
    ]
    if has_documents:
        if not submission_clauses or any(
            any(term in clause for term in ("ho so", "giay to", "thu tuc"))
            for clause in clauses if clause not in submission_clauses
        ):
            add("HOI_HO_SO")
        if submission_clauses:
            add("HOI_NHAP_HOC")
        if "xet tuyen" not in normalized and re.search(r"(?:,|;|\bva\b|\bcon\b)\s*nop\s+(?:o dau|tai dau|o co so nao)", normalized):
            add("HOI_NHAP_HOC")
    if "lich tuyen sinh" in normalized or (re.search(r"\bhan xet tuyen\b", normalized) and not supplementary):
        add("HOI_LICH_TUYEN_SINH")
    if ("nhap hoc" in normalized or "xac nhan nhap hoc" in normalized) and not has_documents:
        add("HOI_NHAP_HOC")
    if "dang ky xet tuyen" in normalized or "nguyen vong" in normalized:
        add("HOI_DANG_KY_XET_TUYEN")
    submission_destination = "HOI_NHAP_HOC" in intents and bool(
        re.search(r"\bnop\s+(?:o|tai)\s+co so nao", normalized)
    )
    contact_text = " ".join(clause for clause in clauses if clause not in submission_clauses)
    if (
        entities.get("website_request")
        or entities.get("website_count_request")
        or _is_social_channel_question(normalized)
        or ("co so" in contact_text and not submission_destination)
        or any(term in normalized for term in ("hotline", "dia chi", "so dien thoai", "email"))
    ):
        add("HOI_CO_SO_LIEN_HE")
    has_supplementary = _has_supplementary_marker(normalized)
    has_specialization = (
        "chuyen nganh" in normalized
        or "chuong trinh" in normalized
        or bool(entities.get("program_name"))
        or bool(entities.get("catalog_operation"))
    )
    major_list_in_multi = (
        not has_supplementary
        and not has_specialization
        and (
            ("danh sach" in normalized and bool(re.search(r"\bnganh\b", normalized)))
            or ("liet ke" in normalized and bool(re.search(r"\bnganh\b", normalized)))
            or any(
                marker in normalized
                for marker in (
                    "co nhung nganh",
                    "nhung nganh nao",
                    "nhung nganh gi",
                    "cac nganh nao",
                    "cac nganh gi",
                    "cac nganh dao tao",
                    "nganh dao tao nao",
                    "dao tao nganh gi",
                    "bao nhieu nganh",
                    "may nganh",
                    "co may nganh",
                    "bao nhiu nganh",
                    "so luong nganh",
                )
            )
        )
    )
    if major_list_in_multi:
        add("DANH_SACH_NGANH")
    faculty_in_multi = (
        bool(re.search(r"\bcac khoa\b", normalized))
        or any(
            marker in normalized
            for marker in (
                "bao nhieu khoa",
                "may khoa",
                "co may khoa",
                "khoa vien",
                "nhung khoa nao",
                "co nhung khoa",
                "khoa dao tao",
            )
        )
    )
    if faculty_in_multi or _is_school_info_request(normalized):
        add("SCHOOL_INFO")
    # Keep an explicitly requested event/activity topic visible in compound
    # answers while preserving the current no-verified-event-data boundary.
    if intents and _has_unsupported_school_event_topic(normalized):
        add("OUT_OF_SCOPE")
    # Preserve the order in which the user raised the issues. Retrieval plans
    # are independent, but the merged answer must follow the conversation's
    # natural order rather than this function's marker-registration order.
    order_markers = {
        "HOI_HOC_PHI": ("hoc phi", "chi phi hoc tap", "tien hoc"),
        "HOI_HOC_BONG": ("hoc bong", "ho tro tai chinh", "uu dai"),
        "HOI_DANG_KY_XET_TUYEN": (
            "dieu kien",
            "yeu cau xet tuyen",
            "tieu chi xet tuyen",
            "dang ky xet tuyen",
            "xet tuyen",
        ),
        "DANH_SACH_CHUONG_TRINH": ("chuong trinh",),
        "DANH_SACH_NGANH": (
            "nganh dao tao", "danh sach nganh", "liet ke nganh",
            "bao nhieu nganh", "may nganh", "nganh",
        ),
        "HOI_NGUONG_DAU_VAO": ("diem san", "nguong dau vao", "diem dau vao"),
        "HOI_DIEM_TRUNG_TUYEN": ("diem trung tuyen", "diem chuan"),
        "HOI_XET_TUYEN_BO_SUNG": ("xet tuyen bo sung", "tuyen sinh bo sung", "dot bo sung"),
        "HOI_PHUONG_THUC_XET_TUYEN": (
            "phuong thuc", "cach thuc xet tuyen", "hinh thuc tuyen sinh",
            "hinh thuc xet tuyen", "phuong an tuyen sinh", "tuyen sinh nhu the nao",
            "tuyen sinh bang cach nao", "tuyen sinh theo cach nao", "to hop",
        ),
        "HOI_CACH_TINH_DIEM": ("cach tinh diem", "quy doi diem"),
        "HOI_HO_SO": ("ho so", "giay to", "thu tuc"),
        "HOI_LICH_TUYEN_SINH": ("lich tuyen sinh", "han xet tuyen"),
        "HOI_NHAP_HOC": ("nhap hoc", "xac nhan nhap hoc", "nop o dau", "nop tai dau", "nop o co so nao"),
        "HOI_DANG_KY_XET_TUYEN": (
            "dang ky xet tuyen", "dang ky tuyen sinh", "cong dang ky", "nguyen vong",
        ),
        "HOI_CO_SO_LIEN_HE": (
            "website", "web ", "co so", "hotline", "dia chi", "so dien thoai", "email",
            "mang xa hoi", "kenh theo doi", "kenh truyen thong", "theo doi o dau",
            "fanpage", "facebook", "tiktok", "zalo", "youtube",
        ),
        "SCHOOL_INFO": (
            "khoa", "thong tin truong", "thong tin ve truong", "gioi thieu", "truong thanh lap",
            "lich su", "lich su hinh thanh", "triet ly", "su menh", "tam nhin",
            "ban giam hieu", "hieu truong", "hoi dong truong", "logo",
        ),
        "OUT_OF_SCOPE": _UNSUPPORTED_SCHOOL_EVENT_MARKERS,
    }

    def first_position(intent: str) -> tuple[int, int]:
        positions = [
            position
            for marker in order_markers.get(intent, ())
            if (position := normalized.find(marker)) >= 0
        ]
        return (min(positions) if positions else len(normalized), intents.index(intent))

    return tuple(sorted(intents, key=first_position))


def _is_global_catalog_request(normalized: str) -> bool:
    """Xem một yêu cầu danh mục có yêu cầu rõ ràng toàn bộ danh mục hay không."""

    return bool(
        re.search(r"\b(?:tat ca|toan bo)\b", normalized)
        or "toan truong" in normalized
    )


_DECOMPOSED_QUERY_LABELS = {
    "HOI_HOC_PHI": "học phí",
    "HOI_HOC_BONG": "học bổng",
    "DANH_SACH_CHUONG_TRINH": "chương trình đào tạo",
    "DANH_SACH_NGANH": "ngành đào tạo",
    "HOI_NGUONG_DAU_VAO": "ngưỡng đầu vào điểm sàn",
    "HOI_DIEM_TRUNG_TUYEN": "điểm trúng tuyển điểm chuẩn",
    "HOI_XET_TUYEN_BO_SUNG": "xét tuyển bổ sung",
    "HOI_PHUONG_THUC_XET_TUYEN": "phương thức xét tuyển",
    "HOI_CACH_TINH_DIEM": "cách tính điểm xét tuyển",
    "HOI_HO_SO": "hồ sơ",
    "HOI_LICH_TUYEN_SINH": "lịch tuyển sinh",
    "HOI_NHAP_HOC": "nhập học",
    "HOI_DANG_KY_XET_TUYEN": "đăng ký xét tuyển",
    "HOI_CO_SO_LIEN_HE": "cơ sở và liên hệ",
    "OUT_OF_SCOPE": "sự kiện và hoạt động trường",
    "SCHOOL_INFO": "thông tin trường",
}


def _entity_filters_from_entities(entities: Mapping[str, object]) -> dict[str, object]:
    """Giữ entity filter nhỏ, có cấu trúc để trace/retriever dùng sau này."""

    filters: dict[str, object] = {}
    for key in ("major_name", "major_code", "program_name", "parent_major", "admission_method"):
        value = entities.get(key)
        if value:
            filters[key] = str(value)
    for key in ("candidate_majors", "candidate_programs", "candidate_methods"):
        value = entities.get(key)
        if isinstance(value, Sequence) and not isinstance(value, str):
            values = [str(item) for item in value if str(item).strip()]
            if values:
                filters[key] = values
    if entities.get("admission_combination_detail"):
        filters["admission_combination_detail"] = True
    return filters


def _decomposed_subquery(
    entities: Mapping[str, object],
    intent: str,
    *,
    target_year: int,
) -> str:
    """Tạo truy vấn hẹp cho từng issue, không mang theo topic của issue khác."""

    anchors: list[str] = []
    for key in ("major_name", "major_code", "program_name", "parent_major"):
        value = str(entities.get(key) or "").strip()
        if value and value not in anchors:
            anchors.append(value)
    if not anchors:
        for key in ("candidate_majors", "candidate_programs"):
            values = entities.get(key)
            if not isinstance(values, Sequence) or isinstance(values, str):
                continue
            for value in values:
                text = str(value).strip()
                if text and text not in anchors:
                    anchors.append(text)
    label = _DECOMPOSED_QUERY_LABELS.get(intent, intent)
    if intent == "HOI_HOC_BONG" and entities.get("scholarship_request_type") == "conditions":
        label = "điều kiện các học bổng"
    if intent == "SCHOOL_INFO" and entities.get("faculty_request"):
        label = "các khoa đào tạo"
    return " ".join((*anchors[:8], label, str(entities.get("year") or target_year)))


def _extract_method_mentions(normalized: str) -> list[str]:
    """Return admission methods in the order in which the user mentioned them."""

    mentions: list[tuple[int, str]] = []
    for method, pattern in _METHOD_PATTERNS:
        mentions.extend((match.start(), method) for match in pattern.finditer(normalized))
    ordered: list[str] = []
    for _, method in sorted(mentions):
        if method not in ordered:
            ordered.append(method)
    return ordered


def _extract_entities(normalized: str, state: ConversationState) -> dict[str, object]:
    year = extract_requested_year(normalized, default_year=state.current_year)
    code_match = _CODE_RE.search(normalized)
    major_code = code_match.group(1) if code_match else None

    program_alias_matches = [
        (alias, canonical)
        for alias, canonical in _PROGRAM_ALIASES
        if re.search(rf"\b{re.escape(alias)}\b", normalized)
    ]
    major_alias_matches: list[tuple[int, int, str, str]] = []
    for alias, canonical in _MAJOR_ALIASES:
        major_alias_matches.extend(
            (match.start(), match.end(), alias, canonical)
            for match in re.finditer(rf"\b{re.escape(alias)}\b", normalized)
        )
    # Prefer a longer alias over a shorter alias nested inside it ("Luật" in
    # "Luật Kinh tế"). Separately written names have non-overlapping spans and
    # remain distinct candidate entities.
    specific_major_matches = [
        (start, end, canonical)
        for start, end, alias, canonical in major_alias_matches
        if not any(
            other_start <= start
            and end <= other_end
            and (other_end - other_start) > (end - start)
            for other_start, other_end, _other_alias, _other_canonical in major_alias_matches
        )
    ]
    major_names = _safe_str_tuple(
        # Keep the historical alias declaration order for candidate lists;
        # only discard nested short aliases such as "Luật" in "Luật Kinh tế".
        [canonical for _start, _end, canonical in specific_major_matches]
    )
    # A verified program may share its display name with its parent major. In
    # ordinary major/catalog questions the major interpretation wins; only an
    # explicit relation question keeps the same-name row as a program entity.
    explicit_program_relation = bool(re.search(r"\bthuoc\s+nganh\b", normalized))
    generic_program_aliases = {"ngon ngu", "du lich", "nhan su"}
    if not explicit_program_relation:
        program_alias_matches = [
            (alias, canonical)
            for alias, canonical in program_alias_matches
            if alias not in generic_program_aliases
        ]
    if not explicit_program_relation:
        major_names_normalized = {normalize_question(name) for name in major_names}
        program_alias_matches = [
            (alias, canonical)
            for alias, canonical in program_alias_matches
            if normalize_question(canonical) not in major_names_normalized
        ]
    program_names = _safe_str_tuple([canonical for _, canonical in program_alias_matches])
    program_name = program_names[0] if program_names else None
    major_name = major_names[0] if major_names else None
    # A major next to a program can be an alternative choice, not the
    # program's parent. Resolve that relationship from evidence later.
    parent_major = None
    method_mentions = _extract_method_mentions(normalized)
    admission_method = method_mentions[0] if method_mentions else None
    if admission_method is None and not state.last_listed_methods:
        ordinal_method_map = {
            1: "thpt",
            2: "hoc_ba",
            3: "dgnl",
            4: "h_sca",
            5: "trung_cap",
        }
        match_pt = re.search(r"phuong thuc\s*(?:thu\s*)?([1-5])\b", normalized)
        if match_pt:
            num = int(match_pt.group(1))
            admission_method = ordinal_method_map.get(num)
            if admission_method and admission_method not in method_mentions:
                method_mentions.append(admission_method)
        else:
            match_pt_word = re.search(r"phuong thuc\s+thu\s+(nhat|hai|ba|tu|bon|nam)\b", normalized)
            if match_pt_word:
                word_map = {"nhat": "thpt", "hai": "hoc_ba", "ba": "dgnl", "tu": "h_sca", "bon": "h_sca", "nam": "trung_cap"}
                admission_method = word_map.get(match_pt_word.group(1))
                if admission_method and admission_method not in method_mentions:
                    method_mentions.append(admission_method)

    score_type = None
    if _has_supplementary_marker(normalized):
        score_type = SUPPLEMENTARY_THRESHOLD
    elif any(term in normalized for term in ("diem trung tuyen", "diem chuan")) or re.search(r"\bdiem dau(?!\s+vao)\b|\btrung tuyen.{0,30}bao nhieu diem\b", normalized) or (
        # "lấy điểm ... trong đợt 1" names the round-1 admission result.
        re.search(r"\bdot\s*(?:1|mot)\b", normalized)
        and "diem" in normalized
        and not any(term in normalized for term in ("diem san", "nguong", "nhan ho so"))
    ):
        score_type = ADMISSION_SCORE
    elif any(term in normalized for term in ("diem san", "nguong dau vao", "diem dau vao", "diem nhan ho so", "nguong nhan ho so", "nguong dam bao chat luong", "duoc dang ky")) or _has_minimum_score_phrase(normalized) or (
        admission_method is not None and _is_score_amount_request(normalized)
    ) or _is_subject_minimum_request(normalized):
        score_type = APPLICATION_THRESHOLD
    explicit_threshold_terms = (
        "diem san",
        "nguong dau vao",
        "diem dau vao",
        "diem nhan ho so",
        "nguong nhan ho so",
        "nguong dam bao chat luong",
    )
    if (
        score_type == APPLICATION_THRESHOLD
        and not any(term in normalized for term in explicit_threshold_terms)
        and _is_major_specific_score_lookup(
        normalized,
        major_name=major_name,
        admission_method=admission_method,
        )
    ):
        # A major/method-specific published score row is more precise than a
        # generic application-floor record associated with the same major.
        # Keep explicit ``điểm sàn``/minimum wording on the threshold route.
        score_type = ADMISSION_SCORE

    score_facts, score_value = _extract_scores(normalized)
    # A follow-up may provide only the number after the method was stated on
    # the previous turn. Re-key the bounded ``unspecified`` slot instead of
    # losing the method semantics.
    if not admission_method and state.current_method and set(score_facts) == {"unspecified"}:
        admission_method = state.current_method
    if admission_method and set(score_facts) == {"unspecified"}:
        score_facts = {admission_method: score_facts["unspecified"]}
        score_value = dict(score_facts)
    score_context_followup = _is_score_context_followup(
        normalized,
        major_name=major_name,
        program_name=program_name,
        state=state,
    )
    if not admission_method and score_context_followup:
        admission_method = state.current_method
    if not score_facts and score_context_followup:
        score_facts = dict(state.student_scores)
        score_value = dict(score_facts) if score_facts else None
    score_query_type = None
    if (
        score_type is None
        and score_facts
        and admission_method
        and (
            score_context_followup
            or any(
                marker in normalized
                for marker in ("nop ho so", "du dieu kien", "nguong", "diem san", "diem dau vao")
            )
        )
    ):
        # A personal score followed by an application question is a threshold
        # comparison, not a document checklist. Keep the method explicit so
        # the deterministic score engine can compare the two values.
        score_type = APPLICATION_THRESHOLD
    major_eligibility_context = _is_major_eligibility_context(normalized, major_name)
    if major_eligibility_context and score_type is None:
        score_type = APPLICATION_THRESHOLD
    if (
        _is_personal_score_comparison_request(normalized, score_facts) or score_context_followup
    ) and not major_eligibility_context:
        score_type = APPLICATION_THRESHOLD
        score_query_type = PERSONAL_SCORE_COMPARISON
    elif score_type is None and score_facts and admission_method and not major_eligibility_context:
        # A standalone score statement is still an in-scope score context;
        # use it for comparison when a verified threshold is available.
        score_type = APPLICATION_THRESHOLD
        score_query_type = PERSONAL_SCORE_COMPARISON
    elif score_type is None and score_facts and state.candidate_majors and not major_eligibility_context:
        # Preserve an ambiguous candidate set and ask for the missing method
        # instead of routing a score-only follow-up out of scope.
        score_type = APPLICATION_THRESHOLD
        score_query_type = PERSONAL_SCORE_COMPARISON
    elif score_type is None and score_facts and not major_eligibility_context:
        # A first-turn score statement is useful bounded context even without
        # a major or method; ask for the missing method instead of discarding
        # the score as unrelated input.
        score_type = APPLICATION_THRESHOLD
        score_query_type = PERSONAL_SCORE_COMPARISON
    elif score_type == ADMISSION_SCORE:
        score_query_type = ADMISSION_SCORE_LOOKUP
    elif score_type == APPLICATION_THRESHOLD:
        score_query_type = APPLICATION_THRESHOLD_LOOKUP
    elif score_type == SUPPLEMENTARY_THRESHOLD:
        score_query_type = SUPPLEMENTARY_THRESHOLD_LOOKUP
    combination_match = _ADMISSION_COMBINATION_RE.search(normalized)
    combination_code = combination_match.group(1).upper() if combination_match else None
    if (
        combination_code is None
        and admission_method == "thpt"
        and re.search(r"\btoan\b", normalized)
        and re.search(r"\b(?:ngu\s+)?van\b", normalized)
        and re.search(r"\b(?:tieng\s+)?anh\b", normalized)
    ):
        combination_code = "D01"
    catalog_operation = _catalog_operation(normalized)
    
    # ``bao nhiêu`` is also used for amounts, scores and prices. Only choose a
    # count/list mode when the question asks for a countable entity, not a
    # numeric value such as tuition per credit or a maximum scholarship rate.
    website_count_request = _is_website_count_request(normalized)
    count_requested = not _is_score_amount_request(normalized) and bool(
        re.search(
            r"\b(?:bao\s+nhieu|bao\s+nhiu|nhieu|nhiu|may|so\s+luong)\s+(?:nganh|phuong\s+thuc|chuong\s+trinh|hoc\s+bong|loai|moc|mon|giay\s+to)\b",
            normalized,
        )
        or re.search(
            r"\b(?:nganh|phuong\s+thuc|chuong\s+trinh|loai|moc|mon|giay\s+to)\b.{0,32}\b(?:bao\s+nhieu|bao\s+nhiu|nhieu|nhiu|may|so\s+luong)\b",
            normalized,
        )
        or re.search(
            r"\bco\s+(?:bao\s+)?(?:nhieu|nhiu|may)\s+nganh\b",
            normalized,
        )
        or website_count_request
    )
    list_requested = any(marker in normalized for marker in (
        "danh sach", "liet ke", "liet ra", "ke ten", "neu ten", "ke ra", "co nhung", "nhung loai",
        "nhung gi", "gom nhung", "gom gi", "toan bo", "tat ca",
        "cac nganh", "nganh nao", "nganh gi", "nhung nganh",
    ))
    method_list_requested = "phuong thuc" in normalized and (
        any(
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
        # "xét tuyển theo phương thức nào?" (the landing suggestion) asks for the list,
        # unlike advice such as "em nên chọn phương thức nào?".
        # Only the short plain form ("[Năm 2026] DHV/trường xét tuyển theo phương thức nào?",
        # the landing suggestion) is the list request; longer wordings may be advice
        # ("... là tốt nhất", "em nên ...") and keep their old routing.
        or bool(re.fullmatch(
            r"(?:nam 20\d\d )?(?:dhv|truong|truong dai hoc hung vuong)?\s*"
            r"(?:nam 20\d\d )?xet tuyen (?:theo|bang|qua) (?:nhung )?phuong thuc nao(?: nam 20\d\d)?[?.!]*",
            normalized,
        ))
    )
    scholarship_catalog_requested = bool(
        re.search(r"\bhoc bong\s+(?:gi|nao)\b", normalized)
        or re.search(r"\b(?:cac|nhung)\s+hoc bong\b", normalized)
    )
    supplementary_list_requested = _has_supplementary_marker(normalized) and bool(
        re.search(
            r"\b(?:nhung|cac|liet ke|liet ra|danh sach)\b.{0,36}\bnganh\b|\bnganh\b.{0,36}\bnao\b",
            normalized,
        )
    )
    list_requested = (
        list_requested
        or method_list_requested
        or supplementary_list_requested
        or scholarship_catalog_requested
    )
    query_mode = "SINGLE_FACT"
    if count_requested and list_requested:
        query_mode = "LIST_AND_COUNT"
    elif count_requested:
        query_mode = "COUNT"
    elif list_requested:
        query_mode = "LIST"
    website_request = _is_website_request(normalized)
    website_kind = None
    if website_request:
        if "tuyen sinh" in normalized or "cong tuyen sinh" in normalized:
            website_kind = "admissions_portal"
        elif "truong" in normalized:
            website_kind = "school_website"
        else:
            website_kind = "official_website"
    score_source = (
        "ĐHQG-HCM"
        if any(
            marker in normalized
            for marker in ("dhqg-hcm", "dhqg hcm", "dai hoc quoc gia tp hcm", "dai hoc quoc gia hcm")
        )
        else None
    )
    supplementary_request = _supplementary_request(normalized)
    if supplementary_request:
        # A quota/deadline/fee question names the round, not a score to look up.
        score_type = score_query_type = None
    if supplementary_request == "supplementary_program_count":
        # Counts the round's programs, not the whole catalogue.
        catalog_operation = None
    issue_intents = _multi_issue_intents(
        normalized,
        {
            "catalog_operation": catalog_operation,
            "score_type": score_type,
            "student_scores": score_facts,
            "admission_method": admission_method,
        },
    )
    entity_type = "program" if program_name else ("major" if major_name or major_code else None)
    return {
        "year": year,
        "major_name": major_name,
        "candidate_majors": list(major_names),
        "major_code": major_code,
        "program_name": program_name,
        "candidate_programs": list(program_names),
        "parent_major": parent_major,
        "entity_type": entity_type,
        "admission_method": admission_method,
        "candidate_methods": list(method_mentions),
        "score_type": score_type,
        "score_query_type": score_query_type,
        "score_value": score_value,
        "student_scores": score_facts,
        "interest": _extract_interest(normalized),
        "catalog_operation": catalog_operation,
        "major_group": _extract_major_group(normalized),
        "issue_intents": list(issue_intents),
        "website_request": website_request,
        "website_count_request": website_count_request,
        "website_kind": website_kind,
        "target_institution": "DHV",
        "score_source": score_source,
        "admission_combination": combination_code,
        "admission_combination_detail": _is_admission_combination_structure_question(normalized),
        "requested_information": [],
        "request_type": enrollment_request(_without_threshold_intake(normalized)) or supplementary_request,
        "query_mode": query_mode,
        "faculty_request": any(
            marker in normalized
            for marker in (
                "bao nhieu khoa",
                "may khoa",
                "co may khoa",
                "cac khoa",
                "khoa vien",
                "nhung khoa nao",
                "co nhung khoa",
                "khoa dao tao",
                "danh sach khoa",
            )
        ),
    }


def _ordinal_index(normalized: str) -> int | None:
    """Read Vietnamese ordinal references such as ``cái thứ hai``."""

    match = re.search(
        r"\b(?:cai|nganh|chuong trinh|phuong thuc)\s+(?:thu\s+)?(?P<value>\d+)\b",
        normalized,
    )
    if match:
        return int(match.group("value"))
    match = re.search(
        r"\b(?:cai|nganh|chuong trinh|phuong thuc)\s+thu\s+(?P<word>[a-z]+)\b",
        normalized,
    )
    if match and match.group("word") in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[match.group("word")]
    return None


def _reference_kind(normalized: str, state: ConversationState) -> str | None:
    if "phuong thuc" in normalized:
        return "method"
    if "chuong trinh" in normalized or "chuyen nganh" in normalized:
        return "program"
    if "nganh" in normalized:
        return "major"
    if "truong" in normalized or "dai hoc" in normalized:
        return "school"
    if "cai" in normalized:
        if state.previous_intent == "DANH_SACH_CHUONG_TRINH" or state.last_listed_programs:
            return "program"
        if state.previous_intent == "HOI_PHUONG_THUC_XET_TUYEN" or state.last_listed_methods:
            return "method"
        return "major"
    return None


def _mark_ambiguous_reference(entities: dict[str, object], reason: str) -> None:
    entities["coreference_ambiguous"] = True
    entities["coreference_reason"] = reason
    entities["entity_type"] = "ambiguous_reference"


def _resolve_coreferences(
    entities: dict[str, object],
    normalized: str,
    state: ConversationState,
) -> None:
    """Resolve bounded references without mixing major/program/method types."""

    ordinal = _ordinal_index(normalized)
    is_list_reference = any(marker in normalized for marker in _REFERENCE_LIST_MARKERS)
    is_single_reference = bool(
        re.search(
            r"\b(?:nganh|chuong trinh|phuong thuc|truong|cai)\s+(?:do|nay|kia)\b",
            normalized,
        )
    )
    if "truong do" in normalized or "truong nay" in normalized:
        entities["school_reference"] = True

    # Explicit current-turn entities always win over a previous-turn reference.
    explicit_entity = bool(
        entities.get("major_name")
        or entities.get("program_name")
        or entities.get("major_code")
        or entities.get("candidate_majors")
        or entities.get("candidate_programs")
        or entities.get("candidate_methods")
        or (entities.get("admission_method") and ordinal is None)
    )

    if is_list_reference and not explicit_entity:
        kind = _reference_kind(normalized, state)
        if kind == "major":
            values = state.last_listed_majors or state.candidate_majors
            if values:
                entities["candidate_majors"] = list(values)
                entities["entity_type"] = "major_list"
                if entities.get("score_type") == APPLICATION_THRESHOLD and any(
                    marker in normalized
                    for marker in ("diem san", "nguong dau vao", "diem nhan ho so", "diem dau vao")
                ):
                    # The verified DHV score-floor table is indexed with the
                    # published major score rows; use that complete table for
                    # a multi-major follow-up instead of partial per-major
                    # general-rule records.
                    entities["score_type"] = ADMISSION_SCORE
                    entities["score_query_type"] = ADMISSION_SCORE_LOOKUP
            elif any(marker in normalized for marker in ("tat ca cac nganh", "toan bo cac nganh")):
                # A first-turn request for every major is still a valid list
                # query. Keep the list scope explicit so retrieval can expand
                # the complete verified score table instead of returning a
                # single school-wide minimum as though it answered the list.
                entities["entity_type"] = "major_list"
                if entities.get("score_type") == APPLICATION_THRESHOLD and any(
                    marker in normalized
                    for marker in ("diem san", "nguong dau vao", "diem nhan ho so", "diem dau vao")
                ):
                    entities["score_type"] = ADMISSION_SCORE
                    entities["score_query_type"] = ADMISSION_SCORE_LOOKUP
            else:
                _mark_ambiguous_reference(entities, "major_list_unavailable")
        elif kind == "program":
            values = state.last_listed_programs or state.candidate_programs
            if values:
                entities["candidate_programs"] = list(values)
                entities["entity_type"] = "program_list"
            else:
                _mark_ambiguous_reference(entities, "program_list_unavailable")
        elif kind == "method":
            values = state.last_listed_methods or state.candidate_methods
            if values:
                entities["candidate_methods"] = list(values)
                entities["entity_type"] = "method_list"
            else:
                _mark_ambiguous_reference(entities, "method_list_unavailable")

    if ordinal is not None and not explicit_entity:
        kind = _reference_kind(normalized, state)
        if kind == "major":
            values = state.last_listed_majors or state.candidate_majors
        elif kind == "program":
            values = state.last_listed_programs or state.candidate_programs
        elif kind == "method":
            values = state.last_listed_methods or state.candidate_methods or ("thpt", "hoc_ba", "dgnl", "h_sca", "trung_cap")
        else:
            values = ()
        if not values or ordinal < 1 or ordinal > len(values):
            _mark_ambiguous_reference(entities, "ordinal_without_resolvable_list")
        else:
            selected = values[ordinal - 1]
            if kind == "major":
                entities["major_name"] = selected
                entities["entity_type"] = "major"
            elif kind == "program":
                entities["program_name"] = selected
                entities["entity_type"] = "program"
                parents = state.last_listed_program_parents
                if ordinal <= len(parents) and parents[ordinal - 1]:
                    entities["parent_major"] = parents[ordinal - 1]
            elif kind == "method":
                entities["admission_method"] = selected
                entities["candidate_methods"] = list(values)
                entities["entity_type"] = "method"

    if is_single_reference and not is_list_reference and not explicit_entity and ordinal is None:
        kind = _reference_kind(normalized, state)
        if kind == "major":
            values = state.candidate_majors or ((state.current_major,) if state.current_major else ())
            if len(values) == 1:
                entities["major_name"] = values[0]
                entities["entity_type"] = "major"
            elif not values and "nganh" in normalized and any(
                marker in normalized
                for marker in ("danh sach", "liet ke", "liet ra", "nhung nganh", "cac nganh")
            ):
                # In a first-turn catalogue request, phrases such as
                # ``liệt kê những ngành đó`` use ``đó`` as a discourse
                # filler, not as a request to resolve a missing entity.
                entities["entity_type"] = "major_list"
            else:
                _mark_ambiguous_reference(entities, "major_reference_unresolved")
        elif kind == "program":
            values = state.candidate_programs or ((state.current_program,) if state.current_program else ())
            if len(values) == 1:
                entities["program_name"] = values[0]
                entities["entity_type"] = "program"
            else:
                _mark_ambiguous_reference(entities, "program_reference_unresolved")
        elif kind == "method":
            values = state.candidate_methods or ((state.current_method,) if state.current_method else ())
            if len(values) == 1:
                entities["admission_method"] = values[0]
                entities["entity_type"] = "method"
            else:
                _mark_ambiguous_reference(entities, "method_reference_unresolved")
        elif kind == "major":
            _mark_ambiguous_reference(entities, "entity_reference_unresolved")

    if "cai kia" in normalized or "con cai kia" in normalized:
        pools: tuple[str, ...] = ()
        kind = _reference_kind(normalized, state)
        if kind == "program":
            pools = state.last_listed_programs or state.candidate_programs
        elif kind == "major":
            pools = state.last_listed_majors or state.candidate_majors
        if len(pools) >= 2:
            current_value = state.current_program if kind == "program" else state.current_major
            alternatives = [value for value in pools if value != current_value]
            if len(alternatives) == 1:
                if kind == "program":
                    entities["program_name"] = alternatives[0]
                    entities["entity_type"] = "program"
                else:
                    entities["major_name"] = alternatives[0]
                    entities["entity_type"] = "major"
            elif len(alternatives) != len(pools):
                _mark_ambiguous_reference(entities, "alternative_reference_ambiguous")
        else:
            _mark_ambiguous_reference(entities, "alternative_reference_unresolved")

    if (
        entities.get("admission_method")
        and not entities.get("score_type")
        and _is_score_amount_request(normalized)
    ):
        entities["score_type"] = APPLICATION_THRESHOLD
        entities["score_query_type"] = APPLICATION_THRESHOLD_LOOKUP


def should_inherit_context(
    current_question: str,
    current_intent: str,
    previous_intent: str | None,
    state: ConversationState | Mapping[str, object] | None,
) -> bool:
    """Decide whether the current turn is a semantic follow-up.

    This intentionally keeps generic school-level questions independent from a
    stale major/program slot while allowing explicit follow-up language such as
    ``còn học phí?`` to reuse the prior entity.
    """

    active_state = ConversationState.from_value(state)
    normalized = normalize_question(current_question)
    if current_intent in {*ROUTER_ONLY_INTENTS, "OUT_OF_SCOPE", "SCHOOL_INFO"}:
        return False
    if previous_intent in {*ROUTER_ONLY_INTENTS, "OUT_OF_SCOPE"}:
        return False
    if any(marker in normalized for marker in ("nganh khac", "chuong trinh khac", "phuong thuc khac")):
        return False
    has_reference = bool(
        any(marker in normalized for marker in _REFERENCE_LIST_MARKERS)
        or re.search(r"\b(?:nganh|chuong trinh|phuong thuc|cai)\s+(?:do|nay|kia|thu)\b", normalized)
    )
    followup = any(marker in normalized for marker in ("con ", "thi sao", "vay", "bao nhieu", "diem"))
    if current_intent == "HOI_HOC_PHI":
        if not has_reference and any(
            marker in normalized
            for marker in ("cua truong", "truong", "dhv", "hien nay", "toan truong", "tong")
        ):
            return False
        if has_reference or followup:
            return bool(active_state.current_major or active_state.current_program)
        # ``Học phí DHV hiện nay?`` and ``Học phí của trường?`` are generic.
        return False
    if current_intent in CONTEXT_INHERIT_EXCLUDED:
        return has_reference or followup
    context_available = bool(
        active_state.current_major
        or active_state.current_program
        or active_state.current_method
        or active_state.candidate_majors
        or active_state.candidate_programs
        or active_state.candidate_methods
    )
    return context_available and bool(has_reference or followup)


_ADMISSIONS_CONTEXT_FOLLOWUP_MARKERS = (
    "con ",
    "thi sao",
    "vay",
    "bao nhieu",
    "khi nao",
    "can nop",
    "can lam gi",
    "nhu the nao",
)


def _is_admissions_context_followup(
    normalized: str,
    *,
    current_intent: str,
    previous_intent: str | None,
) -> bool:
    """Recognize a bounded follow-up even when no major slot exists.

    Enrollment turns commonly establish only a topic (``HOI_NHAP_HOC`` or
    ``HOI_HO_SO``), not a major/program.  Scope must still carry that topic to
    short follow-ups such as ``còn phí thì sao?`` and ``cần nộp khi nào?``.
    This helper is deliberately limited to known admissions intents and
    continuation markers, so greetings and unrelated questions cannot reopen
    retrieval from stale state.
    """

    return bool(
        current_intent in INTENTS
        and previous_intent in INTENTS
        and any(marker in normalized for marker in _ADMISSIONS_CONTEXT_FOLLOWUP_MARKERS)
    )


_HARD_OUT_OF_SCOPE_MARKERS = (
    "thoi tiet",
    "gia vang",
    "xin viec",
    "viec lam",
    "nau pho",
    "cong thuc nau",
    "cau chuyen",
)


def _is_website_request(normalized: str) -> bool:
    padded = f" {normalized.strip()} "
    return bool(
        re.search(r"\b(?:website|web|trang\s+web)\b", normalized)
        or re.search(r"\bcong\s+tuyen\s+sinh\b", normalized)
        or any(marker in padded for marker in _WEBSITE_REQUEST_MARKERS)
    )


def _is_specific_school_unit_website_request(normalized: str) -> bool:
    """Distinguish a requested unit website from a general school overview."""

    unit_markers = (
        "vien dao tao sau dai hoc",
        "vien lien ket giao duc va dao tao tu xa",
        "khoa ngon ngu",
        "khoa du lich",
        "khoa quan tri kinh doanh",
        "khoa luat",
        "khoa ky thuat cong nghe",
        "khoa khoa hoc suc khoe",
    )
    explicit_overview_markers = (
        "thong tin truong",
        "thong tin ve truong",
        "thong tin ve dhv",
        "gioi thieu ve truong",
        "gioi thieu truong",
        "gioi thieu ve dhv",
        "tong quan ve truong",
    )
    return (
        _is_website_request(normalized)
        and any(marker in normalized for marker in unit_markers)
        and not any(marker in normalized for marker in explicit_overview_markers)
    )


def _is_website_count_request(normalized: str) -> bool:
    """Recognize count questions about verified website/portal entries."""

    count = r"(?:bao nhieu|may|so luong)"
    subject = r"(?:website|web|trang\s+web|cong\s+thong\s+tin)"
    return bool(
        re.search(rf"\b{count}\b.{{0,24}}\b{subject}\b", normalized)
        or re.search(rf"\b{subject}\b.{{0,32}}\b{count}\b", normalized)
    )


def _has_admissions_entity(entities: Mapping[str, object] | None) -> bool:
    if not entities:
        return False
    return any(
        entities.get(key)
        for key in (
            "major_name",
            "major_code",
            "program_name",
            "candidate_majors",
            "candidate_programs",
        )
    )


def _is_hard_out_of_scope(
    normalized: str,
    entities: Mapping[str, object] | None = None,
) -> bool:
    """Kiểm tra các tín hiệu ngoài phạm vi có quyền ưu tiên tuyệt đối."""

    # A personal dilemma becomes admissions counselling when it names one or
    # more DHV majors/programmes. This is the dynamic behaviour users expect:
    # the model may compare the verified options, while generic life advice
    # remains outside the bot's knowledge boundary.
    personal_without_admissions_context = is_personal_life_advice(normalized) and not _has_admissions_entity(entities)
    return (
        personal_without_admissions_context
        or _is_event_date_question(normalized)
        or (
            _is_broader_school_contract_question(normalized)
            and not _is_verified_school_info_request(normalized, entities)
        )
        or any(
            marker in normalized for marker in _HARD_OUT_OF_SCOPE_MARKERS
        )
    )


_CAREER_OR_EVENT_TERMS = (
    "viec lam", "thuc tap", "nghe nghiep", "workshop", "hoi thao", "cuoc thi",
    "phong lab", "phong thi nghiem", "hoc bong", "hoc phi",
)


_SCHOLARSHIP_CRITERIA_WORDS = (
    "diem", "toan", "dgnl", "danh gia nang luc", "hoc ba", "to hop", "dieu kien", "toi thieu",
    "quy dinh", "can bao nhieu", "dat bao nhieu",
)


_SCORE_DISTRIBUTION_MARKERS = (
    "giong nhau", "khac nhau", "tat ca cac nganh", "cac muc", "nhung muc", "muc nao",
    "chia thanh", "dao dong", "pham vi",
)


def _is_score_distribution_question(normalized: str, entities: Mapping[str, object]) -> bool:
    """How admission scores vary across majors (no single major named)."""
    if entities.get("major_name") or entities.get("candidate_majors") or entities.get("student_scores"):
        return False
    if "diem" not in normalized or "hoc bong" in normalized or _has_supplementary_marker(normalized):
        return False
    if any(word in normalized for word in ("diem san", "nguong", "nhan ho so")):
        return False
    return any(marker in normalized for marker in _SCORE_DISTRIBUTION_MARKERS)


def _is_scholarship_score_question(normalized: str) -> bool:
    explicit_scholarship = "hoc bong" in normalized
    implicit_support_question = (
        not explicit_scholarship
        and "diem" in normalized
        and any(
            marker in normalized
            for marker in (
                "ho tro hoc phi",
                "duoc ho tro",
                "mien giam hoc phi",
                "duoc giam hoc phi",
            )
        )
        and not any(
            marker in normalized
            for marker in (
                "diem san",
                "nguong dau vao",
                "diem dau vao",
                "diem nhan ho so",
                "diem chuan",
                "diem trung tuyen",
            )
        )
    )
    return (
        (explicit_scholarship or implicit_support_question)
        and any(word in normalized for word in _SCHOLARSHIP_CRITERIA_WORDS)
        and not _has_supplementary_marker(normalized)
        and not any(other in normalized for other in ("diem chuan", "diem trung tuyen", "ho so", "nhap hoc"))
    )


def _classify_intent_rules(normalized: str, entities: dict[str, object], state: ConversationState) -> str:
    # System turns are a deterministic trust-boundary branch. They must be
    # resolved before both the trained classifier and the admissions scope
    # keywords can reinterpret them as a retrieval question.
    if _is_system_identity_request(normalized):
        return "SYSTEM_IDENTITY"
    if _is_system_scope_request(normalized):
        return "SYSTEM_SCOPE"
    if _is_thanks(normalized):
        return "THANKS"
    if _is_greeting(normalized):
        return "GREETING"
    if (
        "chinh sach cam ket" in normalized
        and not any(
            marker in normalized
            for marker in (
                "khong tang hoc phi",
                "tang hoc phi",
                "hoc phi",
                "hoc bong",
                "hoan hoc phi",
            )
        )
    ):
        # This can refer to either tuition stability or a scholarship promise.
        # Keep it in DHV scope and ask which policy the user means.
        entities["requested_information"] = ["commitment_policy"]
        return "HOI_HOC_PHI"
    if _is_admission_subject_count_question(normalized):
        # The presence of "điểm thi tốt nghiệp" can set score_type to an
        # application threshold during extraction. The user is asking how the
        # method is calculated, not for a threshold value.
        entities["score_type"] = None
        entities["score_query_type"] = None
        entities["requested_information"] = ["score_calculation"]
        return "HOI_CACH_TINH_DIEM"
    if _is_score_distribution_question(normalized, entities):
        # "Điểm học bạ có giống nhau ở tất cả các ngành không?", "bảng trúng
        # tuyển chia thành những mức nào?" ask how admission scores vary.
        entities["score_type"] = ADMISSION_SCORE
        entities["score_query_type"] = "admission_score_lookup"
        entities["requested_information"] = [ADMISSION_SCORE]
        return "HOI_DIEM_TRUNG_TUYEN"
    if _is_scholarship_score_question(normalized):
        # "Điểm học bạ/ĐGNL/Toán/tổ hợp bao nhiêu để nhận học bổng" asks for
        # the scholarship criteria, not a threshold or a subject combination.
        entities["score_type"] = None
        entities["score_query_type"] = None
        entities["admission_combination_detail"] = False
        if "hoc bong" not in normalized:
            # A score range used to ask about financial support is a policy
            # criterion, not a personal score supplied for admission advice.
            entities["student_scores"] = {}
        entities["requested_information"] = ["scholarship"]
        if "hoc bong" in normalized and any(
            marker in normalized for marker in _SCHOLARSHIP_CRITERIA_WORDS
        ):
            entities["scholarship_request_type"] = "conditions"
        issue_intents = _multi_issue_intents(normalized, entities)
        if len(issue_intents) >= 2 and (
            _has_standalone_tuition_clause(normalized) or "HOI_NGUONG_DAU_VAO" in issue_intents
        ):
            entities["issue_intents"] = list(issue_intents)
            return "MULTI_ISSUE"
        return "HOI_HOC_BONG"
    if entities.get("admission_combination_detail"):
        # A natural-language description of the published subject structure
        # is a method/combinations question, not a personalized score formula.
        return "HOI_PHUONG_THUC_XET_TUYEN"
    # The active verified school-overview collection supports a small,
    # allowlisted set of institutional facts. Route those before the broader
    # school-life contract guard; event-specific and major-career questions
    # are deliberately excluded by the helper.
    if _is_verified_school_info_request(normalized, entities):
        # A verified overview may be one part of a compound question. Keep the
        # other independently requested topic instead of letting this broad
        # school-info signal short-circuit decomposition.
        issue_intents = _multi_issue_intents(normalized, entities)
        if len(issue_intents) >= 2:
            entities["issue_intents"] = list(issue_intents)
            return "MULTI_ISSUE"
        return "SCHOOL_INFO"
    if "unibridge" in normalized:
        # UniBridge is an approved DHV financial-support programme even when
        # the user does not use the phrase "học bổng" or "hỗ trợ tài chính".
        return "HOI_HOC_BONG"
    # Hard rejection patterns are safety signals, not an intent vocabulary.
    # They prevent an unrelated domain from being reopened by a broad word
    # such as ``ngành`` or ``tuyển sinh``.
    if _is_hard_out_of_scope(normalized, entities):
        return "OUT_OF_SCOPE"
    if _is_single_fee_question(normalized):
        # "Các khoản phải đóng khi nhập học" is a fee-table question.
        entities["score_type"] = None
        entities["score_query_type"] = None
        if str(entities.get("request_type") or "").startswith("supplementary_"):
            entities["request_type"] = ""
        return "HOI_HOC_PHI"
    if entities.get("request_type") == "cash_payment":
        return "HOI_NHAP_HOC"
    if "tuu truong" in normalized:
        # Ngày tựu trường nằm trong hướng dẫn nhập học, không phải lịch xét tuyển.
        return "HOI_NHAP_HOC"
    if entities.get("request_type") == "enrollment_benefits":
        # Gifts and rights after completing enrollment are documented in the
        # verified enrollment guide, but are distinct from the document
        # checklist and application procedure.
        return "HOI_NHAP_HOC"
    advisory = any(
        term in normalized
        for term in ("chon nganh", "chua biet chon", "phan van", "nen hoc nganh", "nen chon", "goi y nganh", "nganh hoc phu hop")
    ) or bool(
        re.search(
            r"\b(?:nganh|chuong trinh)\b.{0,48}\bphu hop\b|"
            r"\bphu hop\b.{0,48}\b(?:nganh|chuong trinh)\b",
            normalized,
        )
    )
    if advisory or (entities.get("interest") and entities.get("student_scores")):
        # A score inside a counselling question is context for the advice,
        # not a request to look up a standalone numeric threshold.
        return "TU_VAN_CHON_NGANH"
    if "hoc ba" in normalized and re.search(
        r"\blop\s+(?:nao|may|10|11|12)\b|\b3\s+nam\b|\bhoc\s+ky\s+nao\b", normalized
    ) and not re.search(r"bao nhieu diem|diem toi thieu|diem chuan|diem san", normalized):
        # Hỏi cách tính/điểm của năm lớp nào trong học bạ là quy tắc phương thức, không phải ngưỡng điểm.
        return "HOI_PHUONG_THUC_XET_TUYEN"
    if _is_subject_minimum_request(normalized):
        # A requested minimum score for a subject is a threshold lookup, even
        # when the question also contains ``tổ hợp xét tuyển`` wording.
        return "HOI_NGUONG_DAU_VAO"
    if entities.get("score_query_type") in {
        PERSONAL_SCORE_COMPARISON,
        APPLICATION_THRESHOLD_LOOKUP,
    } and entities.get("student_scores"):
        # Preserve a personal score-comparison route instead of converting it
        # into a generic admission-condition lookup.
        return "HOI_NGUONG_DAU_VAO"
    if (
        entities.get("score_type") == APPLICATION_THRESHOLD
        and entities.get("admission_method")
        and not entities.get("student_scores")
        and _is_score_amount_request(normalized)
    ):
        # A method-specific ``how many points`` question asks for the
        # published threshold, not application instructions. Keep the method
        # entity so the router searches its verified method/conditions page.
        return "HOI_NGUONG_DAU_VAO"
    if (
        _has_minimum_score_phrase(normalized)
        and not entities.get("student_scores")
        and entities.get("score_query_type") != ADMISSION_SCORE_LOOKUP
    ):
        return "HOI_NGUONG_DAU_VAO"
    if _is_admission_eligibility_question(normalized):
        entities["admission_condition_request"] = True
        condition_issue_intents = _multi_issue_intents(normalized, entities)
        if len(condition_issue_intents) >= 2:
            entities["issue_intents"] = list(condition_issue_intents)
            return "MULTI_ISSUE"
        return "HOI_DANG_KY_XET_TUYEN"
    if "tiep nhan tan sinh vien" in normalized and any(
        marker in normalized for marker in ("khi nao", "ngay nao", "tu ngay", "bat dau")
    ):
        return "HOI_LICH_TUYEN_SINH"
    if "trung tuyen" in normalized and any(
        marker in normalized for marker in ("thong bao", "bao ket qua", "nhan ket qua")
    ):
        return "HOI_DANG_KY_XET_TUYEN"
    if "xac nhan" in normalized and "he thong" in normalized and any(
        marker in normalized for marker in ("bo giao duc", "bo gddt", "trung tuyen", "nhap hoc")
    ):
        return "HOI_NHAP_HOC"
    issue_intents = _multi_issue_intents(normalized, entities)
    if issue_intents == ("HOI_NHAP_HOC",):
        return "HOI_NHAP_HOC"
    if len(issue_intents) >= 2:
        entities["issue_intents"] = list(issue_intents)
        return "MULTI_ISSUE"
    if "ho so nhap hoc" in normalized and re.search(
        r"\b(?:da co|co)\b.+\b(?:con thieu|can gi nua|can them|con lai)\b", normalized
    ):
        entities["admission_method"] = None
        entities["candidate_methods"] = []
        return "HOI_HO_SO"
    if entities.get("request_type") == "reception_hours":
        return "HOI_NHAP_HOC"
    if entities.get("request_type") in {"reception_dates", "deadline"} and not _has_supplementary_marker(normalized):
        return "HOI_LICH_TUYEN_SINH"
    if entities.get("request_type") == "submission_mode":
        return "HOI_NHAP_HOC"
    if entities.get("request_type") == "documents":
        return "HOI_HO_SO"
    if entities.get("request_type") == "enrollment_location":
        return "HOI_NHAP_HOC"
    if issue_intents == ("HOI_DANG_KY_XET_TUYEN",):
        return "HOI_DANG_KY_XET_TUYEN"
    if str(entities.get("request_type") or "").startswith("supplementary_"):
        return "HOI_XET_TUYEN_BO_SUNG"
    if _has_supplementary_marker(normalized) and any(
        marker in normalized
        for marker in ("nganh nao", "nhung nganh", "chuong trinh nao", "nhung chuong trinh")
    ):
        # A request for the supplementary-admission catalogue is not a request
        # for the university-wide major catalogue, even though both use
        # list-like wording.
        entities["score_type"] = None
        entities["score_query_type"] = None
        return "HOI_XET_TUYEN_BO_SUNG"
    if issue_intents == ("HOI_HOC_BONG",):
        # A score/tổ hợp phrase can be the eligibility condition for a
        # scholarship, not a separate request about admission methods.
        return "HOI_HOC_BONG"
    if _is_applicant_support_question(normalized):
        return "HOI_DANG_KY_XET_TUYEN"
    if _is_admissions_bonus_request(normalized):
        return "HOI_CACH_TINH_DIEM"
    if "giay chung nhan ket qua thi" in normalized and any(
        marker in normalized for marker in ("mang theo", "can nop", "ho so", "can mang")
    ):
        return "HOI_HO_SO"
    if _is_admission_date_comparison(normalized):
        return "HOI_LICH_TUYEN_SINH"
    if any(marker in normalized for marker in (
        "thoi gian dao tao", "dao tao may nam", "hoc may nam", "hoc bao nhieu nam",
        "may nam tot nghiep", "may nam ra truong", "may nam hoc", "chuong trinh dao tao may nam",
    )):
        return "SCHOOL_INFO"
    if is_tuition_increase_question(normalized) or "tang hoc phi" in normalized:
        return "HOI_HOC_PHI"
    if (
        "dong tien mat" in normalized
        or "dong tien" in normalized and any(marker in normalized for marker in ("o dau", "thoi gian nao"))
    ):
        return "HOI_NHAP_HOC"
    if (
        "kiem tra nang luc tieng anh" in normalized
        and any(marker in normalized for marker in ("dong", "chi phi", "so tien", "tong cac khoan"))
    ) or (
        "hoc ky i" in normalized
        and any(marker in normalized for marker in ("tong cac khoan", "so tien", "chi phi"))
    ):
        return "HOI_HOC_PHI"
    if _is_website_request(normalized) and not any(
        term in normalized for term in ("dang ky", "nguyen vong", "nop")
    ):
        return "HOI_CO_SO_LIEN_HE"
    if _is_social_channel_question(normalized):
        return "HOI_CO_SO_LIEN_HE"
    if (
        "tu van vien" in normalized
        and any(marker in normalized for marker in ("so dien thoai", "dien thoai", "hotline", "tong dai"))
    ):
        # ``nhập học`` identifies the advisor in this question; the requested
        # fact is a contact number, not an enrollment procedure.
        return "HOI_CO_SO_LIEN_HE"
    # Keep enrollment confirmation distinct from applying for admission.
    if (
        ("xac nhan nhap hoc" in normalized and "ho so" not in normalized)
        or "hoan tat xac nhan" in normalized
        or (
            "nhap hoc" in normalized
            and not any(term in normalized for term in ("ho so", "giay to", "thu tuc"))
        )
    ):
        return "HOI_NHAP_HOC"
    if _is_formula_request(normalized):
        entities["requested_information"] = ["score_calculation"]
        return "HOI_CACH_TINH_DIEM"
    if entities.get("score_query_type") == PERSONAL_SCORE_COMPARISON:
        return "HOI_NGUONG_DAU_VAO"
    if (
        not entities.get("score_type")
        and not entities.get("student_scores")
        and _is_admission_method_question(normalized)
    ):
        return "HOI_PHUONG_THUC_XET_TUYEN"
    if (
        "tin chi" in normalized
        and any(marker in normalized for marker in ("bao nhieu", "gia", "phi", "tien"))
    ):
        return "HOI_HOC_PHI"
    if entities.get("admission_combination"):
        return "HOI_PHUONG_THUC_XET_TUYEN"
    if (
        "phuong thuc" in normalized
        or "hinh thuc xet tuyen" in normalized
        or "to hop xet tuyen" in normalized
        or "to hop mon" in normalized
        or "to hop" in normalized
    ):
        return "HOI_PHUONG_THUC_XET_TUYEN"
    if (
        "dang ky xet tuyen" in normalized
        or "cong dang ky" in normalized
        or "cong thong tin xet tuyen" in normalized
        or "nop nguyen vong" in normalized
        or "nguyen vong" in normalized
        or "dang ky" in normalized
    ) and "nhap hoc" not in normalized and "lich " not in normalized and "han xet tuyen" not in normalized:
        return "HOI_DANG_KY_XET_TUYEN"
    if (
        "co so" in normalized
        or "lien he" in normalized
        or "hotline" in normalized
        or "dia chi" in normalized
        or "so dien thoai" in normalized
        or "dien thoai" in normalized
        or "email" in normalized
    ):
        return "HOI_CO_SO_LIEN_HE"
    if _is_school_info_request(normalized):
        return "SCHOOL_INFO"
    if entities.get("catalog_operation"):
        return "DANH_SACH_CHUONG_TRINH"
    list_markers = ("danh sach", "liet ke", "liet ra", "nhung nganh")
    program_list_requested = (
        "chuong trinh" in normalized
        and any(marker in normalized for marker in list_markers)
    ) or any(
        marker in normalized
        for marker in ("cac chuong trinh dao tao", "co nhung chuong trinh", "nhung chuong trinh nao")
    )
    if program_list_requested:
        return "DANH_SACH_CHUONG_TRINH"
    major_list_requested = (
        ("danh sach" in normalized and "nganh" in normalized)
        or ("liet ke" in normalized and "nganh" in normalized)
        or ("con thieu" in normalized and "nganh" in normalized)
        or any(
            marker in normalized
            for marker in (
                "co nhung nganh",
                "nhung nganh nao",
                "nhung nganh gi",
                "cac nganh nao",
                "cac nganh gi",
                "cac nganh dao tao",
                "nganh dao tao nao",
                "dao tao nganh gi",
                "dao tao nhung nganh",
                "dao tao cac nganh",
                "bao nhieu nganh",
                "nhieu nganh",
                "bao nhiu nganh",
                "nhiu nganh",
                "may nganh",
                "so luong nganh",
                "co may nganh",
            )
        )
        or ("danh sach tren" in normalized and any(
            marker in normalized for marker in ("chua du", "thieu", "sai", "10 nganh", "12 nganh")
        ))
        or (
            state.previous_intent in {"DANH_SACH_NGANH", "DANH_SACH_CHUONG_TRINH"}
            and any(marker in normalized for marker in ("chua du", "con thieu", "thieu nganh", "liet ke lai"))
        )
    )
    if major_list_requested:
        return "DANH_SACH_NGANH"
    if entities.get("score_type") == APPLICATION_THRESHOLD:
        return "HOI_NGUONG_DAU_VAO"
    if entities.get("score_type") == ADMISSION_SCORE:
        return "HOI_DIEM_TRUNG_TUYEN"
    if entities.get("score_type") == SUPPLEMENTARY_THRESHOLD:
        return "HOI_XET_TUYEN_BO_SUNG"
    if entities.get("program_name") or "chuong trinh" in normalized:
        return "HOI_CHUONG_TRINH"
    if entities.get("major_code") or any(term in normalized for term in ("ma nganh", "nganh gi", "nganh nao", "nganh hoc")):
        return "HOI_NGANH"
    if (entities.get("major_name") or entities.get("major_code") or entities.get("program_name")) and any(
        term in normalized for term in ("bao nhieu diem", "lay bao nhieu diem", "diem nao")
    ):
        return "HOI_NGUONG_DAU_VAO"
    if "hoc phi" in normalized:
        return "HOI_HOC_PHI"
    if "hoc bong" in normalized:
        return "HOI_HOC_BONG"
    if _has_supplementary_marker(normalized):
        return "HOI_XET_TUYEN_BO_SUNG"
    if "ho so" in normalized or "giay to" in normalized or "thu tuc" in normalized:
        return "HOI_HO_SO"
    if (
        "lich tuyen sinh" in normalized
        or "lich xet tuyen" in normalized
        or "han xet tuyen" in normalized
        or (
            any(marker in normalized for marker in ("tuyen sinh", "xet tuyen"))
            and any(marker in normalized for marker in ("khi nao", "bao gio", "thoi gian", "ngay nao"))
        )
    ):
        return "HOI_LICH_TUYEN_SINH"
    if "nhap hoc" in normalized or "xac nhan nhap hoc" in normalized:
        return "HOI_NHAP_HOC"
    if entities.get("major_name") or entities.get("major_code"):
        # A named major is an in-scope entity even when the first turn is only
        # an interest statement; the bounded state can then support a follow-up.
        return "HOI_NGANH"
    if state.current_major and any(term in normalized for term in ("thi sao", "con", "vay", "bao nhieu diem", "diem")):
        return "HOI_NGUONG_DAU_VAO" if "diem" in normalized else "HOI_CHUONG_TRINH"
    if "trung tuyen" in normalized and any(term in normalized for term in ("lam gi", "can lam", "buoc tiep theo")):
        # Bước sau trúng tuyển là thủ tục nhập học, không phải danh mục giấy tờ.
        return "HOI_NHAP_HOC"
    return "OUT_OF_SCOPE"


def _fallback_rule_intent(normalized: str, entities: dict[str, object]) -> str | None:
    """Tín hiệu tuyển sinh rõ ràng mà model nhỏ hay bỏ sót.

    Chỉ dùng khi cả rule lẫn model đều không quyết định được, để không rơi thẳng
    vào OUT_OF_SCOPE khi câu hỏi nêu phương thức xét tuyển, bước sau trúng tuyển
    hoặc hỏi DHV có (chuyên) ngành nào đó hay không.
    """

    if entities.get("admission_method"):
        return "HOI_PHUONG_THUC_XET_TUYEN"
    if "trung tuyen" in normalized and any(
        term in normalized
        for term in ("lam gi", "can lam", "buoc tiep theo", "thong bao", "xac nhan", "thu tuc")
    ):
        return "HOI_NHAP_HOC"
    if re.search(r"\bco\b.*\b(?:chuyen nganh|nganh)\b.*\bkhong\b", normalized) and not any(
        term in normalized for term in _CAREER_OR_EVENT_TERMS
    ):
        return "HOI_NGANH"
    return None


def _classify_intent(
    normalized: str,
    entities: dict[str, object],
    state: ConversationState,
) -> tuple[str, float | None, str]:
    """Phân loại bằng model đã được huấn luyện, giữ các quy tắc làm phương án dự phòng an toàn.

    Việc trích xuất thực thể vẫn mang tính tất định (deterministic) vì nó là ranh giới an toàn,
    nhưng quyết định về ý định (intent) được dẫn dắt bởi model. Phương án dự phòng chỉ được
    sử dụng khi model không khả dụng hoặc có độ tự tin quá thấp để đảm bảo một luồng xử lý an toàn.
    """

    rule_intent = _classify_intent_rules(normalized, entities, state)
    if rule_intent in ROUTER_ONLY_INTENTS:
        return rule_intent, None, "deterministic_router"
    if rule_intent == "OUT_OF_SCOPE" and "truong khac" in normalized and entities.get("target_school") != TARGET_SCHOOL_DHV:
        return "OUT_OF_SCOPE", None, "explicit_other_school_guard"

    prediction: IntentPrediction | None = predict_intent(normalized)

    # Generic personal advice remains outside the boundary. A dilemma that
    # names DHV majors/programmes is routed to bounded admissions counselling
    # so the response can be grounded in the verified corpus.
    if _is_hard_out_of_scope(normalized, entities):
        return "OUT_OF_SCOPE", (
            prediction.confidence if prediction is not None else None
        ), "trained_model_with_safety_guard" if prediction is not None else "deterministic_safety_guard"

    # Explicit structured signals are safety guardrails around the learned
    # classifier: catalogue operations, score types, programme relations and
    # named admissions topics must not be routed to a neighbouring intent.
    # Questions without such a signal are decided by the trained model.
    if rule_intent != "OUT_OF_SCOPE":
        if prediction is None:
            return rule_intent, None, "deterministic_fallback"
        return rule_intent, (
            prediction.confidence if prediction is not None else None
        ), "trained_model_with_safety_guard"
    fallback_intent = _fallback_rule_intent(normalized, entities)
    if prediction is not None and prediction.intent in INTENTS:
        if prediction.confidence >= 0.30 and prediction.margin >= 0.10 and not (
            prediction.intent == "OUT_OF_SCOPE" and fallback_intent
        ):
            return prediction.intent, prediction.confidence, prediction.source
    if fallback_intent:
        return fallback_intent, (
            prediction.confidence if prediction is not None else None
        ), "deterministic_fallback_rule"
    return "OUT_OF_SCOPE", (
        prediction.confidence if prediction is not None else None
    ), "deterministic_fallback"


def _is_school_switch_followup(normalized: str) -> bool:
    return bool(re.fullmatch(
        r"(?:con|vay|thi)\s+(?:dhv|hung vuong)(?:\s+thi sao)?[?.!]*|(?:dhv|hung vuong)\s+thi sao[?.!]*",
        normalized,
    ))


def _apply_school_scope(
    entities: dict[str, object],
    *,
    state: ConversationState,
    intent: str,
    normalized: str,
) -> None:
    detected = detect_target_school(normalized)
    target = str(detected["target_school"])
    mentions = list(detected.get("school_mentions") or ())
    # Follow-up questions inherit only the bounded school slot, never raw
    # conversation text. Greetings/system turns must not inherit it.
    if state.current_school == TARGET_SCHOOL_AMBIGUOUS:
        # Whole words only ("da" is inside "dai hoc"); a newly named school or a "không phải" is not a confirmation.
        is_confirmation = (
            target not in {TARGET_SCHOOL_OTHER, TARGET_SCHOOL_MIXED}
            and not re.search(r"\b(?:khong|chua|sai)\b", normalized)
            and bool(re.search(
                r"\b(?:dung|phai|chinh xac|vang|da|uh|dung the|tphcm|tp hcm|dhv|ho chi minh)\b",
                normalized,
            ))
        )
        if is_confirmation:
            target = TARGET_SCHOOL_DHV
            mentions = ["Trường Đại học Hùng Vương TP.HCM"]
    elif (
        target == TARGET_SCHOOL_UNSPECIFIED
        and state.current_school
        and intent not in {"GREETING", "THANKS", "SYSTEM_IDENTITY", "SYSTEM_SCOPE"}
        and (
            entities.get("school_reference")
            or intent != "OUT_OF_SCOPE"
            and any(marker in normalized for marker in ("con ", "vay", "thi sao", "bao nhieu", "diem"))
        )
    ):
        target = state.current_school
        mentions = list(state.school_mentions)
    entities["target_school"] = target
    entities["school_mentions"] = mentions
    verified_school_info = (
        (
            intent == "SCHOOL_INFO"
            and _is_verified_school_info_request(normalized, entities)
        )
        or (intent == "HOI_CO_SO_LIEN_HE" and _is_social_channel_question(normalized))
    )
    entities["verified_school_info_scope"] = verified_school_info
    resolved_scope_reason = scope_reason(
        normalized,
        target_school=target,
        has_verified_school_info=verified_school_info,
        has_admissions_entity=any(
            entities.get(key)
            for key in (
                "major_name",
                "major_code",
                "program_name",
                "candidate_majors",
                "candidate_programs",
                "admission_method",
                "student_scores",
            )
        ),
    )
    if (
        target == TARGET_SCHOOL_UNSPECIFIED
        and resolved_scope_reason == SCOPE_REASON_GENERAL_OUT_OF_SCOPE
        and _is_admissions_context_followup(
            normalized,
            current_intent=intent,
            previous_intent=state.previous_intent,
        )
    ):
        # Keep the target UNSPECIFIED (the normal DHV default), while marking
        # the semantic continuation as in-scope.  External/mixed/ambiguous
        # school targets return earlier and can never be widened by state.
        resolved_scope_reason = SCOPE_REASON_IN_SCOPE_DHV
    entities["scope_reason"] = resolved_scope_reason


def analyze_question(question: str, state: ConversationState | Mapping[str, object] | None = None, *, default_year: int = 2026) -> QueryAnalysis:
    """Chuẩn hóa một lượt hỏi và chỉ trích xuất các thực thể có cấu trúc và giới hạn."""

    active_state = ConversationState.from_value(state, default_year=default_year)
    original = correct_domain_typos(question) if isinstance(question, str) else ""
    normalized = normalize_question(original)
    if active_state.previous_intent in {"HOI_HO_SO", "HOI_NHAP_HOC"} and active_state.current_school in {None, "DHV", "UNSPECIFIED"}:
        followup = re.sub(r"^(?:vay|con|the)\s+", "", normalized).strip(" ?.!")
        if re.fullmatch(r"can (?:mang(?: theo)?|chuan bi)(?: nhung)? gi", followup):
            expanded = "Hồ sơ nhập học cần những giấy tờ gì?"
        elif re.fullmatch(r"nop (?:o|tai) dau", followup):
            expanded = "Nộp hồ sơ nhập học ở đâu?"
        elif re.fullmatch(r"(?:thu bay|chu nhat|ngay le)(?: (?:co )?(?:duoc|nhan|nop)(?: khong)?)?", followup):
            expanded = "Nhận hồ sơ nhập học " + original
        else:
            expanded = ""
        if expanded:
            resolved = analyze_question(expanded, active_state, default_year=active_state.current_year)
            return replace(resolved, question=original,
                           entities={**resolved.entities, "contextual_question": expanded})
    detected_school = detect_target_school(normalized)
    context_state = active_state
    explicit_school_switch = bool(
        detected_school.get("explicit_school")
        and active_state.current_school
        and str(detected_school.get("target_school")) != active_state.current_school
    )
    if explicit_school_switch:
        # An explicit school change clears school-dependent entities. When a
        # short follow-up explicitly switches back to DHV, retain only the
        # admission-method *topic* (for example, ``học bạ``) so the same
        # question can be answered from DHV evidence. Never carry scores,
        # majors, programs, or lists across the school boundary.
        context_state = replace(
            active_state,
            current_major=None,
            current_program=None,
            current_method=(
                active_state.current_method
                if str(detected_school.get("target_school")) == TARGET_SCHOOL_DHV
                and _is_school_switch_followup(normalized)
                else None
            ),
            current_score_type=None,
            student_scores={},
            interest=None,
            candidate_majors=(),
            candidate_programs=(),
            candidate_methods=(),
            last_listed_majors=(),
            last_listed_programs=(),
            last_listed_program_parents=(),
            last_listed_methods=(),
            last_list_count=0,
        )
    entities = _extract_entities(normalized, context_state)
    _resolve_coreferences(entities, normalized, context_state)
    entities.update(detected_school)
    intent, intent_confidence, intent_source = _classify_intent(normalized, entities, context_state)
    if (
        entities.get("target_school") == TARGET_SCHOOL_DHV
        and active_state.previous_intent in INTENTS
        and _is_school_switch_followup(normalized)
    ):
        # ``Còn DHV thì sao?`` keeps the previous bounded topic while
        # explicitly switching the school back to DHV.
        intent = active_state.previous_intent
        intent_source = "conversation_school_switch"
        intent_confidence = None
    if (
        explicit_school_switch
        and entities.get("target_school") == TARGET_SCHOOL_DHV
        and _is_school_switch_followup(normalized)
        and not entities.get("admission_method")
        and active_state.current_method
    ):
        # Keep the subject of a short follow-up while switching its school
        # target. The new DHV retrieval still supplies every factual answer;
        # only the user's requested method is inherited.
        entities["admission_method"] = active_state.current_method
    _apply_school_scope(
        entities,
        state=context_state,
        intent=intent,
        normalized=normalized,
    )
    _clear_ambiguous_advisory_entities(entities, normalized, intent)
    if (
        intent == "DANH_SACH_CHUONG_TRINH"
        and not entities.get("major_name")
        and active_state.current_major
        and intent not in CONTEXT_INHERIT_EXCLUDED
        and not _is_global_catalog_request(normalized)
    ):
        # A short follow-up such as ``gồm những chuyên ngành nào`` inherits
        # only the bounded current_major slot, never raw conversation history.
        entities["major_name"] = active_state.current_major
        entities["entity_type"] = "major"
    requested = {
        "HOI_NGANH": ["major"],
        "HOI_CHUONG_TRINH": ["program"],
        "HOI_NGUONG_DAU_VAO": [APPLICATION_THRESHOLD],
        "HOI_DIEM_TRUNG_TUYEN": [ADMISSION_SCORE],
        "HOI_XET_TUYEN_BO_SUNG": [SUPPLEMENTARY_THRESHOLD],
        "HOI_HOC_PHI": ["tuition"],
        "HOI_HOC_BONG": ["scholarship"],
        "HOI_HO_SO": ["documents"],
        "HOI_LICH_TUYEN_SINH": ["schedule"],
        "HOI_NHAP_HOC": ["enrollment"],
        "HOI_PHUONG_THUC_XET_TUYEN": ["admission_methods"],
        "HOI_CACH_TINH_DIEM": ["score_calculation"],
        "HOI_DANG_KY_XET_TUYEN": ["application_registration"],
        "HOI_CO_SO_LIEN_HE": ["campus_contact"],
        "TU_VAN_CHON_NGANH": ["recommendation"],
        "DANH_SACH_NGANH": ["major_list"],
        "DANH_SACH_CHUONG_TRINH": ["program_list"],
        "SCHOOL_INFO": ["school_information"],
        "MULTI_ISSUE": list(entities.get("issue_intents") or ("multi_issue",)),
    }.get(intent, [])
    if entities.get("website_request"):
        requested = (
            ["official_website_count"]
            if entities.get("website_count_request")
            else ["official_website"]
        )
    elif intent == "HOI_CO_SO_LIEN_HE" and _is_social_channel_question(normalized):
        requested = ["official_social_channels"]
    if intent == "HOI_PHUONG_THUC_XET_TUYEN" and re.fullmatch(
        r"(?:cac )?phuong thuc(?: xet tuyen| tuyen sinh)?(?: (?:cua )?(?:truong|dhv|nam|20\d{2}))*[?.!]*",
        normalized,
    ):
        entities["query_mode"] = "LIST"
    if intent == "HOI_NHAP_HOC" and entities.get("request_type") == "enrollment_benefits":
        requested = ["enrollment_benefits"]
    entities["requested_information"] = requested
    fee_request = analyze_fee_request(normalized)
    if fee_request.is_fee_request:
        entities["fee_request"] = fee_request.to_dict()
        entities["requested_scope"] = fee_request.scope
        entities["requested_detail"] = {
            "topics": list(fee_request.topics),
            "semester": fee_request.semester,
            "credits": fee_request.credits,
            "optional_english": fee_request.optional_english,
            "relationship": fee_request.relationship,
            "fee_items": list(fee_request.fee_items),
            "ambiguous_topics": list(fee_request.ambiguous_topics),
        }
    entities["is_follow_up"] = bool(
        entities.get("contextual_question")
        or should_inherit_context(
            normalized,
            intent,
            active_state.previous_intent,
            active_state,
        )
    )
    return QueryAnalysis(
        question=original,
        normalized_question=normalized,
        intent=intent,
        entities=entities,
        intent_confidence=intent_confidence,
        intent_source=intent_source,
    )


_INTEREST_PREAMBLE = re.compile(r"^(?:em|minh|toi|con)?\s*(?:muon|dinh|thich|se)\s+(?:hoc|vao|theo|dang ky)\b")
_QUESTION_MARKER = re.compile(
    r"\b(?:khong|gi|nao|bao nhieu|sao|the nao|chua|duoc khong|o dau|khi nao|bao gio)\b"
)


def _explicit_issue_analyses(analysis: QueryAnalysis, target_year: int) -> tuple[QueryAnalysis, ...]:
    """Keep original clauses only when every requested issue can be routed safely."""

    parts = [part.strip(" .:–-") for part in re.split(
        r"(?<!\d),(?!\d)|[;?\n]+|\s+(?:và|đồng thời|ngoài ra|(?<!giờ )(?<!tại )(?<!nay )còn)\s+",
        analysis.question, flags=re.IGNORECASE,
    ) if part.strip(" .:–-")]
    if not 2 <= len(parts) <= 4:
        return ()
    expected = set(analysis.entities.get("issue_intents") or ())
    # A clause analysed on its own is more precise than the whole-question
    # guess (``hạn nộp hồ sơ khi nào`` is a deadline, not a document list), so
    # accept any in-scope admissions intent; filler clauses fall to OUT_OF_SCOPE.
    routable = (set(INTENTS) - {"OUT_OF_SCOPE"}) | {"SCHOOL_INFO"}
    children: list[QueryAnalysis] = []
    signatures: set[tuple[str, str]] = set()
    neutral = ConversationState(current_year=int(analysis.entities.get("year") or target_year))
    for part in parts:
        text = normalize_question(part)
        # "Em muốn học CNTT, ..." only names the major; it is shared below, not a question
        # of its own (it became a catalog dump next to the real answer, 22/11/2026).
        if _INTEREST_PREAMBLE.match(text) and not _QUESTION_MARKER.search(text):
            continue
        child = analyze_question(part, neutral, default_year=neutral.current_year)
        # An elliptical destination still refers to the paperwork in this turn.
        if "ho so" in analysis.normalized_question and not any(x in text for x in ("ho so", "giay to", "nhap hoc")):
            contextual = "Hồ sơ nhập học: " + part
            if enrollment_request(contextual) not in {"", "documents"}:
                child = analyze_question(contextual, neutral, default_year=neutral.current_year)
        signature = (child.intent, str(child.entities.get("request_type") or ""))
        if child.intent not in expected | routable or signature in signatures:
            return ()
        signatures.add(signature)
        if child.entities.get("target_school") in {"OTHER_SCHOOL", "MIXED", "AMBIGUOUS"}:
            return ()
        entities = dict(child.entities)
        for key in ("target_school", "school_mentions", "explicit_school", "scope_reason"):
            if not entities.get(key) and analysis.entities.get(key):
                entities[key] = analysis.entities[key]
        # Share an unambiguous major/method, never a list belonging to other clauses.
        for candidate_key, keys in (
            ("candidate_majors", ("major_name", "major_code")),
            ("candidate_programs", ("program_name", "parent_major")),
            ("candidate_methods", ("admission_method",)),
        ):
            if child.intent in {"HOI_CO_SO_LIEN_HE", "SCHOOL_INFO", "HOI_LICH_TUYEN_SINH", "HOI_NHAP_HOC", "HOI_HO_SO"}:
                break
            if candidate_key == "candidate_methods" and child.intent not in {
                "HOI_NGUONG_DAU_VAO", "HOI_DIEM_TRUNG_TUYEN", "HOI_PHUONG_THUC_XET_TUYEN",
                "HOI_CACH_TINH_DIEM", "HOI_DANG_KY_XET_TUYEN",
            }:
                continue
            if len(analysis.entities.get(candidate_key) or ()) <= 1 and not any(entities.get(k) for k in keys):
                for key in keys:
                    if analysis.entities.get(key):
                        entities[key] = analysis.entities[key]
        entities.update(issue_intents=[], multi_issue_subplan=True, requested_information=[child.intent],
                        issue_original_question=part)
        children.append(replace(child, entities=entities))
    return tuple(children)


def _clarification_needed(analysis: QueryAnalysis, state: ConversationState) -> tuple[bool, str]:
    normalized = analysis.normalized_question
    score_type = analysis.entities.get("score_type") or state.current_score_type
    if (
        "chinh sach cam ket" in normalized
        and not any(
            marker in normalized
            for marker in (
                "khong tang hoc phi",
                "tang hoc phi",
                "hoc phi",
                "hoc bong",
                "hoan hoc phi",
            )
        )
    ):
        return True, "commitment_topic"
    if analysis.entities.get("coreference_ambiguous"):
        return True, str(analysis.entities.get("coreference_reason") or "ambiguous_coreference")
    contrastive_major_comparison = (
        "nganh khac" in normalized
        and any(marker in normalized for marker in ("cao hon", "thap hon", "so voi", "vi sao"))
    )
    if not contrastive_major_comparison and any(
        marker in normalized for marker in ("nganh khac", "chuong trinh khac", "phuong thuc khac")
    ):
        return True, "unresolved_entity_reference"
    if (
        analysis.entities.get("score_query_type") == PERSONAL_SCORE_COMPARISON
        and not analysis.entities.get("admission_method")
        and analysis.intent != "TU_VAN_CHON_NGANH"
        and not (
            str(analysis.entities.get("major_name") or "").casefold()
            in {"luật", "luật kinh tế"}
            and "hoc luc" in normalized
            and "lop 12" in normalized
            and any(grade in normalized for grade in ("xuat sac", "gioi", "kha", "trung binh"))
        )
    ):
        return True, "admission_method_for_personal_score"
    has_score_request = _is_score_amount_request(normalized)
    if analysis.intent == "DANH_SACH_NGANH" and "diem" in normalized and not score_type:
        return True, "score_kind_for_major_list"
    if has_score_request and not score_type and analysis.intent in {"HOI_NGANH", "HOI_CHUONG_TRINH", "HOI_NGUONG_DAU_VAO", "OUT_OF_SCOPE"}:
        return True, "score_kind_for_entity"
    return False, ""


def _data_roles_for_route(analysis: QueryAnalysis) -> tuple[str, ...]:
    """Resolve a clear intent to the reviewed document roles it may retrieve."""
    normalized = normalize_question(analysis.normalized_question)
    request_type = str(analysis.entities.get("request_type") or "")
    roles: tuple[str, ...] = ()

    if analysis.intent == "HOI_NHAP_HOC":
        if request_type == "documents":
            roles = ("ho_so_nhap_hoc",)
        elif request_type in {
            "enrollment_benefits", "enrollment_location", "reception_hours",
            "reception_dates", "submission_mode", "cash_payment",
        }:
            roles = ("thu_tuc_va_quyen_loi_nhap_hoc",)
        elif any(marker in normalized for marker in ("hoc phi", "hoc lieu", "phi nhap hoc")):
            roles = ("thu_tuc_va_quyen_loi_nhap_hoc", "hoc_phi_nhap_hoc")
        else:
            roles = ("ho_so_nhap_hoc", "thu_tuc_va_quyen_loi_nhap_hoc")
    elif analysis.intent == "HOI_HO_SO":
        roles = ("ho_so_nhap_hoc",)
    elif analysis.intent == "HOI_HOC_PHI":
        # The payment channel (UniZone) is stated in the enrollment-procedure
        # document, not in the fee table.
        payment = any(marker in normalized for marker in (
            "thanh toan", "chuyen khoan", "ngan hang", "so tai khoan", "unizone",
            "hinh thuc dong", "dong hoc phi o dau", "nop hoc phi", "dong tien mat",
        ))
        roles = ("hoc_phi_nhap_hoc", "thu_tuc_va_quyen_loi_nhap_hoc") if payment else ("hoc_phi_nhap_hoc",)
    elif analysis.intent == "HOI_HOC_BONG":
        unibridge = any(marker in normalized for marker in (
            "unibridge", "hoan hoc phi", "ho tro tai chinh", "uu dai cao nhat",
        ))
        named_policy = any(marker in normalized for marker in (
            "hao khi hung vuong", "hoc bong tuyen sinh", "hoc bong tai nang",
            "nganh tien phong", "doi ban cung tien", "tuong lai vung buoc",
            "bien dao yeu thuong", "cam ket hoan hoc phi",
        ))
        roles = (
            ("unibridge_ho_tro_tai_chinh",)
            if unibridge
            else ("chinh_sach_hoc_bong", "unibridge_ho_tro_tai_chinh")
            if not named_policy
            else ("chinh_sach_hoc_bong",)
        )
    elif analysis.intent == "HOI_LICH_TUYEN_SINH":
        if request_type in {"reception_hours", "reception_dates"} or "tiep nhan tan sinh vien" in normalized:
            roles = ("thu_tuc_va_quyen_loi_nhap_hoc",)
        elif any(marker in normalized for marker in (
            "bo sung", "xet tuyen bo sung", "dot bo sung", "nhan ho so bo sung",
        )):
            roles = ("xet_tuyen_bo_sung",)
        else:
            roles = ("lich_tuyen_sinh_dot_1",)
    elif analysis.intent == "HOI_XET_TUYEN_BO_SUNG":
        roles = ("xet_tuyen_bo_sung",)
    elif analysis.intent == "HOI_DIEM_TRUNG_TUYEN":
        roles = ("diem_trung_tuyen_dot_1",)
    elif analysis.intent in {"HOI_NGANH", "HOI_CHUONG_TRINH", "DANH_SACH_NGANH", "DANH_SACH_CHUONG_TRINH"}:
        roles = ("catalog",)
    elif analysis.intent == "TU_VAN_CHON_NGANH":
        roles = ("catalog", "admission_conditions_and_methods")
    elif analysis.intent == "HOI_DANG_KY_XET_TUYEN" and _is_result_notification_request(normalized):
        # Where results are announced: the enrollment guide (ministry portal,
        # admissions website) and the round-1 score notice.
        roles = ("thu_tuc_va_quyen_loi_nhap_hoc", "diem_trung_tuyen_dot_1", "admission_conditions_and_methods")
    elif analysis.intent in {"HOI_PHUONG_THUC_XET_TUYEN", "HOI_DANG_KY_XET_TUYEN", "HOI_CACH_TINH_DIEM"}:
        roles = (
            ("xet_tuyen_bo_sung",)
            if any(marker in normalized for marker in ("bo sung", "xet tuyen bo sung", "dot bo sung"))
            else ("admission_conditions_and_methods",)
        )
    elif analysis.intent == "HOI_NGUONG_DAU_VAO":
        # Threshold facts are stored inside the reviewed methods document,
        # although their record-level category is ``nguong_dau_vao`` rather
        # than the manifest category ``phuong_thuc_xet_tuyen``.
        roles = ("catalog", "admission_conditions_and_methods")
        major = str(analysis.entities.get("major_name") or "").lower()
        law_eligibility = major in {"luật", "luật kinh tế"} and (
            _is_major_eligibility_context(normalized, major)
            or ("hoc luc" in normalized and "lop 12" in normalized)
        )
        if analysis.entities.get("student_scores") and not law_eligibility and (
            analysis.entities.get("major_name") or analysis.entities.get("candidate_majors")
        ):
            # A personal score for a named major is also compared with that
            # major's published round-1 admission score.
            roles = (*roles, "diem_trung_tuyen_dot_1")
    elif analysis.intent == "HOI_CO_SO_LIEN_HE":
        roles = (
            ("thu_tuc_va_quyen_loi_nhap_hoc", "co_so_va_kenh_lien_he")
            if "tu van vien" in normalized
            else ("co_so_va_kenh_lien_he",)
        )
    elif analysis.intent == "SCHOOL_INFO":
        # A question may touch several school-information documents (an
        # internship question is answered by both the learning-environment and
        # the partnership documents), so collect every matching role.
        role_markers = (
            ("co_cau_to_chuc_va_lanh_dao", ("co cau", "lanh dao", "hieu truong", "pho hieu truong", "khoa vien")),
            (
                "moi_truong_hoc_tap_va_co_hoi_nghe_nghiep",
                ("moi truong hoc tap", "co hoi nghe nghiep", "viec lam", "thuc tap", "kien tap",
                 "ai pro", "cau lac bo", "doanh nghiep", "da van hoa"),
            ),
            (
                "hop_tac_quoc_te_va_doanh_nghiep",
                ("hop tac", "doanh nghiep", "doi tac", "quoc te", "shb", "thuc tap", "kien tap"),
            ),
            (
                "gioi_thieu_triet_ly_va_lich_su",
                ("lich su", "triet ly", "su menh", "gia tri cot loi", "tong quan", "gioi thieu"),
            ),
        )
        roles = tuple(
            role for role, markers in role_markers
            if any(marker in normalized for marker in markers)
        ) or (
            "moi_truong_hoc_tap_va_co_hoi_nghe_nghiep",
            "gioi_thieu_triet_ly_va_lich_su",
            "co_cau_to_chuc_va_lanh_dao",
            "hop_tac_quoc_te_va_doanh_nghiep",
        )

    # The document role comes from the reviewed manifest and outranks a
    # record-level category, which may describe the fact type rather than the
    # containing file. Keep only the role choices made for this intent.
    return tuple(dict.fromkeys(roles))


def route_question(analysis: QueryAnalysis, state: ConversationState | Mapping[str, object] | None = None, *, target_year: int = 2026) -> QueryPlan:
    """Điều hướng một câu hỏi đã được diễn giải tới các bộ lọc danh mục an toàn."""

    active_state = ConversationState.from_value(state, default_year=target_year)
    entities = dict(analysis.entities)
    school_target = str(entities.get("target_school") or TARGET_SCHOOL_UNSPECIFIED)
    can_inherit_dhv_entities = school_target in {TARGET_SCHOOL_DHV, TARGET_SCHOOL_UNSPECIFIED}
    resolved = replace(analysis, entities=entities)
    inherit_context = can_inherit_dhv_entities and should_inherit_context(
        resolved.normalized_question,
        resolved.intent,
        active_state.previous_intent,
        active_state,
    )
    if (
        inherit_context
        and not entities.get("major_name")
        and active_state.current_major
        and not entities.get("program_name")
        and not (
            resolved.intent == "DANH_SACH_CHUONG_TRINH"
            and _is_global_catalog_request(analysis.normalized_question)
        )
    ):
        entities["major_name"] = active_state.current_major
        entities["entity_type"] = "major"
    if (
        inherit_context
        and not entities.get("candidate_majors")
        and active_state.candidate_majors
    ):
        entities["candidate_majors"] = list(active_state.candidate_majors)
    if (
        inherit_context
        and not entities.get("candidate_programs")
        and active_state.candidate_programs
    ):
        entities["candidate_programs"] = list(active_state.candidate_programs)
    score_type = entities.get("score_type") or active_state.current_score_type
    if score_type:
        entities["score_type"] = score_type

    resolved = replace(analysis, entities=entities)
    needs_clarification, reason = _clarification_needed(resolved, active_state)
    categories: tuple[str, ...]
    subplans: tuple[QueryPlan, ...] = ()
    if resolved.intent == "MULTI_ISSUE":
        explicit_issues = _explicit_issue_analyses(resolved, target_year)
        issue_intents = tuple(
            str(intent)
            for intent in entities.get("issue_intents", ())
            if str(intent) in INTENTS or str(intent) == "SCHOOL_INFO"
        )
        if explicit_issues:
            subplans = tuple(route_question(child, active_state, target_year=target_year) for child in explicit_issues)
        else:
            subplans = tuple(
                route_question(
                    replace(
                        resolved,
                        question=_decomposed_subquery(
                            entities,
                            sub_intent,
                            target_year=target_year,
                        ),
                        normalized_question=normalize_question(
                            _decomposed_subquery(
                                entities,
                                sub_intent,
                                target_year=target_year,
                            )
                        ),
                        intent=sub_intent,
                        entities={
                            **entities,
                            "issue_intents": [],
                            "multi_issue_subplan": True,
                            "requested_information": [sub_intent],
                        },
                    ),
                    active_state,
                    target_year=target_year,
                )
                for sub_intent in issue_intents
            )
        categories = tuple(
            dict.fromkeys(
                category
                for subplan in subplans
                for category in subplan.categories
            )
        )
    elif resolved.intent == "HOI_NGUONG_DAU_VAO":
        # The Law rows intentionally contain '-' and must not be mixed with
        # the generic threshold document.
        major = str(entities.get("major_name") or "").lower()
        if _is_subject_minimum_request(resolved.normalized_question):
            categories = ("phuong_thuc_xet_tuyen",)
        elif major in {"luật", "luật kinh tế"} and _is_major_eligibility_context(
            resolved.normalized_question, major
        ) or (
            major in {"luật", "luật kinh tế"}
            and "hoc luc" in resolved.normalized_question
            and "lop 12" in resolved.normalized_question
        ):
            categories = ("phuong_thuc_xet_tuyen",)
        elif (
            major in {"luật", "luật kinh tế"}
            and entities.get("score_query_type") == APPLICATION_THRESHOLD_LOOKUP
            and entities.get("admission_method") in (None, "", "thpt")
        ):
            # Only retrieve typed Law threshold records when no method-specific
            # threshold was requested, or for THPT where Law has its own
            # verified row. The catalogue marks other Law methods as
            # unavailable, so a generic threshold must not fill that gap.
            categories = ("nganh_dao_tao", "nguong_dau_vao")
        elif entities.get("score_query_type") == ADMISSION_SCORE_LOOKUP:
            categories = ("diem_trung_tuyen",)
        else:
            categories = ("nganh_dao_tao",) if major in {"luật", "luật kinh tế"} else ("nganh_dao_tao", "nguong_dau_vao")
            if entities.get("student_scores") and (entities.get("major_name") or entities.get("candidate_majors")):
                # Same rule as the data roles: a personal score for a named
                # major is also shown next to its round-1 admission score.
                categories = (*categories, "diem_trung_tuyen")
    elif resolved.intent == "HOI_DIEM_TRUNG_TUYEN":
        categories = ("diem_trung_tuyen",)
    elif resolved.intent == "HOI_XET_TUYEN_BO_SUNG":
        categories = ("xet_tuyen_bo_sung",)
    elif resolved.intent == "HOI_PHUONG_THUC_XET_TUYEN":
        categories = ("phuong_thuc_xet_tuyen",)
    elif resolved.intent == "HOI_CACH_TINH_DIEM":
        if _is_formula_request(resolved.normalized_question):
            # Published score formulas live in the verified method document;
            # there is no standalone calculation document in the active corpus.
            categories = ("phuong_thuc_xet_tuyen",)
        elif _is_admissions_bonus_request(resolved.normalized_question):
            categories = ("phuong_thuc_xet_tuyen", "cach_tinh_diem")
        elif _is_admission_subject_count_question(resolved.normalized_question):
            categories = ("phuong_thuc_xet_tuyen",)
        else:
            categories = ("cach_tinh_diem",)
    elif resolved.intent == "HOI_DANG_KY_XET_TUYEN":
        normalized = resolved.normalized_question
        if _is_admission_eligibility_question(normalized):
            # Basic eligibility for a current admission year is specified by
            # the official admission-method/conditions document. The
            # supplementary-admission document is not a general eligibility
            # source, so do not broaden this retrieval filter unnecessarily.
            categories = ("phuong_thuc_xet_tuyen",)
        elif "trung tuyen" in normalized and any(
            marker in normalized for marker in ("thong bao", "bao ket qua", "nhan ket qua", "vao dau")
        ):
            categories = ("dang_ky_xet_tuyen", "ho_so", "diem_trung_tuyen")
        elif any(marker in normalized for marker in (
            "xet bo sung", "xet tuyen bo sung", "tuyen sinh bo sung", "dot bo sung",
        )):
            categories = ("xet_tuyen_bo_sung", "dang_ky_xet_tuyen")
        elif _is_applicant_support_question(normalized):
            categories = ("phuong_thuc_xet_tuyen", "ho_so", "diem_trung_tuyen", "hoc_bong")
        else:
            # The active verified 2026 corpus stores general application
            # instructions with the admission-method rules. Retain the
            # semantic registration category for future/current records, but
            # also search the canonical category that actually contains the
            # verified registration rule and timeline.
            categories = ("dang_ky_xet_tuyen", "phuong_thuc_xet_tuyen")
    elif resolved.intent == "HOI_CO_SO_LIEN_HE":
        # Contact facts are indexed with school information; advisor contacts
        # and support instructions are in the enrollment document.
        categories = (
            ("thong_tin_truong", "co_so_lien_he")
            if entities.get("website_request")
            else ("diem_trung_tuyen", "co_so_lien_he")
            if "ma truong" in resolved.normalized_question
            else (
                "ho_so" if "tu van vien" in resolved.normalized_question else "thong_tin_truong",
                "co_so_lien_he",
            )
        )
    elif resolved.intent in {
        "HOI_NGANH",
        "HOI_CHUONG_TRINH",
        "DANH_SACH_NGANH",
        "DANH_SACH_CHUONG_TRINH",
        "TU_VAN_CHON_NGANH",
    }:
        if resolved.intent == "TU_VAN_CHON_NGANH":
            if entities.get("student_scores") or entities.get("admission_combination"):
                categories = (
                    "nganh_dao_tao",
                    "nguong_dau_vao",
                    "phuong_thuc_xet_tuyen",
                )
            else:
                categories = ("nganh_dao_tao", "nguong_dau_vao")
        elif (
            resolved.intent == "DANH_SACH_NGANH"
            and entities.get("query_mode") in {"COUNT", "LIST_AND_COUNT"}
            and not entities.get("major_name")
        ):
            # The verified major/program summary currently lives in the
            # admissions-method PDF category, while the structured catalogue
            # and school overview use separate categories. Retrieve all three
            # so the count answer can include only summary facts actually
            # present in the selected verified sources.
            categories = ("nganh_dao_tao", "thong_tin_truong", "phuong_thuc_xet_tuyen")
        else:
            categories = ("nganh_dao_tao",)
    elif resolved.intent == "HOI_HOC_PHI":
        categories = (
            ("hoc_phi", "ho_so")
            if (
                mentions_optional_english_test(resolved.normalized_question)
                or is_semester_fee_total_question(resolved.normalized_question)
                or "tin chi" in resolved.normalized_question
                # Hình thức/địa điểm đóng học phí nằm trong tài liệu thủ tục nhập học.
                or any(
                    marker in resolved.normalized_question
                    for marker in (
                        "thanh toan", "dong tien", "nop tien", "tien mat",
                        "chuyen khoan", "hinh thuc dong", "dong hoc phi",
                        "nop hoc phi", "unizone",
                    )
                )
            )
            else ("hoc_phi",)
        )
    elif resolved.intent == "HOI_HOC_BONG":
        # Scholarship names, eligibility, awards, and the refund policy are
        # held in the approved scholarship-policy documents. The admission
        # methods file may mention scholarships in passing; searching it for
        # scholarship questions pulled unrelated methods and duplicated data.
        categories = ("hoc_bong",)
    elif resolved.intent == "HOI_HO_SO":
        categories = ("ho_so",)
    elif resolved.intent == "HOI_LICH_TUYEN_SINH":
        if entities.get("request_type") in {"reception_hours", "reception_dates"}:
            categories = ("ho_so", "nhap_hoc")
        elif len(re.findall(r"\b\d{1,2}/\d{1,2}\b", resolved.normalized_question)) >= 2:
            categories = ("ho_so", "xet_tuyen_bo_sung", "lich_tuyen_sinh", "diem_trung_tuyen")
        else:
            categories = (
                ("ho_so", "lich_tuyen_sinh")
                if "tiep nhan tan sinh vien" in resolved.normalized_question
                else ("lich_tuyen_sinh",)
            )
    elif resolved.intent == "HOI_NHAP_HOC":
        categories = ENROLLMENT_CATEGORIES
        if any(marker in resolved.normalized_question for marker in (
            "he thong cua bo", "he thong ho tro tuyen sinh chung", "xac nhan tren he thong",
        )):
            categories = (*ENROLLMENT_CATEGORIES, "diem_trung_tuyen")
        if any(
            marker in resolved.normalized_question
            for marker in ("phi nhap hoc", "hoc lieu")
        ):
            categories = (*ENROLLMENT_CATEGORIES, "hoc_phi")
    elif resolved.intent == "SCHOOL_INFO":
        categories = ("thong_tin_truong",)
    else:
        categories = ()

    parts = [str(entities.get("contextual_question") or analysis.question).strip(), f"intent:{resolved.intent}", f"year:{entities.get('year') or target_year}"]
    if entities.get("multi_issue_subplan"):
        parts.append(_DECOMPOSED_QUERY_LABELS.get(resolved.intent, resolved.intent))
    normalized_question = resolved.normalized_question
    if entities.get("request_type") == "enrollment_benefits":
        # The rights/gifts section is indexed under several short, adjacent
        # chunks. Include its distinctive terms so retrieval keeps the Office
        # entitlement and the gift list together in bounded evidence.
        parts.append(
            "quyen loi va qua tang sau khi hoan tat nhap hoc Microsoft Office 365 "
            "ban quyen 01 nam Word Excel PowerPoint Outlook OneDrive Teams AI Copilot "
            "ma so sinh vien Balo DHV hop dung but day deo the sinh vien"
        )
    if (
        resolved.intent in {"HOI_PHUONG_THUC_XET_TUYEN", "HOI_DANG_KY_XET_TUYEN", "HOI_NGUONG_DAU_VAO"}
        and "trung cap" in normalized_question
        and "cung nhom nganh" in normalized_question
    ):
        # The verified Method 5 eligibility text is indexed under this
        # canonical phrasing; add semantic retrieval cues, not a test sentence.
        parts.append(
            "phuong thuc xet tuyen 5 tot nghiep trung cap nghe cung nhom nganh "
            "hoan thanh chuong trinh van hoa THPT"
        )
    for key in (
        "major_name",
        "major_code",
        "program_name",
        "parent_major",
        "score_type",
        "score_query_type",
        "admission_method",
    ):
        value = entities.get(key)
        if value:
            parts.append(f"{key}:{value}")
    for key in ("candidate_majors", "candidate_programs"):
        values = entities.get(key)
        if isinstance(values, Sequence) and not isinstance(values, str):
            parts.extend(f"{key}:{value}" for value in values if value)
    metadata_filter: dict[str, object] = {"year": target_year}
    if categories:
        metadata_filter["categories"] = list(categories)
    data_roles = (
        tuple(dict.fromkeys(role for subplan in subplans for role in subplan.data_roles))
        if subplans
        else _data_roles_for_route(resolved)
    )
    if data_roles:
        metadata_filter["data_roles"] = list(data_roles)
    entity_filters = _entity_filters_from_entities(entities)
    if (
        resolved.intent == "HOI_PHUONG_THUC_XET_TUYEN"
        and any(
            entity_filters.get(key)
            for key in ("major_name", "major_code", "program_name", "parent_major")
        )
    ):
        # General admission-method pages apply across majors. Allow their
        # untyped page-text chunks only for an explicit method question, so
        # they do not leak into score-based major-counselling retrieval.
        entity_filters["schoolwide_admission_method_request"] = True
    if resolved.intent == "SCHOOL_INFO":
        # School-information documents describe the whole university; a major
        # named in the question is context, not a filter that would discard
        # every school-wide chunk.
        entity_filters = {}
    explicit_query_entity = bool(
        analysis.entities.get("major_name")
        or analysis.entities.get("major_code")
        or analysis.entities.get("program_name")
        or analysis.entities.get("parent_major")
    )
    if resolved.intent == "HOI_HOC_PHI" and inherit_context and not explicit_query_entity:
        # Keep the prior major in conversation state for an elliptical
        # follow-up, but do not filter school-level tuition evidence by a
        # major inherited from the previous turn.
        for key in (
            "major_name", "major_code", "program_name", "parent_major",
            "candidate_majors", "candidate_programs",
        ):
            entity_filters.pop(key, None)
    if resolved.intent == "HOI_HOC_BONG":
        # Scholarship policy questions can mention a major without being
        # restricted to catalogue rows that repeat that major. Keep the name
        # in retrieval_query for ranking, but let verified policy evidence
        # (often stored as school-wide page text) pass the entity boundary.
        for key in (
            "major_name",
            "major_code",
            "program_name",
            "parent_major",
            "candidate_majors",
            "candidate_programs",
        ):
            entity_filters.pop(key, None)
    return QueryPlan(
        intent=resolved.intent,
        categories=categories,
        retrieval_query=" ".join(parts),
        metadata_filter=metadata_filter,
        needs_clarification=needs_clarification,
        clarification_reason=reason,
        subplans=subplans,
        entity_filters=entity_filters,
        query_mode=str(entities.get("query_mode") or "SINGLE_FACT"),
        issue_question=resolved.question if entities.get("multi_issue_subplan") else "",
        issue_entities=dict(entities) if entities.get("multi_issue_subplan") else {},
        data_roles=data_roles,
    )


def enrich_analysis_from_evidence(analysis: QueryAnalysis, evidence: Any) -> QueryAnalysis:
    """Resolve major/program relationships from retrieved corpus evidence."""

    entities = dict(analysis.entities)
    facts = getattr(evidence, "score_facts", ())
    code = entities.get("major_code")
    if code and not entities.get("major_name"):
        for fact in facts:
            if fact.get("major_code") == code and fact.get("major_name"):
                entities["major_name"] = fact["major_name"]
                entities["entity_type"] = "major"
                break
    major = normalize_question(str(entities.get("major_name") or ""))
    if major and not entities.get("major_code"):
        for fact in facts:
            if normalize_question(str(fact.get("major_name") or "")) == major and fact.get("major_code"):
                entities["major_code"] = fact["major_code"]
                break
    program = entities.get("program_name")
    candidate_programs = set(_safe_str_tuple(entities.get("candidate_programs")))
    relations = getattr(evidence, "entity_relations", ())
    if program:
        for relation in relations:
            if normalize_question(str(relation.get("program_name") or "")) == normalize_question(str(program)):
                entities["parent_major"] = relation.get("parent_major")
                break
    candidate_limit = (
        _MAX_LISTED_MAJORS
        if entities.get("entity_type") == "major_list"
        else _MAX_CANDIDATES
    )
    candidate_majors = list(
        _safe_str_tuple(entities.get("candidate_majors"), limit=candidate_limit)
    )
    # In an ambiguous advisory turn, program_name is intentionally empty.
    # Still retain the evidence-derived parent as a candidate, without
    # promoting it to the resolved parent_major slot.
    for relation in relations:
        relation_program = _safe_str(relation.get("program_name"))
        relation_parent = _safe_str(relation.get("parent_major"))
        if relation_program in candidate_programs and relation_parent and relation_parent not in candidate_majors:
            candidate_majors.append(relation_parent)
    parent_major = _safe_str(entities.get("parent_major"))
    if parent_major and parent_major not in candidate_majors and program:
        candidate_majors.append(parent_major)
    if candidate_majors:
        entities["candidate_majors"] = candidate_majors[:candidate_limit]
    return replace(analysis, entities=entities)


def _is_verified_score_fact(fact: Mapping[str, object]) -> bool:
    """Chỉ cho Score Engine dùng rule có provenance verified rõ ràng."""

    return fact.get("status") == "verified" or fact.get("source_status") == "verified" or fact.get("verified") is True


def _score_fact_candidates(
    analysis: QueryAnalysis,
    facts: Any,
    *,
    score_type: str | None = None,
) -> list[dict[str, object]]:
    """Lọc fact theo semantic type với ưu tiên row riêng, rồi fallback từng method."""

    fact_list = [
        fact
        for fact in (facts or ())
        if isinstance(fact, Mapping)
        and _is_verified_score_fact(fact)
        and (score_type is None or fact.get("score_type") == score_type)
    ]
    entities = analysis.entities
    major = normalize_question(str(entities.get("major_name") or ""))
    code = str(entities.get("major_code") or "")
    if entities.get("entity_type") == "major_list":
        candidates = {
            normalize_entity_name(name)
            for name in _safe_str_tuple(
                entities.get("candidate_majors"), limit=_MAX_LISTED_MAJORS
            )
        }
        if candidates:
            return [
                fact
                for fact in fact_list
                if normalize_entity_name(str(fact.get("major_name") or "")) in candidates
            ]
    if major or code:
        specific = [
            fact
            for fact in fact_list
            if (major and normalize_entity_name(str(fact.get("major_name") or "")) == normalize_entity_name(major))
            or (code and str(fact.get("major_code") or "") == code)
        ]
        generic = [
            fact
            for fact in fact_list
            if not fact.get("major_name") and not fact.get("major_code")
        ]
        if not specific:
            return generic
        specific_methods = {str(fact.get("method") or "") for fact in specific}
        return specific + [
            fact
            for fact in generic
            if str(fact.get("method") or "") not in specific_methods
        ]
    generic = [fact for fact in fact_list if not fact.get("major_name") and not fact.get("major_code")]
    return generic or fact_list


def _score_rule_requested(analysis: QueryAnalysis) -> bool:
    score_type = analysis.entities.get("score_type")
    normalized = analysis.normalized_question
    if score_type == ADMISSION_SCORE:
        return True
    if score_type == APPLICATION_THRESHOLD:
        return bool(analysis.entities.get("student_scores")) or _is_score_amount_request(normalized) or any(
            term in normalized
            for term in ("diem san", "nguong dau vao", "diem dau vao", "diem nhan ho so", "duoc dang ky")
        )
    if score_type == SUPPLEMENTARY_THRESHOLD:
        return _is_score_amount_request(normalized) or any(
            term in normalized for term in ("nguong", "diem san", "diem")
        )
    return False


def deterministic_score_evaluation(
    analysis: QueryAnalysis,
    evidence: Any,
) -> dict[str, object]:
    """Đánh giá rule điểm tất định, chỉ trên fact verified và không suy ra đậu/trượt."""

    score_type = analysis.entities.get("score_type")
    result: dict[str, object] = {
        "status": "not_requested",
        "score_type": score_type,
        "reason": "not_a_score_value_request",
        "verified_rule_count": 0,
    }
    if score_type not in {APPLICATION_THRESHOLD, ADMISSION_SCORE, SUPPLEMENTARY_THRESHOLD}:
        return result
    if not _score_rule_requested(analysis):
        return result

    facts = _score_fact_candidates(analysis, getattr(evidence, "score_facts", ()), score_type=score_type)
    method = str(analysis.entities.get("admission_method") or "")
    if method:
        facts = [fact for fact in facts if fact.get("method") == method]
    facts = [fact for fact in facts if fact.get("method") != "deadline"]
    numeric_facts = [fact for fact in facts if isinstance(fact.get("value"), (int, float))]
    result["verified_rule_count"] = len(facts)
    result["method"] = method or None
    if not facts:
        result["status"] = SCORE_ENGINE_INSUFFICIENT_DATA
        result["reason"] = "no_verified_rule_for_requested_score_type_and_entity"
        return result
    if not numeric_facts:
        result["status"] = SCORE_ENGINE_INSUFFICIENT_DATA
        result["reason"] = "verified_rule_is_missing_value"
        return result
    if analysis.entities.get("student_scores"):
        # A personal-score comparison only needs a verified numeric rule for
        # the supplied method. Other rows in a broad catalogue may correctly
        # carry '-' (for example Law); they must not poison an unrelated
        # comparison. Named-major selection above still prevents falling back
        # from a specific missing row to a generic rule.
        facts = numeric_facts
    elif len(numeric_facts) != len(facts):
        result["status"] = SCORE_ENGINE_INSUFFICIENT_DATA
        result["reason"] = "verified_rule_is_missing_value"
        return result
    result["status"] = SCORE_ENGINE_OK
    result["reason"] = "verified_rule_available"
    result["facts"] = [dict(fact) for fact in facts]
    return result


def deterministic_score_comparisons(
    analysis: QueryAnalysis,
    evidence: Any,
) -> tuple[dict[str, object], ...]:
    """Compare explicitly supplied scores with retrieved thresholds only."""

    student_scores = analysis.entities.get("student_scores")
    if not isinstance(student_scores, Mapping):
        return ()
    facts = _score_fact_candidates(
        analysis,
        getattr(evidence, "score_facts", ()),
        score_type=APPLICATION_THRESHOLD,
    )
    comparisons: list[dict[str, object]] = []
    for method, score in student_scores.items():
        if method == "thpt_subjects" or not isinstance(score, (int, float)):
            continue
        candidates = [
            fact
            for fact in facts
            if fact.get("method") == method
            and isinstance(fact.get("value"), (int, float))
        ]
        if not candidates:
            continue
        threshold = candidates[0]["value"]
        comparisons.append(
            {
                "method": method,
                "student_value": score,
                "threshold_value": threshold,
                "operator": ">=",
                "meets_threshold": score >= threshold,
            }
        )
    return tuple(comparisons)


def select_relevant_score_facts(
    analysis: QueryAnalysis,
    facts: Any,
) -> tuple[dict[str, object], ...]:
    """Limit prompt facts to the requested entity/type without losing mapping."""

    fact_list = [fact for fact in (facts or ()) if _is_verified_score_fact(fact)]
    entities = analysis.entities
    major = normalize_question(str(entities.get("major_name") or ""))
    code = str(entities.get("major_code") or "")
    score_type = entities.get("score_type")
    requested_method = str(entities.get("admission_method") or "")
    candidate_methods = _safe_str_tuple(entities.get("candidate_methods"), limit=4)
    filter_method = bool(requested_method and len(candidate_methods) <= 1)

    def apply_method_filter(values: Sequence[dict[str, object]]) -> tuple[dict[str, object], ...]:
        if not filter_method:
            return tuple(values)
        return tuple(fact for fact in values if str(fact.get("method") or "") == requested_method)

    if score_type:
        fact_list = [fact for fact in fact_list if fact.get("score_type") == score_type]
    candidate_limit = _MAX_LISTED_MAJORS if entities.get("entity_type") == "major_list" else _MAX_CANDIDATES
    candidate_names = _safe_str_tuple(entities.get("candidate_majors"), limit=candidate_limit)
    if not candidate_names:
        candidate_names = _safe_str_tuple(entities.get("candidate_programs"), limit=_MAX_LISTED_ENTITIES)
    normalized_question = normalize_question(analysis.normalized_question)
    if entities.get("entity_type") == "major_list" and candidate_names:
        candidate_folds = {normalize_entity_name(name) for name in candidate_names}
        selected = [
            fact
            for fact in fact_list
            if normalize_entity_name(str(fact.get("major_name") or "")) in candidate_folds
        ]
        if selected:
            return apply_method_filter(selected)
    listed_together = len(candidate_names) > 1 and bool(
        re.search(r"\b(?:va|voi)\b|,", normalized_question)
    ) and all(normalize_question(name) in normalized_question for name in candidate_names)
    if len(candidate_names) > 1 and (
        "so sanh" in normalized_question
        or analysis.intent == "TU_VAN_CHON_NGANH"
        # "Ngành Luật và Luật kinh tế lấy điểm ..." asks for each named major.
        or listed_together
    ):
        # A side-by-side answer needs the selected rows for every option. The
        # single-major narrowing below remains in force for ordinary entity
        # questions, so comparison does not broaden retrieval beyond the
        # candidates selected by Evidence Selection.
        candidate_folds = {normalize_question(name) for name in candidate_names}
        selected = [
            fact
            for fact in fact_list
            if normalize_question(str(fact.get("major_name") or "")) in candidate_folds
        ]
        if selected:
            return apply_method_filter(selected)
    if major or code:
        specific = [
            fact
            for fact in fact_list
            if (major and normalize_entity_name(str(fact.get("major_name") or "")) == normalize_entity_name(major))
            or (code and str(fact.get("major_code") or "") == code)
        ]
        # A specific row with '-' is still authoritative for its method. Fill
        # only methods absent from that row from a verified global rule.
        generic = [
            fact
            for fact in fact_list
            if not fact.get("major_name") and not fact.get("major_code")
        ]
        if not specific:
            return apply_method_filter(generic)
        specific_methods = {str(fact.get("method") or "") for fact in specific}
        return apply_method_filter(
            specific
            + [
                fact
                for fact in generic
                if str(fact.get("method") or "") not in specific_methods
            ]
        )
    generic = [fact for fact in fact_list if not fact.get("major_name") and not fact.get("major_code")]
    return apply_method_filter(generic or fact_list[:12])


def update_conversation_state(
    state: ConversationState | Mapping[str, object] | None,
    analysis: QueryAnalysis,
    *,
    target_year: int = 2026,
    last_listed_majors: Sequence[str] | None = None,
    last_list_count: int | None = None,
    last_listed_programs: Sequence[str] | None = None,
    last_listed_program_parents: Sequence[str] | None = None,
    last_listed_methods: Sequence[str] | None = None,
) -> ConversationState:
    """Update slots from one turn without retaining raw messages."""

    current = ConversationState.from_value(state, default_year=target_year)
    entities = analysis.entities
    requested_school = str(entities.get("target_school") or TARGET_SCHOOL_UNSPECIFIED)
    explicit_school_switch = bool(
        entities.get("explicit_school")
        and current.current_school
        and requested_school != current.current_school
    )
    if explicit_school_switch:
        current = replace(
            current,
            current_major=None,
            current_program=None,
            current_method=None,
            current_score_type=None,
            student_scores={},
            interest=None,
            candidate_majors=(),
            candidate_programs=(),
            candidate_methods=(),
            last_listed_majors=(),
            last_listed_programs=(),
            last_listed_program_parents=(),
            last_listed_methods=(),
            last_list_count=0,
        )
    scores = dict(current.student_scores)
    new_scores = entities.get("student_scores")
    if isinstance(new_scores, Mapping):
        scores.update(new_scores)
    turn_major = _safe_str(entities.get("major_name")) or _safe_str(entities.get("parent_major"))
    major_changed = bool(
        turn_major
        and current.current_major
        and normalize_question(turn_major) != normalize_question(current.current_major)
        and analysis.intent != "TU_VAN_CHON_NGANH"
    )
    major = turn_major or current.current_major
    program = entities.get("program_name") or (None if major_changed else current.current_program)
    method = entities.get("admission_method") or current.current_method
    method_changed = bool(
        method
        and current.current_method
        and normalize_question(str(method)) != normalize_question(current.current_method)
    )
    if method and "unspecified" in scores and method not in scores:
        scores[str(method)] = scores.pop("unspecified")
    score_type = entities.get("score_type") or current.current_score_type
    interest = entities.get("interest") or current.interest
    year = entities.get("year") or current.current_year or target_year
    candidate_majors = [] if major_changed else list(current.candidate_majors)
    candidate_programs = [] if major_changed else list(current.candidate_programs)
    candidate_methods = [] if method_changed else list(current.candidate_methods)
    for key, target in (
        ("candidate_majors", candidate_majors),
        ("candidate_programs", candidate_programs),
        ("candidate_methods", candidate_methods),
    ):
        values = entities.get(key)
        for value in _safe_str_tuple(values):
            if value not in target:
                target.append(value)
    explicit_conflict = bool(
        entities.get("program_name")
        and entities.get("major_name")
        and analysis.intent == "TU_VAN_CHON_NGANH"
    )
    ambiguous_choices = analysis.intent == "TU_VAN_CHON_NGANH" and (
        explicit_conflict or (current.current_major is None and len(candidate_majors) > 1)
    )
    if ambiguous_choices:
        major = current.current_major
        program = current.current_program
    listed_majors = () if major_changed else current.last_listed_majors
    listed_count = 0 if major_changed else current.last_list_count
    listed_programs = () if major_changed else current.last_listed_programs
    listed_program_parents = () if major_changed else current.last_listed_program_parents
    listed_methods = () if method_changed else current.last_listed_methods
    if last_listed_majors is not None:
        listed_majors = _safe_str_tuple(last_listed_majors, limit=_MAX_LISTED_MAJORS)
        listed_count = max(
            0,
            last_list_count if last_list_count is not None else len(listed_majors),
        )
    if last_listed_programs is not None:
        listed_programs = _safe_str_tuple(last_listed_programs, limit=_MAX_LISTED_ENTITIES)
        listed_program_parents = _safe_str_tuple(
            last_listed_program_parents, limit=_MAX_LISTED_ENTITIES
        )
    elif len(candidate_programs) > 1 and analysis.intent == "DANH_SACH_CHUONG_TRINH":
        listed_programs = tuple(candidate_programs[:_MAX_LISTED_ENTITIES])
    if last_listed_methods is not None:
        listed_methods = _safe_str_tuple(last_listed_methods, limit=5)
    elif len(candidate_methods) > 1:
        listed_methods = tuple(candidate_methods[:5])
    target_school = str(entities.get("target_school") or TARGET_SCHOOL_UNSPECIFIED)
    if target_school in {
        TARGET_SCHOOL_DHV,
        TARGET_SCHOOL_OTHER,
        TARGET_SCHOOL_MIXED,
        TARGET_SCHOOL_AMBIGUOUS,
    }:
        current_school = target_school
        school_scope = target_school
        school_mentions = _safe_str_tuple(entities.get("school_mentions"), limit=4)
    else:
        # Greetings and generic questions do not erase a bounded school slot;
        # a later follow-up can still refer to the same external school.
        current_school = current.current_school
        school_scope = current.school_scope or TARGET_SCHOOL_UNSPECIFIED
        school_mentions = current.school_mentions
    return ConversationState(
        current_year=int(year),
        current_major=str(major) if major else None,
        current_program=str(program) if program else None,
        current_method=str(method) if method else None,
        current_score_type=str(score_type) if score_type else None,
        student_scores=scores,
        interest=str(interest) if interest else None,
        candidate_majors=tuple(candidate_majors[:_MAX_CANDIDATES]),
        candidate_programs=tuple(candidate_programs[:_MAX_CANDIDATES]),
        candidate_methods=tuple(candidate_methods[:5]),
        last_listed_majors=listed_majors,
        last_listed_programs=listed_programs,
        last_listed_program_parents=listed_program_parents,
        last_listed_methods=listed_methods,
        last_list_count=listed_count,
        previous_intent=analysis.intent,
        current_school=current_school,
        school_scope=school_scope,
        school_mentions=tuple(school_mentions),
        turn_count=current.turn_count + 1,
    )


__all__ = [
    "ADMISSION_SCORE",
    "ADMISSION_SCORE_LOOKUP",
    "APPLICATION_THRESHOLD",
    "APPLICATION_THRESHOLD_LOOKUP",
    "CATALOG_COUNT",
    "CATALOG_LIST",
    "CATALOG_LIST_AND_COUNT",
    "ConversationState",
    "CONTEXT_INHERIT_EXCLUDED",
    "INTENTS",
    "QueryAnalysis",
    "QueryPlan",
    "ROUTER_ONLY_INTENTS",
    "SCORE_ENGINE_INSUFFICIENT_DATA",
    "SCORE_ENGINE_OK",
    "SYSTEM_INTENTS",
    "SUPPLEMENTARY_THRESHOLD",
    "SUPPLEMENTARY_THRESHOLD_LOOKUP",
    "PERSONAL_SCORE_COMPARISON",
    "analyze_question",
    "deterministic_score_comparisons",
    "deterministic_score_evaluation",
    "enrich_analysis_from_evidence",
    "normalize_question",
    "route_question",
    "select_relevant_score_facts",
    "should_inherit_context",
    "unrecognized_major_mention",
    "update_conversation_state",
]
