"""Headless UI regression tests for the Task D Streamlit entry point."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from uuid import uuid4

from streamlit.testing.v1 import AppTest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "app.py"
_TEST_TEMP_ROOT = PROJECT_ROOT / ".qa_tmp"
_TEST_TEMP_ROOT.mkdir(parents=True, exist_ok=True)


def _signed_in_app() -> AppTest:
    at = AppTest.from_file(str(APP_PATH))
    at.session_state["account_page"] = "chat"
    at.session_state["auth_user"] = {
        "id": f"test-user-{uuid4()}",
        "name": "Test User",
        "email": "test@example.com",
    }
    # init_auth signs out a user that has no tokens.
    at.session_state["auth_tokens"] = {"access_token": "a", "refresh_token": "r", "expires_at": 4_000_000_000}
    # Initialise Streamlit's owner state before tests seed an existing conversation.
    return at.run(timeout=30)


def _app() -> AppTest:
    return _signed_in_app()


class StreamlitAppTests(unittest.TestCase):
    def setUp(self) -> None:
        history_directory = tempfile.TemporaryDirectory(dir=_TEST_TEMP_ROOT)
        self.addCleanup(history_directory.cleanup)
        history_env = patch.dict(
            os.environ,
            {"CHAT_HISTORY_PATH": str(Path(history_directory.name) / "history.json")},
        )
        history_env.start()
        self.addCleanup(history_env.stop)

    def test_major_list_renders_as_table_without_changing_history(self):
        answer = ("Các ngành đào tạo:\n\n"
                  "1. Kỹ thuật máy tính — mã ngành 7480106\n\n"
                  "2. Trí tuệ nhân tạo — mã ngành 7480107\n\n"
                  "Bạn muốn tìm hiểu ngành nào?")
        at = _signed_in_app()
        at.session_state["messages"] = [{"role": "assistant", "content": answer}]
        at.run(timeout=30)
        self.assertFalse(at.exception)
        rendered = "\n".join(element.value for element in at.markdown)
        self.assertIn("| STT | Ngành đào tạo | Mã ngành |", rendered)
        self.assertIn("| 1 | Kỹ thuật máy tính | 7480106 |", rendered)
        self.assertIn("| 2 | Trí tuệ nhân tạo | 7480107 |", rendered)
        self.assertIn("Bạn muốn tìm hiểu ngành nào?", rendered)
        self.assertNotIn("1. Kỹ thuật máy tính —", rendered)
        self.assertEqual(at.session_state["messages"][0]["content"], answer)

    def test_sidebar_lists_saved_chats_and_active_chat_hides_welcome(self):
        at = _signed_in_app()
        now = datetime.now()
        at.session_state["chats"] = {
            1: {"messages": [{"role": "user", "content": "Câu hỏi hôm nay"}],
                "conversation_state": {}, "updated_at": now.isoformat()},
            2: {"messages": [{"role": "user", "content": "Câu hỏi hôm qua"}],
                "conversation_state": {}, "updated_at": (now - timedelta(days=1)).isoformat()},
        }
        at.run(timeout=30)
        self.assertFalse(at.exception)
        labels = [button.label for button in at.button]
        self.assertIn("Câu hỏi hôm nay", labels)
        self.assertIn("Câu hỏi hôm qua", labels)
        at.button(key="sidebar_chat_2").click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["messages"][0]["content"], "Câu hỏi hôm qua")
        self.assertEqual(len(at.title), 0)
        self.assertFalse(any(button.key.startswith("chat_suggestion_") for button in at.button))

    def test_pending_answer_hides_faded_leftovers_of_the_previous_screen(self):
        at = _signed_in_app()
        # Streamlit 1.66 main area; a wrong container name silently hides nothing.
        hide_rule = '[data-testid="stMainBlockContainer"] [data-stale="true"]'
        self.assertFalse(any(hide_rule in str(node.value) for node in at.get("html")))
        # A screen rendered while an answer is still being produced (AppTest would
        # otherwise follow the reruns to the finished, idle screen).
        at.session_state["messages"] = [{"role": "user", "content": "học bổng học phí"}]
        at.session_state["chat_request_in_progress"] = True
        at.session_state["chat_request_phase"] = "processing"
        at.run(timeout=30)
        self.assertFalse(at.exception)
        self.assertTrue(any(hide_rule in str(node.value) for node in at.get("html")))

    def test_ui_passes_previous_questions_and_answers_to_backend(self):
        previous = [
            {"role": "user", "content": "Hồ sơ nhập học cần gì?"},
            {"role": "assistant", "content": "Bạn mang học bạ và căn cước.", "status": "ok"},
        ]
        at = _signed_in_app()
        at.session_state["messages"] = previous.copy()
        with patch("src.chatbot.chat_service.ask_chatbot", return_value={"answer": "Bạn mang bản gốc nhé.", "status": "ok"}) as backend:
            at.run(timeout=30)
            at.chat_input[0].set_value("Cần mang gì?").run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(backend.call_args.kwargs["conversation_history"][:2], previous)

    def test_empty_state_has_welcome_quick_questions_chat_input_and_privacy_notice(self) -> None:
        at = _app()
        self.assertFalse(at.exception)
        self.assertTrue(any("Chọn hướng đi của" in element.proto.body and "DHV." in element.proto.body for element in at.get("html")))
        self.assertEqual(len(at.chat_message), 0)
        self.assertEqual(len(at.chat_input), 1)
        labels = [button.label for button in at.button]
        for label in ("Cuộc trò chuyện mới", "Học phí ngành CNTT năm 2026 là bao nhiêu?", "Điều kiện xét tuyển vào DHV?", "Phương thức xét tuyển năm 2026"):
            self.assertIn(label, labels)
        self.assertTrue(any("Cổng tuyển sinh DHV" in element.value for element in at.caption))

    def test_chat_css_hides_detached_stale_elements_after_conversation_mounts(self) -> None:
        css = (PROJECT_ROOT / "assets" / "chat.css").read_text(encoding="utf-8")

        self.assertIn(
            '[data-testid="stApp"]:has(.st-key-conversation_layout) '
            ".st-key-chat_landing_reference",
            css,
        )
        self.assertIn(
            '[data-testid="stElementContainer"][data-stale="true"]',
            css,
        )
        self.assertIn(".st-key-landing_details_reference", css)

    def test_new_chat_clears_context_and_saved_chat_restores_its_own_state(self) -> None:
        at = _signed_in_app()
        messages = [{"role": "user", "content": "Hồ sơ cần gì?"},
                    {"role": "assistant", "content": "Bạn mang học bạ.", "status": "ok"}]
        state = {"previous_intent": "HOI_HO_SO", "current_year": 2026}
        at.session_state["messages"] = messages.copy()
        at.session_state["conversation_state"] = state.copy()
        at.run(timeout=30)
        at.button(key="new_chat").click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["messages"], [])
        self.assertIsNone(at.session_state["conversation_state"]["previous_intent"])
        at.button(key="sidebar_chat_0").click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["messages"], messages)
        self.assertEqual(at.session_state["conversation_state"], state)

    def test_table_answer_uses_only_a_bordered_table_container(self) -> None:
        table = "| Tiêu chí | Giá trị |\n|---|---|\n| Mã ngành | 7480201 |"
        at = _signed_in_app()
        at.session_state["messages"] = [
            {"role": "user", "content": "Mã ngành là gì?"},
            {
                "role": "assistant",
                "content": f"Thông tin đã ghi nhận:\n\n{table}\n\nCác dòng trên không phải kết luận trúng tuyển.",
                "status": "ok",
            },
        ]
        at.run(timeout=30)

        self.assertFalse(at.exception)
        self.assertTrue(any(element.value == table for element in at.markdown))
        self.assertTrue(
            any(element.value == "Thông tin đã ghi nhận:" for element in at.markdown)
        )
        self.assertTrue(
            any(
                element.value == "Các dòng trên không phải kết luận trúng tuyển."
                for element in at.markdown
            )
        )

    def test_chat_input_persists_history_and_handles_out_of_scope(self) -> None:
        at = _app()

        at.chat_input[0].set_value("Thời tiết hôm nay?").run(timeout=30)

        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["state"], at.session_state["conversation_state"])
        self.assertEqual(
            at.session_state["messages"][-2:],
            [
                {"role": "user", "content": "Thời tiết hôm nay?"},
                {
                    "role": "assistant",
                    "content": (
                        "Tôi không thể trả lời câu hỏi này vì nội dung không nằm trong "
                        "phạm vi tuyển sinh của Trường Đại học Hùng Vương TP.HCM. Tôi "
                        "chỉ hỗ trợ các câu hỏi liên quan đến tuyển sinh của trường."
                    ),
                    "status": "out_of_scope",
                    "suggested_questions": [
                        "DHV hiện có những ngành đào tạo nào năm 2026?",
                        "Các phương thức xét tuyển DHV năm 2026 gồm những gì?",
                        "Học phí và học bổng DHV năm 2026 có thông tin gì?",
                    ],
                },
            ],
        )
        self.assertTrue(
            any("chỉ hỗ trợ các câu hỏi liên quan" in element.value for element in at.markdown)
        )
        self.assertEqual(at.session_state["state"], at.session_state["conversation_state"])
        self.assertEqual(len(at.pills), 0)
        self.assertEqual(
            [button.label for button in at.button if button.key.startswith("answer_followup_")],
            [
                "DHV hiện có những ngành đào tạo nào năm 2026?",
                "Các phương thức xét tuyển DHV năm 2026 gồm những gì?",
                "Học phí và học bổng DHV năm 2026 có thông tin gì?",
            ],
        )

    def test_starter_question_sends_its_full_query_to_chat_service(self) -> None:
        with patch(
            "src.chatbot.chat_service.ask_chatbot",
            return_value={
                "answer": "Học phí theo dữ liệu DHV.",
                "status": "ok",
                "related_questions": [
                    "Học phí ngành Công nghệ thông tin năm 2026 bao nhiêu?",
                    "DHV có những học bổng nào cho tân sinh viên 2026?",
                    "Học phí học kỳ I DHV 2026 gồm những khoản nào?",
                    "Cách đóng học phí tại DHV như thế nào?",
                ],
            },
        ) as ask_chatbot:
            at = _app()
            next(button for button in at.button if button.label == "Học phí ngành CNTT năm 2026 là bao nhiêu?").click().run(timeout=30)

        self.assertFalse(at.exception)
        self.assertEqual(
            at.session_state["messages"][-2:],
            [
                {"role": "user", "content": "Học phí ngành Công nghệ thông tin năm 2026 bao nhiêu?"},
                {
                    "role": "assistant",
                    "content": "Học phí theo dữ liệu DHV.",
                    "status": "ok",
                    "suggested_questions": [
                        "DHV có những học bổng nào cho tân sinh viên 2026?",
                        "Học phí học kỳ I DHV 2026 gồm những khoản nào?",
                        "Cách đóng học phí tại DHV như thế nào?",
                    ],
                },
            ],
        )
        self.assertEqual(ask_chatbot.call_args.args[0], "Học phí ngành Công nghệ thông tin năm 2026 bao nhiêu?")
        self.assertEqual(
            [button.label for button in at.button if button.key.startswith("answer_followup_")],
            [
                "DHV có những học bổng nào cho tân sinh viên 2026?",
                "Học phí học kỳ I DHV 2026 gồm những khoản nào?",
                "Cách đóng học phí tại DHV như thế nào?",
            ],
        )
        self.assertEqual(len(at.pills), 0)

    def test_followups_avoid_the_recent_question_and_shown_suggestions(self) -> None:
        previous = [
            {"role": "user", "content": "Điều kiện học bổng tuyển sinh DHV năm 2026 là gì?"},
            {
                "role": "assistant",
                "content": "Có một số điều kiện được công bố.",
                "status": "ok",
                "suggested_questions": [
                    "Hồ sơ xét học bổng DHV 2026 cần chuẩn bị gì?",
                    "Học bổng tuyển sinh DHV 2026 được xét theo phương thức nào?",
                ],
            },
        ]
        response = {
            "answer": "Đây là thông tin học bổng.",
            "status": "ok",
            "related_questions": [
                "Điều kiện học bổng tuyển sinh DHV năm 2026 là gì?",
                "Điều kiện của các học bổng DHV 2026 gồm những gì?",
                "Hồ sơ xét học bổng DHV 2026 cần chuẩn bị gì?",
                "Học bổng tuyển sinh DHV 2026 được xét theo phương thức nào?",
                "Học phí học kỳ I DHV 2026 là bao nhiêu?",
                "Học bổng nào áp dụng cho tân sinh viên DHV 2026?",
            ],
        }
        at = _signed_in_app()
        at.session_state["messages"] = previous
        with patch("src.chatbot.chat_service.ask_chatbot", return_value=response):
            at.run(timeout=30)
            at.chat_input[0].set_value("Điều kiện học bổng tuyển sinh DHV năm 2026 là gì?").run(timeout=30)

        self.assertFalse(at.exception)
        self.assertEqual(
            at.session_state.messages[-1]["suggested_questions"],
            [
                "Học phí học kỳ I DHV 2026 là bao nhiêu?",
                "Học bổng nào áp dụng cho tân sinh viên DHV 2026?",
            ],
        )

    def test_followup_fallback_does_not_repeat_questions_shown_on_previous_turn(self) -> None:
        first_suggestions = [
            "DHV có những học bổng nào cho tân sinh viên 2026?",
            "Học phí học kỳ I DHV 2026 gồm những khoản nào?",
            "Cách đóng học phí tại DHV như thế nào?",
        ]
        first_response = {
            "answer": "Mức học phí ngành CNTT năm 2026 được công bố theo tín chỉ.",
            "status": "ok",
            "related_questions": first_suggestions,
        }
        next_suggestion = "Học phí mỗi tín chỉ tại DHV năm 2026 bao nhiêu?"
        followup_response = {
            "answer": "Học phí học kỳ I phụ thuộc vào số tín chỉ đăng ký.",
            "status": "ok",
            "related_questions": [*first_suggestions, next_suggestion],
        }

        at = _signed_in_app()
        with patch(
            "src.chatbot.chat_service.ask_chatbot",
            side_effect=[first_response, followup_response],
        ) as ask_chatbot:
            at.chat_input[0].set_value("Học phí ngành CNTT năm 2026 bao nhiêu?").run(timeout=30)
            at.chat_input[0].set_value("Còn học phí học kỳ I thì sao?").run(timeout=30)

        self.assertFalse(at.exception)
        self.assertEqual(ask_chatbot.call_count, 2)
        self.assertEqual(
            at.session_state.messages[-1]["suggested_questions"],
            [next_suggestion],
        )
        visible_followups = [
            button.label
            for button in at.button
            if button.key.startswith("answer_followup_")
        ]
        self.assertEqual(visible_followups, [next_suggestion])

    def test_history_displays_public_backend_sources_and_all_service_statuses(self) -> None:
        messages = [
            {"role": "user", "content": "Học phí?"},
            {
                "role": "assistant",
                "content": "Học phí được cập nhật theo dữ liệu DHV.",
                "status": "ok",
                "sources": [
                    {"title": "Nguồn học phí DHV", "url": "https://dhv.edu.vn/hoc-phi"}
                ],
            },
            {"role": "user", "content": "Câu hỏi thiếu dữ liệu"},
            {
                "role": "assistant",
                "content": "Chưa có dữ liệu.",
                "status": "no_data",
                "sources": [],
            },
            {"role": "user", "content": "Ngoài phạm vi"},
            {
                "role": "assistant",
                "content": "Ngoài phạm vi.",
                "status": "out_of_scope",
                "sources": [],
            },
            {"role": "user", "content": "Ollama"},
            {
                "role": "assistant",
                "content": "Ollama offline.",
                "status": "ollama_offline",
                "sources": [],
            },
            {"role": "user", "content": "Vector DB"},
            {
                "role": "assistant",
                "content": "Vector DB lỗi.",
                "status": "vector_db_error",
                "sources": [],
            },
            {"role": "user", "content": "Lỗi"},
            {"role": "assistant", "content": "Lỗi.", "status": "error", "sources": []},
        ]
        at = _signed_in_app()
        at.session_state["messages"] = messages
        at.run(timeout=30)

        self.assertFalse(at.exception)
        self.assertEqual(len(at.chat_message), len(messages))
        rendered_text = "\n".join(
            [element.value for element in at.markdown]
            + [element.value for element in at.caption]
            + [element.value for element in at.info]
            + [element.value for element in at.warning]
            + [element.value for element in at.error]
        )
        self.assertIn("https://dhv.edu.vn/hoc-phi", rendered_text)
        self.assertIn("Nguồn học phí DHV", rendered_text)
        self.assertNotIn("Nguồn chính thức", rendered_text)
        self.assertTrue(any(element.value == "Chưa có dữ liệu." for element in at.markdown))
        self.assertTrue(any(element.value == "Ollama offline." for element in at.markdown))
        self.assertTrue(any(element.value == "Ngoài phạm vi." for element in at.markdown))
        self.assertTrue(any(element.value == "Vector DB lỗi." for element in at.markdown))
        self.assertTrue(any(element.value == "Lỗi." for element in at.markdown))
        self.assertEqual(len(at.pills), 0)

    def test_direct_website_answer_keeps_requested_url_without_source_card(self) -> None:
        url = "https://tec.dhv.edu.vn/"
        at = _signed_in_app()
        at.session_state["messages"] = [
            {"role": "user", "content": "website Khoa Kỹ thuật Công nghệ là gì?"},
            {
                "role": "assistant",
                "content": f"Website chính thức của khoa: [{url}]({url})",
                "status": "ok",
                "allow_direct_website_url": True,
            },
        ]
        at.run(timeout=30)

        self.assertFalse(at.exception)
        rendered_text = "\n".join(element.value for element in at.markdown)
        self.assertIn(url, rendered_text)
        self.assertNotIn("Nguồn chính thức", rendered_text)
        self.assertEqual(len(at.pills), 0)

    def test_verified_contact_channel_links_render_and_persist_in_history(self) -> None:
        url = "https://www.tiktok.com/@dhv.official"
        website_url = "https://dhv.edu.vn/"
        backend_result = {
            "answer": (
                "Bạn có thể theo dõi thông tin chính thức của DHV tại các kênh sau:\n\n"
                f"**Website DHV:** [dhv.edu.vn]({website_url})\n\n"
                f"**TikTok:** [@dhv.official]({url})"
            ),
            "status": "ok",
            "trace": {
                "intent": "HOI_CO_SO_LIEN_HE",
                "entities": {"website_request": False},
                "evidence_selection": {
                    "selected": [{"selected": True, "category": "co_so_lien_he"}],
                },
            },
        }
        at = _signed_in_app()
        with patch("src.chatbot.chat_service.ask_chatbot", return_value=backend_result):
            at.run(timeout=30)
            at.chat_input[0].set_value("Thông tin liên hệ").run(timeout=30)

        self.assertFalse(at.exception)
        rendered_text = "\n".join(element.value for element in at.markdown)
        self.assertIn(url, rendered_text)
        self.assertIn(website_url, rendered_text)
        self.assertIn("Website DHV", rendered_text)
        self.assertIn("@dhv.official", rendered_text)
        self.assertTrue(at.session_state["messages"][-1]["allow_contact_channel_urls"])

    def test_account_avatar_and_name_are_display_only(self) -> None:
        at = _app()
        self.assertFalse(at.exception)
        keys = {button.key for button in at.button}
        self.assertTrue({"chat_account_profile", "chat_account_logout"} <= keys)
        for key in ("account_settings", "logout", "account_avatar_button", "account_profile_button", "popup_avatar", "popup_name"):
            self.assertNotIn(key, keys)
        self.assertNotIn("Test User", [button.label for button in at.button])

    def test_settings_opens_profile_and_back_returns_to_chat(self) -> None:
        at = _app()
        at.button(key="chat_account_profile").click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["account_page"], "profile")
        self.assertIn("### Đổi mật khẩu", [element.value for element in at.markdown])
        at.button(key="profile_back_to_chat").click().run(timeout=30)
        self.assertEqual(at.session_state["account_page"], "chat")
        self.assertTrue(at.chat_input)

    def test_logout_from_account_menu_clears_session(self) -> None:
        with patch("src.ui_auth.logout_user") as remote_logout:
            at = _app()
            at.button(key="chat_account_logout").click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertIsNone(at.session_state["auth_user"])
        self.assertIsNone(at.session_state["auth_tokens"])
        remote_logout.assert_called_once()


if __name__ == "__main__":
    unittest.main()
