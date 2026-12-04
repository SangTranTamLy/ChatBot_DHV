"""P1 answers reproduced against real Qwen on 22/11/2026 (refund, expired round, score + scholarship)."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from src.chatbot.rag_chain import ask_chatbot
from tests.test_task_f import _retriever


class FluentLLM:
    """Answers confidently, like Qwen did, so a reply that reaches the model is visible."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls = 0

    def generate(self, prompt: str) -> str:
        self.calls += 1
        return self.answer


class LiveP1AnswerTests(TestCase):
    def test_withdrawal_refund_is_not_invented(self):
        llm = FluentLLM("Trường Đại học Hùng Vương TP.HCM (DHV) không hỗ trợ hoàn tiền.")
        result = ask_chatbot(
            "Em đã đóng học phí, muốn rút hồ sơ thì có được hoàn tiền không?",
            retriever=_retriever(), llm=llm,
        )
        self.assertNotIn("không hỗ trợ hoàn tiền", result["answer"])
        self.assertIn("hoàn tiền", result["answer"])
        self.assertIn("0287 1000 888", result["answer"])
        self.assertEqual(result["status"], "no_data")
        self.assertEqual(llm.calls, 0)

    def test_tuition_refund_pledge_is_still_answered(self):
        result = ask_chatbot(
            "Học bổng cam kết hoàn học phí áp dụng cho ngành nào?",
            retriever=_retriever(), llm=FluentLLM("X"),
        )
        self.assertNotIn("rút hồ sơ", result["answer"])

    def test_expired_supplementary_round_is_not_reworded_as_open(self):
        llm = FluentLLM("Em có thể tham gia xét tuyển bổ sung của DHV năm 2026.")
        with patch("src.chatbot.year_semantics.datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 22, tzinfo=timezone.utc)
            result = ask_chatbot(
                "Em muốn xét tuyển bổ sung bây giờ còn kịp không ạ?",
                retriever=_retriever(), llm=llm,
            )
        self.assertIn("đã hết hạn", result["answer"])
        self.assertNotIn("có thể tham gia", result["answer"])
        self.assertEqual(llm.calls, 0)

    def test_score_check_survives_a_scholarship_clause(self):
        llm = FluentLLM("### Thông tin liên quan\nAI và IoT ứng dụng\n7480106")
        result = ask_chatbot(
            "Em muốn học CNTT, 18 điểm thi THPT có đậu không và có học bổng không?",
            retriever=_retriever(), llm=llm,
        )
        self.assertIn("bạn nêu là 18, cao hơn hoặc bằng ngưỡng nhận hồ sơ 15", result["answer"])
        self.assertIn("không phải kết luận trúng tuyển", result["answer"])
        self.assertIn("### Học bổng", result["answer"])
        self.assertNotIn("Thông tin liên quan", result["answer"])
        self.assertEqual(llm.calls, 0)

    def test_scholarship_eligibility_with_a_score_stays_one_topic(self):
        result = ask_chatbot(
            "Em 26 điểm thi THPT có đủ điều kiện nhận học bổng không?",
            retriever=_retriever(), llm=FluentLLM("X"),
        )
        self.assertNotIn("không phải kết luận trúng tuyển", result["answer"])
