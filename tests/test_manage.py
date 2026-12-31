import io
import os
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

import requests

from whatsclaw import config as C
from whatsclaw import manage
from whatsclaw.locks import AgentLock
from whatsclaw.whatsapp import AuthError


def ns(**kw):
    base = dict(name=None, backend=None, account=None, model=None, tools=None, key_source=None, token_env=None,
                key_stdin=False, no_check=False, force=False, interactive=False, yes=False, delete_key=False,
                delete_data=False, names=[], online=False)
    base.update(kw)
    return types.SimpleNamespace(**base)


class FakeClient:
    """Stands in for AgentClient: records keys it was asked to check."""
    keys = []
    result = "ok"

    def __init__(self, key):
        FakeClient.keys.append(key)

    def check(self):
        if isinstance(FakeClient.result, Exception):
            raise FakeClient.result
        return FakeClient.result


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = self.dir.name
        self.lines = []
        FakeClient.keys, FakeClient.result = [], "ok"

    def tearDown(self):
        self.dir.cleanup()

    def add(self, key="KEY-1", env=None, **kw):
        kw.setdefault("key_stdin", True)
        return manage.cmd_add(ns(**kw), self.home, out=self.lines.append, client_factory=FakeClient,
                              env=env or {}, stdin=io.StringIO(key + "\n"))

    def text(self):
        return "\n".join(self.lines)

    def config_text(self):
        with open(C.config_path(self.home), encoding="utf-8") as f:
            return f.read()


