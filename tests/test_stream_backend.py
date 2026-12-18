import json
import os
import sys
import tempfile
import textwrap
import unittest

from whatsclaw.backends.base import BackendError, TurnHandle
from whatsclaw.backends.claude_cli import ClaudeCLIBackend

FAKE = textwrap.dedent('''
    import json, sys
    args = sys.argv[1:]
    sid = args[args.index("--session-id") + 1] if "--session-id" in args else args[args.index("--resume") + 1]
    mode = __import__("os").environ.get("FAKE_MODE", "ask")
    json.loads(sys.stdin.readline())  # the user message
    def out(o): sys.stdout.write(json.dumps(o) + "\\n"); sys.stdout.flush()
    if mode == "crash":
        sys.stderr.write("boom: not signed in\\n"); sys.exit(3)
    if mode == "hang":
        sys.stdin.readline()
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "touch x"}}]}})
    out({"type": "control_request", "request_id": "r1", "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "touch x"}}})
    reply = json.loads(sys.stdin.readline())["response"]
    assert reply["subtype"] == "success" and reply["request_id"] == "r1", reply
    verdict = reply["response"]
    out({"type": "control_request", "request_id": "r2", "request": {"subtype": "set_model"}})
    err = json.loads(sys.stdin.readline())["response"]
    text = "allowed:" + json.dumps(verdict["updatedInput"]) if verdict["behavior"] == "allow" else "denied:" + verdict["message"]
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
    out({"type": "result", "subtype": "success", "is_error": err["subtype"] != "error", "result": text, "session_id": sid})
''')


class StreamBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.fake = os.path.join(self.tmp, "fake_claude.py")
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write(FAKE)
        self.backend = ClaudeCLIBackend("system", os.path.join(self.tmp, "cwd"), binary=[sys.executable, self.fake])
        self.seen = []
        os.environ.pop("FAKE_MODE", None)

    def tearDown(self):
        os.environ.pop("FAKE_MODE", None)

    def ask(self, decide, session_id=None, **kw):
        return self.backend.ask_stream("hi", session_id, label="t", workdir=os.path.join(self.tmp, "w"),
                                       decide=decide, progress=lambda tool, i: self.seen.append((tool, i)), **kw)

    def test_allow(self):
        text, sid = self.ask(lambda tool, i: (True, ""))
        self.assertEqual(text, 'allowed:{"command": "touch x"}')
        self.assertEqual(self.seen, [("Bash", {"command": "touch x"})])
        self.assertTrue(sid)

    def test_deny_passes_the_message_to_the_agent(self):
        text, _ = self.ask(lambda tool, i: (False, "no thanks"))
        self.assertEqual(text, "denied:no thanks")

    def test_resume_keeps_the_id(self):
        _, sid = self.ask(lambda tool, i: (True, ""), session_id="abc-123")
        self.assertEqual(sid, "abc-123")

    def test_unsupported_requests_get_an_error_reply(self):
        text, _ = self.ask(lambda tool, i: (True, ""))  # the fake fails its own check if r2 got no error reply
        self.assertTrue(text.startswith("allowed"))

    def test_crash_reports_stderr(self):
        os.environ["FAKE_MODE"] = "crash"
        with self.assertRaises(BackendError) as cm:
            self.ask(lambda tool, i: (True, ""))
        self.assertIn("not signed in", str(cm.exception))

    def test_cancel(self):
        os.environ["FAKE_MODE"] = "hang"
        handle = TurnHandle()
        import threading
        threading.Timer(0.5, handle.cancel).start()
        with self.assertRaises(BackendError) as cm:
            self.ask(lambda tool, i: (True, ""), handle=handle)
        self.assertEqual(str(cm.exception), "stopped")

    def test_command_line(self):
        captured = {}
        import subprocess
        real = subprocess.Popen

        def spy(cmd, **kw):
            captured["cmd"] = cmd
            return real(cmd, **kw)
        import whatsclaw.backends.claude_cli as mod
        mod.subprocess.Popen = spy
        try:
            self.backend.add_dirs = ["/data/proj"]
            self.backend.model = "m1"
            self.ask(lambda tool, i: (True, ""))
        finally:
            mod.subprocess.Popen = real
        cmd = captured["cmd"]
        for flag in ("--permission-prompt-tool", "--input-format", "--add-dir"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")  # user settings must not auto-approve things
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], "stdio")
        self.assertEqual(cmd[cmd.index("--model") + 1], "m1")
        self.assertNotIn("--dangerously-skip-permissions", cmd)


if __name__ == "__main__":
    unittest.main()
