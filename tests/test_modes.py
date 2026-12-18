import json
import os
import shutil
import tempfile
import unittest

from whatsclaw.modes import CHAT, DANGER, DEFAULT, MODES, parse_token, resolve, tag
from whatsclaw.sessions import SessionStore


class TokenTests(unittest.TestCase):
    def test_every_alias(self):
        for word, mode in [("chat", "chat"), ("default", "default"), ("ask", "default"), ("stream", "default"),
                           ("manual", "default"), ("plan", "plan"), ("edits", "edits"), ("auto", "auto"),
                           ("danger", "danger"), ("dangerous", "danger"), ("STREAM", "default")]:
            self.assertEqual(parse_token(f"+{word} do it"), (mode, "do it"), word)

    def test_body_and_no_body(self):
        self.assertEqual(parse_token("+plan"), ("plan", ""))
        self.assertEqual(parse_token("+auto   fix\nthe bug"), ("auto", "fix\nthe bug"))

    def test_not_a_mode(self):
        for text in ("plan it", "+planet", "+autopilot go", "+ plan", "++auto", "hello +auto", ""):
            self.assertIsNone(parse_token(text), text)

    def test_resolve(self):
        self.assertEqual(resolve("off"), CHAT)
        self.assertEqual(resolve("+Auto"), "auto")
        self.assertEqual(resolve("stream"), DEFAULT)
        self.assertIsNone(resolve("turbo"))

    def test_tags(self):
        self.assertEqual(tag("w", CHAT), "[@w]")
        self.assertEqual(tag("w", DEFAULT), "[@w]")
        self.assertEqual(tag("w", "auto"), "[@w · auto]")
        self.assertIn("DANGER", tag("w", DANGER))

    def test_only_the_asking_modes_ask(self):
        self.assertEqual({m for m, s in MODES.items() if s.asks}, {"default", "plan", "edits"})
        self.assertEqual({m for m, s in MODES.items() if s.visible}, {"edits", "auto", "danger"})
        self.assertEqual(MODES["danger"].claude, ("--dangerously-skip-permissions",))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "s.json")
        self.store = SessionStore(self.path)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_default_is_chat(self):
        self.assertEqual(self.store.mode("w"), "chat")
        self.assertFalse(self.store.is_stream("w"))

    def test_older_files_keep_working(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"last": "w", "sessions": {}, "stream": {"w": True}}, f)
        self.assertEqual(self.store.mode("w"), "default")  # the old on/off flag meant approval mode
        self.assertTrue(self.store.is_stream("w"))
        self.store.set_mode("w", "auto")
        self.assertEqual(self.store.mode("w"), "auto")
        self.store.set_mode("w", "chat")
        self.assertEqual(self.store.mode("w"), "chat")  # the old flag is cleared too

    def test_set_stream_still_works(self):
        self.store.set_stream("w", True)
        self.assertEqual(self.store.mode("w"), "default")
        self.store.set_stream("w", False)
        self.assertEqual(self.store.mode("w"), "chat")

    def test_dangerous_expires(self):
        self.store.set_mode("w", "danger", until=1000)
        self.assertEqual(self.store.mode("w", now=999), "danger")
        self.assertEqual(self.store.mode("w", now=1001), "default")
        self.assertEqual(self.store.mode("w"), "danger")  # no clock given: nothing expires

    def test_return_mode_for_plans(self):
        self.assertEqual(self.store.return_mode("w"), "default")
        self.store.set_mode("w", "plan", previous="auto")
        self.assertEqual(self.store.return_mode("w"), "auto")

    def test_forget_clears_everything(self):
        self.store.set_mode("w", "danger", until=5, previous="auto")
        self.store.forget("w")
        self.assertEqual(self.store.mode("w"), "chat")
        self.assertEqual(self.store.return_mode("w"), "default")


if __name__ == "__main__":
    unittest.main()
