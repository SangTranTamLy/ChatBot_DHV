"""New conversation must still work when chat history cannot be stored (Claude test of Codex's fix A)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "app.py"
_TEST_TEMP_ROOT = PROJECT_ROOT / ".qa_tmp"
_TEST_TEMP_ROOT.mkdir(parents=True, exist_ok=True)


class NewChatWithBrokenHistoryStorageTests(unittest.TestCase):
    def test_new_chat_button_still_clears_the_conversation_when_storage_fails(self) -> None:
        directory = tempfile.TemporaryDirectory(dir=_TEST_TEMP_ROOT)
        self.addCleanup(directory.cleanup)
        # A regular file used as the parent directory makes every history write fail.
        blocker = Path(directory.name) / "not_a_directory"
        blocker.write_text("x", encoding="utf-8")
        env = patch.dict(os.environ, {"CHAT_HISTORY_PATH": str(blocker / "history.json")})
        env.start()
        self.addCleanup(env.stop)

        at = AppTest.from_file(str(APP_PATH))
        at.session_state["account_page"] = "chat"
        at.session_state["auth_user"] = {"id": f"test-user-{uuid4()}", "name": "T", "email": "t@example.com"}
        at.session_state["auth_tokens"] = {"access_token": "a", "refresh_token": "r", "expires_at": 4_000_000_000}
        at.run(timeout=30)
        at.session_state["messages"] = [
            {"role": "user", "content": "Học phí bao nhiêu?"},
            {"role": "assistant", "content": "1.250.000 đồng/tín chỉ.", "status": "ok"},
        ]
        at.run(timeout=30)
        new_chat = next(b for b in at.button if b.key == "new_chat")
        new_chat.click().run(timeout=30)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["messages"], [])


if __name__ == "__main__":
    unittest.main()
