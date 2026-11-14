"""Regressions for audit integrity and metrics that cannot hide failed cases."""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from langchain_core.documents import Document

from evaluation.evaluator import EvaluationCase, calculate_retrieval_metrics, evaluate_answers, evaluate_retrieval, load_cases, validate_dataset
from src.data_quality import audit_normalized_rows, normalize_row, normalize_text, row_fingerprint, source_review
from src.diagnostics import check_index, check_local_imports
from src.supabase_auth import _client_options
from src.chatbot.query_analysis import analyze_question
from evaluation.run_evaluation import _where_matches

ROOT = Path(__file__).resolve().parents[1]


def test_canonical_dataset_hash_is_portable_to_git_zip_and_other_platforms(tmp_path):
    from scripts.build_phase5_dataset import write_jsonl
    master = ROOT / "data/evaluation/qa_master_500.jsonl"
    payload = master.read_bytes()
    assert b"\r\n" not in payload
    assert hashlib.sha256(payload).hexdigest() == master.with_suffix(".lock").read_text().strip()
    exported = tmp_path / "canonical.jsonl"
    write_jsonl(exported, [json.loads(line) for line in payload.decode("utf-8").splitlines()])
    assert exported.read_bytes() == payload


def test_canonical_normalization_preserves_original_cells_and_detects_tampering():
    row = {"id": "UQ0001", "tt": "1", "question": "  Học phí\u00a0? ",
           "reference_answer": "12.500.000 đồng\r\n  + phí khác", "source": "Tự làm", "source_excel_row": 3}
    row["source_row_sha256"] = row_fingerprint(row)
    normalized = normalize_row(row)
    assert all(normalized[key] == value for key, value in row.items())
    assert normalized["normalized"]["question"] == "Học phí ?"
    assert normalized["normalized"]["reference_answer"] == "12.500.000 đồng\n+ phí khác"
    assert audit_normalized_rows([normalized], expected_total=1)["valid"]
    normalized["reference_answer"] = "14.500.000 đồng"
    assert not audit_normalized_rows([normalized], expected_total=1)["valid"]


@pytest.mark.parametrize("source,kind", [("Tự làm", "self_authored"), ("old.pdf", "unresolved_local_document"),
    ("https://dhv.edu.vn/admissions", "official_url"), ("https://dhv.edu.vn.attacker.test/", "unverified_url"),
    ("http://dhv.edu.vn/", "unverified_url"), ("https://person@dhv.edu.vn/", "unverified_url")])
def test_source_label_never_claims_reference_answer_verified(source, kind):
    result = source_review(source)
    assert result["kind"] == kind
    assert result["answer_fact_checked"] is False
    assert result["review_required"] is True


def test_all_500_rows_are_normalized_and_original_hashes_match():
    rows = [json.loads(line) for line in (ROOT / "data/evaluation/qa_master_500.jsonl").read_text(encoding="utf-8").splitlines()]
    report = audit_normalized_rows(rows)
    assert report["valid"], report["errors"]
    assert report["total"] == 500


def test_review_200_has_exact_topics_traceable_gold_and_real_dialogues():
    path = ROOT / "evaluation/review_200"
    cases = load_cases(dataset_dir=path)
    assert Counter(case.topic for case in cases) == {"nganh": 40, "hoc_phi": 40, "nhap_hoc": 30, "diem": 30, "hoi_thoai": 20, "diem_san": 40}
    assert sum(case.has_retrieval_gold for case in cases) == 195
    assert all(case.evidence_provenance for case in cases)
    assert all(case.conversation and not case.state for case in cases if case.topic == "hoi_thoai")
    families = [{case.family_id for case in load_cases(split, dataset_dir=path) if case.family_id} for split in ("dev", "holdout")]
    assert not families[0] & families[1]
    assert validate_dataset(dataset_dir=path)["provenance"]["verified_sources"] >= 7


def test_retrieval_cannot_pass_with_same_score_from_wrong_method_or_type():
    case = EvaluationCase(case_id="threshold", question="Điểm sàn THPT?", expected_categories=("nguong_dau_vao",),
                          expected_record_types=("application_threshold",), expected_methods=("thpt",), evidence_contains=("18",))
    for record_type, method in [("admission_score", "thpt"), ("application_threshold", "hoc_ba")]:
        doc = Document(page_content="18 điểm", metadata={"category": "nguong_dau_vao", "record_type": record_type, "method": method})
        assert calculate_retrieval_metrics(case, [doc])["hit_at_k"] == 0