class AddTests(Base):
    def test_file_key_is_checked_stored_privately_and_never_in_the_config(self):
        self.add(key="'SECRET-ABC'", name="Work", account="personal")  # pasted with quotes, mixed-case name
        self.assertEqual(FakeClient.keys, ["SECRET-ABC"])
        cfg = C.load_config(self.home, {})
        a = cfg.agents[0]
        self.assertEqual((a.name, a.account, a.backend), ("work", "personal", "claude-cli"))
        self.assertNotIn("SECRET-ABC", self.config_text())
        self.assertEqual(C.resolve_token(a, {}), "SECRET-ABC")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(a.token_file).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(a.token_file)).st_mode), 0o700)

    def test_rejected_key_saves_nothing(self):
        FakeClient.result = AuthError("bad")
        with self.assertRaises(C.ConfigError) as cm:
            self.add(name="work")
        self.assertIn("nothing was saved", str(cm.exception))
        self.assertFalse(os.path.exists(C.config_path(self.home)))
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys", "work.key")))

    def test_force_saves_a_rejected_key(self):
        FakeClient.result = AuthError("bad")
        self.add(name="work", force=True)
        self.assertEqual(C.load_config(self.home, {}).agents[0].name, "work")

    def test_network_failure_still_saves_and_says_so(self):
        FakeClient.result = requests.ConnectionError("offline")
        self.add(name="work")
        self.assertIn("Could not reach WhatsApp", self.text())
        self.assertEqual(len(C.load_config(self.home, {}).agents), 1)

    def test_no_check_skips_the_network(self):
        self.add(name="work", no_check=True)
        self.assertEqual(FakeClient.keys, [])

    def test_key_shared_with_another_agent_is_refused(self):
        self.add(key="SAME", name="one")
        with self.assertRaises(C.ConfigError) as cm:
            self.add(key="SAME", name="two")
        self.assertIn("'one'", str(cm.exception))
        self.assertEqual([a.name for a in C.load_config(self.home, {}).agents], ["one"])

    def test_duplicate_name_unknown_backend_and_bad_key_are_refused(self):
        self.add(name="one")
        with self.assertRaises(C.ConfigError):
            self.add(key="K2", name="ONE")
        with self.assertRaises(C.ConfigError) as cm:
            self.add(key="K3", name="two", backend="nope")
        self.assertIn("claude-cli", str(cm.exception))
        with self.assertRaises(C.ConfigError):
            self.add(key="has spaces", name="three")
        with self.assertRaises(C.ConfigError):
            self.add(key="", name="four")
        with self.assertRaises(C.ConfigError):
            self.add(key="K5", name="../evil")

    def test_non_interactive_needs_a_name(self):
        with self.assertRaises(C.ConfigError) as cm:
            self.add()
        self.assertIn("--name", str(cm.exception))

    def test_env_source_stores_no_key_and_checks_the_env_value_when_set(self):
        self.add(name="work", key_source="env", token_env="MY_TOK", key_stdin=False, env={"MY_TOK": "FROM-ENV"})
        self.assertEqual(FakeClient.keys, ["FROM-ENV"])
        self.assertEqual(C.load_config(self.home, {}).agents[0].token_env, "MY_TOK")
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys")))

    def test_env_source_with_unset_variable_defaults_to_a_named_variable(self):
        self.add(name="my-bot", key_source="env", key_stdin=False)
        self.assertEqual(C.load_config(self.home, {}).agents[0].token_env, "WHATSCLAW_MY_BOT_TOKEN")
        self.assertIn("not checked", self.text())

    def test_keychain_source(self):
        fake = types.ModuleType("keyring")
        stored = {}
        fake.set_password = lambda svc, name, key: stored.update({(svc, name): key})
        with mock.patch.dict(sys.modules, {"keyring": fake}):
            self.add(key="KC-KEY", name="work", key_source="keychain")
        self.assertEqual(stored, {("whatsclaw", "work"): "KC-KEY"})
        self.assertTrue(C.load_config(self.home, {}).agents[0].token_keyring)
        self.assertNotIn("KC-KEY", self.config_text())

    def test_second_agent_is_appended_and_existing_comments_survive(self):
        self.add(key="A", name="one")
        with open(C.config_path(self.home), "a", encoding="utf-8") as f:
            f.write("\n# my own note\n")
        self.add(key="B", name="two", backend="codex-cli", account="work", model="gpt-x", tools="none")
        text = self.config_text()
        self.assertIn("# my own note", text)
        cfg = C.load_config(self.home, {})
        two = cfg.agent("two")
        self.assertEqual((two.backend, two.account, two.model, two.tools), ("codex-cli", "work", "gpt-x", "none"))
        self.assertIn("Codex cannot disable", self.text())

    def test_existing_single_agent_setup_is_kept_as_default(self):
        env = {"WHATSAPP_AGENT_TOKEN": "OLD", "WHATSCLAW_STT": "off", "WHATSCLAW_BACKEND": "codex-cli"}
        self.add(key="NEW", name="second", env=env)
        cfg = C.load_config(self.home, env)
        self.assertEqual([a.name for a in cfg.agents], ["default", "second"])
        self.assertEqual(cfg.agent("default").backend, "codex-cli")
        self.assertEqual(C.resolve_token(cfg.agent("default"), env), "OLD")
        self.assertFalse(cfg.defaults["stt"])
        self.assertNotIn("OLD", self.config_text())

    def test_sixth_agent_in_one_account_warns(self):
        for i in range(6):
            self.add(key=f"K{i}", name=f"a{i}", account="personal")
        self.assertTrue(any("WARNING" in l and "personal" in l for l in self.lines))

    def test_command_backend_gets_a_template_in_comments(self):
        self.add(name="tool", backend="command")
        self.assertIn('# run = ["mytool"', self.config_text())
        self.assertIn("whatsclaw doctor tool", self.text())

    def test_interactive_prompts(self):
        answers = iter(["Helper", "claude-cli", "personal", "file"])
        manage.cmd_add(ns(interactive=True), self.home, input_fn=lambda prompt: next(answers),
                       secret_fn=lambda prompt: "TYPED-KEY", out=self.lines.append, client_factory=FakeClient, env={})
        a = C.load_config(self.home, {}).agents[0]
        self.assertEqual((a.name, a.account), ("helper", "personal"))
        self.assertEqual(FakeClient.keys, ["TYPED-KEY"])
        self.assertNotIn("TYPED-KEY", self.text(), "the key must never be printed back")

    def test_the_hidden_prompt_is_used_only_for_the_key(self):
        asked = []
        answers = iter(["Helper", "claude-cli", "", "file"])
        manage.cmd_add(ns(interactive=True), self.home, input_fn=lambda prompt: next(answers),
                       secret_fn=lambda prompt: asked.append(prompt) or "TYPED-KEY", out=self.lines.append,
                       client_factory=FakeClient, env={})
        self.assertEqual(len(asked), 1)
        self.assertIn("API key", asked[0])

    def test_without_a_keyboard_the_key_must_be_given_another_way(self):
        with self.assertRaises(C.ConfigError) as cm:
            manage.cmd_add(ns(name="quiet", interactive=False, key_source="file"), self.home, out=self.lines.append,
                           client_factory=FakeClient, env={})
        self.assertIn("--key-stdin", str(cm.exception))

    def test_interactive_reprompts_on_a_bad_name(self):
        answers = iter(["bad name!", "good", "", "", ""])
        manage.cmd_add(ns(interactive=True), self.home, input_fn=lambda prompt: next(answers),
                       secret_fn=lambda prompt: "K", out=self.lines.append, client_factory=FakeClient, env={})
        self.assertEqual(C.load_config(self.home, {}).agents[0].name, "good")
        self.assertIn("1-30 characters", self.text())


