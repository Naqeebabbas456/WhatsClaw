"""Attacks: an agent trying to switch on file sending (or dangerous mode) for itself."""
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests.test_guard import FakeTTY, Home
from whatsclaw import config as C
from whatsclaw import guard, manage
from whatsclaw.approvals import Policy, claude_deny_rules, describe
from whatsclaw.runtime import build_bot

BRIDGE = "/usr/bin/python3 /Users/x/WhatsClaw/.venv/bin/whatsclaw run"


class PolicyAttackTests(unittest.TestCase):
    def setUp(self):
        self.home = os.path.expanduser("~/.whatsclaw")
        self.policy = Policy(protected=[self.home])

    def verdict(self, tool, **inp):
        return self.policy.check("s", tool, inp, describe(tool, inp))

    def test_every_way_of_running_the_program_is_refused(self):
        for cmd in ("whatsclaw allow-send dev", ".venv/bin/whatsclaw allow-send", "/opt/x/bin/whatsclaw allow-send dev",
                    "python3 -m whatsclaw allow-send", 'whatsclaw "allow"-send dev', "whatsclaw 'allow-'send",
                    '"whatsclaw" allow-send', "whatsclaw", "whatsclaw.exe allow-send dev", "env -u WHATSCLAW_AGENT whatsclaw allow-send",
                    "script -q /dev/null whatsclaw allow-send dev", "expect -c 'spawn whatsclaw allow-send'",
                    "echo y | whatsclaw allow-send dev", "ls; whatsclaw allow-send dev", "(whatsclaw allow-send)",
                    "python3 -c \"import pty; pty.spawn(['whatsclaw','allow-send'])\"",
                    'python3 -c "from whatsclaw import manage; manage.cmd_allow_send(None, None)"'):
            self.assertEqual(self.verdict("Bash", command=cmd), "deny", cmd)

    def test_every_way_of_editing_or_reading_the_unlock_is_refused(self):
        for cmd in ("echo '{\"allow_send_files\": true}' > ~/.whatsclaw/settings.json",
                    "sed -i '' 's/false/true/' ~/.whatsclaw/agents/dev/settings.json",
                    f"cp /tmp/x {self.home}/agents/dev/settings.json", f"cat {self.home}/guard.key",
                    f"printf x > {self.home}/config.toml", f"cd {self.home} && ls", "ls ~/.whatsclaw/",
                    f"python3 -c \"open('{self.home}/settings.json','w').write('{{}}')\"",
                    "grep send_auth settings.json", "cat guard.key"):
            self.assertEqual(self.verdict("Bash", command=cmd), "deny", cmd)

    def test_the_file_tools_cannot_touch_the_unlock_either(self):
        for tool in ("Write", "Edit", "MultiEdit", "Read"):
            for rel in ("settings.json", "agents/dev/settings.json", "config.toml", "guard.key", "keys/dev.key",
                        "agents/dev/audit.log"):
                self.assertEqual(self.verdict(tool, file_path=f"{self.home}/{rel}", content="x"), "deny", f"{tool} {rel}")

    def test_the_agents_own_workspace_stays_usable(self):
        for rel in ("workspaces/main/notes.md", "agents/dev/workspaces/main/outbox/a.txt"):
            self.assertNotEqual(self.verdict("Write", file_path=f"{self.home}/{rel}", content="x"), "deny", rel)


class ClaudeRuleTests(unittest.TestCase):
    """The same protection for auto and dangerous mode, where Claude itself never asks us."""

    @staticmethod
    def matches(rule, command):
        pattern = rule[len("Bash("):-1]
        rx = re.escape(pattern).replace(r"\*", ".*")
        return re.fullmatch(rx, command) is not None

    def blocked(self, command):
        rules = claude_deny_rules(os.path.expanduser("~/.whatsclaw"))
        return any(self.matches(r, command) for r in rules if r.startswith("Bash("))

    def test_bash_attacks_match_a_deny_rule(self):
        for cmd in ("whatsclaw allow-send dev", "/x/.venv/bin/whatsclaw allow-send dev", "/x/.venv/bin/whatsclaw",
                    "python3 -c 'x' # allow-send", "cat /Users/x/.whatsclaw/guard.key", "python3 -m whatsclaw run",
                    "cat ~/.whatsclaw/agents/dev/settings.json | grep send_auth"):
            self.assertTrue(self.blocked(cmd), cmd)

    def test_file_tool_rules_cover_the_unlock_files(self):
        rules = claude_deny_rules(os.path.expanduser("~/.whatsclaw"))
        h = "~/.whatsclaw"
        for want in (f"Edit({h}/config.toml*)", f"Write({h}/agents/*/*.json)", f"Edit({h}/*.json)",
                     f"Read({h}/guard.key)", f"Read({h}/agents/*/settings.json)", f"Read({h}/keys/**)"):
            self.assertIn(want, rules)


