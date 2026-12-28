import argparse
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from whatsclaw import deps
from whatsclaw import setup as S
from whatsclaw.whatsapp import AuthError

KEY = "wa-test-key-1234567890"


class Tty:
    def isatty(self):
        return True


class Asked(Exception):
    pass


class FakeComputer:
    """A computer where programs appear when an installer 'runs', so the flow can be followed end to end."""

    def __init__(self, paths=None, extras=(), voice=True):
        self.paths = dict(paths or {})
        self.extras = {t: None for t in deps.TOOLS}
        for t in extras:
            self.extras[t] = "/x/" + t
        self.voice = voice
        self.calls = []
        self.fetched = []

    def which(self, name):
        return self.paths.get(name)

    def status(self):
        return dict(self.extras)

    def find_spec(self, name):
        return object() if self.voice else None

    def fetch(self, url):
        self.fetched.append(url)
        return b"#!/bin/sh\necho installing\n"

    def run(self, cmd):
        self.calls.append(list(cmd))
        joined = " ".join(cmd)
        if cmd[0] in ("bash", "powershell"):
            self.paths["claude"] = "/x/claude"
        elif "--cask" in cmd and "codex" in cmd or "@openai/codex" in cmd:
            self.paths["codex"] = "/x/codex"
        elif cmd[:2] == ["brew", "install"] and "node" in cmd or "OpenJS.NodeJS.LTS" in cmd:
            self.paths["npm"] = "/x/npm"
        elif "libreoffice" in joined.lower():
            self.extras["libreoffice"] = "/x/soffice"
        elif "tesseract" in joined.lower():
            self.extras["tesseract"] = "/x/tesseract"
        elif "poppler" in joined.lower():
            self.extras["poppler"] = "/x/pdftoppm"
        elif "faster-whisper" in joined:
            self.voice = True
        return mock.Mock(returncode=0)


class Client:
    """A fake WhatsApp client: accepts the key, or refuses the first `refuse` keys."""
    refuse = 0
    seen = []

    def __init__(self, key):
        Client.seen.append(key)
        self.key = key

    def check(self):
        if len(Client.seen) <= Client.refuse:
            raise AuthError("no")
        return "ok"


def args(**kw):
    base = dict(check=False, dry_run=False, yes=False, minimal=False, skip_ai=False, pin_claude=False)
    base.update(kw)
    return argparse.Namespace(**base)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wcsetup")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.out, self.prompts = [], []
        Client.refuse, Client.seen = 0, []
        doctor = mock.patch("whatsclaw.setup.manage.cmd_doctor", side_effect=self.fake_doctor)
        self.doctor = doctor.start()
        self.addCleanup(doctor.stop)
        self.doctor_code = 0

    def fake_doctor(self, ns, home, out=print, env=None, client_factory=None):
        out("WhatsClaw doctor (fake)")
        return self.doctor_code

    def wizard(self, answers, computer=None, platform="macos", a=None, secret=None, env=None, **kw):
        self.computer = computer or FakeComputer()
        self.computer.paths.setdefault("whatsclaw", "/x/whatsclaw")   # so no test ever makes a launcher in the real home
        queue = list(answers)

        def ask(prompt):
            self.prompts.append(prompt)
            if not queue:
                raise Asked("asked something not expected: " + prompt)
            return queue.pop(0)

        self.queue = queue
        c = self.computer
        return S.Wizard(a or args(), self.home, out=self.out.append, env={} if env is None else env, ask=ask,
                        secret=secret or (lambda p: KEY), run=c.run, fetcher=c.fetch, which=c.which,
                        version=lambda cmd: "1.0", status=c.status, platform=platform, py=(3, 12, 0),
                        root="/Users/me/WhatsClaw", find_spec=c.find_spec, stdin=Tty(), stdout=Tty(),
                        ancestors=lambda: [], is_root=False, client_factory=Client, **kw)

    def text(self):
        return "\n".join(self.out)

    def config(self):
        with open(os.path.join(self.home, "config.toml"), encoding="utf-8") as f:
            return f.read()