class ListTests(Base):
    def test_shows_agents_keys_state_and_session_counts(self):
        self.add(key="A", name="one", account="personal")
        self.add(key="B", name="two")
        os.makedirs(os.path.join(self.home, "agents", "one"), exist_ok=True)
        with open(os.path.join(self.home, "agents", "one", "sessions.json"), "w") as f:
            f.write('{"last":"x","sessions":{"x":{"backend":"claude-cli","id":"1"},"y":{"backend":"claude-cli","id":"2"}}}')
        lock = AgentLock(os.path.join(self.home, "agents", "two", "run.lock"))
        lock.acquire()
        try:
            self.lines.clear()
            manage.cmd_list(ns(agents=True), self.home, out=self.lines.append, env={})
        finally:
            lock.release()
        rows = {l.split()[0]: l for l in self.lines if l.split() and l.split()[0] in ("one", "two")}
        self.assertIn("stopped", rows["one"])
        self.assertTrue(rows["one"].rstrip().endswith("2"))
        self.assertIn("running (pid", rows["two"])
        self.assertIn("(found)", rows["one"])

    def test_missing_key_is_flagged(self):
        self.add(key="A", name="one")
        os.remove(os.path.join(self.home, "keys", "one.key"))
        self.lines.clear()
        manage.cmd_list(ns(agents=True), self.home, out=self.lines.append, env={})
        self.assertIn("(MISSING)", self.text())

    def test_legacy_environment_setup_is_listed(self):
        manage.cmd_list(ns(agents=True), self.home, out=self.lines.append, env={"WHATSAPP_AGENT_TOKEN": "k"})
        self.assertIn("default", self.text())
        self.assertIn("environment variables", self.text())


class RemoveTests(Base):
    def remove(self, name, **kw):
        return manage.cmd_remove(ns(name=name, **kw), self.home, input_fn=lambda p: "n", out=self.lines.append, env={})

    def test_removes_only_the_named_agent(self):
        self.add(key="A", name="one")
        self.add(key="B", name="two")
        self.assertEqual(self.remove("one", yes=True), 0)
        self.assertEqual([a.name for a in C.load_config(self.home, {}).agents], ["two"])
        self.assertTrue(os.path.exists(os.path.join(self.home, "keys", "one.key")))  # kept unless asked

    def test_without_yes_a_non_interactive_remove_changes_nothing(self):
        self.add(key="A", name="one")
        self.assertEqual(self.remove("one"), 1)
        self.assertEqual(len(C.load_config(self.home, {}).agents), 1)

    def test_delete_key_and_data(self):
        self.add(key="A", name="one")
        self.add(key="B", name="two")
        data = os.path.join(self.home, "agents", "one")
        os.makedirs(data)
        open(os.path.join(data, "state.json"), "w").close()
        self.remove("one", yes=True, delete_key=True, delete_data=True)
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys", "one.key")))
        self.assertFalse(os.path.exists(data))
        self.assertTrue(os.path.exists(os.path.join(self.home, "keys", "two.key")))

    def test_a_key_file_outside_the_keys_folder_is_never_deleted(self):
        outside = os.path.join(self.dir.name, "mine.key")
        open(outside, "w").write("K\n")
        with open(C.config_path(self.home), "w") as f:
            f.write(f'[[agent]]\nname = "x"\ntoken_file = {C.toml_value(outside)}\n[[agent]]\nname = "y"\ntoken_env = "T"\n')
        self.remove("x", yes=True, delete_key=True)
        self.assertTrue(os.path.exists(outside))

    def test_legacy_default_agent_data_in_home_is_left_alone(self):
        open(os.path.join(self.home, "sessions.json"), "w").write("{}")
        with open(C.config_path(self.home), "w") as f:
            f.write('[[agent]]\nname = "default"\ntoken_env = "T"\n[[agent]]\nname = "y"\ntoken_env = "T2"\n')
        self.remove("default", yes=True, delete_data=True)
        self.assertTrue(os.path.exists(os.path.join(self.home, "sessions.json")))
        self.assertIn("left alone", self.text())

    def test_unknown_agent_and_missing_config(self):
        with self.assertRaises(C.ConfigError):
            self.remove("ghost", yes=True)
        self.add(key="A", name="one")
        with self.assertRaises(C.ConfigError):
            self.remove("ghost", yes=True)


