import os
import shutil
import stat
import tempfile
import time
import types
import unittest

from whatsclaw import claude_tokens as T
from whatsclaw import config as C
from whatsclaw import manage
from whatsclaw.backends.base import AllTokensLimited, Backend, BackendError, SessionLost
from whatsclaw.router import Router
from whatsclaw.runtime import hide_secrets, make_token_pool
from whatsclaw import compat
from whatsclaw.sessions import SessionStore

TOKEN_A = "sk-ant-oat01-" + "A" * 40
TOKEN_B = "sk-ant-oat01-" + "B" * 40

CONFIG = """# my notes
[defaults]
stt = false

[[agent]]
name = "work"   # the busy one
backend = "claude-cli"
token_env = "WORK_KEY"
"""


class FlakyBackend(Backend):
    """Stand-in for a Claude backend with tokens: it can fail on cue and report a notice."""
    name = "fake"
    keeps_history = True

    def __init__(self):
        self.calls, self.n, self.fail_next, self.notice, self.lines = [], 0, None, "", None

    def take_notice(self):
        notice, self.notice = self.notice, ""
        return notice

    def token_status(self):
        return self.lines

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        self.calls.append((text, session_id))
        if self.fail_next:
            error, self.fail_next = self.fail_next, None
            raise error
        if session_id is None:
            self.n += 1
            session_id = f"sid-{self.n}"
        return f"echo:{text.splitlines()[-1]}", session_id


class RouterTokenTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.backend = FlakyBackend()
        self.router = Router(SessionStore(os.path.join(self.dir, "s.json")), self.backend, os.path.join(self.dir, "ws"))

    def test_a_pasted_key_is_not_sent_to_the_ai_or_saved(self):
        for text in (f"here is my token {TOKEN_A}", f"@work {TOKEN_B}", "sk-ant-api03-" + "x" * 30):
            reply = self.router.handle(text)
            self.assertIn("did not send it to the AI", reply.text)
            self.assertNotIn("sk-ant", reply.text)
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.router.store.names(), [])
        self.assertIn("whatsclaw claude-token add", reply.text)

    def test_the_token_command_shows_labels_not_tokens(self):
        self.assertIn("no Claude tokens", self.router.handle("!token").text)
        self.backend.lines = ["1. CT_A: at its limit until 3:45pm", "2. CT_B: ready (in use)"]
        text = self.router.handle("!token").text
        self.assertIn("CT_A", text)
        self.assertIn("CT_B", text)
        self.assertIn("whatsclaw claude-token add", text)
        self.assertEqual(self.backend.calls, [])  # it was a command, not a question

    def test_a_switch_notice_is_shown_after_the_answer_and_not_remembered_as_part_of_it(self):
        self.backend.notice = "'CT_A' reached its limit, so I switched to Claude token 'CT_B'."
        reply = self.router.handle("@work hello")
        self.assertTrue(reply.text.startswith("[@work]\n\necho:hello"))
        self.assertTrue(reply.text.endswith("switched to Claude token 'CT_B'."))
        saved = open(os.path.join(self.dir, "ws", "work", "history.json"), encoding="utf-8").read()
        self.assertNotIn("switched", saved)

    def test_a_lost_session_starts_again_with_the_recent_messages(self):
        self.router.handle("@work my name is Sam")
        self.router.handle("@work I like tea")
        self.backend.fail_next = SessionLost("No conversation found with session ID: sid-1")
        reply = self.router.handle("@work what do I like?")
        first, second, third = self.backend.calls[-2], self.backend.calls[-1], None
        self.assertEqual(first[1], "sid-1")          # tried to continue the old session
        self.assertIsNone(second[1])                 # then started a new one...
        self.assertIn("my name is Sam", second[0])   # ...and gave it the earlier messages
        self.assertIn("I like tea", second[0])
        self.assertIn("started a new one", reply.text)
        self.assertEqual(self.router.store.get("work")["id"], "sid-2")

    def test_a_lost_session_with_nothing_to_resume_is_still_an_error(self):
        self.backend.fail_next = SessionLost("No conversation found")
        with self.assertRaises(SessionLost):
            self.router.handle("@work first message")

    def test_a_friendly_error_is_shown_instead_of_a_generic_one(self):
        message = "Every Claude token for this agent is at its usage limit. The first one is back at 3:45pm."
        self.backend.fail_next = AllTokensLimited(message, time.time() + 600)
        reply = self.router.handle("@work hi")
        self.assertEqual(reply.text, "[@work]\n\n" + message)
        self.assertIsNone(self.router.store.get("work"))   # nothing was saved for a turn that never happened

    def test_a_technical_error_is_still_raised_for_the_bot_to_hide(self):
        self.backend.fail_next = BackendError("raw technical text")
        with self.assertRaises(BackendError):
            self.router.handle("@work hi")


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
