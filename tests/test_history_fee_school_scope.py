"""Fee follow-ups preserve the requested school and credit-based calculation."""

from unittest import TestCase

from evaluation.run_evaluation import _retriever
from src.chatbot.chat_service import ChatService
from src.chatbot.history_context import resolve_history_question
from src.chatbot.scope_guard import detect_target_school
from src.config.settings import settings


HISTORY = (
    {"role": "user", "content": "Học phí học kỳ I DHV năm 2026 bao nhiêu?"},
    {
        "role": "assistant",
        "content": "Học phí HKI năm 2026 của DHV là 12.500.000 đồng cho 10 tín chỉ. "
        "Đơn giá là 1.250.000 đồng/tín chỉ.",
    },
)


class _NoGeneration:
    def generate(self, prompt):
        return ""


class FeeHistoryScopeTests(TestCase):
    def resolve(self, question):
        return resolve_history_question(
            question, HISTORY, settings_obj=settings, llm=_NoGeneration()
        )

    def test_named_other_mixed_and_ambiguous_schools_are_not_replaced(self):
        cases = (
            ("Vậy tổng học phí học kỳ I của Đại học FPT là bao nhiêu?", "OTHER_SCHOOL"),
            ("Vậy tổng học phí DHV và Đại học FPT là bao nhiêu?", "MIXED"),
            ("Vậy tổng học phí Đại học Hùng Vương là bao nhiêu?", "AMBIGUOUS"),
        )
        for question, school in cases:
            with self.subTest(question=question):
                resolution = self.resolve(question)
                self.assertEqual(resolution.question, question)
                self.assertEqual(detect_target_school(resolution.question)["target_school"], school)

    def test_other_school_is_preserved_even_with_credit_and_optional_fee_constraints(self):
        question = "Vậy tổng học phí 20 tín chỉ Đại học FPT, không gồm kiểm tra tiếng Anh, là bao nhiêu?"
        self.assertEqual(self.resolve(question).question, question)

    def test_credit_calculation_keeps_the_question_and_inherits_only_the_year(self):
        question = "Vậy tổng học phí cho 20 tín chỉ là bao nhiêu?"
        resolution = self.resolve(question)
        self.assertIn(question, resolution.question)
        self.assertIn("2026", resolution.question)
        self.assertNotIn("học kỳ I", resolution.question)

    def test_explicit_credit_year_and_semester_are_preserved(self):
        question = "Vậy tổng học phí cho 20 tín chỉ học kỳ II năm 2027 là bao nhiêu?"
        resolution = self.resolve(question)
        self.assertIn(question, resolution.question)
        self.assertNotIn("2026", resolution.question)

    def test_credit_constraints_survive_optional_fee_and_discount_markers(self):
        for question in (
            "Vậy tổng học phí 20 tín chỉ không gồm phí kiểm tra tiếng Anh là bao nhiêu?",
            "Vậy tổng học phí 20 tín chỉ nếu được hỗ trợ 12,5% là bao nhiêu?",
        ):
            with self.subTest(question=question):
                self.assertIn(question, self.resolve(question).question)

    def test_short_credit_followup_inherits_the_fee_topic(self):
        for question in ("Vậy 20 tín chỉ thì sao?", "Con 15 tin chi thi sao?"):
            with self.subTest(question=question):
                resolution = self.resolve(question)
                self.assertEqual(resolution.method, "fee_history_resolution")
                self.assertIn(question, resolution.question)
                self.assertIn("Học phí", resolution.question)

    def test_short_credit_question_does_not_inherit_a_fee_topic_from_unrelated_history(self):
        question = "Vậy 20 tín chỉ thì sao?"
        history = (
            {"role": "user", "content": "Hồ sơ nhập học cần gì?"},
            {"role": "assistant", "content": "Hồ sơ nhập học cần học bạ và căn cước."},
        )
        resolution = resolve_history_question(
            question, history, settings_obj=settings, llm=_NoGeneration()
        )
        self.assertEqual(resolution.question, question)
        self.assertEqual(resolution.method, "independent_question")

    def test_phu_tho_qualified_hung_vuong_names_are_external(self):
        for question in (
            "Còn Đại học Hùng Vương ở Phú Thọ thì sao?",
            "Con Dai hoc Hung Vuong o Phu Tho thi sao?",
            "Đại học Hùng Vương tại Phú Thọ học phí bao nhiêu?",
            "Đại học Hùng Vương (Phú Thọ) có những ngành nào?",
        ):
            with self.subTest(question=question):
                school = detect_target_school(question)
                self.assertEqual(school["target_school"], "OTHER_SCHOOL")
                self.assertNotIn("Hùng Vương", school["school_mentions"])

    def test_phu_tho_qualification_preserves_other_scope_distinctions(self):
        for question, expected in (
            ("Học phí Đại học Hùng Vương bao nhiêu?", "AMBIGUOUS"),
            ("Học phí Đại học Hùng Vương TP.HCM bao nhiêu?", "DHV"),
            ("Em ở Phú Thọ, học phí DHV bao nhiêu?", "DHV"),
            ("Em ở Phú Thọ, học phí Đại học Hùng Vương bao nhiêu?", "AMBIGUOUS"),
            ("So sánh DHV và Đại học Hùng Vương ở Phú Thọ", "MIXED"),
            ("DHV hợp tác với Đại học Hùng Vương ở Phú Thọ không?", "DHV"),
        ):
            with self.subTest(question=question):
                self.assertEqual(detect_target_school(question)["target_school"], expected)


class FeeHistoryServiceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = ChatService(retriever=_retriever(), llm=_NoGeneration())

    def ask(self, question):
        return self.service.ask(question, conversation_history=HISTORY, bypass_cache=True)

    def test_other_school_followup_is_refused(self):
        result = self.ask("Vậy tổng học phí học kỳ I của Đại học FPT là bao nhiêu?")
        self.assertEqual(result["status"], "out_of_scope")
        self.assertEqual(result["sources"], [])
        self.assertNotIn("14.250.000", result["answer"])

    def test_twenty_credits_uses_the_rate_instead_of_the_fixed_semester_total(self):
        result = self.ask("Vậy tổng học phí cho 20 tín chỉ là bao nhiêu?")
        self.assertEqual(result["status"], "ok")
        self.assertIn("20 tín chỉ", result["answer"])
        self.assertIn("25.000.000", result["answer"])
        self.assertNotIn("14.250.000", result["answer"])
        self.assertNotIn("14.500.000", result["answer"])

    def test_explicit_dhv_credit_followup_still_calculates_tuition(self):
        result = self.ask("Vậy tổng học phí DHV cho 15 tín chỉ là bao nhiêu?")
        self.assertEqual(result["status"], "ok")
        self.assertIn("18.750.000", result["answer"])

    def test_unqualified_total_keeps_existing_fee_table_behavior(self):
        result = self.ask("Vậy tổng là bao nhiêu?")
        self.assertEqual(result["status"], "ok")
        self.assertIn("14.250.000", result["answer"])
        self.assertIn("14.500.000", result["answer"])

    def test_ui_style_history_and_state_preserve_credit_count_then_school_switch(self):
        history = []
        state = None
        for question, expected_status, expected_amount in (
            (HISTORY[0]["content"], "ok", "12.500.000"),
            ("Vậy tổng học phí cho 20 tín chỉ là bao nhiêu?", "ok", "25.000.000"),
            ("Vậy tổng học phí học kỳ I của Đại học FPT là bao nhiêu?", "out_of_scope", None),
        ):
            result = self.service.ask(
                question, conversation_state=state, conversation_history=history,
                bypass_cache=True,
            )
            self.assertEqual(result["status"], expected_status, result["answer"])
            if expected_amount:
                self.assertIn(expected_amount, result["answer"])
            else:
                self.assertEqual(result["sources"], [])
                self.assertEqual(result["state"]["current_school"], "OTHER_SCHOOL")
            state = result["state"]
            history.extend((
                {"role": "user", "content": question},
                {"role": "assistant", "content": result["answer"]},
            ))

    def test_short_credit_followups_calculate_with_history_and_state(self):
        question = "Học phí học kỳ I năm 2026 của DHV là bao nhiêu?"
        first = self.service.ask(question, bypass_cache=True)
        history = (
            {"role": "user", "content": question},
            {"role": "assistant", "content": first["answer"]},
        )
        for followup, expected_amount in (
            ("Vậy 20 tín chỉ thì sao?", "25.000.000"),
            ("Con 15 tin chi thi sao?", "18.750.000"),
        ):
            with self.subTest(followup=followup):
                result = self.service.ask(
                    followup, conversation_history=history,
                    conversation_state=first["state"], bypass_cache=True,
                )
                self.assertEqual(result["status"], "ok", result["answer"])
                self.assertIn(expected_amount, result["answer"])
                self.assertNotIn("14.250.000", result["answer"])

    def test_money_to_credit_followup_preserves_the_reverse_calculation(self):
        question = "Học phí học kỳ I năm 2026 của DHV là bao nhiêu?"
        first = self.service.ask(question, bypass_cache=True)
        history = (
            {"role": "user", "content": question},
            {"role": "assistant", "content": first["answer"]},
        )
        for followup, expected_credits in (
            ("Vậy 12,5 triệu là bao nhiêu tín chỉ?", "10 tín chỉ"),
            ("Vay 12,5 trieu la bao nhieu tin chi?", "10 tín chỉ"),
            ("Vậy 18.750.000 đồng là bao nhiêu tín chỉ?", "15 tín chỉ"),
        ):
            with self.subTest(followup=followup):
                result = self.service.ask(
                    followup, conversation_history=history,
                    conversation_state=first["state"], bypass_cache=True,
                )
                self.assertEqual(result["status"], "ok", result["answer"])
                self.assertIn("1.250.000 đồng/tín chỉ", result["answer"])
                self.assertIn(f"tương ứng {expected_credits}", result["answer"])
                resolved = result["trace"]["history_resolution"]["resolved_question"]
                self.assertIn(followup, resolved)
                self.assertIn("2026", resolved)

    def test_phu_tho_school_followup_is_refused_after_dhv_or_ambiguous_school(self):
        for question in (
            "Học phí học kỳ I năm 2026 của DHV là bao nhiêu?",
            "Đại học Hùng Vương có những ngành nào?",
        ):
            with self.subTest(question=question):
                first = self.service.ask(question, bypass_cache=True)
                result = self.service.ask(
                    "Còn Đại học Hùng Vương ở Phú Thọ thì sao?",
                    conversation_state=first["state"],
                    conversation_history=(
                        {"role": "user", "content": question},
                        {"role": "assistant", "content": first["answer"]},
                    ),
                    bypass_cache=True,
                )
                self.assertEqual(result["status"], "out_of_scope", result["answer"])
                self.assertEqual(result["state"]["current_school"], "OTHER_SCHOOL")
                self.assertEqual(result["sources"], [])
                self.assertEqual(result["trace"]["retrieval_calls"], 0)
