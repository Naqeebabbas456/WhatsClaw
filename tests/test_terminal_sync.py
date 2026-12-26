import json
import os
import shutil
import tempfile
import threading
import unittest

from tests.test_bot import FakeClient, FakeRouter, msg, upd
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.bot import BUSY_PHONE, BUSY_TERMINAL, Bot
from whatsclaw.hub import Hub
from whatsclaw.router import Reply, Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class SlowRouter(FakeRouter):
    """A router whose turn waits until released, to test the one-turn-at-a-time rule."""

    def __init__(self):
        super().__init__()
        self.release, self.started = threading.Event(), threading.Event()

    def handle(self, text, attachments=()):
        self.started.set()
        self.release.wait(5)
        return Reply("slow:" + text)


class FakeLive:
    def __init__(self, clients=0):
        self.clients, self.detached = clients, []

    def detach_all(self, reason="detached"):
        n, self.clients = self.clients, 0
        self.detached.append(reason)
        return n


def feed(sub):
    out = []
    while True:
        e = sub.get()
        if e is None:
            return out
        out.append(e)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcs")
        self.client = FakeClient()
        self.hub = Hub()
        self.sub = self.hub.subscribe(0)
        self.bot = None

    def tearDown(self):
        if self.bot is not None and self.bot.gate is not None:
            self.bot.gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def plain(self, router=None):
        self.router = router or FakeRouter()
        self.bot = Bot(self.client, self.router, State(os.path.join(self.dir, "state.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, hub=self.hub)
        return self.bot

    def streaming(self):
        d = self.dir
        self.backend = FakeBackend()
        router = Router(SessionStore(os.path.join(d, "s.json")), self.backend, os.path.join(d, "ws"), stream_enabled=True)
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(d, "audit.log")))
        self.bot = Bot(self.client, router, State(os.path.join(d, "state.json")), os.path.join(d, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=0, hub=self.hub)
        return self.bot

    def phone_texts(self):
        return [t for _, t in self.client.sent]


class TerminalChatTests(Base):
    def test_a_terminal_message_gets_an_answer_everywhere(self):
        bot = self.plain()
        bot.process(upd(msg("a", "hello from the phone")))  # the phone chat exists
        self.client.sent.clear()
        feed(self.sub)
        bot.terminal_say("what time is it")
        self.assertTrue(wait_for(lambda: len(self.phone_texts()) == 2))
        self.assertEqual(self.phone_texts(), ["\U0001F4BB what time is it", "re:what time is it"])
        events = feed(self.sub)
        self.assertEqual([(e.kind, e.source) for e in events], [("message", "terminal"), ("reply", "agent")])
        self.assertEqual(self.router.calls[-1][0], "what time is it")  # the same session and router as the phone

    def test_quiet_keeps_the_reply_and_the_echo_off_the_phone(self):
        bot = self.plain()
        bot.process(upd(msg("a", "hi")))
        self.client.sent.clear()
        bot.terminal_say("private question", quiet=True)
        self.assertTrue(wait_for(lambda: any(e.kind == "reply" for e in feed(self.sub))))
        self.assertEqual(self.phone_texts(), [])

    def test_with_no_phone_chat_yet_nothing_is_sent_and_nothing_breaks(self):
        bot = self.plain()
        self.assertIsNone(bot.owner)
        bot.terminal_say("anyone there")
        self.assertTrue(wait_for(lambda: any(e.kind == "reply" for e in feed(self.sub))))
        self.assertEqual(self.client.sent, [])

    def test_the_phone_chat_owner_survives_a_restart(self):
        self.plain().process(upd(msg("a", "hi")))
        with open(os.path.join(self.dir, "state.json")) as f:
            self.assertEqual(json.load(f)["owner"], "user:1")
        again = Bot(self.client, FakeRouter(), State(os.path.join(self.dir, "state.json")), self.dir, now=lambda: 1010)
        self.assertEqual(again.owner, "user:1")

    def test_blank_input_does_nothing(self):
        bot = self.plain()
        bot.terminal_say("   ")
        self.assertEqual(feed(self.sub), [])

    def test_a_failing_turn_tells_the_terminal_not_the_phone(self):
        bot = self.plain(FakeRouter(fail=RuntimeError("boom")))
        bot.log = lambda m: None
        bot.owner = "user:1"
        bot.terminal_say("x", quiet=True)
        self.assertTrue(wait_for(lambda: any("error" in e.text for e in feed(self.sub))))
        self.assertEqual(self.client.sent, [])


class OneTurnAtATimeTests(Base):
    def test_a_terminal_message_while_the_phone_is_busy_is_told_so(self):
        router = SlowRouter()
        bot = self.plain(router)
        t = threading.Thread(target=bot.process, args=(upd(msg("a", "long one")),), daemon=True)
        t.start()
        self.assertTrue(router.started.wait(5))
        bot.terminal_say("me too", quiet=True)
        self.assertTrue(wait_for(lambda: any(e.text == BUSY_PHONE for e in feed(self.sub))))
        router.release.set()
        t.join(5)

    def test_a_phone_message_while_a_terminal_turn_runs_is_told_so(self):
        router = SlowRouter()
        bot = self.plain(router)
        bot.owner = "user:1"
        bot.terminal_say("from the terminal", quiet=True)
        self.assertTrue(router.started.wait(5))
        bot.process(upd(msg("b", "from the phone")))
        self.assertIn(BUSY_TERMINAL, self.phone_texts())
        router.release.set()
        self.assertTrue(wait_for(lambda: any(e.kind == "reply" for e in feed(self.sub))))

    def test_after_a_turn_ends_the_next_message_is_accepted(self):
        bot = self.plain()
        bot.owner = "user:1"
        bot.terminal_say("one", quiet=True)
        self.assertTrue(wait_for(lambda: not bot._chat_busy.locked() and len(self.router.calls) == 1))
        bot.process(upd(msg("c", "two")))
        self.assertEqual(self.phone_texts()[-1], "re:two")


class SharedApprovalTests(Base):
    def ask_for_approval(self, from_phone=True):
        bot = self.streaming()
        bot.process(upd(msg("1", "@dev +stream run the tests")))
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))
        return bot

    def test_the_question_goes_to_the_phone_and_the_terminal(self):
        bot = self.ask_for_approval()
        asked = [t for t in self.phone_texts() if "wants to" in t]
        self.assertEqual(len(asked), 1)
        self.assertTrue(any(e.kind == "approval" and "npm test" in e.text for e in feed(self.sub)))
        bot.terminal_say("no")

    def test_yes_typed_in_the_terminal_allows_it_and_tells_the_phone(self):
        bot = self.ask_for_approval()
        bot.terminal_say("yes")
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertTrue(any("Allowed #1" in t and "terminal" in t for t in self.phone_texts()))
        self.assertTrue(wait_for(lambda: any("ran it" in t for t in self.phone_texts())))  # delivered just after the task ends

    def test_no_typed_in_the_terminal_rejects_it(self):
        bot = self.ask_for_approval()
        bot.terminal_say("no")
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertTrue(any("Rejected #1" in t for t in self.phone_texts()))

    def test_yes_from_the_phone_still_works_and_the_terminal_sees_it(self):
        bot = self.ask_for_approval()
        feed(self.sub)
        bot.process(upd(msg("2", "yes")))
        self.assertTrue(wait_for(lambda: bot.active is None))
        notices = [e for e in feed(self.sub) if e.kind == "notice" and "Allowed #1" in e.text]
        self.assertEqual(notices[0].source, "phone")

    def test_the_first_answer_wins_and_a_late_one_is_ordinary_chat(self):
        bot = self.ask_for_approval()
        bot.terminal_say("yes")
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertEqual(len([c for c in self.backend.calls if c[0] == "stream"]), 1)  # only the first task ran so far
        bot.process(upd(msg("3", "yes")))  # nothing is waiting any more: this is a new message, not a second approval
        self.assertTrue(wait_for(lambda: len([c for c in self.backend.calls if c[0] == "stream"]) == 2))
        self.assertIn("yes", self.backend.calls[-1][1])  # the late "yes" went to the agent as an ordinary message
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))  # the new message asks for its own approval
        self.assertEqual(bot.gate.broker.pending.number, 2)
        bot.terminal_say("no")

    def test_a_quiet_terminal_still_tells_the_phone_who_answered(self):
        bot = self.ask_for_approval()
        bot.terminal_say("yes", quiet=True)
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertTrue(any("answered in the terminal" in t for t in self.phone_texts()))

    def test_a_stray_message_while_an_approval_waits_gets_a_reminder_in_the_terminal(self):
        bot = self.ask_for_approval()
        feed(self.sub)
        bot.terminal_say("what is this")
        self.assertTrue(wait_for(lambda: any("Approval #1 is waiting" in e.text for e in feed(self.sub))))
        bot.terminal_say("no")


