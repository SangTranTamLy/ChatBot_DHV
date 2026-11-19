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
