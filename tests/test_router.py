import os
import tempfile
import unittest

from whatsclaw.backends.base import Backend
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore


class FakeBackend(Backend):
    name = "fake"

    def __init__(self):
        self.calls, self.n = [], 0

    def ask(self, text, session_id=None, label=None):
        if session_id is None:
            self.n += 1
            session_id = f"sid-{self.n}"
        self.calls.append((text, session_id, label))
        return f"echo:{text}", session_id


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = SessionStore(os.path.join(self.dir.name, "sessions.json"))
        self.backend = FakeBackend()
        self.router = Router(self.store, self.backend)

    def tearDown(self):
        self.dir.cleanup()

    def test_named_session_is_created_and_reused(self):
        self.assertEqual(self.router.handle("@work hi"), "[@work] echo:hi")
        self.router.handle("@work again")
        self.assertEqual([c[1] for c in self.backend.calls], ["sid-1", "sid-1"])

    def test_no_prefix_continues_last_session(self):
        self.router.handle("@work one")
        self.router.handle("@study two")
        self.assertEqual(self.router.handle("three"), "[@study] echo:three")
        self.assertEqual(self.backend.calls[-1][1], "sid-2")

    def test_first_message_uses_main(self):
        self.assertEqual(self.router.handle("hello"), "[@main] echo:hello")

    def test_name_only_switches(self):
        self.router.handle("@work one")
        self.router.handle("@study two")
        self.assertIn("Switched to @work", self.router.handle("@work"))
        self.assertEqual(self.router.handle("x"), "[@work] echo:x")

    def test_names_are_case_insensitive(self):
        self.router.handle("@Work a")
        self.router.handle("@work b")
        self.assertEqual({c[1] for c in self.backend.calls}, {"sid-1"})

    def test_sessions_and_forget(self):
        self.router.handle("@a x")
        self.router.handle("@b y")
        self.assertIn("a, b", self.router.handle("!sessions"))
        self.router.handle("!forget a")
        self.assertNotIn("a,", self.router.handle("!sessions"))

    def test_sessions_survive_restart(self):
        self.router.handle("@work one")
        again = Router(SessionStore(self.store.path), FakeBackend())
        again.handle("@work two")  # new backend instance, same file
        self.assertEqual(again.backend.calls[0][1], "sid-1")

    def test_backend_mismatch_is_reported(self):
        self.store.put("work", "other-backend", "x")
        self.assertIn("other-backend", self.router.handle("@work hi"))

    def test_failed_reply_is_not_saved(self):
        class Boom(FakeBackend):
            def ask(self, *a, **k):
                raise RuntimeError("nope")
        r = Router(self.store, Boom())
        with self.assertRaises(RuntimeError):
            r.handle("@new hi")
        self.assertIsNone(self.store.get("new"))


if __name__ == "__main__":
    unittest.main()