def test_same_score_from_another_major_is_not_relevant_evidence():
    case = EvaluationCase(case_id="major-score", question="Điểm Luật?", expected_categories=("diem_trung_tuyen",),
                          evidence_contains=("20",), retrieval_entities={"major_name": "Luật"})
    wrong = Document(page_content="20 điểm", metadata={"category": "diem_trung_tuyen", "major_name": "Luật kinh tế"})
    assert calculate_retrieval_metrics(case, [wrong])["hit_at_k"] == 0


def test_runtime_errors_remain_in_metric_denominators():
    cases = [EvaluationCase(case_id=str(n), question="học phí", expected_categories=("hoc_phi",), evidence_contains=("100",), answer_contains=("100",)) for n in range(2)]
    def answer(case):
        if case.case_id == "1":
            raise RuntimeError("model unavailable")
        return {"status": "ok", "answer": "100"}
    report = evaluate_answers(cases, answer)
    assert report["metrics"]["cases"] == 2
    assert report["metrics"]["answer_correctness"] == 0.5
    def retrieve(case):
        if case.case_id == "1":
            raise RuntimeError("index unavailable")
        return [Document(page_content="100", metadata={"category": "hoc_phi"})]
    report = evaluate_retrieval(cases, retrieve)
    assert report["metrics"]["eligible_cases"] == 2
    assert report["metrics"]["hit_at_k"] == 0.5


def test_failed_dialogue_setup_is_reported_once_without_crashing_runner(monkeypatch):
    import importlib
    runner = importlib.import_module("evaluation.run_evaluation")
    case = EvaluationCase(case_id="broken-setup", question="Còn học phí?", expected_intent="HOI_HOC_PHI",
                          conversation=({"question": "Mã ngành Luật là gì?", "answer_contains": ["7380101"]},))

    class BrokenService:
        calls = 0

        def ask(self, *_args, **_kwargs):
            self.calls += 1
            raise RuntimeError("unavailable during setup")

    broken = BrokenService()
    monkeypatch.setattr(runner, "ChatService", lambda **_kwargs: broken)
    monkeypatch.setattr(runner, "load_cases", lambda *_args, **_kwargs: (case,))
    monkeypatch.setattr(runner, "_retriever", lambda **_kwargs: object())
    report = runner.run_evaluation()
    assert broken.calls == 1
    assert report["answer"]["metrics"]["cases"] == 1
    assert report["answer"]["metrics"]["answer_correctness"] == 0
    assert "setup turn 1" in report["answer"]["errors"][0]["error"]
    assert report["results"][0]["conversation_setup_passed"] is False


def test_missing_index_check_never_creates_database(tmp_path):
    target = tmp_path / "absent"
    assert check_index(target, "collection", backend="ollama", model="model")["errors"]
    assert not target.exists()


def test_import_audit_detects_missing_relative_module(tmp_path):
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    folder = tmp_path / "src" / "chatbot"
    folder.mkdir(parents=True)
    (folder / "example.py").write_text("from .browser import open_page\n", encoding="utf-8")
    report = check_local_imports(tmp_path)
    assert any("src.chatbot.browser" in error for error in report["errors"])


def test_supabase_recovery_options_match_fragment_callback():
    options = _client_options()
    assert options.flow_type == "implicit"
    assert options.persist_session is False
    assert options.auto_refresh_token is False


@pytest.mark.parametrize("question,intent", [
    ("Khi nhập học có cần mang thư mời nhập học không?", "HOI_HO_SO"),
    ("Nhập học có cần giấy chứng nhận kết quả thi tốt nghiệp THPT không?", "HOI_HO_SO"),
    ("Phí học liệu điện tử khi nhập học là bao nhiêu?", "HOI_HOC_PHI"),
    ("Học phí xét tuyển bổ sung có khác đợt 1 không?", "HOI_HOC_PHI"),
])
def test_specific_document_and_fee_questions_are_not_generic_enrollment(question, intent):
    assert analyze_question(question).intent == intent


def test_offline_filter_checks_every_field_and_supported_operators():
    metadata = {"year": 2026, "category": "nguong_dau_vao", "method": "thpt"}
    assert not _where_matches(metadata, {"year": 2026, "category": "diem_trung_tuyen"})
    assert _where_matches(metadata, {"$and": [{"year": {"$eq": 2026}}, {"method": {"$in": ["thpt"]}}]})
    with pytest.raises(ValueError, match="Unsupported"):
        _where_matches(metadata, {"year": {"$unknown": 2026}})