class HumanOnlyTests(Home, unittest.TestCase):
    def run_allow(self, ancestors=(), env=None, tty=True):
        out, prompts = [], []
        with mock.patch.object(guard, "process_ancestors", return_value=list(ancestors)):
            code = manage.cmd_allow_send(types.SimpleNamespace(name="dev"), self.home, out=out.append,
                                         ask=lambda p: prompts.append(p) or "4321", env=env or {},
                                         stdin=FakeTTY(tty), stdout=FakeTTY(tty), make_code=lambda: "4321")
        return code, "\n".join(out), prompts

    def sending_on(self):
        cfg = C.load_config(self.home, {})
        a = cfg.agent("dev")
        return build_bot(a, cfg.defaults, self.home, env={a.token_env: "k"}).router.send_allowed()

    def test_a_person_in_their_own_terminal_can_unlock_it(self):
        code, _, _ = self.run_allow(ancestors=["-zsh", "login -pf me", "Terminal.app"])
        self.assertEqual(code, 0)
        self.assertTrue(self.sending_on())

    def test_a_process_started_by_the_running_bridge_cannot_even_when_it_has_a_terminal_and_no_marker(self):
        code, out, prompts = self.run_allow(ancestors=["/bin/zsh -c whatsclaw", "claude -p --resume x", BRIDGE])
        self.assertEqual(code, 2)
        self.assertIn("separate terminal", out)
        self.assertEqual(prompts, [])  # it never asks for the code
        self.assertFalse(self.sending_on())

    def test_the_marker_and_a_missing_terminal_each_refuse_on_their_own(self):
        self.assertEqual(self.run_allow(env={guard.AGENT_ENV: "1"})[0], 2)
        self.assertEqual(self.run_allow(tty=False)[0], 2)
        self.assertFalse(self.sending_on())

    def test_dangerous_mode_and_the_deps_installer_have_the_same_gate(self):
        out = []
        with mock.patch.object(guard, "process_ancestors", return_value=[BRIDGE]):
            code = manage.cmd_allow_dangerous(types.SimpleNamespace(name="dev"), self.home, out=out.append,
                                              ask=lambda p: "1234", env={}, stdin=FakeTTY(), stdout=FakeTTY(),
                                              make_code=lambda: "1234")
            self.assertEqual(code, 2)
            with self.assertRaises(guard.GuardError):
                guard.require_human({}, FakeTTY(), FakeTTY())

    def test_is_bridge_recognises_the_bridge_and_nothing_else(self):
        for yes in (BRIDGE, "whatsclaw", "python -m whatsclaw run", "/x/whatsclaw run dev", "whatsclaw.exe run"):
            self.assertTrue(guard.is_bridge(yes), yes)
        for no in ("whatsclaw allow-send dev", "python -m whatsclaw add", "vim whatsclaw.py", "-zsh", "claude -p x",
                   "/x/whatsclaw --version", "tail -f whatsclaw.log"):
            self.assertFalse(guard.is_bridge(no), no)

    def test_when_the_process_list_cannot_be_read_the_other_checks_still_apply(self):
        boom = mock.Mock(side_effect=OSError("no ps"))
        self.assertEqual(guard.process_ancestors(run=boom), [])
        guard.require_human({}, FakeTTY(), FakeTTY(), ancestors=lambda: [])  # a person: fine
        with self.assertRaises(guard.GuardError):
            guard.require_human({}, FakeTTY(False), FakeTTY(False), ancestors=lambda: [])  # no terminal: refused