class DoctorTests(Base):
    def doctor(self, **kw):
        return manage.cmd_doctor(ns(**kw), self.home, out=self.lines.append, env={}, client_factory=FakeClient)

    def test_healthy_setup_exits_zero(self):
        self.add(key="A", name="one", backend="command")
        with open(C.config_path(self.home), "a") as f:
            f.write(f'run = [{C.toml_value(sys.executable)}, "{{prompt}}"]\n')
        self.assertEqual(self.doctor(), 0)
        self.assertIn("Everything looks fine", self.text())

    def test_missing_binary_and_missing_key_fail(self):
        self.add(key="A", name="one", backend="command")
        with open(C.config_path(self.home), "a") as f:
            f.write('run = ["definitely-not-installed-xyz", "{prompt}"]\n')
        os.remove(os.path.join(self.home, "keys", "one.key"))
        self.assertEqual(self.doctor(), 1)
        self.assertIn("[FAIL]", self.text())
        self.assertIn("definitely-not-installed-xyz", self.text())

    def test_bad_backend_settings_fail_with_the_reason(self):
        self.add(key="A", name="one", backend="command")  # no run = [...] yet
        self.assertEqual(self.doctor(), 1)
        self.assertIn("run", self.text())

    def test_online_check_reports_rejected_keys(self):
        self.add(key="A", name="one", backend="command")
        with open(C.config_path(self.home), "a") as f:
            f.write(f'run = [{C.toml_value(sys.executable)}, "{{prompt}}"]\n')
        FakeClient.result = AuthError("bad")
        self.assertEqual(self.doctor(online=True), 1)
        self.assertIn("rejected the key", self.text())
        FakeClient.result = "ok"
        self.lines.clear()
        self.assertEqual(self.doctor(online=True), 0)
        self.assertIn("WhatsApp accepted the key", self.text())

    def test_online_check_is_skipped_for_a_running_agent(self):
        self.add(key="A", name="one", backend="command")
        with open(C.config_path(self.home), "a") as f:
            f.write(f'run = [{C.toml_value(sys.executable)}, "{{prompt}}"]\n')
        lock = AgentLock(os.path.join(self.home, "agents", "one", "run.lock"))
        lock.acquire()
        try:
            self.doctor(online=True)
        finally:
            lock.release()
        self.assertIn("skipped", self.text())
        self.assertEqual(FakeClient.keys.count("A"), 1)  # only the check made by `add`, none by doctor

    def test_shared_key_between_agents_fails(self):
        shared = os.path.join(self.home, "shared.key")
        open(shared, "w").write("SAME\n")
        os.chmod(shared, 0o600)
        with open(C.config_path(self.home), "w") as f:
            for n in ("a", "b"):
                f.write(f'[[agent]]\nname = "{n}"\ntoken_file = {C.toml_value(shared)}\nbackend = "command"\n'
                        f'run = [{C.toml_value(sys.executable)}, "x"]\n')
        self.assertEqual(self.doctor(), 1)
        self.assertIn("same API key", self.text())

    def test_unknown_agent_name_is_an_error(self):
        self.add(key="A", name="one")
        with self.assertRaises(C.ConfigError):
            self.doctor(names=["ghost"])


class TomlWriterTests(unittest.TestCase):
    def test_round_trip_with_awkward_strings(self):
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib
        data = {"defaults": {"stt": False, "max_parallel": 2},
                "agent": [{"name": "a", "system_prompt": 'quote " backslash \\ tab \t nl \n del \x7f اردو \U0001F600',
                           "run": ["x", "{prompt}"], "opts": {"k": 1, "my key": "v"}}]}
        self.assertEqual(tomllib.loads(C.dump_toml(data)), data)


if __name__ == "__main__":
    unittest.main()
