import os
import shutil
import socket
import tempfile
import threading
import time
import unittest

from tests.test_bot import FakeClient, FakeRouter, msg, upd
from whatsclaw import livesocket as L
from whatsclaw.bot import Bot
from whatsclaw.state import State

UNIX = hasattr(socket, "AF_UNIX")


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class IdleClient(FakeClient):
    """A WhatsApp client with nothing to deliver: poll waits a moment and returns None."""

    def poll(self, offset):
        time.sleep(0.02)
        return None


def events_until(client, predicate, limit=40):
    got = []
    for _ in range(limit):
        msg_ = client.read()
        if msg_ is None:
            break
        if "event" in msg_:
            got.append(msg_["event"])
            if predicate(msg_["event"]):
                break
    return got


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wce")
        self.agent_dir = os.path.join(self.dir, "a")
        self.client = IdleClient()
        self.stop = threading.Event()
        self.logs = []
        self.bot = Bot(self.client, FakeRouter(), State(os.path.join(self.dir, "state.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, stop=self.stop, log=self.logs.append)
        self.bot.live = L.LiveServer(self.agent_dir, self.bot.hub, agent="work", on_say=self.bot.terminal_say,
                                     on_stop=self.bot.terminal_stop)
        self.thread = threading.Thread(target=self.bot.run, daemon=True)
        self.thread.start()
        self.assertTrue(wait_for(lambda: os.path.exists(self.bot.live.sock_path)), self.logs)
        self.attached = []

    def tearDown(self):
        for c in self.attached:
            c.close()
        self.stop.set()
        self.thread.join(5)
        shutil.rmtree(self.dir, ignore_errors=True)

    def attach(self, **hello):
        c = L.LiveClient(self.agent_dir, **hello)
        self.attached.append(c)
        return c

    def test_a_phone_message_shows_up_in_the_terminal_and_the_reply_follows(self):
        c = self.attach(replay=0)
        self.bot.process(upd(msg("1", "what is 2+2")))
        seen = events_until(c, lambda e: e["kind"] == "reply")
        self.assertEqual([(e["kind"], e["source"], e["text"]) for e in seen],
                         [("message", "phone", "what is 2+2"), ("reply", "agent", "re:what is 2+2")])

    def test_typing_in_the_terminal_reaches_the_agent_and_the_phone(self):
        self.bot.process(upd(msg("1", "hello")))  # the phone chat exists
        self.client.sent.clear()
        c = self.attach(replay=0)
        c.send({"say": "from my laptop"})
        seen = events_until(c, lambda e: e["kind"] == "reply")
        self.assertEqual(seen[0]["source"], "terminal")
        self.assertEqual(seen[-1]["text"], "re:from my laptop")
        self.assertTrue(wait_for(lambda: len(self.client.sent) == 2))
        self.assertEqual([t for _, t in self.client.sent], ["\U0001F4BB from my laptop", "re:from my laptop"])

    def test_a_quiet_terminal_keeps_the_phone_out_of_it(self):
        self.bot.process(upd(msg("1", "hello")))
        self.client.sent.clear()
        c = self.attach(replay=0, quiet=True)
        c.send({"say": "just me"})
        events_until(c, lambda e: e["kind"] == "reply")
        self.assertEqual(self.client.sent, [])

    def test_attaching_late_replays_what_happened_while_away(self):
        self.bot.process(upd(msg("1", "first")))
        self.bot.process(upd(msg("2", "second")))
        c = self.attach(replay=20)
        seen = events_until(c, lambda e: e["text"] == "re:second")
        self.assertEqual([e["text"] for e in seen], ["first", "re:first", "second", "re:second"])

    def test_detaching_leaves_the_bot_and_the_phone_working(self):
        c = self.attach()
        self.assertTrue(wait_for(lambda: self.bot.live.clients == 1))
        c.send({"detach": True})
        self.assertTrue(wait_for(lambda: self.bot.live.clients == 0))
        self.bot.process(upd(msg("1", "still there?")))
        self.assertEqual(self.client.sent[-1][1], "re:still there?")
        self.assertTrue(self.thread.is_alive())

    def test_the_phone_can_detach_the_terminal(self):
        c = self.attach()
        self.assertTrue(wait_for(lambda: self.bot.live.clients == 1))
        self.bot.process(upd(msg("1", "!detach")))
        self.assertIn("Detached 1 terminal", self.client.sent[-1][1])
        self.assertTrue(wait_for(lambda: self.bot.live.clients == 0))
        said = []
        for _ in range(10):
            m = c.read()
            if m is None:
                break
            said.append(m)
        self.assertTrue(any(m.get("bye") == "detached from the phone" for m in said), said)

    def test_stopping_the_bot_closes_the_socket_and_tells_the_terminal(self):
        c = self.attach()
        self.assertTrue(wait_for(lambda: self.bot.live.clients == 1))
        self.stop.set()
        self.thread.join(5)
        self.assertFalse(os.path.exists(os.path.join(self.agent_dir, L.SOCKET_NAME)))
        self.assertFalse(os.path.exists(os.path.join(self.agent_dir, L.TOKEN_NAME)))
        said = []
        for _ in range(10):
            m = c.read()
            if m is None:
                break
            said.append(m)
        self.assertTrue(any("WhatsClaw stopped" in str(m) for m in said), said)


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class CannotListenTests(unittest.TestCase):
    def test_a_socket_that_cannot_start_does_not_stop_the_bot(self):
        d = tempfile.mkdtemp(prefix="wce")
        try:
            logs, stop = [], threading.Event()
            bot = Bot(IdleClient(), FakeRouter(), State(os.path.join(d, "state.json")), d, now=lambda: 1010, stop=stop,
                      log=logs.append)
            bot.live = L.LiveServer(os.path.join(d, "x" * 120), bot.hub)  # a path far too long for a Unix socket
            t = threading.Thread(target=bot.run, daemon=True)
            t.start()
            self.assertTrue(wait_for(lambda: any("live terminals are off" in m for m in logs)))
            self.assertIsNone(bot.live)
            bot.process(upd(msg("1", "hi")))
            self.assertEqual(bot.client.sent[-1][1], "re:hi")
            stop.set()
            t.join(5)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
