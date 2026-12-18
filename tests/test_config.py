import os
import stat
import sys
import tempfile
import unittest

from whatsclaw.config import (AgentConfig, ConfigError, agent_dir, legacy_config, load_config, parse_config,
                              resolve_token)
from whatsclaw.prompt import PERSONA, build_system
from whatsclaw.runtime import build_bot


def agent(**kw):
    base = {"name": "a", "token_env": "TOK_A"}
    base.update(kw)
    return base


class ShowToolCallsTests(unittest.TestCase):
    def test_off_by_default_so_the_chat_only_gets_the_answer(self):
        self.assertFalse(parse_config({"agent": [agent()]}).agents[0].show_tool_calls)

    def test_an_agent_can_turn_it_on_and_defaults_apply(self):
        self.assertTrue(parse_config({"agent": [agent(show_tool_calls=True)]}).agents[0].show_tool_calls)
        cfg = parse_config({"defaults": {"show_tool_calls": True}, "agent": [agent(name="x"),
                            agent(name="y", show_tool_calls=False)]})
        self.assertEqual([a.show_tool_calls for a in cfg.agents], [True, False])

    def test_it_must_be_true_or_false(self):
        with self.assertRaises(ConfigError):
            parse_config({"agent": [agent(show_tool_calls="yes")]})

    def test_the_setting_reaches_the_bot(self):
        os.environ["TOK_A"] = "x"
        for value in (False, True):
            cfg = parse_config({"agent": [agent(show_tool_calls=value)]})
            with tempfile.TemporaryDirectory() as home:
                self.assertEqual(build_bot(cfg.agents[0], cfg.defaults, home).show_tools, value)


class ParseTests(unittest.TestCase):
    def test_minimal_agent_gets_defaults(self):
        cfg = parse_config({"agent": [agent()]})
        a = cfg.agents[0]
        self.assertEqual((a.name, a.backend, a.tools, a.stt), ("a", "claude-cli", "read", True))
        self.assertEqual(cfg.defaults["max_parallel"], 3)

    def test_defaults_are_inherited_and_overridden(self):
        cfg = parse_config({"defaults": {"backend": "codex-cli", "tools": "none"},
                            "agent": [agent(name="x"), agent(name="y", backend="claude-cli", tools="read")]})
        x, y = cfg.agents
        self.assertEqual((x.backend, x.tools), ("codex-cli", "none"))
        self.assertEqual((y.backend, y.tools), ("claude-cli", "read"))

    def test_unknown_keys_become_backend_options(self):
        a = parse_config({"agent": [agent(backend="command", run=["x", "{prompt}"])]}).agents[0]
        self.assertEqual(a.options, {"run": ["x", "{prompt}"]})

    def test_names_are_lowercased_and_validated(self):
        self.assertEqual(parse_config({"agent": [agent(name="Work")]}).agents[0].name, "work")
        for bad in ("", "has space", "-x", "../evil", "a" * 31, "x/y"):
            with self.assertRaises(ConfigError, msg=bad):
                parse_config({"agent": [agent(name=bad)]})

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config({"agent": [agent(), agent(name="A")]})

    def test_exactly_one_key_source(self):
        with self.assertRaises(ConfigError):
            parse_config({"agent": [{"name": "a"}]})
        with self.assertRaises(ConfigError):
            parse_config({"agent": [agent(token_file="/x")]})
        parse_config({"agent": [{"name": "a", "token_keyring": True}]})

    def test_bad_tools_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config({"agent": [agent(tools="all")]})

    def test_stream_settings(self):
        a = parse_config({"agent": [agent()]}).agents[0]
        self.assertEqual((a.allow_stream, a.approval_timeout, a.allow, a.deny, a.options), (None, 600, [], [], {}))
        a = parse_config({"agent": [agent(allow_stream=True, approval_timeout=30, allow=["git status"],
                                          deny=["git push"], add_dirs=["~/proj"])]}).agents[0]
        self.assertEqual((a.allow_stream, a.approval_timeout, a.allow, a.deny), (True, 30, ["git status"], ["git push"]))
        self.assertEqual(a.options, {"add_dirs": ["~/proj"]})  # backend option, not a stream setting

    def test_allow_stream_is_true_false_or_unset(self):
        for value in (True, False, None):
            raw = agent() if value is None else agent(allow_stream=value)
            self.assertIs(parse_config({"agent": [raw]}).agents[0].allow_stream, value)
        with self.assertRaises(ConfigError):
            parse_config({"agent": [agent(allow_stream="yes")]})

    def test_bad_stream_settings_rejected(self):
        for bad in ({"approval_timeout": 5}, {"approval_timeout": "600"}, {"approval_timeout": True},
                    {"allow": "git status"}, {"deny": [1]}):
            with self.assertRaises(ConfigError, msg=str(bad)):
                parse_config({"agent": [agent(**bad)]})

    def test_no_agents_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config({})

    def test_account_warning_above_five(self):
        agents = [agent(name=f"a{i}", account="personal") for i in range(6)]
        cfg = parse_config({"agent": agents})
        self.assertEqual(len(cfg.warnings), 1)
        self.assertIn("personal", cfg.warnings[0])
        five = parse_config({"agent": agents[:5]})
        self.assertEqual(five.warnings, [])

    def test_two_accounts_of_five_is_fine(self):
        agents = [agent(name=f"a{i}", account="one") for i in range(5)] + \
                 [agent(name=f"b{i}", account="two") for i in range(5)]
        self.assertEqual(parse_config({"agent": agents}).warnings, [])

    def test_more_than_ten_warns(self):
        agents = [agent(name=f"a{i}") for i in range(11)]
        self.assertEqual(len(parse_config({"agent": agents}).warnings), 1)


