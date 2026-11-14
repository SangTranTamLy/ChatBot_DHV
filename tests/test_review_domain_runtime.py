"""Run reviewer boundary cases through real corpus retrieval and composition."""

import pytest
from langchain_core.documents import Document

from evaluation.run_evaluation import EvidenceEchoLLM, OfflineCorpusStore, _retriever
from src.chatbot.chat_service import ChatService
from src.chatbot.evidence import EvidenceBundle
from src.chatbot.output_validator import _extract_method_value, _score_mapping_failure
from src.chatbot.query_analysis import analyze_question


@pytest.fixture(scope="module")
def service():
    return ChatService(retriever=_retriever(), llm=EvidenceEchoLLM())


def test_named_invitation_document_preserves_the_published_alternative(service):
    result = service.ask("Khi nhập học có cần mang thư mời nhập học không?")
    assert result["status"] == "ok"
    assert "Thư mời nhập học" in result["answer"]
    assert "hoặc tin nhắn Zalo" in result["answer"]


def test_directory_existence_cannot_be_negated_by_generation():
    class DirectoryRetriever:
        def retrieve(self, *_args, **_kwargs):
            return [Document(
                page_content="Viện Liên kết Giáo dục và Đào tạo từ xa\nWebsite: https://epdl.dhv.edu.vn/",
                metadata={"title": "Danh bạ đơn vị DHV", "category": "thong_tin_truong", "year": 2026,
                          "status": "verified", "verification_status": "verified", "school_code": "DHV",
                          "source_url": "https://epdl.dhv.edu.vn/", "chunk_id": "directory-regression"},
            )]

    class UnfaithfulLLM:
        calls = 0

        def generate(self, *_args, **_kwargs):
            self.calls += 1
            return "DHV chưa có thông tin chính thức về đào tạo từ xa."

    llm = UnfaithfulLLM()
    service = ChatService(retriever=DirectoryRetriever(), llm=llm)
    result = service.ask("DHV có đào tạo từ xa không?")
    assert result["status"] == "ok"
    assert "Viện Liên kết Giáo dục và Đào tạo từ xa" in result["answer"]
    assert "chưa kết luận về chương trình" in result["answer"]
    assert result["trace"]["deterministic_branch"] == "verified_school_unit"
    assert llm.calls == 0


def test_law_threshold_and_admission_score_are_different_facts(service):
    floor = service.ask("Điểm sàn ngành Luật theo THPT năm 2026 là bao nhiêu?")
    admission = service.ask("Điểm trúng tuyển ngành Luật đợt 1 theo THPT năm 2026 là bao nhiêu?")
    assert floor["status"] == admission["status"] == "ok"
    assert "18" in floor["answer"] and "20 điểm" not in floor["answer"]
    assert "20" in admission["answer"]
    assert floor["trace"]["entities"]["score_type"] == "application_threshold"
    assert admission["trace"]["entities"]["score_type"] == "admission_score"


@pytest.mark.parametrize("method,value", [("THPT", "15"), ("học bạ", "18"), ("đánh giá năng lực", "600")])
def test_verified_score_lookup_cannot_be_rewritten_by_the_model(method, value):
    class WrongMethodLLM:
        calls = 0

        def generate(self, *_args, **_kwargs):
            self.calls += 1
            return "Điểm trúng tuyển ngành Công nghệ thông tin theo học bạ là 15 điểm."

    llm = WrongMethodLLM()
    service = ChatService(retriever=_retriever(), llm=llm)
    result = service.ask(f"Điểm trúng tuyển ngành Công nghệ thông tin đợt 1 theo {method} năm 2026 là bao nhiêu?")
    assert result["status"] == "ok"
    assert f"{value} điểm" in result["answer"]
    assert result["sources"]
    assert llm.calls == 0


def test_score_validator_does_not_accept_thpt_value_for_transcript_admission():
    question = "Điểm trúng tuyển ngành Công nghệ thông tin theo học bạ năm 2026?"
    evidence = EvidenceBundle(chunks=(), context="", sources=(), score_facts=tuple(
        {"major_name": "Công nghệ thông tin", "major_code": "7480201", "score_type": "admission_score",
         "method": method, "raw_value": value, "status": "verified"}
        for method, value in [("thpt", "15"), ("hoc_ba", "18"), ("dgnl", "600")]
    ))
    analysis = analyze_question(question)
    bad_answer = "Điểm trúng tuyển ngành Công nghệ thông tin theo học bạ là 15 điểm."
    assert _score_mapping_failure(bad_answer, evidence, question, analysis) == "wrong_admission_mapping"
    assert _score_mapping_failure(bad_answer.replace("15", "18"), evidence, question, analysis) == ""


@pytest.mark.parametrize("year", [2025, 2026, 2027])
def test_admission_year_is_not_a_dgnl_student_score(year):
    question = f"Điểm trúng tuyển CNTT theo đánh giá năng lực năm {year} là bao nhiêu?"
    assert not analyze_question(question).entities.get("student_scores")
    actual_score = analyze_question(f"Em được 720 điểm ĐGNL, xét tuyển CNTT năm {year} thế nào?")
    assert actual_score.entities["student_scores"]["dgnl"] == 720


