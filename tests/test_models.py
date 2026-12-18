import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from tests.test_bot import FakeClient, msg, upd
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw import config as C
from whatsclaw import manage
from whatsclaw import models as M
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.backends.base import Backend
from whatsclaw.backends.claude_cli import ClaudeCLIBackend
from whatsclaw.bot import Bot
from whatsclaw.modes import parse_tokens, tag
from whatsclaw.router import Router
from whatsclaw.runtime import ModelDefault, build_bot
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class RulesTests(unittest.TestCase):
    def test_claude_agents_default_to_sonnet_and_others_to_nothing(self):
        self.assertEqual(M.default_for("claude-cli"), "sonnet")
        self.assertEqual(M.default_for("anthropic-api"), "sonnet")
        self.assertIsNone(M.default_for("codex-cli"))
        self.assertIsNone(M.default_for("command"))

    def test_precedence_of_defaults(self):
        self.assertEqual(M.default_for("claude-cli", "opus", "haiku"), "opus")   # the agent's own wins
        self.assertEqual(M.default_for("claude-cli", None, "haiku"), "haiku")    # then [defaults] claude_model
        self.assertEqual(M.default_for("codex-cli", "gpt-x", "haiku"), "gpt-x")  # a Claude default never reaches Codex
        self.assertIsNone(M.default_for("codex-cli", None, "haiku"))

    def test_what_a_chat_may_pick(self):
        self.assertEqual(M.allowed("claude-cli"), ["haiku", "sonnet", "opus", "fable"])
        self.assertEqual(M.allowed("claude-cli", ["sonnet"]), ["sonnet"])
        self.assertEqual(M.allowed("codex-cli"), [])
        self.assertEqual(M.check("claude-cli", [], "OPUS"), ("opus", None))
        self.assertEqual(M.check("claude-cli", ["Sonnet"], "sonnet"), ("Sonnet", None))
        model, err = M.check("claude-cli", ["sonnet"], "opus")
        self.assertIsNone(model)
        self.assertIn("sonnet", err)
        self.assertIn("models = [", M.check("codex-cli", [], "x")[1])

    def test_terminal_names(self):
        self.assertEqual(M.check_terminal("claude-cli", "Sonnet"), ("sonnet", None))
        self.assertEqual(M.check_terminal("claude-cli", "claude-sonnet-5-5"), ("claude-sonnet-5-5", None))
        for bad in ("turbo", "gpt-5", "two words", "", "claude-"):
            self.assertIsNotNone(M.check_terminal("claude-cli", bad)[1], bad)
        self.assertEqual(M.check_terminal("codex-cli", "gpt-5-codex"), ("gpt-5-codex", None))

    def test_effort_and_api_names(self):
        self.assertEqual(M.check_effort("HIGH"), ("high", None))
        self.assertIsNotNone(M.check_effort("extreme")[1])
        self.assertEqual(M.api_id("opus"), "claude-opus-5-5")
        self.assertEqual(M.api_id("claude-sonnet-5-5"), "claude-sonnet-5-5")


class TokenTests(unittest.TestCase):
    def test_any_order(self):
        for text in ("+auto +model opus +effort low fix it", "+model opus +auto +effort low fix it",
                     "+effort low +model opus +auto fix it"):
            t = parse_tokens(text)
            self.assertEqual((t.mode, t.model, t.effort, t.body, t.error), ("auto", "opus", "low", "fix it", None), text)

    def test_resets_and_case(self):
        t = parse_tokens("+MODEL Default hello")
        self.assertEqual((t.model, t.body), ("", "hello"))
        self.assertEqual(parse_tokens("+effort reset").effort, "")
        self.assertEqual(parse_tokens("+Model OPUS").model, "opus")

    def test_missing_value_is_an_error(self):
        for text in ("+model", "+effort", "+auto +model"):
            self.assertIn("needs a name", parse_tokens(text).error, text)

    def test_plain_text_and_lookalikes_are_untouched(self):
        for text in ("fix it", "+modelx opus", "+models", "model opus", "hello +model opus"):
            t = parse_tokens(text)
            self.assertEqual((t.mode, t.model, t.effort, t.body), (None, None, None, text), text)

    def test_only_the_first_mode_counts_and_multiline_bodies_survive(self):
        t = parse_tokens("+plan +auto go")
        self.assertEqual((t.mode, t.body), ("plan", "+auto go"))
        self.assertEqual(parse_tokens("+model opus line one\nline two").body, "line one\nline two")

    def test_reply_tag(self):
        self.assertEqual(tag("w", "chat", "opus"), "[@w · opus]")
        self.assertEqual(tag("w", "auto", "opus"), "[@w · auto · opus]")
        self.assertEqual(tag("w", "default"), "[@w]")


