import os
import shutil
import tempfile
import unittest

from tests.test_bot import FakeClient, FakeRouter, msg, upd
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.bot import Bot
from whatsclaw.hub import Hub
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class BotFeedTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.client = FakeClient()
        self.hub = Hub()

    def tearDown(self):
        self.dir.cleanup()

    def bot(self, router=None):
        return Bot(self.client, router or FakeRouter(), State(os.path.join(self.dir.name, "state.json")),
                   os.path.join(self.dir.name, "stage"), max_age=900, now=lambda: 1010, typing_every=3600, hub=self.hub)

    def test_a_phone_message_and_its_reply_reach_the_feed(self):
        sub = self.hub.subscribe(0)
        self.bot().process(upd(msg("a", "hello there")))
        first, second = sub.get(), sub.get()
        self.assertEqual((first.kind, first.source, first.text), ("message", "phone", "hello there"))
        self.assertEqual((second.kind, second.source, second.text), ("reply", "agent", "re:hello there"))

    def test_the_feed_gets_the_same_text_the_phone_got(self):
        sub = self.hub.subscribe(0)
        self.bot().process(upd(msg("a", "x")))
        sub.get()
        self.assertEqual(sub.get().text, self.client.sent[-1][1])

    def test_a_bot_without_a_hub_still_works(self):
        b = Bot(self.client, FakeRouter(), State(os.path.join(self.dir.name, "s2.json")), self.dir.name, now=lambda: 1010)
        b.process(upd(msg("a", "hi")))
        self.assertEqual(self.client.sent, [("user:1", "re:hi")])

    def test_the_owner_is_remembered_for_later_mirroring(self):
        b = self.bot()
        self.assertIsNone(b.owner)
        b.process(upd(msg("a", "hi")))
        self.assertEqual(b.owner, "user:1")

    def test_an_old_or_duplicate_message_is_not_published(self):
        b = self.bot()
        b.process(upd(msg("a", "hi")))
        b.process(upd(msg("a", "hi")))  # duplicate
        self.assertEqual(len([e for e in self.hub.recent(50) if e.kind == "message"]), 1)

    def test_a_failing_handler_does_not_publish_a_reply(self):
        b = self.bot(FakeRouter(fail=RuntimeError("boom")))
        b.log = lambda m: None
        b.process(upd(msg("a", "hi")))
        self.assertEqual([e.kind for e in self.hub.recent(50)], ["message"])


class StreamFeedTests(unittest.TestCase):
    """Stream turns: every tool, every approval question and every answer reaches the feed, even though the chat
    hides the tool lines."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.client = FakeClient()
        self.bot = None

    def tearDown(self):
        if self.bot is not None:
            self.bot.gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir.name, ignore_errors=True)

    def make(self):
        d = self.dir.name
        backend = FakeBackend()
        router = Router(SessionStore(os.path.join(d, "s.json")), backend, os.path.join(d, "ws"), stream_enabled=True)
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(d, "audit.log")))
        self.bot = Bot(self.client, router, State(os.path.join(d, "state.json")), os.path.join(d, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=0)
        return self.bot

    def test_feed_tools_and_approvals_are_published_and_the_chat_stays_quiet(self):
        bot = self.make()
        hub = bot.hub
        sub = hub.subscribe(0)
        bot.process(upd(msg("1", "@dev +stream run the tests")))
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))
        bot.process(upd(msg("2", "yes")))
        self.assertTrue(wait_for(lambda: bot.active is None))
        events = []
        while True:
            e = sub.get()
            if e is None:
                break
            events.append(e)
        kinds = [(e.kind, e.source) for e in events]
        self.assertIn(("tool", "agent"), kinds)
        self.assertIn(("approval", "agent"), kinds)
        self.assertIn(("notice", "phone"), kinds)  # the yes was answered from the phone
        self.assertTrue(any("npm test" in e.text for e in events if e.kind == "approval"))
        self.assertTrue(any(e.kind == "tool" and "a.txt" in e.text for e in events))
        chat = " ".join(t for _, t in self.client.sent)
        self.assertNotIn("a.txt", chat)  # show_tools is off, so no tool line reaches WhatsApp

    def test_feed_blocked_actions_show_up_as_notices(self):
        bot = self.make()
        sub = bot.hub.subscribe(0)
        bot.gate.notify = lambda t: None
        bot.process(upd(msg("1", "@dev +stream go")))
        self.assertTrue(wait_for(lambda: bot.gate.broker.pending is not None))
        bot.process(upd(msg("2", "no")))
        self.assertTrue(wait_for(lambda: bot.active is None))
        texts = []
        while True:
            e = sub.get()
            if e is None:
                break
            texts.append(e.text)
        self.assertTrue(any("Rejected" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
