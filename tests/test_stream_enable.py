import json
import os
import shutil
import tempfile
import unittest

from tests.test_bot import FakeClient, msg, upd
from tests.test_stream_bot import FakeBackend, NoStreamBackend, wait_for
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.bot import Bot
from whatsclaw.config import parse_config
from whatsclaw.router import ENABLE_PROMPT, STREAM_OFF, Router
from whatsclaw.runtime import build_bot
from whatsclaw.sessions import SessionStore
from whatsclaw.settings import AgentSettings
from whatsclaw.state import State


class RouterEnableTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.now = [1000.0]
        self.changes = []
        self.backend = FakeBackend()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def router(self, enabled=False, locked=False, backend=None):
        return Router(SessionStore(os.path.join(self.dir, "s.json")), backend or self.backend, os.path.join(self.dir, "ws"),
                      stream_enabled=enabled, stream_locked=locked, on_stream_change=self.changes.append,
                      clock=lambda: self.now[0])

    def test_plus_stream_asks_then_yes_enables(self):
        r = self.router()
        reply = r.handle("+stream")
        self.assertEqual(reply.text, ENABLE_PROMPT.format(name="main", mode="default"))
        self.assertFalse(r.stream_enabled)
        self.assertEqual(self.changes, [])
        reply = r.handle("yes")
        self.assertIn("Stream mode is enabled, and @main is now in stream mode", reply.text)
        self.assertTrue(r.stream_enabled)
        self.assertEqual(self.changes, [True])
        self.assertTrue(r.store.is_stream("main"))
        self.assertTrue(r.wants_stream("hello"))  # the next plain message runs as a stream turn

    def test_named_session_is_the_one_switched(self):
        r = self.router()
        self.assertIn("@work", r.handle("@work +stream").text)
        r.handle("y")
        self.assertTrue(r.store.is_stream("work"))
        self.assertEqual(r.store.last, "work")

    def test_no_keeps_it_off(self):
        r = self.router()
        r.handle("+stream")
        self.assertEqual(r.handle("no").text, "OK, stream mode stays off.")
        self.assertFalse(r.stream_enabled)
        self.assertEqual(self.changes, [])

    def test_anything_else_cancels_the_question(self):
        r = self.router()
        r.handle("+stream")
        reply = r.handle("hello there")  # handled as ordinary chat, and the question is gone
        self.assertEqual(reply.text, "[@main]\n\nplain:hello there")
        self.assertIn("plain:yes", r.handle("yes").text)
        self.assertFalse(r.stream_enabled)

    def test_answer_after_the_expiry_does_nothing(self):
        r = self.router()
        r.handle("+stream")
        self.now[0] += 301
        self.assertIn("plain:yes", r.handle("yes").text)
        self.assertFalse(r.stream_enabled)

    def test_always_and_numbered_are_not_a_yes(self):
        for text in ("always", "y3"):
            r = self.router()
            r.handle("+stream")
            r.handle(text)
            self.assertFalse(r.stream_enabled, text)

    def test_locked_agent_cannot_be_enabled_from_chat(self):
        r = self.router(locked=True)
        self.assertEqual(r.handle("+stream").text, STREAM_OFF)
        self.assertIn("plain:yes", r.handle("yes").text)
        self.assertFalse(r.stream_enabled)

    def test_backend_without_approvals_is_refused_before_asking(self):
        r = self.router(backend=NoStreamBackend())
        self.assertIn("can't ask for approvals", r.handle("+stream").text)
        self.assertIsNone(r._confirm)

    def test_already_enabled_just_switches(self):
        r = self.router(enabled=True)
        reply = r.handle("+stream")
        self.assertIn("Stream mode is on for @main", reply.text)
        self.assertEqual(self.changes, [])

    def test_chat_switches_back(self):
        r = self.router(enabled=True)
        r.handle("@w +stream")
        self.assertTrue(r.store.is_stream("w"))
        self.assertEqual(r.handle("+chat").text, "@w is back to normal chat (no tools).")
        self.assertFalse(r.store.is_stream("w"))
        self.assertFalse(r.wants_stream("hello"))

    def test_chat_with_a_message_runs_it_as_normal_chat(self):
        r = self.router(enabled=True)
        r.handle("@w +stream")
        reply = r.handle("@w +chat what is 2+2")
        self.assertEqual(reply.text, "[@w]\n\nplain:what is 2+2")
        self.assertFalse(r.store.is_stream("w"))
        self.assertFalse(r.wants_stream("@w +chat hi"))  # never a stream turn
        self.assertTrue(r.wants_stream("@w +default hi"))  # +default is approval mode now, not chat

    def test_disable_turns_the_agent_off(self):
        r = self.router(enabled=True)
        r.handle("@w +stream")
        self.assertIn("turned off", r.handle("!stream disable").text)
        self.assertFalse(r.stream_enabled)
        self.assertEqual(self.changes, [False])
        self.assertFalse(r.wants_stream("hello"))  # the session is still flagged but can't run tools
        self.assertIn("plain:hello", r.handle("hello").text)


class SavedChoiceTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def bot(self, **agent_kw):
        raw = {"name": "a", "token_env": "TOK", **agent_kw}
        cfg = parse_config({"agent": [raw]})
        return build_bot(cfg.agents[0], cfg.defaults, self.home, env={"TOK": "k"})

    def settings(self):
        return AgentSettings(os.path.join(self.home, "agents", "a", "settings.json"))

    def test_unset_starts_off_but_can_be_enabled_from_chat(self):
        b = self.bot()
        self.assertFalse(b.router.stream_enabled)
        self.assertFalse(b.router.stream_locked)
        self.assertIsNotNone(b.gate)

    def test_chat_choice_is_saved_and_survives_a_restart(self):
        b = self.bot()
        b.router.handle("+stream")
        b.router.handle("yes")
        self.assertIs(self.settings().get("allow_stream"), True)
        self.assertTrue(self.bot().router.stream_enabled)
        b2 = self.bot()
        b2.router.handle("!stream disable")
        self.assertFalse(self.bot().router.stream_enabled)

    def test_config_true_is_overridden_by_disable_in_chat(self):
        b = self.bot(allow_stream=True)
        self.assertTrue(b.router.stream_enabled)
        b.router.handle("!stream disable")
        self.assertFalse(self.bot(allow_stream=True).router.stream_enabled)

    def test_config_false_locks_even_if_settings_say_true(self):
        self.settings().set("allow_stream", True)
        b = self.bot(allow_stream=False)
        self.assertTrue(b.router.stream_locked)
        self.assertFalse(b.router.stream_enabled)
        self.assertIsNone(b.gate)
        self.assertEqual(b.router.handle("+stream").text, STREAM_OFF)

    def test_config_file_is_never_touched(self):
        path = os.path.join(self.home, "config.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# my notes\n[[agent]]\nname = 'a'\n")
        b = self.bot()
        b.router.handle("+stream")
        b.router.handle("yes")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "# my notes\n[[agent]]\nname = 'a'\n")

    def test_damaged_settings_file_is_ignored(self):
        os.makedirs(os.path.join(self.home, "agents", "a"))
        with open(os.path.join(self.home, "agents", "a", "settings.json"), "w") as f:
            f.write("{not json")
        self.assertFalse(self.bot().router.stream_enabled)


class EndToEndChatTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.client = FakeClient()
        backend = FakeBackend()
        self.backend = backend
        router = Router(SessionStore(os.path.join(self.dir, "s.json")), backend, os.path.join(self.dir, "ws"),
                        stream_enabled=False, stream_locked=False)
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(self.dir, "audit.log")))
        self.bot = Bot(self.client, router, State(os.path.join(self.dir, "st.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=0)
        self.n = 0

    def tearDown(self):
        self.bot.gate.broker.cancel()
        wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def say(self, text):
        self.n += 1
        self.bot.process(upd(msg(f"m{self.n}", text)))

    def has(self, needle):
        return any(needle in t for _, t in self.client.sent)

    def test_whole_flow_from_a_fresh_agent(self):
        self.say("+stream")
        self.assertTrue(self.has("Enable it and switch @main"))
        self.say("yes")
        self.assertTrue(self.has("Stream mode is enabled"))
        self.say("go")  # now a real stream turn that asks for approval
        self.assertTrue(wait_for(lambda: self.has("wants to:\n```npm test```")))
        self.say("yes")  # this yes answers the approval, not the enable question
        self.assertTrue(wait_for(lambda: self.has("[@main]\n\nran it")))
        self.say("+chat")
        self.assertTrue(self.has("back to normal chat"))
        self.say("hello")
        self.assertTrue(wait_for(lambda: self.has("plain:hello")))

    def test_disable_cancels_a_running_task(self):
        self.say("+stream")
        self.say("yes")
        self.say("go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.say("!stream disable")
        self.assertTrue(wait_for(lambda: self.has("Task stopped.")))
        self.assertTrue(self.has("turned off"))
        self.assertFalse(self.bot.router.stream_enabled)


if __name__ == "__main__":
    unittest.main()
