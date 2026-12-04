from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest


def test_failed_answer_render_allows_next_submission(monkeypatch):
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    monkeypatch.setattr("src.chatbot.warmup.start_background_warmup", lambda: None)
    monkeypatch.setattr(
        "src.chatbot.chat_service.ask_chatbot",
        lambda question, **kwargs: {"answer": f"Answer to {question}", "status": "ok"},
    )
    markdown = st.markdown

    def fail_first_answer(body, *args, **kwargs):
        if body == "Answer to first question":
            raise RuntimeError("injected render failure")
        return markdown(body, *args, **kwargs)

    monkeypatch.setattr(st, "markdown", fail_first_answer)
    app.run(timeout=30)
    app.chat_input[0].set_value("first question").run(timeout=30)
    assert app.exception[0].message == "injected render failure"
    assert app.session_state["chat_request_phase"] == "idle"
    assert not app.session_state["chat_request_in_progress"]

    app.run(timeout=30)
    app.chat_input[0].set_value("second question").run(timeout=30)
    assert not app.exception
    assert app.session_state["messages"][-1]["content"] == "Answer to second question"
