from copy import deepcopy

import pytest

from src.chat_history import ChatHistoryStorageError, ChatHistoryStore
from tests.test_chat_history_two_tabs import _tab


def test_store_rejects_divergent_save_from_stale_snapshot(tmp_path):
    path = tmp_path / "history.json"
    first, second = ChatHistoryStore(path), ChatHistoryStore(path)
    first.save_conversation("account", 0, {"messages": [{"content": "Question"}]}, 0)
    stale = second.load_user("account")[0][0]
    current = deepcopy(stale)
    current["messages"].append({"content": "Newer answer"})
    first.save_conversation("account", 0, current, 0)
    stale["messages"].append({"content": "Stale answer"})

    with pytest.raises(ChatHistoryStorageError):
        second.save_conversation("account", 0, stale, 0)

    assert first.load_user("account")[0][0]["messages"] == current["messages"]


def test_stale_tab_rerun_preserves_newer_exchange(tmp_path, monkeypatch):
    path = tmp_path / "history.json"
    monkeypatch.setenv("CHAT_HISTORY_PATH", str(path))
    monkeypatch.setattr("src.chatbot.warmup.start_background_warmup", lambda: None)
    monkeypatch.setattr(
        "src.chatbot.chat_service.ask_chatbot",
        lambda *args, **kwargs: {"answer": "Newer answer", "status": "ok"},
    )
    first = _tab()
    first.session_state["messages"] = [
        {"role": "user", "content": "Original question"},
        {"role": "assistant", "content": "Original answer"},
    ]
    first.run(timeout=30)
    stale = _tab()
    chat_id = first.session_state["active_chat"]

    first.chat_input[0].set_value("Newer question").run(timeout=30)
    assert not first.exception
    stale.run(timeout=30)
    assert not stale.exception

    saved = ChatHistoryStore(path).load_user("same-account")[0][chat_id]
    assert [message["content"] for message in saved["messages"]] == [
        "Original question", "Original answer", "Newer question", "Newer answer",
    ]