class TerminalStreamTests(Base):
    def test_a_stream_task_started_in_the_terminal_asks_on_both_sides(self):
        bot = self.streaming()
        bot.owner = "user:1"
        bot.terminal_say("@dev +stream run the tests")
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))
        self.assertTrue(any("wants to" in t for t in self.phone_texts()))
        self.assertTrue(any(e.kind == "approval" for e in feed(self.sub)))
        bot.terminal_say("yes")
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertTrue(any(e.kind == "reply" and "ran it" in e.text for e in feed(self.sub)))

    def test_quiet_stream_replies_stay_off_the_phone_but_questions_do_not(self):
        bot = self.streaming()
        bot.owner = "user:1"
        bot.terminal_say("@dev +stream run the tests", quiet=True)
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))
        bot.terminal_say("yes", quiet=True)
        self.assertTrue(wait_for(lambda: bot.active is None))
        phone = self.phone_texts()
        self.assertTrue(any("wants to" in t for t in phone))       # the question was shown
        self.assertFalse(any("ran it" in t for t in phone))  # the answer was not mirrored

    def test_a_second_stream_task_is_refused_while_one_runs(self):
        bot = self.streaming()
        self.backend.block = True
        bot.terminal_say("@dev +stream first")
        self.assertTrue(wait_for(lambda: bot.active is not None))
        bot.terminal_say("@dev +stream second", quiet=True)
        self.assertTrue(wait_for(lambda: any(e.text == BUSY_PHONE for e in feed(self.sub))))
        self.backend.release.set()
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))  # the first task goes on to ask
        bot.terminal_say("no")

    def test_ctrl_c_in_the_terminal_stops_the_task(self):
        bot = self.streaming()
        bot.owner = "user:1"
        self.backend.block = True
        bot.terminal_say("@dev +stream long job")
        self.assertTrue(wait_for(lambda: bot.active is not None))
        bot.terminal_stop()
        self.assertTrue(wait_for(lambda: bot.active is None))
        self.assertTrue(any("stopped" in t.lower() for t in self.phone_texts()))

    def test_stop_with_nothing_running_says_so_in_the_terminal_only(self):
        bot = self.streaming()
        bot.owner = "user:1"
        bot.terminal_stop()
        self.assertEqual(self.client.sent, [])
        self.assertTrue(any("Nothing is running" in e.text for e in feed(self.sub)))