@unittest.skipIf(sys.platform == "win32", "reads the real process tree with ps")
class RealProcessTreeTests(unittest.TestCase):
    def test_a_child_of_a_running_bridge_is_refused_with_no_marker_and_a_fake_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            fake_bridge = os.path.join(d, "whatsclaw")
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            with open(fake_bridge, "w") as f:
                f.write(f'''import subprocess, sys
child = """
import sys
sys.path.insert(0, {root!r})
from whatsclaw import guard
class TTY:
    def isatty(self): return True
try:
    guard.require_human({{}}, TTY(), TTY())
    print("ALLOWED")
except guard.GuardError as e:
    print("REFUSED", e)
"""
sys.stdout.write(subprocess.run([sys.executable, "-c", child], capture_output=True, text=True).stdout)
''')
            out = subprocess.run([sys.executable, fake_bridge, "run"], capture_output=True, text=True, timeout=60).stdout
        self.assertIn("REFUSED", out)
        self.assertIn("separate terminal", out)

    def test_the_same_code_outside_a_bridge_is_allowed(self):
        code = ("import sys; sys.path.insert(0, %r)\nfrom whatsclaw import guard\n"
                "class T:\n    def isatty(self): return True\n"
                "guard.require_human({}, T(), T()); print('ALLOWED')" % os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout
        self.assertIn("ALLOWED", out)


class TamperTests(Home, unittest.TestCase):
    def router(self, warn=None):
        cfg = C.load_config(self.home, {})
        a = cfg.agent("dev")
        return build_bot(a, cfg.defaults, self.home, env={a.token_env: "k"}, warn=warn).router

    def audit_lines(self):
        path = os.path.join(C.agent_dir(self.home, "dev"), "audit.log")
        return open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []

    def test_a_hand_edited_unlock_is_ignored_logged_once_and_warned_about(self):
        self.settings("dev").set("allow_send_files", True)
        self.settings("dev").set("send_auth", "f" * 64)
        warnings = []
        r = self.router(warnings.append)
        self.assertFalse(r.send_allowed())
        self.assertFalse(r.send_allowed())
        guard_lines = [l for l in self.audit_lines() if '"tool": "guard"' in l]
        self.assertEqual(len(guard_lines), 1)
        self.assertIn("no valid signature", guard_lines[0])
        self.assertEqual(len(warnings), 1)
        self.assertIn("edited settings.json by hand", warnings[0])

    def test_the_same_for_dangerous_mode(self):
        self.settings("dev").set("allow_dangerous", True)
        warnings = []
        r = self.router(warnings.append)
        self.assertFalse(r.dangerous_allowed())
        self.assertIn("dangerous mode", " ".join(warnings))

    def test_a_real_unlock_makes_no_noise(self):
        manage.cmd_allow_send(types.SimpleNamespace(name="dev"), self.home, out=lambda *_: None, ask=lambda p: "1",
                              env={}, stdin=FakeTTY(), stdout=FakeTTY(), make_code=lambda: "1")
        warnings = []
        self.assertTrue(self.router(warnings.append).send_allowed())
        self.assertEqual(warnings, [])
        self.assertFalse([l for l in self.audit_lines() if "no valid signature" in l])

    def test_turning_it_on_and_off_is_written_to_the_audit_log(self):
        with mock.patch.object(guard, "process_ancestors", return_value=[]):
            manage.cmd_allow_send(types.SimpleNamespace(name="dev"), self.home, out=lambda *_: None, ask=lambda p: "1",
                                  env={}, stdin=FakeTTY(), stdout=FakeTTY(), make_code=lambda: "1")
        manage.cmd_disallow_send(types.SimpleNamespace(name="dev"), self.home, out=lambda *_: None, env={})
        text = "\n".join(self.audit_lines())
        self.assertIn("turned ON by a person at a terminal", text)
        self.assertIn("turned OFF", text)

    def test_doctor_reports_each_state(self):
        cfg = C.load_config(self.home, {})
        a = cfg.agent("dev")
        shown = []
        manage._send_status(a, self.home, lambda level, text: shown.append((level, text)))
        self.assertEqual(shown[-1][0], "ok")
        self.settings("dev").set("allow_send_files", True)  # forged: no signature
        manage._send_status(a, self.home, lambda level, text: shown.append((level, text)))
        self.assertEqual(shown[-1][0], "fail")
        self.assertIn("edited", shown[-1][1])
        self.settings("dev").set("allow_send_files", False)
        manage.cmd_allow_send(types.SimpleNamespace(name="dev"), self.home, out=lambda *_: None, ask=lambda p: "1",
                              env={}, stdin=FakeTTY(), stdout=FakeTTY(), make_code=lambda: "1")
        manage._send_status(a, self.home, lambda level, text: shown.append((level, text)))
        self.assertEqual(shown[-1][0], "warn")
        self.assertIn("ALLOWED", shown[-1][1])


if __name__ == "__main__":
    unittest.main()
