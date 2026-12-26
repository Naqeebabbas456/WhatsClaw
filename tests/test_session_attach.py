"""`whatsclaw attach SESSION`: follow one session (the @name made in WhatsApp) instead of the whole agent."""
import os
import shutil
import socket
import tempfile
import threading
import unittest

from tests.test_attach import Args, Home, Tty
from tests.test_bot import FakeClient
from tests.test_live_end_to_end import IdleClient, events_until
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw import attach as A
from whatsclaw import config as C
from whatsclaw import livesocket as L
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.bot import Bot
from whatsclaw.hub import Hub, follows
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State

UNIX = hasattr(socket, "AF_UNIX")


def drain(sub):
    out = []
    while True:
        e = sub.get()
        if e is None:
            return out
        out.append(e)


class FeedFilterTests(unittest.TestCase):
    def test_follows(self):
        self.assertTrue(follows("work", None))
        self.assertTrue(follows("work", ""))
        self.assertTrue(follows("work", "work"))
        self.assertFalse(follows("work", "terminal"))
        self.assertTrue(follows("", "terminal"))  # events that belong to no session reach everyone

    def test_a_subscription_to_one_session_sees_only_that_session(self):
        hub = Hub()
        sub = hub.subscribe(0, "terminal")
        hub.publish("message", "phone", "a", "work")
        hub.publish("message", "phone", "b", "terminal")
        hub.publish("notice", "system", "WhatsClaw is stopping", "")
        self.assertEqual([e.text for e in drain(sub)], ["b", "WhatsClaw is stopping"])

    def test_the_replay_counts_only_that_sessions_events(self):
        hub = Hub()
        for n in range(6):
            hub.publish("message", "phone", f"t{n}", "terminal")
            hub.publish("message", "phone", f"w{n}", "work")
        got = [e.text for e in drain(hub.subscribe(3, "terminal"))]
        self.assertEqual(got, ["t3", "t4", "t5"])

    def test_events_for_another_session_never_drop_a_slow_listener(self):
        hub = Hub()
        sub = hub.subscribe(0, "terminal")
        for n in range(2000):  # far more than the queue holds
            hub.publish("message", "phone", str(n), "work")
        self.assertFalse(sub.dropped)
        self.assertFalse(sub.closed)


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class SocketTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcq")
        self.hub, self.said = Hub(), []
        self.server = L.LiveServer(self.dir, self.hub, agent="work",
                                   on_say=lambda *a: self.said.append(a), on_stop=lambda: None)
        ok, why = self.server.start()
        self.assertTrue(ok, why)
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.server.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def connect(self, **hello):
        c = L.LiveClient(self.dir, **hello)
        self.clients.append(c)
        return c

    def test_a_session_terminal_gets_only_its_session(self):
        c = self.connect(session="terminal", replay=0)
        self.assertEqual(c.hello["session"], "terminal")
        self.hub.publish("reply", "agent", "for work", "work")
        self.hub.publish("reply", "agent", "for terminal", "terminal")
        got = events_until(c, lambda e: e["text"] == "for terminal")
        self.assertEqual([e["text"] for e in got], ["for terminal"])

    def test_the_session_name_is_lowercased(self):
        self.assertEqual(self.connect(session="Terminal").hello["session"], "terminal")

    def test_typed_text_carries_the_session(self):
        self.connect(session="terminal", quiet=True).send({"say": "hello"})
        self.assertTrue(wait_for(lambda: self.said))
        self.assertEqual(self.said[0], ("hello", True, "terminal"))

    def test_a_terminal_with_no_session_still_calls_on_say_the_old_way(self):
        self.connect().send({"say": "hello"})
        self.assertTrue(wait_for(lambda: self.said))
        self.assertEqual(self.said[0], ("hello", False))

    def test_a_bad_session_name_is_refused(self):
        for bad in ("two words", "a/b", "x" * 31, "../x"):
            with self.assertRaises(L.LiveError):
                self.connect(session=bad)

    def test_the_audit_note_names_the_session(self):
        notes = []
        self.server.audit = notes.append
        self.connect(session="terminal")
        self.assertTrue(wait_for(lambda: notes))
        self.assertIn("@terminal", notes[0])


