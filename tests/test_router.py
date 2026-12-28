import os
import tempfile
import unittest

from whatsclaw.backends.base import Backend
from whatsclaw.locks import AgentLock, session_lock_path
from whatsclaw.router import TERMINAL_BUSY, Router
from whatsclaw.sessions import SessionStore


class FakeBackend(Backend):
    name = "fake"

    def __init__(self):
        self.calls, self.n = [], 0

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        if session_id is None:
            self.n += 1
            session_id = f"sid-{self.n}"
        self.calls.append((text, session_id, label))
        self.last = {"attachments": list(attachments), "workdir": workdir}
        return f"echo:{text}", session_id


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = SessionStore(os.path.join(self.dir.name, "sessions.json"))
        self.backend = FakeBackend()
        self.router = Router(self.store, self.backend, os.path.join(self.dir.name, "ws"))

    def tearDown(self):
        self.dir.cleanup()

    def test_named_session_is_created_and_reused(self):
        self.assertEqual(self.router.handle("@work hi").text, "[@work]\n\necho:hi")
        self.router.handle("@work again")
        self.assertEqual([c[1] for c in self.backend.calls], ["sid-1", "sid-1"])

    def test_no_prefix_continues_last_session(self):
        self.router.handle("@work one")
        self.router.handle("@study two")
        self.assertEqual(self.router.handle("three").text, "[@study]\n\necho:three")
        self.assertEqual(self.backend.calls[-1][1], "sid-2")

    def test_first_message_uses_main(self):
        self.assertEqual(self.router.handle("hello").text, "[@main]\n\necho:hello")

    def test_name_only_switches(self):
        self.router.handle("@work one")
        self.router.handle("@study two")
        self.assertIn("Switched to @work", self.router.handle("@work").text)
        self.assertEqual(self.router.handle("x").text, "[@work]\n\necho:x")

    def test_names_are_case_insensitive(self):
        self.router.handle("@Work a")
        self.router.handle("@work b")
        self.assertEqual({c[1] for c in self.backend.calls}, {"sid-1"})

    def test_sessions_and_forget(self):
        self.router.handle("@a x")
        self.router.handle("@b y")
        self.assertIn("a, b", self.router.handle("!sessions").text)
        self.router.handle("!forget a")
        self.assertNotIn("a,", self.router.handle("!sessions").text)

    def test_sessions_survive_restart(self):
        self.router.handle("@work one")
        again = Router(SessionStore(self.store.path), FakeBackend(), os.path.join(self.dir.name, "ws"))
        again.handle("@work two")  # new backend instance, same file
        self.assertEqual(again.backend.calls[0][1], "sid-1")

    def test_attachments_move_into_the_session_workspace(self):
        from whatsclaw.media import Attachment
        staging = os.path.join(self.dir.name, "stage")
        os.makedirs(staging)
        path = os.path.join(staging, "1-cv.txt")
        open(path, "w").write("CV TEXT")
        att = Attachment(path=path, name="cv.txt", mime="text/plain", kind="document")
        self.router.handle("@work fix my cv", [att])
        self.assertTrue(att.path.startswith(os.path.join(self.dir.name, "ws", "work", "inbox")))
        self.assertTrue(os.path.exists(att.path) and not os.path.exists(path))
        self.assertIn("CV TEXT", self.backend.calls[-1][0])  # document text reaches the model
        self.assertEqual(self.backend.last["workdir"], os.path.join(self.dir.name, "ws", "work"))

    def test_agents_command_uses_the_provided_description(self):
        r = Router(self.store, self.backend, os.path.join(self.dir.name, "ws"), about=lambda: "Agents on this host:\n- x")
        self.assertEqual(r.handle("!agents").text, "Agents on this host:\n- x")
        self.assertEqual(r.handle("!AGENTS").text, "Agents on this host:\n- x")
        self.assertEqual(self.backend.calls, [])  # commands never reach the AI

    def test_agents_command_without_a_supervisor_names_the_backend(self):
        self.assertIn("fake", self.router.handle("!agents").text)

    def test_help_lists_the_commands(self):
        text = self.router.handle("!help").text
        for word in ("@name", "!sessions", "!forget", "!agents"):
            self.assertIn(word, text)

    def test_backend_mismatch_is_reported(self):
        self.store.put("work", "other-backend", "x")
        self.assertIn("other-backend", self.router.handle("@work hi").text)

    def test_failed_reply_is_not_saved(self):
        class Boom(FakeBackend):
            def ask(self, *a, **k):
                raise RuntimeError("nope")
        r = Router(self.store, Boom(), os.path.join(self.dir.name, "ws"))
        with self.assertRaises(RuntimeError):
            r.handle("@new hi")
        self.assertIsNone(self.store.get("new"))


if __name__ == "__main__":
    unittest.main()


class TerminalLockTests(unittest.TestCase):
    """A session open in `whatsclaw start` is not written to from WhatsApp at the same time."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        # Cleanups run last-in-first-out, so a lock taken by hold() is let go before its folder is deleted. Windows
        # refuses to delete a file that is still open; tearDown would run too early for that.
        self.addCleanup(self.dir.cleanup)
        self.backend = FakeBackend()
        self.router = Router(SessionStore(os.path.join(self.dir.name, "sessions.json")), self.backend,
                             os.path.join(self.dir.name, "ws"))

    def hold(self, name):
        lock = AgentLock(session_lock_path(self.router.workspace(name)))
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        return lock

    def test_a_message_to_a_session_open_in_a_terminal_is_refused_with_a_reason(self):
        self.hold("work")
        reply = self.router.handle("@work hi")
        self.assertIn("open in a terminal", reply.text)
        self.assertEqual(self.backend.calls, [])

    def test_other_sessions_are_not_affected(self):
        self.hold("work")
        self.assertIn("echo:hi", self.router.handle("@study hi").text)

    def test_it_answers_again_once_the_terminal_lets_go(self):
        lock = self.hold("work")
        self.router.handle("@work hi")
        lock.release()
        self.assertIn("echo:hi", self.router.handle("@work hi").text)

    def test_the_bridge_lets_go_after_each_turn(self):
        self.router.handle("@work hi")
        probe = AgentLock(session_lock_path(self.router.workspace("work")))
        self.assertTrue(probe.acquire())
        probe.release()

    def test_the_wording_is_unchanged_by_the_whatsapp_formatter(self):
        from whatsclaw.style import to_whatsapp
        text = TERMINAL_BUSY.format(name="work")
        self.assertEqual(to_whatsapp(text), text)
