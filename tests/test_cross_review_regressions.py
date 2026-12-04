"""Regressions found in the Claude/Codex cross review (2026-11-19)."""

from __future__ import annotations

import unittest

from evaluation.run_evaluation import _retriever
from src.chatbot.chat_service import ChatService


class _NeverGenerate:
    def generate(self, prompt: str) -> str:
        raise AssertionError("verified fee-table answers should not need generation")


class CrossReviewRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = ChatService(retriever=_retriever(), llm=_NeverGenerate())

    def ask(self, question: str, state: object = None) -> dict:
        return self.service.ask(question, conversation_state=state, bypass_cache=True)

    def test_paying_full_percentage_is_not_a_discount(self) -> None:
        answer = str(self.ask("Đóng 100% học phí HK1 DHV thì phải đóng bao nhiêu?")["answer"])
        self.assertIn("12.500.000", answer)
        self.assertNotIn("0 đồng.", answer.replace("000 đồng.", ""))
        self.assertNotIn("Hỗ trợ", answer)

    def test_negated_scholarship_still_pays_in_full(self) -> None:
        answer = str(self.ask("Không được học bổng, đóng 100% học phí HK1 DHV thì phải đóng bao nhiêu?")["answer"])
        self.assertIn("12.500.000", answer)
        self.assertNotIn("Hỗ trợ", answer)

    def test_negation_with_filler_words_still_pays_in_full(self) -> None:
        answer = str(self.ask("Không được học bổng nên đóng 100% học phí HK1 DHV thì phải đóng bao nhiêu?")["answer"])
        self.assertIn("tương đương 12.500.000", answer)
        self.assertNotIn("Hỗ trợ", answer)

    def test_reduced_to_percentage_is_the_payable_share(self) -> None:
        answer = str(self.ask("Học phí HK1 DHV được giảm còn 30% thì phải đóng bao nhiêu?")["answer"])
        self.assertIn("3.750.000", answer)
        self.assertNotIn("8.750.000", answer)

    def test_negated_support_percentage_is_not_a_discount(self) -> None:
        answer = str(self.ask("Không được hỗ trợ 30% học phí HK1 DHV thì phải đóng bao nhiêu?")["answer"])
        self.assertIn("phải đóng đủ học phí chuẩn HK1 năm 2026 là 12.500.000", answer)
        self.assertNotIn("8.750.000", answer)
        self.assertNotIn("3.750.000", answer)

    def test_already_paid_percentage_reports_the_balance(self) -> None:
        answer = str(self.ask("Em đã đóng 30% học phí HK1 DHV thì còn phải đóng bao nhiêu?")["answer"])
        self.assertIn("3.750.000", answer)
        self.assertIn("còn phải đóng là 8.750.000", answer)

    def test_support_with_filler_word_is_a_discount(self) -> None:
        answer = str(self.ask("Học phí HK1 DHV được hỗ trợ đến 70% thì còn đóng bao nhiêu?")["answer"])
        self.assertIn("3.750.000", answer)
        self.assertIn("Hỗ trợ 70%", answer)

    def test_per_credit_confirmation_uses_per_credit_rate(self) -> None:
        wrong = str(self.ask("Học phí mỗi tín chỉ DHV có phải là 12,5 triệu đồng không?")["answer"])
        right = str(self.ask("Học phí mỗi tín chỉ DHV có phải là 1,25 triệu đồng không?")["answer"])
        self.assertTrue(wrong.startswith("Không."), wrong)
        self.assertIn("1.250.000 đồng/tín chỉ", wrong)
        self.assertTrue(right.startswith("Đúng."), right)

    def test_rejecting_school_clarification_does_not_pick_dhv(self) -> None:
        first = self.service.ask("Đại học Hùng Vương có những ngành nào?", bypass_cache=True)
        followup = self.service.ask("Không phải.", conversation_state=first.get("state"), bypass_cache=True)
        self.assertNotEqual((followup.get("state") or {}).get("current_school"), "DHV")

    def test_decimal_support_percentage(self) -> None:
        answer = str(self.ask("Học phí HK1 DHV được hỗ trợ 12,5% thì còn đóng bao nhiêu?")["answer"])
        self.assertIn("12,5%", answer)
        self.assertIn("1.562.500", answer)
        self.assertIn("10.937.500", answer)

    def test_correct_amount_confirmation_is_yes(self) -> None:
        right = str(self.ask("Học phí HKI của DHV có phải là 12,5 triệu đồng không?")["answer"])
        wrong = str(self.ask("Học phí HKI của DHV có phải là 15 triệu đồng không?")["answer"])
        self.assertTrue(right.startswith("Đúng."), right)
        self.assertTrue(wrong.startswith("Không."), wrong)

    def test_total_excluding_named_fee_subtracts_it(self) -> None:
        answer = str(self.ask("Tổng học phí học kỳ I không gồm phí nhập học là bao nhiêu?")["answer"])
        self.assertIn("12.750.000", answer)
        self.assertNotIn("14.250.000", answer)

    def test_followup_total_excluding_named_fee_subtracts_it(self) -> None:
        first_question = "Học phí học kỳ I năm 2026 của DHV bao nhiêu?"
        first = self.ask(first_question)
        followup = self.service.ask(
            "Vậy tổng không gồm phí nhập học là bao nhiêu?",
            conversation_state=first.get("state"),
            conversation_history=[
                {"role": "user", "content": first_question},
                {"role": "assistant", "content": str(first["answer"])},
            ],
            bypass_cache=True,
        )
        self.assertIn("12.750.000", str(followup["answer"]))
        self.assertNotIn("14.250.000", str(followup["answer"]))

    def _followup(self, question: str) -> str:
        first_question = "Học phí học kỳ I năm 2026 của DHV là bao nhiêu?"
        first = self.ask(first_question)
        return str(self.service.ask(
            question,
            conversation_state=first.get("state"),
            conversation_history=[
                {"role": "user", "content": first_question},
                {"role": "assistant", "content": str(first["answer"])},
            ],
            bypass_cache=True,
        )["answer"])

    def test_paid_in_advance_reports_the_balance(self) -> None:
        answer = str(self.ask("Em đã nộp trước 30% học phí HK1 DHV thì còn phải đóng bao nhiêu?")["answer"])
        self.assertIn("còn phải đóng là 8.750.000", answer)

    def test_followup_excluding_two_named_fees_keeps_both_exclusions(self) -> None:
        answer = self._followup(
            "Vậy tổng không gồm phí nhập học và phí kiểm tra năng lực tiếng Anh là bao nhiêu?"
        )
        self.assertIn("12.750.000", answer)
        self.assertNotIn("14.250.000", answer)

    def test_which_admission_methods_question_gets_the_verified_list(self) -> None:
        # The landing-page suggestion sends this wording; it took ~60 s through the model
        # because "theo phương thức nào" was read as a single fact, not the method list.
        class NoModel:
            def generate(self, prompt: str) -> str:
                raise AssertionError("the verified method list needs no model")

        service = ChatService(retriever=_retriever(), llm=NoModel())
        for question in (
            "Năm 2026 DHV xét tuyển theo phương thức nào?",
            "DHV xét tuyển bằng phương thức nào?",
        ):
            with self.subTest(question=question):
                result = service.ask(question, bypass_cache=True)
                self.assertEqual(result["status"], "ok")
                self.assertIn("Xét tuyển kết quả học tập THPT (học bạ)", str(result["answer"]))

    def test_codex_round10_regressions(self) -> None:
        cases = {
            # "những" folds to the same "nhung" as "nhưng"; it introduces the excluded fees here.
            "Tổng học phí học kỳ I DHV không gồm những khoản như phí nhập học và phí học liệu là bao nhiêu?":
                ("12.500.000", "14.250.000"),
            "Tổng học phí học kỳ I DHV không gồm khoản mà trường gọi là phí nhập học là bao nhiêu?":
                ("12.750.000", "14.250.000"),
            # "không" three words before the support word still negates it.
            "Học phí 20 tín chỉ DHV nếu không được trường hỗ trợ 30% thì phải đóng bao nhiêu?":
                ("25.000.000", "17.500.000"),
        }
        for question, (expected, wrong) in cases.items():
            with self.subTest(question=question):
                answer = str(self.ask(question)["answer"])
                self.assertIn(expected, answer)
                self.assertNotIn(wrong, answer)
        for question in (
            "Có phải học phí HKI DHV là 12,5 triệu đồng và không bao gồm phí nhập học không?",
            "Có phải học phí HKI DHV là 12,5 triệu đồng và chưa bao gồm phí nhập học không?",
        ):
            with self.subTest(question=question):
                confirmed = str(self.ask(question)["answer"])
                self.assertTrue(confirmed.startswith("Đúng."), confirmed)

    def test_codex_round11_regressions(self) -> None:
        cases = {
            # "có tính chất" is not a contrast that re-includes a fee.
            "Tổng học phí học kỳ I DHV không gồm những khoản có tính chất như phí nhập học và phí học liệu là bao nhiêu?":
                ("12.500.000", "14.250.000"),
            # A negation in the previous sentence does not negate the support.
            "Em chưa rõ. Nếu được hỗ trợ 30% học phí HK1 DHV thì còn phải đóng bao nhiêu?":
                ("8.750.000", "phải đóng đủ"),
        }
        for question, (expected, wrong) in cases.items():
            with self.subTest(question=question):
                answer = str(self.ask(question)["answer"])
                self.assertIn(expected, answer)
                self.assertNotIn(wrong, answer)

    def test_method_advice_is_not_turned_into_the_method_list(self) -> None:
        from src.chatbot.query_analysis import analyze_question

        for question in (
            "Em nên xét tuyển theo phương thức nào vào DHV nếu chỉ có điểm học bạ?",
            "Với điểm học bạ của em, DHV xét tuyển theo phương thức nào là tốt nhất?",
        ):
            with self.subTest(question=question):
                self.assertNotEqual(analyze_question(question).entities.get("query_mode"), "LIST")

    def test_multi_channel_contact_question_keeps_every_requested_channel(self) -> None:
        class ContactComposer:
            def generate(self, prompt: str) -> str:
                return (
                    "Tổng đài tư vấn tuyển sinh DHV: 0287 1000 888. "
                    "Email liên hệ của DHV: info@dhv.edu.vn, media@dhv.edu.vn."
                )

        for question in (
            "Số điện thoại và email tuyển sinh của DHV là gì?",
            "Cho em xin hotline và mail tuyển sinh của DHV?",
        ):
            with self.subTest(question=question):
                result = ChatService(retriever=_retriever(), llm=ContactComposer()).ask(
                    question, bypass_cache=True
                )
                self.assertIn("0287 1000 888", str(result["answer"]))
                self.assertIn("info@dhv.edu.vn", str(result["answer"]))

    def test_common_questions_with_verified_answers_skip_the_model(self) -> None:
        # Measured with real Qwen: these took 10-104 s (often two model calls) although a
        # verified answer extracted from the sources already existed. Owner chose speed.
        class CountingLLM:
            calls = 0

            def generate(self, prompt: str) -> str:
                CountingLLM.calls += 1
                return "Câu trả lời do mô hình viết lại."

        service = ChatService(retriever=_retriever(), llm=CountingLLM())
        expected = {
            "Phương thức xét tuyển năm 2026": "phương thức",
            "Điều kiện xét tuyển vào DHV?": "tốt nghiệp",
            "Trường có những ngành nào?": "ngành",
            "Học bổng cho thủ khoa là bao nhiêu?": "100%",
            # Contact questions intentionally keep the composer (see rag_chain).
        }
        for question, phrase in expected.items():
            with self.subTest(question=question):
                CountingLLM.calls = 0
                result = service.ask(question, bypass_cache=True)
                self.assertEqual(result["status"], "ok")
                self.assertIn(phrase, str(result["answer"]))
                self.assertEqual(CountingLLM.calls, 0)

    def test_abbreviated_major_score_check_is_answered(self) -> None:
        # "CNTT" is resolved to Công nghệ thông tin but was matched only by its full name.
        answer = str(self.ask("Em được 18 điểm học bạ có đủ vào CNTT không?")["answer"])
        self.assertIn("Công nghệ thông tin", answer)
        self.assertIn("18 điểm", answer)

    def test_review_i1_i2_multi_part_questions(self) -> None:
        class CountingLLM:
            calls = 0

            def generate(self, prompt: str) -> str:
                CountingLLM.calls += 1
                return "x"

        service = ChatService(retriever=_retriever(), llm=CountingLLM())
        # I1: asking for values too does not get a bare name list.
        answer = service.ask("Học bổng tân sinh viên có những loại nào và giá trị bao nhiêu?", bypass_cache=True)["answer"]
        self.assertIn("Học bổng Tài năng", answer)
        self.assertIn("mức hỗ trợ và điều kiện riêng", answer)
        count = service.ask("Có bao nhiêu loại học bổng?", bypass_cache=True)["answer"]
        self.assertNotIn("mức hỗ trợ và điều kiện riêng", count)
        # I2: the refund part is never dropped silently.
        answer = str(service.ask(
            "Nếu thôi học thì có được hoàn học phí không và học phí bao nhiêu?", bypass_cache=True
        )["answer"])
        self.assertIn("chưa nêu chính sách hoàn tiền", answer)

    def test_paid_or_agreed_is_not_read_as_closed(self) -> None:
        # Review C1: "đã đóng"/"đã đồng ý" fold to "da dong" like "closed".
        for question in (
            "Em đã đồng ý nhập học, hồ sơ nhập học gồm gì?",
            "Em đã đóng tiền nhập học rồi thì cần nộp hồ sơ gì?",
        ):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertFalse(result.get("temporal_checked"))
                self.assertNotIn("còn nhận hồ sơ", str(result["answer"]))

    def test_score_comparison_answer_skips_the_model(self) -> None:
        # The comparison is computed from verified scores; Qwen was called twice, both drafts
        # were rejected, and the user waited 12-51 s for the same computed answer.
        class CountingLLM:
            calls = 0

            def generate(self, prompt: str) -> str:
                CountingLLM.calls += 1
                return "Bạn chắc chắn đủ điều kiện trúng tuyển."

        result = ChatService(retriever=_retriever(), llm=CountingLLM()).ask(
            "Em được 18 điểm học bạ có đủ vào CNTT không?", bypass_cache=True
        )
        self.assertIn("18 điểm", str(result["answer"]))
        self.assertEqual(CountingLLM.calls, 0)

    def test_is_the_supplementary_round_still_open_checks_the_date(self) -> None:
        # The deadline (21/8/2026) has passed, so the answer is the same for any later day.
        for question in ("Đợt xét tuyển bổ sung còn mở không?", "Đợt xét tuyển bổ sung còn hạn không?"):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertTrue(result.get("temporal_checked"))
                self.assertIn("đã hết hạn ngày 21/08/2026", str(result["answer"]))

    def test_complete_precomputed_answer_skips_the_model(self) -> None:
        class CountingLLM:
            calls = 0

            def generate(self, prompt: str) -> str:
                CountingLLM.calls += 1
                return "Câu trả lời do mô hình viết lại."

        service = ChatService(retriever=_retriever(), llm=CountingLLM())
        result = service.ask("Học phí ngành CNTT năm 2026 là bao nhiêu?", bypass_cache=True)
        self.assertEqual(result["status"], "ok")
        self.assertIn("1.250.000", str(result["answer"]))
        self.assertEqual(CountingLLM.calls, 0)

    def test_other_school_after_ambiguous_school_is_not_confirmation(self) -> None:
        first = self.service.ask("Đại học Hùng Vương có những ngành nào?", bypass_cache=True)
        followup = self.service.ask(
            "Đại học FPT học phí mỗi tín chỉ bao nhiêu?",
            conversation_state=first.get("state"),
            bypass_cache=True,
        )
        self.assertNotIn("1.250.000", str(followup["answer"]))
        self.assertNotEqual((followup.get("state") or {}).get("current_school"), "DHV")


if __name__ == "__main__":
    unittest.main()
