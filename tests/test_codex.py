import json
import os
import sys
import tempfile
import unittest

from whatsclaw.backends.base import BackendError
from whatsclaw.backends.codex_cli import CodexCLIBackend, parse_events

GOOD = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started", "thread_id": "T-1"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "thinking"}},
    {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "hello"}},
    {"type": "turn.completed", "usage": {}},
])


class ParseTest(unittest.TestCase):
    def test_parses_thread_and_reply(self):
        self.assertEqual(parse_events("warning: noise\n" + GOOD), ("T-1", "hello"))

    def test_assistant_message_alias(self):
        out = '{"type":"item.completed","item":{"type":"assistant_message","text":"hi"}}'
        self.assertEqual(parse_events(out), (None, "hi"))

    def test_turn_failed_raises(self):
        with self.assertRaises(BackendError):
            parse_events('{"type":"turn.failed","error":{"message":"quota"}}')


class FakeCodexTest(unittest.TestCase):
    """Runs the backend against a fake `codex` executable that records its args/stdin."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.dir.name, "log.txt")
        self.bin = os.path.join(self.dir.name, "codex")
        with open(self.bin, "w") as f:  # a Python script, so this runs on Windows too
            f.write("import sys\n"
                    f"open({self.log!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n' + sys.stdin.read())\n"
                    "print('{\"type\":\"thread.started\",\"thread_id\":\"T-9\"}')\n"
                    "print('{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"pong\"}}')\n")
        self.b = CodexCLIBackend("SYS", cwd=self.dir.name, binary=[sys.executable, self.bin])

    def tearDown(self):
        self.dir.cleanup()

    def test_new_then_resume(self):
        reply, sid = self.b.ask("ping")
        self.assertEqual((reply, sid), ("pong", "T-9"))
        self.b.ask("again", sid)
        log = open(self.log).read()
        self.assertIn("exec --json --skip-git-repo-check --sandbox read-only -", log)
        self.assertIn("exec resume T-9 --json", log)
        self.assertIn("sandbox_mode=read-only", log)
        self.assertIn("SYS", log)          # persona sent on the first message
        self.assertEqual(log.count("SYS"), 1)  # but not repeated on resume

    def test_images_are_passed_with_dash_i_before_a_flag(self):
        from whatsclaw.media import Attachment
        img = Attachment(path="/tmp/x.png", name="x.png", mime="image/png", kind="image")
        self.b.ask("look", None, attachments=[img])
        self.assertIn("-i %s --json" % os.path.abspath("/tmp/x.png"), open(self.log).read())


if __name__ == "__main__":
    unittest.main()