class SwitchBackend(FakeBackend):
    """Like the Claude backend as far as the router can tell, and records the model it was asked to use."""
    name = "claude-cli"
    model_switch = True

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, **kw):
        self.calls.append(("ask", text))
        self.last_kw = kw
        return "plain:" + text, session_id or "sid-1"


class RouterModelTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.backend = SwitchBackend()
        self.default = ["sonnet"]
        self.client = FakeClient()
        self.n = 0
        self.bot = None

    def tearDown(self):
        if self.bot is not None:
            self.bot.gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def router(self, **kw):
        opts = dict(stream_enabled=True, stream_locked=False, auto_enabled=True, default_model=lambda: self.default[0])
        opts.update(kw)
        self.r = Router(SessionStore(os.path.join(self.dir, "s.json")), self.backend, os.path.join(self.dir, "ws"), **opts)
        return self.r

    def test_the_default_is_sent_when_nothing_was_chosen(self):
        r = self.router()
        self.assertEqual(r.handle("hello").text, "[@main]\n\nplain:hello")
        self.assertEqual(self.backend.last_kw, {"model": "sonnet", "effort": None})

    def test_choosing_a_model_for_a_session(self):
        r = self.router()
        self.assertEqual(r.handle("@w +model opus").text,
                         "@w: model opus (chosen for this session); effort the default.")
        self.assertEqual(r.store.last, "w")
        reply = r.handle("@w what is 2+2")
        self.assertEqual(reply.text, "[@w · opus]\n\nplain:what is 2+2")  # the tag shows a chosen model
        self.assertEqual(self.backend.last_kw["model"], "opus")
        self.assertEqual(r.handle("@other hi").text, "[@other]\n\nplain:hi")  # other sessions keep the default
        self.assertEqual(self.backend.last_kw["model"], "sonnet")

    def test_model_and_message_in_one_go_and_back_to_default(self):
        r = self.router()
        self.assertEqual(r.handle("@w +model haiku fix the typo").text, "[@w · haiku]\n\nplain:fix the typo")
        self.assertEqual(self.backend.last_kw["model"], "haiku")
        r.handle("@w +model default")
        self.assertEqual(r.handle("@w again").text, "[@w]\n\nplain:again")
        self.assertEqual(self.backend.last_kw["model"], "sonnet")

    def test_the_default_can_change_while_running(self):
        r = self.router()
        r.handle("hi")
        self.default[0] = "opus"  # `whatsclaw model opus` in a terminal
        r.handle("hi again")
        self.assertEqual(self.backend.last_kw["model"], "opus")

    def test_effort(self):
        r = self.router()
        r.handle("@w +effort HIGH")
        r.handle("@w go")
        self.assertEqual(self.backend.last_kw, {"model": "sonnet", "effort": "high"})
        r.handle("@w +effort default")
        r.handle("@w go")
        self.assertIsNone(self.backend.last_kw["effort"])
        self.assertIn("I don't know the effort", r.handle("+effort extreme").text)

    def test_bad_values_change_nothing(self):
        r = self.router()
        reply = r.handle("@w +model gpt-5 +effort high do it")
        self.assertIn("I don't know the model 'gpt-5'", reply.text)
        self.assertIn("haiku, sonnet, opus, fable", reply.text)
        self.assertIsNone(r.store.model("w"))
        self.assertIsNone(r.store.effort("w"))  # nothing was applied, not even the valid effort
        self.assertEqual(self.backend.calls, [])
        self.assertIn("needs a name", r.handle("+model").text)

    def test_the_owners_list_limits_the_choices(self):
        r = self.router(models=["sonnet", "haiku"])
        self.assertIn("I don't know the model 'opus'", r.handle("+model opus").text)
        self.assertIn("model haiku", r.handle("+model haiku").text)

    def test_a_model_removed_from_the_list_falls_back_with_a_note(self):
        r = self.router()
        r.handle("@w +model opus")
        r.models = ["sonnet"]  # the owner edited the list
        reply = r.handle("@w hello")
        self.assertEqual(self.backend.last_kw["model"], "sonnet")
        self.assertIn("is no longer allowed", reply.text)
        self.assertTrue(reply.text.startswith("[@w]\n\nplain:hello"))
        self.assertIsNone(r.store.model("w"))
        self.assertNotIn("no longer allowed", r.handle("@w hello").text)

    def test_commands(self):
        r = self.router()
        self.assertIn("model sonnet (the default)", r.handle("!model").text)
        r.handle("!model opus")
        self.assertEqual(r.store.model("main"), "opus")
        r.handle("!model w haiku")
        self.assertEqual(r.store.model("w"), "haiku")
        self.assertIn("model haiku (chosen for this session)", r.handle("!model w").text)  # one word that is a session
        r.handle("!model default")  # applies to the session used last, which is now w
        self.assertIsNone(r.store.model("w"))
        self.assertEqual(r.store.model("main"), "opus")
        self.assertIn("I don't know the model 'turbo'", r.handle("!model turbo").text)
        self.assertIn("Usage", r.handle("!model a b c").text)
        text = r.handle("!models").text
        self.assertIn("haiku, sonnet, opus, fable", text)
        self.assertIn("The default for every session: sonnet", text)
        self.assertIn("whatsclaw model NAME", text)
        self.assertEqual(self.backend.calls, [])  # none of it reached the AI

    def test_a_backend_that_cannot_switch_says_so(self):
        r = self.router()
        r.backend = FakeBackend()  # model_switch is False
        self.assertIn("can't switch models", r.handle("+model opus").text)
        self.assertIn("can't switch models", r.handle("+effort low").text)
        r.handle("hello")  # and it is not sent model arguments it would not understand
        self.assertEqual(r.backend.last_kw, {})

    def test_effort_is_for_claude_cli_only(self):
        self.backend.name = "anthropic-api"
        r = self.router()
        self.assertIn("claude-cli", r.handle("+effort low").text)
        self.assertIn("model opus", r.handle("+model opus").text)

    def test_other_backends_need_a_list(self):
        self.backend.name = "codex-cli"
        r = self.router(default_model=lambda: None)
        self.assertIn("models = [", r.handle("+model gpt-5-codex").text)
        r.models = ["gpt-5-codex"]
        self.assertIn("model gpt-5-codex", r.handle("+model gpt-5-codex").text)
        r.handle("hello")
        self.assertEqual(self.backend.last_kw["model"], "gpt-5-codex")

    def test_forgetting_a_session_forgets_its_model(self):
        r = self.router()
        r.handle("@w +model opus +effort high")
        r.handle("!forget w")
        self.assertEqual((r.store.model("w"), r.store.effort("w")), (None, None))

    def test_setting_only_messages_never_start_a_task(self):
        r = self.router()
        r.handle("@w +default")
        self.assertTrue(r.wants_stream("@w do it"))
        self.assertFalse(r.wants_stream("@w +model opus"))
        self.assertFalse(r.wants_stream("+effort low"))
        self.assertFalse(r.wants_stream("+model"))
        self.assertTrue(r.wants_stream("@w +model opus now do it"))

    def make_bot(self):
        r = self.router()
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(self.dir, "audit.log")))
        self.bot = Bot(self.client, r, State(os.path.join(self.dir, "st.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=60)

    def say(self, text):
        self.n += 1
        self.bot.process(upd(msg(f"m{self.n}", text)))

    def has(self, needle):
        return any(needle in t for _, t in self.client.sent)

    def settle(self):
        """Wait for the background task of the last message to finish (the next one would be told 'still running')."""
        self.assertTrue(wait_for(lambda: self.bot.active is None))

    def test_mode_model_and_effort_together(self):
        self.make_bot()
        self.say("@w +auto +model opus +effort low fix it")
        self.assertTrue(wait_for(lambda: self.has("[@w · auto · opus]\n\nran it without asking")))
        kw = self.backend.last_kw
        self.assertEqual((kw["mode"], kw["model"], kw["effort"]), ("auto", "opus", "low"))

    def test_a_plan_keeps_the_sessions_model_when_it_is_carried_out(self):
        self.make_bot()
        self.say("@w +default")
        self.settle()
        self.say("@w +model haiku")
        self.say("@w +plan add a page")
        self.assertTrue(wait_for(lambda: self.has("Nothing has run")))
        self.settle()
        self.assertEqual(self.backend.last_kw["model"], "haiku")
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.assertEqual(self.backend.last_kw["model"], "haiku")
        self.assertEqual(self.backend.last_kw["mode"], "default")


class BackendFlagTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cmds = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fake_run(self, cmd, input_text, cwd, timeout):
        self.cmds.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

    def test_claude_cli_plain_turns(self):
        b = ClaudeCLIBackend("sys", self.dir, binary=["claude"], model="sonnet")
        with mock.patch("whatsclaw.backends.claude_cli.run", self.fake_run):
            b.ask("hi", None)                                  # the agent's default
            b.ask("hi", None, model="opus", effort="high")     # the session's choice wins
            b.ask("hi", "sid-1", model="haiku")                # also when resuming
        flag = lambda cmd, name: cmd[cmd.index(name) + 1] if name in cmd else None
        self.assertEqual([flag(c, "--model") for c in self.cmds], ["sonnet", "opus", "haiku"])
        self.assertEqual([flag(c, "--effort") for c in self.cmds], [None, "high", None])
        self.assertIn("--resume", self.cmds[2])

    def test_claude_cli_without_any_model_adds_no_flag(self):
        b = ClaudeCLIBackend("sys", self.dir, binary=["claude"])
        with mock.patch("whatsclaw.backends.claude_cli.run", self.fake_run):
            b.ask("hi", None)
        self.assertNotIn("--model", self.cmds[0])

    def test_claude_cli_stream_turns(self):
        b = ClaudeCLIBackend("sys", self.dir, binary=["claude"], model="sonnet")
        seen = []

        class Boom(Exception):
            pass

        def spy(cmd, **kw):
            seen.append(cmd)
            raise OSError("not starting anything")
        with mock.patch("whatsclaw.backends.claude_cli.subprocess.Popen", spy):
            for kwargs in ({}, {"model": "opus", "effort": "max"}):
                try:
                    b.ask_stream("hi", None, workdir=self.dir, decide=lambda t, i: (True, ""), **kwargs)
                except Exception:  # noqa: BLE001
                    pass
        self.assertEqual(seen[0][seen[0].index("--model") + 1], "sonnet")
        self.assertEqual(seen[1][seen[1].index("--model") + 1], "opus")
        self.assertEqual(seen[1][seen[1].index("--effort") + 1], "max")
        self.assertNotIn("--effort", seen[0])

    def test_anthropic_api_uses_full_names(self):
        from whatsclaw.backends.anthropic_api import AnthropicAPIBackend
        b = AnthropicAPIBackend.__new__(AnthropicAPIBackend)
        b.system, b.model, b.max_turns, b.history = "s", "claude-sonnet-5-5", 5, {}
        used = []

        class Client:
            class messages:
                @staticmethod
                def create(**kw):
                    used.append(kw["model"])
                    return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="hi")])
        b.client = Client
        b._load = lambda sid, wd: []
        b._save = lambda sid, wd: None
        b.ask("hi", None, workdir=self.dir)
        b.ask("hi", None, workdir=self.dir, model="opus")
        b.ask("hi", None, workdir=self.dir, model="claude-haiku-5-5")
        self.assertEqual(used, ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"])

    def test_codex_and_command_use_the_sessions_model(self):
        from whatsclaw.backends.codex_cli import CodexCLIBackend
        from whatsclaw.backends.command import CommandBackend
        codex = CodexCLIBackend("sys", self.dir, binary=["codex"], model="base-model")
        run = mock.Mock(return_value=types.SimpleNamespace(
            returncode=0, stdout='{"type":"thread.started","thread_id":"t1"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n', stderr=""))
        with mock.patch("whatsclaw.backends.codex_cli.run", run):
            codex.ask("hi", None, workdir=self.dir)
            codex.ask("hi", None, workdir=self.dir, model="other-model")
        cmds = [c.args[0] for c in run.call_args_list]
        self.assertEqual([c[c.index("-m") + 1] for c in cmds], ["base-model", "other-model"])
        cmdb = CommandBackend("sys", self.dir, model="m0", run=["tool", "--model", "{model}", "-"])
        with mock.patch("whatsclaw.backends.command.run", self.fake_run):
            cmdb.ask("hi", None, workdir=self.dir)
            cmdb.ask("hi", None, workdir=self.dir, model="m1")
        self.assertEqual([c[c.index("--model") + 1] for c in self.cmds], ["m0", "m1"])


class Home:
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.config = os.path.join(self.home, "config.toml")
        self.write('# my notes\n[[agent]]\nname = "work"   # claude\ntoken_env = "T_WORK"\n\n'
                   '[[agent]]\nname = "coder"\nbackend = "codex-cli"\ntoken_env = "T_CODER"\n')

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def write(self, text):
        with open(self.config, "w", encoding="utf-8") as f:
            f.write(text)

    def text(self):
        with open(self.config, encoding="utf-8") as f:
            return f.read()

    def cfg(self):
        return C.load_config(self.home, {})


class ConfigModelTests(Home, unittest.TestCase):
    def test_effective_defaults(self):
        cfg = self.cfg()
        self.assertEqual(C.effective_model(cfg.agent("work"), cfg.defaults), "sonnet")
        self.assertIsNone(C.effective_model(cfg.agent("coder"), cfg.defaults))

    def test_set_defaults_creates_the_table_before_the_first_agent(self):
        C.set_defaults_key(self.home, "claude_model", "opus")
        text = self.text()
        self.assertTrue(text.startswith('# my notes\n[defaults]\nclaude_model = "opus"\n\n[[agent]]'))
        self.assertIn('name = "work"   # claude', text)
        cfg = self.cfg()
        self.assertEqual(C.effective_model(cfg.agent("work"), cfg.defaults), "opus")
        self.assertIsNone(C.effective_model(cfg.agent("coder"), cfg.defaults))  # never reaches a Codex agent

    def test_set_defaults_replaces_and_inserts_in_an_existing_table(self):
        self.write('[defaults]\nstt = false  # no voice\n\n[[agent]]\nname = "a"\ntoken_env = "T"\n')
        C.set_defaults_key(self.home, "claude_model", "haiku")
        self.assertIn('[defaults]\nclaude_model = "haiku"\nstt = false  # no voice\n', self.text())
        C.set_defaults_key(self.home, "claude_model", "opus")
        self.assertEqual(self.text().count("claude_model"), 1)
        self.assertIn('claude_model = "opus"', self.text())

    def test_set_defaults_when_the_file_has_no_final_newline(self):
        self.write('# notes\n[[agent]]\nname = "a"\ntoken_env = "T"')
        C.set_defaults_key(self.home, "claude_model", "opus")
        self.assertTrue(self.text().startswith('# notes\n[defaults]\nclaude_model = "opus"\n\n[[agent]]'))
        self.assertTrue(self.text().endswith('token_env = "T"'))  # the original last line is untouched
        self.assertEqual(self.cfg().defaults["claude_model"], "opus")

    def test_a_bad_value_is_rolled_back(self):
        before = self.text()
        with self.assertRaises(C.ConfigError):
            C.set_defaults_key(self.home, "claude_model", "turbo")
        self.assertEqual(self.text(), before)

    def test_models_list_is_checked(self):
        cfg = C.parse_config({"agent": [{"name": "a", "token_env": "T", "models": ["sonnet", "opus"]}]})
        self.assertEqual(cfg.agents[0].models, ["sonnet", "opus"])
        for bad in ("opus", ["a b"], [1], [""]):
            with self.assertRaises(C.ConfigError):
                C.parse_config({"agent": [{"name": "a", "token_env": "T", "models": bad}]})
        with self.assertRaises(C.ConfigError):
            C.parse_config({"defaults": {"claude_model": "turbo"}, "agent": [{"name": "a", "token_env": "T"}]})

    def test_build_bot_wires_the_defaults(self):
        cfg = self.cfg()
        work = build_bot(cfg.agent("work"), cfg.defaults, self.home, env={"T_WORK": "k"})
        self.assertEqual(work.router.default_model(), "sonnet")
        self.assertEqual(work.router.backend.model, "sonnet")
        coder = build_bot(cfg.agent("coder"), cfg.defaults, self.home, env={"T_CODER": "k"})
        self.assertIsNone(coder.router.default_model())

    def test_a_running_agent_sees_a_new_default_at_once(self):
        cfg = self.cfg()
        live = ModelDefault(self.home, cfg.agent("work"), cfg.defaults, {})
        self.assertEqual(live(), "sonnet")
        C.set_defaults_key(self.home, "claude_model", "opus")
        os.utime(self.config, ns=(time.time_ns(), time.time_ns() + 5_000_000))  # make sure the stamp moved
        self.assertEqual(live(), "opus")
        C.set_agent_key(self.home, "work", "model", "haiku")
        os.utime(self.config, ns=(time.time_ns(), time.time_ns() + 9_000_000))
        self.assertEqual(live(), "haiku")

    def test_a_half_saved_file_keeps_the_last_good_value(self):
        cfg = self.cfg()
        live = ModelDefault(self.home, cfg.agent("work"), cfg.defaults, {})
        C.set_defaults_key(self.home, "claude_model", "opus")
        os.utime(self.config, ns=(time.time_ns(), time.time_ns() + 5_000_000))
        self.assertEqual(live(), "opus")
        self.write("[[agent\nname = broken")
        os.utime(self.config, ns=(time.time_ns(), time.time_ns() + 9_000_000))
        self.assertEqual(live(), "opus")


class ModelCommandTests(Home, unittest.TestCase):
    def run_cmd(self, model=None, agent=None, all_sessions=False):
        out = []
        code = manage.cmd_model(types.SimpleNamespace(model=model, agent=agent, all_sessions=all_sessions), self.home,
                                out=out.append, env={})
        return code, "\n".join(out)

    def test_shows_the_table(self):
        code, out = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"work\s+claude-cli\s+sonnet\s+built-in default")
        self.assertRegex(out, r"coder\s+codex-cli\s+-\s+the CLI's own default")
        self.assertIn("whatsclaw model opus --agent work", out)

    def test_sets_the_default_for_every_claude_agent(self):
        code, out = self.run_cmd("Opus")
        self.assertEqual(code, 0)
        self.assertIn("claude_model = \"opus\"", self.text())
        self.assertIn("every Claude agent", out)
        self.assertIn("no restart needed", out)
        self.assertRegex(self.run_cmd()[1], r"work\s+claude-cli\s+opus\s+\[defaults\] claude_model")

    def test_sets_one_agent(self):
        self.assertEqual(self.run_cmd("haiku", "work")[0], 0)
        self.assertRegex(self.run_cmd()[1], r"work\s+claude-cli\s+haiku\s+this agent's model setting")
        self.assertEqual(self.run_cmd("gpt-5-codex", "coder")[0], 0)  # another backend: its own names
        self.assertIn('model = "gpt-5-codex"', self.text())

    def test_refuses_bad_input(self):
        before = self.text()
        self.assertEqual(self.run_cmd("turbo")[0], 1)
        self.assertEqual(self.run_cmd("gpt-5")[0], 1)
        self.assertEqual(self.run_cmd("opus", "nobody")[0], 1)
        self.assertEqual(self.text(), before)

    def test_all_sessions_resets_their_own_choices(self):
        store = SessionStore(os.path.join(C.agent_dir(self.home, "work"), "sessions.json"))
        store.set_model("a", "opus")
        store.set_model("b", "haiku")
        self.assertIn("2 session(s) picked their own", self.run_cmd()[1])
        code, out = self.run_cmd("sonnet")
        self.assertIn("keep it", out)  # without the flag their choices stay
        self.assertEqual(store.chosen_models(), {"a": "opus", "b": "haiku"})
        code, out = self.run_cmd("sonnet", all_sessions=True)
        self.assertIn("Cleared the own-model choice of 2", out)
        self.assertEqual(store.chosen_models(), {})

    def test_agents_cannot_change_it(self):
        from whatsclaw.approvals import GUARDED
        for command in ("whatsclaw model opus", "cd x && whatsclaw model --agent work haiku"):
            self.assertTrue(any(g.search(command) for g in GUARDED), command)
        self.assertFalse(any(g.search("the model WhatsClaw uses") for g in GUARDED))

    def test_doctor_shows_the_default(self):
        from whatsclaw.manage import cmd_doctor
        out = []
        cmd_doctor(types.SimpleNamespace(names=[], online=False), self.home, out=out.append, env={"T_WORK": "k", "T_CODER": "k"})
        self.assertIn("default model: sonnet", "\n".join(out))

    def test_the_command_is_in_the_help(self):
        env = {**os.environ, "WHATSCLAW_HOME": self.home}
        r = subprocess.run([sys.executable, "-m", "whatsclaw", "model", "--help"], capture_output=True, text=True, env=env)
        self.assertIn("--all-sessions", r.stdout)
        r = subprocess.run([sys.executable, "-m", "whatsclaw", "--help"], capture_output=True, text=True, env=env)
        self.assertIn("whatsclaw model opus", r.stdout)


if __name__ == "__main__":
    unittest.main()