@pytest.mark.parametrize("answer", ["Học bạ: 22,5 điểm; thi tốt nghiệp THPT: 15 điểm.",
                                    "22,5 điểm theo học bạ, 15 điểm theo thi tốt nghiệp THPT.",
                                    "Học bạ: 22.5 điểm; thi tốt nghiệp THPT: 15 điểm."])
def test_decimal_separator_does_not_split_score_from_method(answer):
    assert float(_extract_method_value(answer, "hoc_ba").replace(",", ".")) == 22.5
    assert _extract_method_value(answer, "thpt") == "15"
    question = "Điểm trúng tuyển ngành Tâm lý học theo học bạ?"
    evidence = EvidenceBundle(chunks=(), context="", sources=(), score_facts=({
        "major_name": "Tâm lý học", "method": "hoc_ba", "raw_value": "22,5",
        "score_type": "admission_score", "status": "verified",
    },))
    assert _score_mapping_failure(answer, evidence, question, analyze_question(question)) == ""


def test_published_fractional_transcript_score_remains_answerable(service):
    result = service.ask("Điểm trúng tuyển ngành Tâm lý học theo học bạ năm 2026 là bao nhiêu?")
    assert result["status"] == "ok"
    assert "22,5 điểm" in result["answer"]
    assert result["trace"]["deterministic_validation"]["status"] == "ok"


def test_threshold_followup_keeps_summary_when_individual_major_row_is_absent():
    _retriever()
    documents = [doc for doc in OfflineCorpusStore.chunks if
                 doc.metadata.get("record_type") == "major_catalog_summary" or
                 (doc.metadata.get("record_type") == "application_threshold"
                  and not doc.metadata.get("major_name") and doc.metadata.get("method") in {"thpt", "dgnl"})]
    assert any(doc.metadata.get("record_type") == "major_catalog_summary" for doc in documents)

    class SummaryAndThresholdRetriever:
        def retrieve(self, *_args, **_kwargs):
            return documents

    service = ChatService(retriever=SummaryAndThresholdRetriever(), llm=EvidenceEchoLLM())
    question = "Mã ngành Quản trị kinh doanh của DHV là gì?"
    setup = service.ask(question)
    assert "7340101" in setup["answer"]
    result = service.ask("Thế điểm sàn ngành đó theo điểm thi THPT là bao nhiêu?",
        conversation_state=setup["state"], conversation_history=[
            {"role": "user", "content": question}, {"role": "assistant", "content": setup["answer"]}])
    assert result["status"] == "ok"
    assert "15" in result["answer"]
    assert any("Quản trị kinh doanh" in item.get("matched_entities", [])
               for item in result["trace"]["evidence_selection"]["selected"])


def test_unknown_major_does_not_receive_general_tuition(service):
    result = service.ask("Học phí ngành Y khoa tại DHV năm 2026?")
    assert "không tìm thấy ngành" in result["answer"]
    assert "1.250.000" not in result["answer"]


def test_supplementary_tuition_is_not_free_application(service):
    result = service.ask("Học phí xét tuyển bổ sung có khác đợt 1 không?")
    assert result["trace"]["intent"] == "HOI_HOC_PHI"
    assert result["status"] == "ok"
    assert "bảng học phí riêng" in result["answer"]
    assert "1.250.000" in result["answer"]
    assert "miễn học phí" not in result["answer"].casefold()
    assert "chưa" in result["answer"].casefold()


def test_supplementary_registration_fee_does_not_turn_into_deadline(service):
    result = service.ask("Lệ phí xét tuyển bổ sung là bao nhiêu?")
    assert result["status"] == "ok"
    assert "miễn phí xét tuyển" in result["answer"]
    assert "Hạn xét tuyển" not in result["answer"]


def test_fee_totals_keep_optional_english_separate_through_real_turns(service):
    state = None
    history = []
    questions = ["Học phí ngành CNTT bao nhiêu?", "Vậy học kỳ I đóng bao nhiêu?",
                 "Nếu thêm các khoản khác thì sao?", "Vậy tổng là bao nhiêu?", "Nếu không kiểm tra tiếng Anh thì sao?"]
    results = []
    for question in questions:
        result = service.ask(question, conversation_state=state, conversation_history=history)
        assert result["status"] == "ok", result["answer"]
        state = result["state"]
        history.extend([{"role": "user", "content": question}, {"role": "assistant", "content": result["answer"]}])
        results.append(result)
    assert "1.250.000" in results[0]["answer"]
    assert "12.500.000" in results[1]["answer"]
    assert "14.250.000" in results[3]["answer"] and "14.500.000" in results[3]["answer"]
    assert "14.250.000" in results[4]["answer"] and "14.500.000" not in results[4]["answer"]