class LoadTests(unittest.TestCase):
    def test_reads_toml_file(self):
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as f:
                f.write('[defaults]\nstt = false\n\n[[agent]]\nname = "malik"\ntoken_env = "M"\n'
                        'system_prompt = "Reply in Urdu – briefly."\n')
            cfg = load_config(home, env={})
            self.assertEqual(cfg.agents[0].system_prompt, "Reply in Urdu – briefly.")
            self.assertFalse(cfg.defaults["stt"])

    def test_invalid_toml_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, "config.toml"), "w") as f:
                f.write("[[agent\n")
            with self.assertRaises(ConfigError):
                load_config(home, env={})

    def test_falls_back_to_legacy_environment(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = load_config(home, env={"WHATSAPP_AGENT_TOKEN": "k", "WHATSCLAW_BACKEND": "codex-cli",
                                         "WHATSCLAW_STT": "off", "WHATSCLAW_MODEL": "m"})
            a = cfg.agents[0]
            self.assertEqual((a.name, a.backend, a.model, a.token_env), ("default", "codex-cli", "m", "WHATSAPP_AGENT_TOKEN"))
            self.assertFalse(cfg.defaults["stt"])

    def test_legacy_claude_cli_ignores_a_stale_model_variable(self):
        env = {"WHATSAPP_AGENT_TOKEN": "k", "CLAUDE_MODEL": "old-alias"}
        self.assertIsNone(legacy_config(env).agents[0].model)
        env["WHATSCLAW_BACKEND"] = "codex-cli"
        self.assertEqual(legacy_config(env).agents[0].model, "old-alias")

    def test_legacy_backend_follows_api_key(self):
        self.assertEqual(legacy_config({"WHATSAPP_AGENT_TOKEN": "k", "ANTHROPIC_API_KEY": "x"}).agents[0].backend,
                         "anthropic-api")
        self.assertEqual(legacy_config({"WHATSAPP_AGENT_TOKEN": "k"}).agents[0].backend, "claude-cli")

    def test_no_config_and_no_token_explains_what_to_do(self):
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(ConfigError) as cm:
                load_config(home, env={})
            self.assertIn("whatsclaw add", str(cm.exception))


class TokenTests(unittest.TestCase):
    def test_env_source(self):
        self.assertEqual(resolve_token(AgentConfig("a", token_env="T"), env={"T": " secret \n"}), "secret")

    def test_missing_env_error_never_contains_a_key(self):
        with self.assertRaises(ConfigError) as cm:
            resolve_token(AgentConfig("a", token_env="T"), env={})
        self.assertIn("T", str(cm.exception))

    def test_file_source_and_permission_warning(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "k")
            with open(p, "w") as f:
                f.write("filekey\n")
            warnings = []
            if os.name == "posix":
                os.chmod(p, 0o644)
                self.assertEqual(resolve_token(AgentConfig("a", token_file=p), warn=warnings.append), "filekey")
                self.assertEqual(len(warnings), 1)
                self.assertNotIn("filekey", warnings[0])
                os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
                warnings.clear()
            self.assertEqual(resolve_token(AgentConfig("a", token_file=p), warn=warnings.append), "filekey")
            self.assertEqual(warnings, [])

    def test_missing_and_empty_key_files(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ConfigError):
                resolve_token(AgentConfig("a", token_file=os.path.join(d, "nope")))
            p = os.path.join(d, "empty")
            open(p, "w").close()
            with self.assertRaises(ConfigError):
                resolve_token(AgentConfig("a", token_file=p))

    def test_keyring_source_reports_missing_package_or_key(self):
        fake = type(sys)("keyring")
        fake.get_password = lambda service, name: {"a": "kr-key"}.get(name)
        old = sys.modules.get("keyring")
        sys.modules["keyring"] = fake
        try:
            self.assertEqual(resolve_token(AgentConfig("a", token_keyring=True)), "kr-key")
            with self.assertRaises(ConfigError):
                resolve_token(AgentConfig("b", token_keyring=True))
        finally:
            if old is None:
                del sys.modules["keyring"]
            else:
                sys.modules["keyring"] = old


class DataDirTests(unittest.TestCase):
    def test_new_agents_get_their_own_folder(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(agent_dir(home, "coder"), os.path.join(home, "agents", "coder"))
            self.assertEqual(agent_dir(home, "default"), os.path.join(home, "agents", "default"))

    def test_legacy_default_keeps_the_old_folder_so_claude_sessions_still_resume(self):
        with tempfile.TemporaryDirectory() as home:
            open(os.path.join(home, "sessions.json"), "w").close()
            self.assertEqual(agent_dir(home, "default"), home)
            self.assertEqual(agent_dir(home, "other"), os.path.join(home, "agents", "other"))

    def test_existing_agents_folder_wins(self):
        with tempfile.TemporaryDirectory() as home:
            open(os.path.join(home, "state.json"), "w").close()
            os.makedirs(os.path.join(home, "agents", "default"))
            self.assertEqual(agent_dir(home, "default"), os.path.join(home, "agents", "default"))


class BuildTests(unittest.TestCase):
    def test_agents_do_not_share_data(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"T1": "k1", "T2": "k2"}
            cfg = parse_config({"agent": [agent(name="one", token_env="T1"), agent(name="two", token_env="T2")]})
            b1 = build_bot(cfg.agents[0], cfg.defaults, home, env=env)
            b2 = build_bot(cfg.agents[1], cfg.defaults, home, env=env)
            self.assertNotEqual(b1.state.path, b2.state.path)
            self.assertNotEqual(b1.router.store.path, b2.router.store.path)
            self.assertNotEqual(b1.router.workspaces, b2.router.workspaces)
            self.assertEqual(b1.client.http.headers["Authorization"], "Bearer k1")
            self.assertEqual(b2.client.http.headers["Authorization"], "Bearer k2")
            self.assertTrue(b1.state.path.startswith(os.path.join(home, "agents", "one")))

    def test_stt_flag_controls_transcriber(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = parse_config({"agent": [agent(stt=False)]})
            bot = build_bot(cfg.agents[0], cfg.defaults, home, transcriber=object(), env={"TOK_A": "k"})
            self.assertIsNone(bot.transcriber)


class PromptTests(unittest.TestCase):
    def test_custom_persona_replaces_default_but_keeps_rules(self):
        s = build_system("You edit docs.")
        self.assertIn("You edit docs.", s)
        self.assertNotIn(PERSONA, s)
        self.assertIn("ONE message", s)
        self.assertIn("<file", s)
        self.assertIn(PERSONA, build_system())


if __name__ == "__main__":
    unittest.main()
