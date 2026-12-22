import json
import os
import shutil
import stat
import sys
import tempfile
import types
import unittest

from whatsclaw import config as C
from whatsclaw import guard, manage
from whatsclaw.approvals import Policy, claude_deny_rules
from whatsclaw.runtime import build_bot
from whatsclaw.settings import AgentSettings


class FakeTTY:
    def __init__(self, tty=True):
        self.tty = tty

    def isatty(self):
        return self.tty


CONFIG = """# my notes: keep these
[defaults]
stt = false   # no voice

[[agent]]
name = "dev"      # the coder
token_env = "T_DEV"
# a comment inside the table
backend = "claude-cli"

[[agent]]
name = "docs"
token_env = "T_DOCS"
allow_dangerous = false
"""


class Home:
    """A throwaway WhatsClaw home with a config file."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.config = os.path.join(self.home, "config.toml")
        with open(self.config, "w", encoding="utf-8") as f:
            f.write(CONFIG)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def text(self):
        with open(self.config, encoding="utf-8") as f:
            return f.read()

    def settings(self, name):
        return AgentSettings(os.path.join(C.agent_dir(self.home, name), "settings.json"))


class SignatureTests(Home, unittest.TestCase):
    def test_sign_and_verify(self):
        token = guard.sign(self.home, "dev", create=True)
        self.assertTrue(guard.verify(self.home, "dev", token))

    def test_other_agent_wrong_token_and_missing_secret_fail(self):
        token = guard.sign(self.home, "dev", create=True)
        self.assertFalse(guard.verify(self.home, "docs", token))
        self.assertFalse(guard.verify(self.home, "dev", token[:-1] + ("0" if token[-1] != "0" else "1")))
        self.assertFalse(guard.verify(self.home, "dev", None))
        self.assertFalse(guard.verify(self.home, "dev", ""))
        os.remove(guard.secret_path(self.home))
        self.assertFalse(guard.verify(self.home, "dev", token))  # a copied token is useless without the secret

    def test_nothing_is_made_without_create(self):
        self.assertIsNone(guard.sign(self.home, "dev"))
        self.assertFalse(os.path.exists(guard.secret_path(self.home)))

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_secret_is_owner_only(self):
        guard.sign(self.home, "dev", create=True)
        self.assertEqual(stat.S_IMODE(os.stat(guard.secret_path(self.home)).st_mode), 0o600)

    def test_require_human(self):
        guard.require_human({}, FakeTTY(), FakeTTY())
        with self.assertRaises(guard.GuardError):
            guard.require_human({guard.AGENT_ENV: "1"}, FakeTTY(), FakeTTY())  # started by an agent
        with self.assertRaises(guard.GuardError):
            guard.require_human({}, FakeTTY(False), FakeTTY())  # input is piped
        with self.assertRaises(guard.GuardError):
            guard.require_human({}, FakeTTY(), FakeTTY(False))  # output is captured


class ConfigEditorTests(Home, unittest.TestCase):
    def test_inserts_after_the_name_and_keeps_everything_else(self):
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)
        text = self.text()
        self.assertIn('name = "dev"      # the coder\nallow_dangerous = true\n', text)
        for keep in ("# my notes: keep these", "stt = false   # no voice", "# a comment inside the table",
                     'backend = "claude-cli"', 'name = "docs"'):
            self.assertIn(keep, text)
        self.assertEqual(text.count("allow_dangerous"), 2)  # dev's new line and docs' own
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, True)
        self.assertIs(C.load_config(self.home, {}).agent("docs").allow_dangerous, False)  # untouched

    def test_replaces_an_existing_value(self):
        C.set_agent_key(self.home, "docs", "allow_dangerous", True)
        self.assertIn('token_env = "T_DOCS"\nallow_dangerous = true\n', self.text())
        self.assertEqual(self.text().count("allow_dangerous"), 1)
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, None)

    def test_keeps_a_backup_of_the_old_file(self):
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)
        with open(self.config + ".bak", encoding="utf-8") as f:
            self.assertEqual(f.read(), CONFIG)

    def test_unknown_agent_and_missing_file(self):
        with self.assertRaises(C.ConfigError):
            C.set_agent_key(self.home, "nobody", "allow_dangerous", True)
        self.assertEqual(self.text(), CONFIG)
        os.remove(self.config)
        with self.assertRaises(C.ConfigError):
            C.set_agent_key(self.home, "dev", "allow_dangerous", True)

    def test_a_result_that_does_not_load_is_rolled_back(self):
        with self.assertRaises(C.ConfigError):
            C.set_agent_key(self.home, "dev", "turn_timeout", 1)  # outside the allowed range
        self.assertEqual(self.text(), CONFIG)

    def test_works_when_the_last_agent_has_no_final_newline(self):
        with open(self.config, "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "dev"\ntoken_env = "T"')
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, True)

    def test_single_quoted_names_and_crlf(self):
        with open(self.config, "w", encoding="utf-8", newline="") as f:
            f.write("[[agent]]\r\nname = 'dev'\r\ntoken_env = 'T'\r\n")
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, True)


class ProtectedPathTests(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(allow=["whatsclaw", "cat"], protected=["/Users/me/.whatsclaw"])

    def verdict(self, command, tool="Bash"):
        return self.policy.check("s", tool, {"command": command}, command)

    def test_agents_cannot_run_or_touch_whatsclaw(self):
        for command in ("whatsclaw allow-dangerous dev", "whatsclaw run", "cd /x && whatsclaw add", "python -m whatsclaw run",
                        "echo '{}' > ~/.whatsclaw/agents/dev/settings.json", "cat /Users/me/.whatsclaw/guard.key",
                        "sed -i s/false/true/ config.toml  # allow_dangerous", "echo dangerous_auth", "cat guard.key",
                        "/usr/local/bin/whatsclaw disallow-dangerous"):
            self.assertEqual(self.verdict(command), "deny", command)

    def test_file_tools_are_covered_through_their_description(self):
        from whatsclaw.approvals import describe
        for tool, args in (("Write", {"file_path": "/Users/me/.whatsclaw/config.toml", "content": "x"}),
                           ("Edit", {"file_path": "/Users/me/.whatsclaw/agents/a/settings.json", "old_string": "a", "new_string": "b"})):
            summary = describe(tool, args)
            self.assertEqual(self.policy.check("s", tool, args, summary), "deny", tool)

    def test_ordinary_work_is_not_blocked(self):
        for command in ("cd WhatsClaw && ls", "git log -1 -- WhatsClaw/README.md", "ls", "echo hello", "cat settings.json"):
            self.assertNotEqual(self.verdict(command), "deny", command)

    def test_the_agents_own_workspace_stays_open(self):
        # the workspaces live inside the same folder as the secrets, so protecting "the folder" would break every task
        for command in ("touch /Users/me/.whatsclaw/agents/dev/workspaces/main/a.txt",
                        "cat ~/.whatsclaw/agents/dev/workspaces/main/settings.json",
                        "ls /Users/me/.whatsclaw/agents/dev/workspaces/main/inbox",
                        "cat /Users/me/.whatsclaw/workspaces/x/state.json"):
            self.assertNotEqual(self.verdict(command), "deny", command)
        for command in ("cat /Users/me/.whatsclaw/agents/dev/settings.json", "cat /Users/me/.whatsclaw/sessions.json",
                        "cat /Users/me/.whatsclaw/agents/dev/audit.log", "ls /Users/me/.whatsclaw", "cd ~/.whatsclaw"):
            self.assertEqual(self.verdict(command), "deny", command)

    def test_an_allow_list_entry_cannot_unblock_it(self):
        self.assertEqual(self.verdict("whatsclaw list"), "deny")

    def test_claude_deny_rules(self):
        home = os.path.join(os.path.expanduser("~"), ".whatsclaw")
        rules = claude_deny_rules(home, ["git push"])
        for needed in ("Bash(whatsclaw *)", "Bash(*allow-dangerous*)", "Bash(*guard.key*)", "Bash(*.whatsclaw/config.toml*)",
                       "Edit(~/.whatsclaw/config.toml*)", "Write(~/.whatsclaw/guard.key)", "Edit(~/.whatsclaw/agents/*/*.json)",
                       "Read(~/.whatsclaw/guard.key)", "Read(~/.whatsclaw/keys/**)", "Read(~/.whatsclaw/agents/*/settings.json)",
                       "Bash(sudo *)", "Read(**/.ssh/**)", "Bash(git push*)"):
            self.assertIn(needed, rules)
        self.assertNotIn("Bash(rm -rf *)", rules)  # ordinary `rm -rf build` must keep working
        if sys.platform != "win32":  # how Claude writes an absolute Windows path in a rule is untested
            self.assertIn("Edit(//opt/wc-home/guard.key)", claude_deny_rules("/opt/wc-home"))  # outside your home: absolute

    def test_no_claude_rule_covers_an_agents_workspace(self):
        import re

        def matches(rule_path, path):  # Claude's globs: * stays inside one folder, ** crosses folders
            rx = re.escape(rule_path).replace(r"\*\*", "\0").replace(r"\*", "[^/]*").replace("\0", ".*")
            return re.fullmatch(rx, path) is not None
        home = os.path.join(os.path.expanduser("~"), ".whatsclaw")
        workspace = "~/.whatsclaw/agents/dev/workspaces/main/"
        legacy = "~/.whatsclaw/workspaces/main/"
        for rule in claude_deny_rules(home):
            tool, _, rest = rule.partition("(")
            if tool not in ("Edit", "Write", "Read") or not rest.startswith("~/.whatsclaw"):
                continue
            for folder in (workspace, legacy):
                for name in ("notes.md", "data.json", "run.log", "settings.json", "x.lock", "config.toml", "keys/a.txt"):
                    self.assertFalse(matches(rest[:-1], folder + name), f"{rule} would block {folder}{name}")


class AllowDangerousTests(Home, unittest.TestCase):
    def run_cmd(self, name="dev", typed=None, env=None, tty=True, command=None):
        out, prompts = [], []
        code = "4321"

        def ask(prompt):
            prompts.append(prompt)
            if typed == "EOF":
                raise EOFError
            return code if typed is None else typed
        fn = command or manage.cmd_allow_dangerous
        result = fn(types.SimpleNamespace(name=name), self.home, out=out.append, ask=ask, env=env or {},
                    stdin=FakeTTY(tty), stdout=FakeTTY(tty), make_code=lambda: code) \
            if fn is manage.cmd_allow_dangerous else fn(types.SimpleNamespace(name=name), self.home, out=out.append, env={})
        return result, "\n".join(out), prompts

    def allowed(self, name="dev"):
        return manage._authorized(self.home, name)

    def test_a_person_with_the_right_code_unlocks_it(self):
        code, out, _ = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertTrue(self.allowed())
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, True)
        self.assertIs(self.settings("dev").get("allow_dangerous"), True)
        self.assertIn("whatsclaw disallow-dangerous dev", out)
        self.assertIn("DANGEROUS MODE", out)
        self.assertFalse(self.allowed("docs"))  # only the named agent

    def test_wrong_code_changes_nothing(self):
        for typed in ("0000", "", "EOF"):
            code, out, _ = self.run_cmd(typed=typed)
            self.assertEqual(code, 1, typed)
        self.assertFalse(self.allowed())
        self.assertEqual(self.text(), CONFIG)
        self.assertFalse(os.path.exists(guard.secret_path(self.home)))

    def test_refused_inside_an_agent_and_without_a_terminal(self):
        for kwargs in ({"env": {guard.AGENT_ENV: "1"}}, {"tty": False}):
            code, out, prompts = self.run_cmd(**kwargs)
            self.assertEqual(code, 2)
            self.assertEqual(prompts, [])  # it never even asks for the code
            self.assertFalse(self.allowed())
        self.assertEqual(self.text(), CONFIG)

    def test_no_flag_can_skip_the_code(self):
        from whatsclaw.cli import build_parser
        parser = build_parser(self.home)
        for flag in ("--yes", "-y", "--force", "--code"):
            with self.assertRaises(SystemExit):
                parser.parse_args(["allow-dangerous", "dev", flag])

    def test_unknown_agent_and_ambiguous_choice(self):
        code, out, _ = self.run_cmd(name="nobody")
        self.assertEqual(code, 1)
        self.assertIn("dev, docs", out)
        code, out, _ = self.run_cmd(name=None)
        self.assertEqual(code, 1)
        self.assertIn("Which agent?", out)

    def test_single_agent_needs_no_name(self):
        with open(self.config, "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "solo"\ntoken_env = "T"\n')
        code, _, _ = self.run_cmd(name=None)
        self.assertEqual(code, 0)
        self.assertTrue(self.allowed("solo"))

    def test_without_a_config_file_it_still_unlocks_via_settings(self):
        os.remove(self.config)
        env = {"WHATSAPP_AGENT_TOKEN": "k"}
        out = []
        code = manage.cmd_allow_dangerous(types.SimpleNamespace(name=None), self.home, out=out.append, ask=lambda p: "1234",
                                          env=env, stdin=FakeTTY(), stdout=FakeTTY(), make_code=lambda: "1234")
        self.assertEqual(code, 0)
        self.assertIn("config.toml not changed", "\n".join(out))
        self.assertTrue(self.allowed("default"))

    def test_revoking(self):
        self.run_cmd()
        code, out, _ = self.run_cmd(command=manage.cmd_disallow_dangerous)
        self.assertEqual(code, 0)
        self.assertFalse(self.allowed())
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_dangerous, False)


class UnlockCannotBeForgedTests(Home, unittest.TestCase):
    def router_for(self, name="dev"):
        cfg = C.load_config(self.home, {})
        agent = cfg.agent(name)
        return build_bot(agent, cfg.defaults, self.home, env={agent.token_env: "k"}).router

    def unlock(self):
        out = []
        manage.cmd_allow_dangerous(types.SimpleNamespace(name="dev"), self.home, out=out.append, ask=lambda p: "1234",
                                   env={}, stdin=FakeTTY(), stdout=FakeTTY(), make_code=lambda: "1234")

    def test_locked_by_default(self):
        self.assertFalse(self.router_for().dangerous_allowed())

    def test_editing_the_files_by_hand_unlocks_nothing(self):
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)  # what a hijacked agent could do to the config
        self.settings("dev").set("allow_dangerous", True)           # ... and to the settings
        self.settings("dev").set("dangerous_auth", "a" * 64)        # ... and a made-up signature
        self.assertFalse(self.router_for().dangerous_allowed())

    def test_even_with_the_secret_missing_it_is_locked(self):
        self.unlock()
        self.assertTrue(self.router_for().dangerous_allowed())
        os.remove(guard.secret_path(self.home))
        self.assertFalse(self.router_for().dangerous_allowed())

    def test_a_signature_for_another_agent_does_not_work(self):
        self.unlock()
        token = self.settings("dev").get("dangerous_auth")
        self.settings("docs").set("allow_dangerous", True)
        self.settings("docs").set("dangerous_auth", token)
        self.assertFalse(self.router_for("docs").dangerous_allowed())

    def test_the_check_is_live_so_revoking_takes_effect_at_once(self):
        self.unlock()
        router = self.router_for()
        self.assertTrue(router.dangerous_allowed())
        manage.cmd_disallow_dangerous(types.SimpleNamespace(name="dev"), self.home, out=lambda m: None, env={})
        self.assertFalse(router.dangerous_allowed())  # the same running router, no restart

    def test_doctor_notices_a_flag_without_a_valid_unlock(self):
        C.set_agent_key(self.home, "dev", "allow_dangerous", True)
        lines = []
        manage._dangerous_status(C.load_config(self.home, {}).agent("dev"), self.home, lambda level, msg: lines.append((level, msg)))
        self.assertEqual(lines[0][0], "warn")
        self.assertIn("no valid unlock record", lines[0][1])


if __name__ == "__main__":
    unittest.main()
