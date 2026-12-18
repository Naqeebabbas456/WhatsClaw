import os
import shutil
import tempfile
import threading
import time
import unittest

from tests.test_bot import FakeClient, msg, upd
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.backends.base import Backend, BackendError
from whatsclaw.bot import Bot
from whatsclaw.router import STREAM_OFF, Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class FakeBackend(Backend):
    name = "fake"
    streaming = True

    def __init__(self):
        self.calls = []
        self.action = {"command": "npm test"}
        self.last_kw = {}
        self.block = False
        self.release = threading.Event()

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        self.calls.append(("ask", text))
        return "plain:" + text, session_id or "sid-1"

    def ask_stream(self, text, session_id=None, label=None, attachments=(), workdir=None, decide=None,
                   progress=None, handle=None, **kw):
        self.calls.append(("stream", text))
        self.last_kw = kw
        progress("Read", {"file_path": "a.txt"})
        end = time.time() + 5
        while self.block and not self.release.is_set() and not handle.cancelled and time.time() < end:
            time.sleep(0.01)
        if handle.cancelled:
            raise BackendError("stopped")
        if kw.get("mode") in ("auto", "danger", "edits"):  # modes where the agent never asks
            progress("Bash", self.action)
            return "ran it without asking", session_id or "sid-1"
        if kw.get("mode") == "plan":
            return "Step 1: do the thing. Step 2: check it.", session_id or "sid-1"
        allowed, message = decide("Bash", self.action)
        if handle.cancelled:
            raise BackendError("stopped")
        return ("ran it" if allowed else "ok, waiting for you"), session_id or "sid-1"


class NoStreamBackend(Backend):
    name = "plain"

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        return "x", "sid"


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class StreamBotTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.client = FakeClient()
        self.n = 0
        self.bot = None

    def tearDown(self):
        if self.bot is not None:
            if self.bot.gate:
                self.bot.gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir.name, ignore_errors=True)

    def make(self, enabled=True, backend=None, allow=(), timeout=5):
        d = self.dir.name
        self.backend = backend or FakeBackend()
        router = Router(SessionStore(os.path.join(d, "s.json")), self.backend, os.path.join(d, "ws"), stream_enabled=enabled)
        gate = Gatekeeper(Policy(allow=allow), Broker(timeout=timeout), Audit(os.path.join(d, "audit.log"))) if enabled else None
        self.bot = Bot(self.client, router, State(os.path.join(d, "state.json")), os.path.join(d, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=0)
        return self.bot

    def say(self, text):
        self.n += 1
        self.bot.process(upd(msg(f"m{self.n}", text)))

    def texts(self):
        return [t for _, t in self.client.sent]

    def has(self, needle):
        return any(needle in t for t in self.texts())

    def test_off_by_default(self):
        self.make(enabled=False)
        self.say("@w +stream hi")
        self.assertTrue(wait_for(lambda: self.texts() == [STREAM_OFF]))
        self.assertEqual(self.backend.calls, [])

    def test_backend_without_approvals(self):
        self.make(backend=NoStreamBackend())
        self.say("@w +stream hi")
        self.assertTrue(wait_for(lambda: self.has("can't ask for approvals")))

    def test_enable_without_message(self):
        self.make()
        self.say("@w +stream")
        self.assertTrue(wait_for(lambda: self.has("Stream mode is on for @w")))
        self.assertTrue(self.has("not end-to-end encrypted"))
        self.assertEqual(self.backend.calls, [])

    def test_approve_flow(self):
        self.make()
        self.bot.progress_every = 60  # real-world batching: lines are held back, so the asked-about one can be dropped
        self.say("@w +stream run the tests")
        self.assertTrue(wait_for(lambda: self.has("wants to:\n```npm test```")))
        self.assertFalse(self.has("\U0001F4D6 Read a.txt"))  # the action being asked about is not announced twice
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))
        self.assertTrue(self.has("Allowed #1."))
        self.assertTrue(self.has("not end-to-end encrypted"))  # first use of stream mode in this session
        self.assertEqual(self.backend.calls, [("stream", "run the tests")])

    def test_reject_flow_then_next_instruction_continues(self):
        self.make()
        self.say("@w +stream run the tests")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nok, waiting for you")))
        self.assertTrue(self.has("Rejected #1. Waiting for your next instruction."))
        self.say("try something else")  # no @name: the stream session is the last one used
        self.assertTrue(wait_for(lambda: self.backend.calls[-1] == ("stream", "try something else")))

    def test_numbered_and_always(self):
        self.make()
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("y9")
        self.assertTrue(self.has("not #9"))
        self.say("a1")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))
        self.say("again")  # same command is remembered, so no new question
        self.assertTrue(wait_for(lambda: sum("[@w]\n\nran it" in t for t in self.texts()) == 2))
        self.assertEqual(sum("wants to:" in t for t in self.texts()), 1)

    def test_other_text_while_waiting_is_not_an_answer(self):
        self.make()
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("yes and also remove everything")
        self.assertTrue(self.has("Approval #1 is waiting"))
        self.assertEqual(self.backend.calls, [("stream", "go")])  # not forwarded as a new instruction
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("ok, waiting for you")))

    def test_busy_while_a_task_runs(self):
        self.make()
        self.backend.block = True
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.backend.calls))
        self.say("@other +stream hello")
        self.assertTrue(self.has("A task is still running"))
        self.assertEqual(self.backend.calls, [("stream", "go")])
        self.backend.release.set()
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("@other +stream hello")  # while an approval is open, only yes/no (or !stop) is accepted
        self.assertTrue(self.has("Approval #1 is waiting"))
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("ok, waiting for you")))

    def test_stop(self):
        self.make()
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("!stop")
        self.assertTrue(wait_for(lambda: self.has("Task stopped.")))
        self.assertTrue(self.has("Stopping the running task."))
        self.assertIsNone(self.bot.active)

    def test_stop_with_nothing_running(self):
        self.make()
        self.say("!stop")
        self.assertEqual(self.texts(), ["Nothing is running."])

    def test_timeout_counts_as_no(self):
        self.make(timeout=0.2)
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nok, waiting for you")))
        self.assertTrue(self.has("timed out"))

    def test_policy_block_and_allow_rule(self):
        self.make(allow=["npm test"])
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))
        self.assertFalse(self.has("wants to:"))  # on the allow list: no question
        self.backend.action = {"command": "sudo reboot"}
        self.say("again")
        self.assertTrue(wait_for(lambda: self.has("Blocked by policy")))
        self.assertTrue(wait_for(lambda: self.has("ok, waiting for you")))

    def test_plain_yes_is_normal_chat_when_nothing_waits(self):
        self.make()
        self.say("@plain hello")  # a normal (non-stream) session
        self.assertTrue(wait_for(lambda: self.has("plain:hello")))
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("plain:yes")))

    def test_mode_off(self):
        self.make()
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))
        self.say("!mode w off")
        self.assertTrue(self.has("back to normal chat"))
        self.say("hello")
        self.assertTrue(wait_for(lambda: self.has("plain:hello")))

    def test_pending_command(self):
        self.make()
        self.say("!pending")
        self.assertEqual(self.texts(), ["No approval is waiting."])
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("!pending")
        self.assertTrue(self.has("Waiting for you: #1"))
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("ok, waiting for you")))

    def test_audit_log(self):
        self.make()
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("ok, waiting for you")))
        with open(os.path.join(self.dir.name, "audit.log"), encoding="utf-8") as f:
            self.assertIn('"outcome": "rejected"', f.read())


if __name__ == "__main__":
    unittest.main()
