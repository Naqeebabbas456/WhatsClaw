"""The per-OS modules (whatsclaw/platforms): one for macOS, Windows and Linux, all with the same functions, so
`whatsclaw setup` never branches on the operating system itself."""
import inspect
import os
import shutil
import sys
import tempfile
import unittest

from whatsclaw import installers, platforms, plan
from whatsclaw.backends.claude_cli import CLAUDE_TESTED
from whatsclaw.platforms import linux, macos, windows

MODULES = (macos, windows, linux)
FUNCTIONS = ("claude_step", "node_step", "codex_steps", "package_manager", "profile_path", "persist_path",
             "make_launcher", "exe_in_prefix", "start_command")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def have(*names):
    return lambda name: "/bin/" + name if name in names else None


class PickingTests(unittest.TestCase):
    def test_each_name_gets_its_module(self):
        self.assertIs(platforms.for_platform("macos"), macos)
        self.assertIs(platforms.for_platform("windows"), windows)
        self.assertIs(platforms.for_platform("linux"), linux)

    def test_anything_else_is_treated_like_linux(self):
        for name in ("freebsd", "", None):
            self.assertIs(platforms.for_platform(name), linux)

    def test_names_match_the_modules(self):
        self.assertEqual(platforms.NAMES, tuple(m.NAME for m in MODULES))


class SameInterfaceTests(unittest.TestCase):
    def test_every_module_has_the_same_functions_with_the_same_arguments(self):
        for name in FUNCTIONS:
            shapes = {m.NAME: list(inspect.signature(getattr(m, name)).parameters) for m in MODULES}
            self.assertEqual(len({tuple(v) for v in shapes.values()}), 1, f"{name} differs: {shapes}")

    def test_every_module_has_the_same_constants(self):
        for m in MODULES:
            for const in ("NAME", "PATH_SEP", "PYTHON_FIX", "CLAUDE_FIX", "CODEX_FIX"):
                self.assertTrue(getattr(m, const), f"{m.NAME} has no {const}")

    def test_path_separator_follows_the_system(self):
        self.assertEqual((macos.PATH_SEP, linux.PATH_SEP, windows.PATH_SEP), (":", ":", ";"))

    def test_setup_and_installers_do_not_branch_on_the_operating_system(self):
        for name in ("installers.py", "setup.py"):
            with open(os.path.join(ROOT, "whatsclaw", name), encoding="utf-8") as f:
                text = f.read()
            for literal in ('"windows"', '"macos"', "'windows'", "'macos'", "win32", "darwin"):
                self.assertNotIn(literal, text, f"{name} names the OS {literal}: that belongs in whatsclaw/platforms")


class ClaudeStepTests(unittest.TestCase):
    def test_unix_systems_run_the_bash_installer(self):
        for m in (macos, linux):
            step = m.claude_step()
            script, path = step.actions
            self.assertEqual((script.kind, script.args, script.url), ("script", ["bash"], "https://claude.ai/install.sh"))
            self.assertEqual(path.kind, "path")

    def test_windows_runs_the_powershell_installer(self):
        script, path = windows.claude_step().actions
        self.assertEqual(script.args, plan.POWERSHELL)
        self.assertEqual(script.url, "https://claude.ai/install.ps1")
        self.assertEqual(path.path, plan.local_bin())

    def test_pin_asks_for_the_tested_version_everywhere(self):
        for m in MODULES:
            self.assertEqual(m.claude_step(pin=True).actions[0].extra, [CLAUDE_TESTED])
            self.assertEqual(m.claude_step().actions[0].extra, [])


class NodeAndCodexTests(unittest.TestCase):
    def test_nothing_to_do_when_npm_is_there(self):
        for m in MODULES:
            self.assertIsNone(m.node_step(have("npm")))

    def test_macos_installs_node_with_homebrew_or_explains(self):
        self.assertEqual(macos.node_step(have("brew")).actions[0].args, ["brew", "install", "node"])
        self.assertIn("Homebrew", macos.node_step(have()).notes[0])

    def test_windows_installs_node_with_winget_and_puts_it_on_path(self):
        step = windows.node_step(have("winget"), env={"ProgramFiles": r"C:\PF"})
        self.assertEqual(step.actions[0].args[:3], ["winget", "install", "-e"])
        self.assertTrue(step.actions[1].path.endswith("nodejs"))
        self.assertIn("winget", windows.node_step(have(), env={}).notes[0])

    def test_linux_leaves_node_to_the_package_manager(self):
        step = linux.node_step(have())
        self.assertEqual(step.actions, [])
        self.assertIn("package manager", step.notes[0])

    def test_macos_codex_is_a_homebrew_cask(self):
        (step,) = macos.codex_steps(have("brew"))
        self.assertEqual(step.actions[0].args, ["brew", "install", "--cask", "codex"])
        (missing,) = macos.codex_steps(have())
        self.assertEqual(missing.actions, [])

    def test_windows_codex_goes_through_npm_and_adds_its_folder(self):
        steps = windows.codex_steps(have("npm"), env={"APPDATA": r"C:\Users\me\AppData\Roaming"})
        self.assertEqual([s.key for s in steps], ["codex"])
        self.assertEqual(steps[0].actions[0].args, ["npm", "install", "-g", "@openai/codex"])
        self.assertTrue(steps[0].actions[1].path.endswith("npm"))

    def test_windows_codex_installs_node_first_when_missing(self):
        steps = windows.codex_steps(have("winget"), env={})
        self.assertEqual([s.key for s in steps], ["node", "codex"])

    def test_linux_codex_stops_with_a_note_when_there_is_no_npm(self):
        steps = linux.codex_steps(have())
        self.assertEqual([s.key for s in steps], ["node"])
        self.assertEqual(steps[0].actions, [])
        self.assertEqual([s.key for s in linux.codex_steps(have("npm"))], ["codex"])

    def test_installers_gives_the_same_answers_as_the_modules(self):
        for name, m in (("macos", macos), ("windows", windows), ("linux", linux)):
            self.assertEqual(installers.claude_step(name), m.claude_step())
            self.assertEqual(installers.codex_step(name, have("npm", "brew"), env={}), m.codex_steps(have("npm", "brew"), {}))


