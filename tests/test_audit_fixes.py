"""Hồi quy cho đợt rà soát: rò rỉ prompt, học bổng theo danh hiệu, định tuyến ý định dự phòng."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from src.chatbot.output_validator import has_prompt_leak, sanitize_answer
from src.chatbot.chat_service import ChatService
from src.chatbot.generation_guards import _is_context_echo
from src.chatbot.output_validator import _contains_numeric_literal
from src.chatbot.query_analysis import analyze_question, route_question, unrecognized_major_mention
from src.chatbot.query_semantics import analyze_fee_request


class PromptLeakTests(unittest.TestCase):
    def test_context_reference_is_detected_and_stripped(self) -> None:
        self.assertTrue(has_prompt_leak("Theo thông tin từ CONTEXT, học phí không tăng."))
        cleaned = sanitize_answer("Theo thông tin từ CONTEXT, học phí không tăng.")
        self.assertNotIn("CONTEXT", cleaned)

    def test_retry_instruction_echo_is_detected_with_or_without_diacritics(self) -> None:
        leaked_prefixes = (
            "BẢN ĐÁP ÁN TRƯỚC ĐÃ BỎ SÓT NỘI DUNG BẮT BUỘC. "
            "Ở lần trả lời này, hãy bao gồm đầy đủ các cụm/tiêu đề sau.",
            "Ban dap an truoc da bo sot noi dung bat buoc; khong bo bat ky muc nao.",
            "Bản đáp án mới: Tổng các khoản cơ bản học kỳ I là 14.250.000 đồng.",
            "BẢN NHÁP CẦN KIỂM TRA: Tổng các khoản cơ bản học kỳ I là 14.250.000 đồng.",
            "CÂU TRẢ LỜI MỚI: Học phí HKI là 12.500.000 đồng.",
        )
        for answer in leaked_prefixes:
            with self.subTest(answer=answer):
                self.assertTrue(has_prompt_leak(answer))


class FallbackIntentTests(unittest.TestCase):
    def test_program_existence_is_not_out_of_scope(self) -> None:
        for question in ("DHV có ngành An ninh mạng không?", "DHV có đào tạo ngành Du lịch không?"):
            with self.subTest(question=question):
                self.assertEqual(analyze_question(question).intent, "HOI_NGANH")

    def test_hsca_routes_to_admission_methods(self) -> None:
        self.assertEqual(
            analyze_question("Em có điểm H-SCA thì DHV có nhận không ạ?").intent,
            "HOI_PHUONG_THUC_XET_TUYEN",
        )

    def test_hoc_ba_which_grades_is_a_method_rule(self) -> None:
        self.assertEqual(
            analyze_question("Xét học bạ năm 2026 lấy điểm của lớp nào vậy ạ?").intent,
            "HOI_PHUONG_THUC_XET_TUYEN",
        )

    def test_unrelated_question_stays_out_of_scope(self) -> None:
        self.assertEqual(analyze_question("hôm nay thời tiết thế nào").intent, "OUT_OF_SCOPE")


class ReviewFeedbackTests(unittest.TestCase):
    def test_unknown_major_is_detected_but_known_or_generic_mentions_are_not(self) -> None:
        self.assertEqual(unrecognized_major_mention("Học phí ngành Y khoa là bao nhiêu?"), "Y khoa")
        self.assertEqual(unrecognized_major_mention("Điểm chuẩn ngành Dược 2026?"), "Dược")
        for question in (
            "Học phí ngành Công nghệ thông tin?",
            "Học phí ngành này là bao nhiêu?",
            "Ngành nào học phí thấp nhất?",
            "Học phí ngành Công nghệ là bao nhiêu?",
            "Ngành được nhiều bạn chọn có điểm chuẩn bao nhiêu?",
        ):
            with self.subTest(question=question):
                self.assertIsNone(unrecognized_major_mention(question))

    def test_supplementary_floor_is_one_issue_not_two(self) -> None:
        analysis = analyze_question("Điểm sàn xét tuyển bổ sung ngành Công nghệ thông tin là bao nhiêu?")
        self.assertEqual(analysis.intent, "HOI_XET_TUYEN_BO_SUNG")
        both = analyze_question("Điểm sàn đợt 1 và điểm xét tuyển bổ sung ngành Luật khác nhau thế nào?")
        self.assertEqual(both.intent, "MULTI_ISSUE")

    def test_service_rejects_empty_and_oversized_questions_without_calling_the_pipeline(self) -> None:
        service = ChatService(retriever=object(), llm=object())
        for question in ("   ", "x" * 2001):
            with self.subTest(length=len(question)):
                self.assertEqual(service.ask(question)["status"], "clarification")

    def test_fee_request_reads_unit_price_first_semester_and_bank_major(self) -> None:
        self.assertEqual(analyze_fee_request("Một tín chỉ ở DHV năm 2026 giá bao nhiêu?").scope, "per_credit")
        self.assertEqual(analyze_fee_request("Tiền học phí kỳ đầu tiên khoảng bao nhiêu?").semester, "HKI")
        self.assertNotEqual(
            analyze_fee_request("Học phí ngành Tài chính ngân hàng năm 2026 là bao nhiêu?").scope, "annual"
        )
        self.assertEqual(analyze_fee_request("Học phí hằng năm là bao nhiêu?").scope, "annual")

    def test_number_at_sentence_end_is_still_a_complete_number(self) -> None:
        self.assertTrue(_contains_numeric_literal("ĐGNL: 600.", "600"))
        self.assertFalse(_contains_numeric_literal("1.600 điểm", "600"))
        self.assertFalse(_contains_numeric_literal("15,5 điểm", "15"))

    def test_law_thpt_floor_and_school_start_routing(self) -> None:
        law = analyze_question("Điểm sàn ngành Luật theo điểm thi tốt nghiệp THPT là bao nhiêu?")
        self.assertIn("nguong_dau_vao", route_question(law).categories)
        self.assertEqual(analyze_question("Ngày tựu trường của tân sinh viên là ngày nào?").intent, "HOI_NHAP_HOC")
        self.assertEqual(analyze_question("Thí sinh trúng tuyển cần làm gì tiếp theo?").intent, "HOI_NHAP_HOC")

    def test_context_echo_rejects_copies_but_keeps_faithful_summaries(self) -> None:
        source = " ".join(f"câu {i} nói về môi trường học tập thực hành tại trường" for i in range(60))
        evidence = SimpleNamespace(context=source, chunks=())
        self.assertTrue(_is_context_echo(source[:1500], evidence))
        words = source.split()
        summary = " ".join(reversed(words[:200]))  # cùng từ vựng, không chép nguyên văn
        self.assertFalse(_is_context_echo(summary, evidence))


if __name__ == "__main__":
    unittest.main()