class ChoiceTests(unittest.TestCase):
    """Which agent and which session `whatsclaw attach NAME` means."""

    def setUp(self):
        self.home = Home()
        self.out, self.calls = [], []
        self.add_session("work", "terminal")

    def tearDown(self):
        self.home.cleanup()

    def add_session(self, agent, name):
        os.makedirs(self.home.agent_dir(agent), exist_ok=True)
        SessionStore(os.path.join(self.home.agent_dir(agent), "sessions.json")).put(name, "claude-cli", "id-" + name)

    def attach(self, args):
        def factory(data_dir, **hello):
            self.calls.append((data_dir, hello))
            raise L.LiveError("stop here")  # the choice is made by now; do not run a terminal

        return A.cmd_attach(args, self.home.path, out=self.out.append, env={}, stdin=Tty(), stdout=Tty(),
                            ancestors=lambda: [], client_factory=factory)

    def test_a_session_name_attaches_to_that_session(self):
        self.attach(Args(session="terminal"))
        self.assertEqual(self.calls[0][1]["session"], "terminal")
        self.assertEqual(self.calls[0][0], self.home.agent_dir("work"))

    def test_an_at_sign_and_capitals_are_forgiven(self):
        self.attach(Args(session="@Terminal"))
        self.assertEqual(self.calls[0][1]["session"], "terminal")

    def test_no_name_follows_the_whole_agent(self):
        self.attach(Args())
        self.assertEqual(self.calls[0][1]["session"], "")

    def test_an_unknown_session_lists_the_real_ones(self):
        self.assertEqual(self.attach(Args(session="nope")), 1)
        self.assertEqual(self.calls, [])
        self.assertIn("no session called @nope", self.out[0])
        self.assertIn("@terminal", self.out[0])

    def test_an_agent_name_given_as_the_session_is_explained(self):
        self.assertEqual(self.attach(Args(session="work")), 1)
        self.assertIn("--agent work", self.out[0])

    def test_an_agent_with_no_sessions_says_to_send_a_message_first(self):
        self.home.cleanup()
        self.home = Home()
        self.assertEqual(self.attach(Args(session="terminal")), 1)
        self.assertIn("no sessions yet", self.out[0])

    def test_with_two_agents_the_one_that_has_the_session_is_used(self):
        self.home.second_agent()
        self.attach(Args(session="terminal"))
        self.assertEqual(self.calls[0][0], self.home.agent_dir("work"))

    def test_with_two_agents_and_the_session_in_both_it_asks_which(self):
        self.home.second_agent()
        self.add_session("home", "terminal")
        self.assertEqual(self.attach(Args(session="terminal")), 1)
        self.assertIn("--agent", self.out[0])
        self.assertEqual(self.calls, [])

    def test_agent_flag_picks_the_agent(self):
        self.home.second_agent()
        self.add_session("home", "terminal")
        self.attach(Args(session="terminal", agent="home"))
        self.assertEqual(self.calls[0][0], self.home.agent_dir("home"))

    def test_with_two_agents_and_no_session_it_asks_for_an_agent(self):
        self.home.second_agent()
        self.assertEqual(self.attach(Args()), 1)
        self.assertIn("whatsclaw attach NAME", self.out[0])

    def test_a_session_nobody_has_is_not_guessed_with_two_agents(self):
        self.home.second_agent()
        self.assertEqual(self.attach(Args(session="ghost")), 1)
        self.assertIn("No agent has a session called @ghost", self.out[0])


class SayToRouter:
    """A router that records what it is asked, and answers like the real one for @name."""

    def __init__(self):
        self.asked = []
        self.store = type("S", (), {"last": "work"})()

    def _target(self, t):
        if t.startswith("@"):
            name, _, rest = t[1:].partition(" ")
            return name.lower(), rest
        return self.store.last, t

    def wants_stream(self, text):
        return False

    def handle(self, text, attachments=(), io=None):
        from whatsclaw.router import Reply
        self.asked.append(text)
        name = self._target(text)[0]
        self.store.last = name
        return Reply(f"[@{name}] ok")


class OneAgentSetupTests(unittest.TestCase):
    """The old setup has no config.toml; its key is a variable only the `run` window has."""

    def setUp(self):
        self.home = Home()
        os.remove(os.path.join(self.home.path, "config.toml"))  # the old setup has none
        self.out, self.calls = [], []
        data = self.home.path  # the agent called default keeps its data right in the home folder
        SessionStore(os.path.join(data, "sessions.json")).put("terminal", "claude-cli", "id-1")

    def tearDown(self):
        self.home.cleanup()

    def run_with_socket(self, present):
        sock = os.path.join(self.home.path, "live.sock")
        if present:
            open(sock, "w").close()

        def factory(data_dir, **hello):
            self.calls.append((data_dir, hello))
            raise L.LiveError("stop here")

        return A.cmd_attach(Args(session="terminal"), self.home.path, out=self.out.append, env={},
                            stdin=Tty(), stdout=Tty(), ancestors=lambda: [], client_factory=factory)

    def test_a_window_without_the_key_still_finds_the_running_agent(self):
        self.run_with_socket(True)
        self.assertEqual(self.calls[0][0], self.home.path)
        self.assertEqual(self.calls[0][1]["session"], "terminal")

    def test_no_running_agent_keeps_the_old_message(self):
        with self.assertRaises(C.ConfigError):
            self.run_with_socket(False)

    def test_detach_works_there_too(self):
        open(os.path.join(self.home.path, "live.sock"), "w").close()
        got = []

        def factory(data_dir, **hello):
            got.append(data_dir)
            raise L.LiveError("nothing")

        A.cmd_detach(Args(name=None), self.home.path, out=self.out.append, env={}, client_factory=factory)
        self.assertEqual(got, [self.home.path])


class BotTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcb")
        self.client = FakeClient()
        self.router = SayToRouter()
        self.bot = Bot(self.client, self.router, State(os.path.join(self.dir, "state.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600)
        self.bot.owner = "me"
        self.sub = self.bot.hub.subscribe(0)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def texts(self):
        return [t for _, t in self.client.sent]

    def test_typed_text_goes_to_the_attached_session(self):
        self.bot.terminal_say("hello", False, "terminal")
        self.assertTrue(wait_for(lambda: self.router.asked))
        self.assertEqual(self.router.asked, ["@terminal hello"])

    def test_without_a_session_it_goes_to_the_last_used_one_as_before(self):
        self.bot.terminal_say("hello", False)
        self.assertTrue(wait_for(lambda: self.router.asked))
        self.assertEqual(self.router.asked, ["hello"])

    def test_a_typed_at_name_or_command_keeps_its_own_meaning(self):
        self.bot.terminal_say("@other hi", False, "terminal")
        self.bot.terminal_say("!sessions", False, "terminal")
        self.assertTrue(wait_for(lambda: len(self.router.asked) == 2))
        self.assertEqual(sorted(self.router.asked), ["!sessions", "@other hi"])

    def test_the_feed_tags_events_with_the_session_they_belong_to(self):
        self.bot.terminal_say("hello", True, "terminal")
        self.assertTrue(wait_for(lambda: any(e.kind == "reply" for e in list(self.bot.hub.recent(20)))))
        events = self.bot.hub.recent(20)
        self.assertTrue(all(e.session == "terminal" for e in events if e.kind in ("message", "reply")), events)

    def test_a_phone_message_naming_another_session_is_tagged_with_that_one(self):
        self.router.store.last = "work"
        self.assertEqual(self.bot._session_of("@terminal do it"), "terminal")
        self.assertEqual(self.bot._session_of("plain text"), "work")
        self.assertEqual(self.bot._session_of("!sessions"), "work")

    def test_a_quiet_terminal_keeps_replies_off_the_phone(self):
        self.bot.terminal_say("hello", True, "terminal")
        self.assertTrue(wait_for(lambda: any(e.kind == "reply" for e in self.bot.hub.recent(20))))
        self.assertEqual(self.client.sent, [])

    def test_the_phone_sees_which_session_a_typed_line_went_to(self):
        self.bot.terminal_say("hello", False, "terminal")
        self.assertTrue(wait_for(lambda: any("[@terminal] hello" in t for t in self.texts())))
        self.assertTrue(wait_for(lambda: any(t.endswith("ok") for t in self.texts())))  # and the reply reached the phone


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class EndToEndTests(unittest.TestCase):
    """A real bot, router and socket with two sessions: the terminal on one never sees the other."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcz")
        self.agent_dir = os.path.join(self.dir, "a")
        self.backend = FakeBackend()
        router = Router(SessionStore(os.path.join(self.dir, "s.json")), self.backend, os.path.join(self.dir, "ws"))
        self.client, self.stop = IdleClient(), threading.Event()
        self.bot = Bot(self.client, router, State(os.path.join(self.dir, "state.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, stop=self.stop, log=lambda m: None)
        self.bot.live = L.LiveServer(self.agent_dir, self.bot.hub, agent="work", on_say=self.bot.terminal_say,
                                     on_stop=self.bot.terminal_stop)
        self.thread = threading.Thread(target=self.bot.run, daemon=True)
        self.thread.start()
        self.assertTrue(wait_for(lambda: os.path.exists(self.bot.live.sock_path)))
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

    def test_each_terminal_sees_only_its_own_session(self):
        terminal, work = self.attach(session="terminal", replay=0), self.attach(session="work", replay=0)
        terminal.send({"say": "question for terminal"})
        got = events_until(terminal, lambda e: e["kind"] == "reply")
        self.assertTrue(any(e["kind"] == "message" and e["text"] == "question for terminal" for e in got), got)
        self.assertTrue(all(e["session"] == "terminal" for e in got), got)
        work.send({"say": "question for work"})
        got_work = events_until(work, lambda e: e["kind"] == "reply")
        self.assertTrue(all(e["session"] == "work" for e in got_work), got_work)
        self.assertFalse(any("terminal" in e["text"] for e in got_work if e["kind"] == "message"), got_work)

    def test_a_session_terminal_types_into_the_session_it_follows(self):
        terminal = self.attach(session="terminal", replay=0)
        terminal.send({"say": "remember BANANA"})
        events_until(terminal, lambda e: e["kind"] == "reply")
        self.assertEqual(self.bot.router.store.last, "terminal")
        self.assertIsNotNone(self.bot.router.store.get("terminal"))


if __name__ == "__main__":
    unittest.main()