class PackageManagerTests(unittest.TestCase):
    def test_macos_reports_homebrew(self):
        self.assertEqual(macos.package_manager(have("brew"))[:2], ("Homebrew", True))
        label, found, _, fix = macos.package_manager(have())
        self.assertEqual((label, found, fix), ("Homebrew", False, "https://brew.sh"))

    def test_windows_reports_winget_or_chocolatey(self):
        self.assertTrue(windows.package_manager(have("choco"))[1])
        self.assertFalse(windows.package_manager(have())[1])

    def test_linux_reports_nothing(self):
        self.assertIsNone(linux.package_manager(have("brew")))


class PathTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wc-plat-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_profile_file_per_system_and_shell(self):
        h = self.dir
        self.assertEqual(macos.profile_path("/bin/zsh", h), os.path.join(h, ".zprofile"))
        self.assertEqual(macos.profile_path("/bin/bash", h), os.path.join(h, ".bash_profile"))
        self.assertEqual(macos.profile_path(None, h), os.path.join(h, ".zprofile"))
        self.assertEqual(linux.profile_path("/bin/bash", h), os.path.join(h, ".bashrc"))
        self.assertEqual(linux.profile_path("/bin/zsh", h), os.path.join(h, ".zprofile"))
        self.assertEqual(linux.profile_path("/bin/fish", h), os.path.join(h, ".profile"))
        self.assertEqual(windows.profile_path("/usr/bin/bash", h), os.path.join(h, ".bashrc"))

    def test_unix_persist_writes_one_marked_line_and_only_once(self):
        out = []
        for m in (macos, linux):
            home = tempfile.mkdtemp(dir=self.dir)
            folder = os.path.join(home, "tools")
            self.assertTrue(m.persist_path(folder, {"SHELL": "/bin/zsh"}, home, out.append))
            self.assertFalse(m.persist_path(folder, {"SHELL": "/bin/zsh"}, home, out.append))
            with open(os.path.join(home, ".zprofile"), encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(text.count(plan.PATH_MARK), 1)
            self.assertIn('export PATH="$HOME' + os.sep + 'tools:$PATH"', text)

    def test_dry_run_changes_nothing_anywhere(self):
        out = []
        for m in MODULES:
            self.assertFalse(m.persist_path(os.path.join(self.dir, "x"), {"SHELL": "/bin/zsh"}, self.dir, out.append, True))
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(len(out), 3)
        self.assertTrue(all(line.lstrip().startswith("would") for line in out))


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wc-plat-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_windows_launcher_is_a_cmd_file_that_forwards_every_argument(self):
        path = windows.make_launcher(self.dir, r"C:\W C\.venv\Scripts\whatsclaw.exe", out=lambda _: None)
        self.assertEqual(os.path.basename(path), "whatsclaw.cmd")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b'@"C:\\W C\\.venv\\Scripts\\whatsclaw.exe" %*\r\n')

    @unittest.skipIf(sys.platform == "win32", "symlinks need extra rights on Windows")
    def test_unix_launcher_is_a_symlink_that_can_be_remade(self):
        target = os.path.join(self.dir, "real")
        open(target, "w").close()
        for m in (macos, linux):
            folder = os.path.join(self.dir, m.NAME)
            path = m.make_launcher(folder, target, out=lambda _: None)
            self.assertEqual(os.readlink(path), target)
            m.make_launcher(folder, target, out=lambda _: None)
            self.assertEqual(os.readlink(path), target)

    def test_dry_run_makes_nothing(self):
        for m in MODULES:
            m.make_launcher(os.path.join(self.dir, m.NAME), "/x/whatsclaw", out=lambda _: None, dry_run=True)
        self.assertEqual(os.listdir(self.dir), [])

    def test_program_path_and_start_command(self):
        self.assertEqual(macos.exe_in_prefix("/v"), os.path.join("/v", "bin", "whatsclaw"))
        self.assertEqual(linux.exe_in_prefix("/v"), os.path.join("/v", "bin", "whatsclaw"))
        self.assertEqual(windows.exe_in_prefix("C:\\v"), os.path.join("C:\\v", "Scripts", "whatsclaw.exe"))
        self.assertEqual(macos.start_command("/a b/whatsclaw"), '"/a b/whatsclaw"')
        self.assertEqual(windows.start_command(r"C:\a b\whatsclaw.exe"), '& "C:\\a b\\whatsclaw.exe"')


if __name__ == "__main__":
    unittest.main()
