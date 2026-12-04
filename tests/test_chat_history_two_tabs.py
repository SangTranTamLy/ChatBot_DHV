"""Offline regressions for account-wide chat allocation and ownership."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier

import pytest
from streamlit.testing.v1 import AppTest

from src.chat_history import ChatHistoryStorageError, ChatHistoryStore


APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture(autouse=True)
def disable_background_services(monkeypatch):
    monkeypatch.setattr("src.chatbot.warmup.start_background_warmup", lambda: None)


def _tab():
    tab = AppTest.from_file(str(APP_PATH))
    tab.session_state["account_page"] = "chat"
    tab.session_state["auth_user"] = {"id": "same-account", "email": "test@example.com"}
    tab.session_state["auth_tokens"] = {
        "access_token": "a", "refresh_token": "r", "expires_at": 4_000_000_000,
    }
    tab.run(timeout=30)
    assert not tab.exception
    return tab


@pytest.mark.parametrize("click_new", [False, True], ids=["initial-chat", "new-chat"])
def test_two_tabs_preserve_distinct_conversations(tmp_path, monkeypatch, click_new):
    path = tmp_path / "history.json"
    monkeypatch.setenv("CHAT_HISTORY_PATH", str(path))
    first, second = _tab(), _tab()
    for tab, question in ((first, "First tab question"), (second, "Second tab question")):
        if click_new:
            tab.button(key="new_chat").click().run(timeout=30)
        # Seed messages without calling a backend, then exercise the real UI save.
        tab.session_state["messages"] = [{"role": "user", "content": question}]
        tab.run(timeout=30)
        assert not tab.exception
    assert first.session_state["active_chat"] != second.session_state["active_chat"]
    chats, _ = ChatHistoryStore(path).load_user("same-account")
    assert {chat["messages"][0]["content"] for chat in chats.values() if chat["messages"]} == {
        "First tab question", "Second tab question",
    }
    # Saving the first tab again must update its own conversation after both exist.
    first.session_state["messages"].append({"role": "assistant", "content": "First reply"})
    first.run(timeout=30)
    chats, _ = ChatHistoryStore(path).load_user("same-account")
    assert chats[first.session_state["active_chat"]]["messages"][-1]["content"] == "First reply"
    assert chats[second.session_state["active_chat"]]["messages"][0]["content"] == "Second tab question"


def test_allocation_is_atomic_and_survives_store_recreation(tmp_path):
    path = tmp_path / "history.json"
    barrier = Barrier(8)

    def allocate(_):
        store = ChatHistoryStore(path)
        barrier.wait(timeout=10)
        return store.allocate_conversation("same-account")

    with ThreadPoolExecutor(max_workers=8) as pool:
        conversations = list(pool.map(allocate, range(8)))
    assert len({chat["id"] for chat in conversations}) == 8
    assert len({chat["conversation_key"] for chat in conversations}) == 8
    restarted = ChatHistoryStore(path)
    next_conversation = restarted.allocate_conversation("same-account")
    assert next_conversation["id"] > max(chat["id"] for chat in conversations)


def test_reloaded_tab_does_not_adopt_another_tabs_empty_reservation(tmp_path, monkeypatch):
    path = tmp_path / "history.json"
    monkeypatch.setenv("CHAT_HISTORY_PATH", str(path))
    reserved = ChatHistoryStore(path).allocate_conversation("same-account", initial=True)
    tab = _tab()
    assert not any(button.key.startswith("sidebar_chat_") for button in tab.button)
    tab.session_state["messages"] = [{"role": "user", "content": "Independent chat"}]
    tab.run(timeout=30)
    assert not tab.exception
    assert tab.session_state["active_chat"] != reserved["id"]
    chats, _ = ChatHistoryStore(path).load_user("same-account")
    assert chats[reserved["id"]]["messages"] == []


@pytest.mark.parametrize("intruder_key", ["different-conversation", None])
def test_save_rejects_a_different_owner_of_the_same_id(tmp_path, intruder_key):
    path = tmp_path / "history.json"
    store = ChatHistoryStore(path)
    original = {"conversation_key": "first-conversation", "messages": [{"content": "keep"}]}
    store.save_conversation("same-account", 1, original, 1)
    before = path.read_bytes()
    intruder = {"messages": [{"content": "overwrite"}]}
    if intruder_key:
        intruder["conversation_key"] = intruder_key
    with pytest.raises(ChatHistoryStorageError):
        ChatHistoryStore(path).save_conversation("same-account", 1, intruder, 1)
    assert path.read_bytes() == before
    updated = deepcopy(original)
    updated["messages"].append({"content": "legitimate update"})
    ChatHistoryStore(path).save_conversation("same-account", 1, updated, 1)
    assert store.load_user("same-account")[0][1]["messages"] == updated["messages"]


def test_failed_allocation_does_not_consume_an_id(tmp_path, monkeypatch):
    store = ChatHistoryStore(tmp_path / "history.json")
    original = store.allocate_conversation("same-account")
    before = store.storage_path.read_bytes()
    with monkeypatch.context() as context:
        def fail(_):
            raise ChatHistoryStorageError("disk full")
        context.setattr(store, "_write_document", fail)
        with pytest.raises(ChatHistoryStorageError, match="disk full"):
            store.allocate_conversation("same-account")
    assert store.storage_path.read_bytes() == before
    assert store.allocate_conversation("same-account")["id"] == original["id"] + 1