class HumanOnlyTests(Base):
    def test_an_agent_cannot_run_setup(self):
        w = self.wizard([], env={"WHATSCLAW_AGENT": "1"})
        self.assertEqual(w.run(), 2)
        self.assertEqual(self.computer.calls, [])
        self.assertIn("can't be run by an agent", self.text())
        self.assertFalse(os.path.exists(os.path.join(self.home, "setup.log")))   # a refused run leaves nothing behind

    def test_a_dry_run_needs_no_terminal_because_it_changes_nothing(self):
        w = self.wizard([], env={"WHATSCLAW_AGENT": "1"}, a=args(dry_run=True))
        self.assertEqual(w.run(), 0)


class FreshComputerTests(Base):
    def test_a_fresh_mac_gets_claude_the_extras_and_an_agent(self):
        c = FakeComputer({"brew": "/x/brew", "whatsclaw": "/x/whatsclaw"}, voice=False)
        # 1 = Claude Code; install yes; sign in no; extras yes; add agent yes; name; (key is hidden); token no
        w = self.wizard(["1", "y", "n", "y", "y", "work", "n"], computer=c)
        self.assertEqual(w.run(), 0)
        self.assertEqual(c.fetched, ["https://claude.ai/install.sh"])
        flat = [" ".join(x) for x in c.calls]
        self.assertTrue(any(x.startswith("bash ") for x in flat))
        self.assertIn("brew install --cask libreoffice", flat)
        self.assertIn("brew install tesseract", flat)
        self.assertIn("brew install poppler", flat)
        self.assertTrue(any("faster-whisper" in x for x in flat))
        self.assertIn('name = "work"', self.config())
        self.assertIn("claude-cli", self.config())
        self.assertEqual(Client.seen, [KEY])
        self.assertIn("WhatsClaw is ready.", self.text())

    def test_the_key_is_saved_in_a_file_and_never_printed_or_logged(self):
        c = FakeComputer({"claude": "/x/claude", "brew": "/x/brew", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["n", "y", "work", "n"], computer=c).run()   # no Codex; add the agent; its name; no token
        keyfile = os.path.join(self.home, "keys", "work.key")
        with open(keyfile, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), KEY)
        self.assertIn("token_file", self.config())
        self.assertNotIn(KEY, self.text())
        self.assertNotIn(KEY, " ".join(self.prompts))
        with open(os.path.join(self.home, "setup.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertNotIn(KEY, log)
        self.assertIn("setup", log)
        self.assertNotIn("token_env =", self.config())   # the key lives in a file, never in an environment variable

    @unittest.skipIf(sys.platform == "win32", "file modes")
    def test_the_log_is_private(self):
        self.wizard([], computer=FakeComputer({"claude": "/x/c", "whatsclaw": "/x/w"}, extras=deps.TOOLS),
                    a=args(minimal=True, yes=True)).run()
        self.assertEqual(os.stat(os.path.join(self.home, "setup.log")).st_mode & 0o777, 0o600)

    def test_choosing_codex_installs_codex_through_homebrew(self):
        c = FakeComputer({"brew": "/x/brew", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["2", "y", "y", "work"], computer=c).run()
        self.assertIn(["brew", "install", "--cask", "codex"], c.calls)
        self.assertIn("codex-cli", self.config())

    def test_choosing_both_installs_both(self):
        c = FakeComputer({"brew": "/x/brew", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["3", "y", "n", "y", "1", "work", "n"], computer=c).run()
        self.assertTrue({"claude", "codex"} <= set(c.paths))

    def test_declining_the_ai_install_leaves_it_as_a_problem(self):
        c = FakeComputer({"whatsclaw": "/x/w"}, extras=deps.TOOLS)
        code = self.wizard(["1", "n", "n"], computer=c, a=args(minimal=True)).run()
        self.assertEqual(code, 1)
        self.assertEqual(c.calls, [])
        self.assertIn("an AI program", self.text())

    def test_a_program_installed_but_not_yet_visible_says_to_open_a_new_window(self):
        c = FakeComputer({"whatsclaw": "/x/w"}, extras=deps.TOOLS)
        c.run = lambda cmd: (c.calls.append(list(cmd)), mock.Mock(returncode=0))[1]  # installs, but PATH has no claude
        code = self.wizard(["1", "y", "n"], computer=c, a=args(minimal=True)).run()
        self.assertEqual(code, 1)
        self.assertIn("can't find it yet", self.text())
        self.assertIn("Open a new window", self.text())

    def test_a_failing_installer_is_a_problem_and_stops(self):
        c = FakeComputer({"whatsclaw": "/x/w"}, extras=deps.TOOLS)
        c.run = lambda cmd: mock.Mock(returncode=7)
        code = self.wizard(["1", "y", "n"], computer=c, a=args(minimal=True)).run()
        self.assertEqual(code, 1)
        self.assertIn("The installer failed (exit code 7)", self.text())

    def test_pinning_asks_for_the_tested_version(self):
        from whatsclaw.backends.claude_cli import CLAUDE_TESTED
        c = FakeComputer({"whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["1", "y", "n", "n"], computer=c, a=args(minimal=True, pin_claude=True)).run()
        self.assertEqual([x for x in c.calls if x[0] == "bash"][0][2:], [CLAUDE_TESTED])


class WindowsTests(Base):
    def test_windows_runs_the_powershell_installer_and_uses_npm_for_codex(self):
        c = FakeComputer({"winget": "C:/winget", "whatsclaw": "C:/w"}, extras=deps.TOOLS)
        w = self.wizard(["3", "y", "n", "n"], computer=c, platform="windows", a=args(minimal=True))
        w.winreg_module = FakeReg()
        w.env["PATH"] = ""
        w.run()
        self.assertEqual(c.fetched, ["https://claude.ai/install.ps1"])
        ps = [x for x in c.calls if x[0] == "powershell"][0]
        self.assertIn("Bypass", ps)
        flat = [" ".join(x) for x in c.calls]
        self.assertTrue(any("OpenJS.NodeJS.LTS" in x for x in flat))
        self.assertIn("npm install -g @openai/codex", flat)
        self.assertLess([i for i, x in enumerate(flat) if "OpenJS" in x][0], flat.index("npm install -g @openai/codex"))

    def test_the_claude_folder_is_put_on_the_user_path_so_claude_is_found(self):
        c = FakeComputer({"whatsclaw": "C:/w"}, extras=deps.TOOLS)
        reg = FakeReg()
        w = self.wizard(["1", "y", "n", "n"], computer=c, platform="windows", a=args(minimal=True))
        w.winreg_module, w.env["PATH"] = reg, ""
        w.run()
        self.assertIn(".local", reg.value)
        self.assertIn(".local", w.env["PATH"])


class FakeReg:
    HKEY_CURRENT_USER, KEY_READ, KEY_WRITE, REG_EXPAND_SZ = "HKCU", 1, 2, 2

    def __init__(self):
        self.value, self.kind = "", 2

    def OpenKey(self, *a):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def QueryValueEx(self, key, name):
        return self.value, self.kind

    def SetValueEx(self, key, name, _, kind, value):
        self.value, self.kind = value, kind


class ExistingSetupTests(Base):
    def ready(self, **extra):
        return FakeComputer({"claude": "/x/claude", "codex": "/x/codex", "brew": "/x/brew", "whatsclaw": "/x/w"},
                            extras=deps.TOOLS, **extra)

    def test_nothing_is_installed_or_asked_when_everything_is_there(self):
        c = self.ready()
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "a"\ntoken_env = "K1"\n')
        w = self.wizard([], computer=c)
        self.assertEqual(w.run(), 0)
        self.assertEqual((c.calls, self.prompts), ([], []))

    def test_an_agent_that_already_exists_is_not_added_again(self):
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "a"\ntoken_env = "K1"\n')
        c = self.ready()
        w = self.wizard([], computer=c, a=args(yes=True))
        self.assertEqual(w.run(), 0)
        self.assertEqual(Client.seen, [])
        self.assertNotIn("Your WhatsApp agent", self.text())

    def test_a_second_ai_is_offered_but_not_forced(self):
        c = FakeComputer({"claude": "/x/claude", "brew": "/x/brew", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["n", "n"], computer=c, a=args(minimal=True)).run()
        self.assertTrue(any("Install Codex too?" in p for p in self.prompts))
        self.assertEqual(c.calls, [])

    def test_a_missing_extra_is_installed_on_request_and_skipped_with_minimal(self):
        c = FakeComputer({"claude": "/x/c", "brew": "/x/brew", "whatsclaw": "/x/w"}, extras=("libreoffice", "poppler"))
        self.wizard(["n", "y", "n"], computer=c).run()
        self.assertEqual(c.calls, [["brew", "install", "tesseract"]])
        c2 = FakeComputer({"claude": "/x/c", "brew": "/x/brew", "whatsclaw": "/x/w"}, extras=("libreoffice", "poppler"))
        self.wizard(["n", "n"], computer=c2, a=args(minimal=True)).run()
        self.assertEqual(c2.calls, [])

    def test_skip_ai_does_not_even_ask_about_the_ai_programs(self):
        c = FakeComputer({"whatsclaw": "/x/w"}, extras=deps.TOOLS)
        self.wizard(["n"], computer=c, a=args(skip_ai=True, minimal=True)).run()
        self.assertFalse(any("Codex" in p or "Claude" in p for p in self.prompts))
        self.assertEqual(c.calls, [])


class AgentTests(Base):
    def ready(self):
        return FakeComputer({"claude": "/x/claude", "codex": "/x/codex", "brew": "/x/brew", "whatsclaw": "/x/w"},
                            extras=deps.TOOLS)

    def test_a_rejected_key_can_be_typed_again(self):
        Client.refuse = 1
        keys = iter(["wrong-key-aaaaaaaaaaaa", KEY])
        w = self.wizard(["y", "1", "work", "y", "n"], computer=self.ready(), secret=lambda p: next(keys),
                        a=args(minimal=True))
        self.assertEqual(w.run(), 0)
        self.assertIn('name = "work"', self.config())
        self.assertIn("rejected", self.text())

    def test_three_rejected_keys_give_up_without_saving_anything(self):
        Client.refuse = 9
        keys = iter(["k1-aaaaaaaaaaaaaaaaaa", "k2-aaaaaaaaaaaaaaaaaa", "k3-aaaaaaaaaaaaaaaaaa"])
        w = self.wizard(["y", "1", "work", "y", "y"], computer=self.ready(), secret=lambda p: next(keys),
                        a=args(minimal=True))
        self.assertEqual(w.run(), 1)
        self.assertFalse(os.path.exists(os.path.join(self.home, "config.toml")))
        self.assertIn("the agent", self.text())

    def test_declining_to_add_the_agent_points_at_whatsclaw_add(self):
        self.wizard(["n"], computer=self.ready(), a=args(minimal=True)).run()
        self.assertIn("whatsclaw add", self.text())
        self.assertFalse(os.path.exists(os.path.join(self.home, "config.toml")))

    def test_a_bad_name_is_asked_again(self):
        self.wizard(["y", "1", "Bad Name!", "work", "n"], computer=self.ready(), a=args(minimal=True)).run()
        self.assertIn('name = "work"', self.config())
        self.assertIn("Use 1-30", self.text())

    def test_when_both_are_installed_the_backend_can_be_chosen(self):
        self.wizard(["y", "2", "work"], computer=self.ready(), a=args(minimal=True)).run()
        self.assertIn("codex-cli", self.config())

    def test_a_claude_agent_is_offered_a_token_and_codex_is_not(self):
        with mock.patch("whatsclaw.setup.manage.cmd_claude_token") as tok:
            self.wizard(["y", "1", "work", "y"], computer=self.ready(), a=args(minimal=True)).run()
            tok.assert_called_once()
            self.assertEqual(tok.call_args.args[0].action, "add")
            self.assertEqual(tok.call_args.args[0].target, "work")
        with mock.patch("whatsclaw.setup.manage.cmd_claude_token") as tok:
            self.home = tempfile.mkdtemp(prefix="wcsetup2")
            self.addCleanup(shutil.rmtree, self.home, True)
            self.wizard(["y", "2", "work"], computer=self.ready(), a=args(minimal=True)).run()
            tok.assert_not_called()

    def test_with_yes_the_defaults_are_taken_and_only_the_key_is_asked(self):
        c = FakeComputer({"claude": "/x/claude", "brew": "/x/brew", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
        w = self.wizard([], computer=c, a=args(yes=True))
        self.assertEqual(w.run(), 0)
        self.assertIn('name = "default"', self.config())
        self.assertEqual(self.prompts, [])
        self.assertEqual(c.calls, [])

    def test_a_failing_doctor_is_a_problem(self):
        self.doctor_code = 1
        code = self.wizard(["n"], computer=self.ready(), a=args(minimal=True)).run()
        self.assertEqual(code, 1)


class FinishMessageTests(Base):
    def test_the_last_message_gives_a_command_that_works_in_this_window(self):
        with mock.patch.object(S.Wizard, "exe_path", return_value="/home/me/WhatsClaw/.venv/bin/whatsclaw"):
            c = FakeComputer({"claude": "/x/c", "brew": "/x/b", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
            self.wizard(["n", "n"], computer=c, a=args(minimal=True)).run()
        self.assertIn('Start it now:    "/home/me/WhatsClaw/.venv/bin/whatsclaw" run', self.text())
        self.assertIn("In a new window the short command works too: whatsclaw run", self.text())

    def test_on_windows_the_path_is_quoted_for_powershell(self):
        with mock.patch.object(S.Wizard, "exe_path", return_value=r"C:\Users\me\Wh C\.venv\Scripts\whatsclaw.exe"):
            c = FakeComputer({"claude": "/x/c", "winget": "C:/w", "whatsclaw": "C:/x"}, extras=deps.TOOLS)
            self.wizard(["n", "n"], computer=c, platform="windows", a=args(minimal=True)).run()
        self.assertIn('& "C:\\Users\\me\\Wh C\\.venv\\Scripts\\whatsclaw.exe" run', self.text())

    def test_without_a_known_program_it_falls_back_to_the_short_command(self):
        with mock.patch.object(S.Wizard, "exe_path", return_value=None):
            c = FakeComputer({"claude": "/x/c", "brew": "/x/b", "whatsclaw": "/x/w"}, extras=deps.TOOLS)
            self.wizard(["n", "n"], computer=c, a=args(minimal=True)).run()
        self.assertIn("Start it:        whatsclaw run", self.text())

    def test_the_real_path_points_into_this_environment(self):
        c = FakeComputer()
        w = self.wizard([], computer=c)
        path = w.exe_path()
        if path:
            self.assertTrue(path.startswith(sys.prefix))
            self.assertTrue(os.path.exists(path))


class DryRunTests(Base):
    def test_a_dry_run_lists_what_it_would_do_and_changes_nothing(self):
        c = FakeComputer({"brew": "/x/brew"})
        w = self.wizard([], computer=c, a=args(dry_run=True))
        self.assertEqual(w.run(), 0)
        self.assertEqual((c.calls, c.fetched, self.prompts), ([], [], []))
        self.assertEqual(os.listdir(self.home), [])
        text = self.text()
        self.assertIn("[dry run]", text)
        self.assertIn("download https://claude.ai/install.sh", text)
        self.assertIn("brew install --cask libreoffice", text)
        self.assertIn("Run it again without --dry-run", text)


class CheckModeTests(Base):
    def test_check_never_starts_the_wizard(self):
        out = []
        code = S.cmd_setup(args(check=True), self.home, out=out.append, env={}, which=lambda b: None,
                           version=lambda c: "1", status=lambda: {t: None for t in deps.TOOLS}, platform="macos",
                           py=(3, 12, 0), root="/r", find_spec=lambda n: None)
        self.assertEqual(code, 1)
        self.assertIn("WhatsClaw setup check", "\n".join(out))
        self.assertFalse(os.path.exists(os.path.join(self.home, "setup.log")))


if __name__ == "__main__":
    unittest.main()