class TerminalCommandTests(Base):
    def test_terminal_command_counts_attached_terminals(self):
        bot = self.plain()
        bot.live = FakeLive(clients=2)
        bot.process(upd(msg("a", "!terminal")))
        self.assertIn("2 terminals are attached", self.phone_texts()[-1])
        self.assertEqual(self.router.calls, [])  # not passed on to the AI

    def test_terminal_command_with_none_attached_shows_how(self):
        bot = self.plain()
        bot.live = FakeLive(clients=0)
        bot.process(upd(msg("a", "!terminal")))
        self.assertIn("whatsclaw attach", self.phone_texts()[-1])

    def test_detach_from_the_phone_disconnects_every_terminal(self):
        bot = self.plain()
        bot.live = FakeLive(clients=3)
        bot.process(upd(msg("a", "!detach")))
        self.assertIn("Detached 3 terminals", self.phone_texts()[-1])
        self.assertEqual(bot.live.detached, ["detached from the phone"])
        self.assertEqual(self.router.calls, [])

    def test_detach_with_none_attached_is_harmless(self):
        bot = self.plain()
        bot.live = FakeLive(clients=0)
        bot.process(upd(msg("a", "!detach")))
        self.assertIn("No terminal was attached", self.phone_texts()[-1])

    def test_without_live_terminals_the_commands_explain_why(self):
        bot = self.plain()
        bot.process(upd(msg("a", "!terminal")))
        self.assertIn("turned off", self.phone_texts()[-1])

    def test_these_commands_work_in_a_different_case(self):
        bot = self.plain()
        bot.live = FakeLive(clients=1)
        bot.process(upd(msg("a", "!DETACH")))
        self.assertIn("Detached 1 terminal.", self.phone_texts()[-1])


if __name__ == "__main__":
    unittest.main()
