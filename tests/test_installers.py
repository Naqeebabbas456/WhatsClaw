import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from whatsclaw import installers as I
from whatsclaw.backends.claude_cli import CLAUDE_TESTED


class Res:
    def __init__(self, code=0):
        self.returncode = code


class Recorder:
    """A fake `run` that remembers what it was asked to run."""
    def __init__(self, codes=None, raises=None):
        self.calls, self.codes, self.raises = [], list(codes or []), raises

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        if self.raises:
            raise self.raises
        return Res(self.codes.pop(0) if self.codes else 0)


def has(*names):
    return lambda b: "/x/" + b if b in names else None


class PlanTests(unittest.TestCase):
    def test_claude_on_unix_downloads_the_script_and_runs_it_with_bash(self):
        step = I.claude_step("macos", home="/h")
        script, path = step.actions
        self.assertEqual((script.kind, script.args, script.url), ("script", ["bash"], "https://claude.ai/install.sh"))
        self.assertEqual((path.kind, path.path), ("path", os.path.join("/h", ".local", "bin")))

    def test_claude_on_windows_runs_the_script_in_powershell_for_this_run_only(self):
        script = I.claude_step("windows").actions[0]
        self.assertEqual(script.url, "https://claude.ai/install.ps1")
        self.assertEqual(script.args[0], "powershell")
        self.assertIn("Bypass", script.args)
        self.assertEqual(script.args[-1], "-File")

    def test_claude_can_be_pinned_to_the_tested_version(self):
        self.assertEqual(I.claude_step("macos", pin=True).actions[0].extra, [CLAUDE_TESTED])
        self.assertEqual(I.claude_step("macos").actions[0].extra, [])

    def test_claude_step_tells_the_person_how_to_sign_in(self):
        self.assertIn("claude", " ".join(I.claude_step("macos").notes))

    def test_node_is_skipped_when_npm_is_there(self):
        self.assertIsNone(I.node_step("windows", which=has("npm")))

    def test_node_on_windows_comes_from_winget_and_its_folder_joins_path(self):
        step = I.node_step("windows", which=has("winget"), env={"ProgramFiles": r"C:\PF"})
        self.assertIn("OpenJS.NodeJS.LTS", step.actions[0].args)
        self.assertEqual(step.actions[1].kind, "path")
        self.assertTrue(step.actions[1].path.endswith("nodejs"))

    def test_node_without_winget_or_brew_says_where_to_get_it_and_plans_nothing(self):
        for platform, word in (("windows", "nodejs.org"), ("macos", "brew.sh")):
            step = I.node_step(platform, which=has())
            self.assertEqual(step.actions, [])
            self.assertIn(word, step.notes[0])

    def test_codex_on_macos_is_a_homebrew_cask(self):
        (step,) = I.codex_step("macos", which=has("brew"))
        self.assertEqual(step.actions[0].args, ["brew", "install", "--cask", "codex"])

    def test_codex_on_macos_without_homebrew_plans_nothing(self):
        (step,) = I.codex_step("macos", which=has())
        self.assertEqual(step.actions, [])
        self.assertIn("brew.sh", step.notes[0])

    def test_codex_on_windows_uses_npm_and_puts_its_folder_on_path(self):
        (step,) = I.codex_step("windows", which=has("npm"), env={"APPDATA": r"C:\Users\me\AppData\Roaming"})
        self.assertEqual(step.actions[0].args, ["npm", "install", "-g", "@openai/codex"])
        self.assertTrue(step.actions[1].path.endswith("npm"))

    def test_codex_on_windows_without_npm_installs_node_first(self):
        steps = I.codex_step("windows", which=has("winget"), env={})
        self.assertEqual([s.key for s in steps], ["node", "codex"])

    def test_codex_on_windows_with_no_way_to_get_node_stops_at_the_note(self):
        steps = I.codex_step("windows", which=has(), env={})
        self.assertEqual([s.key for s in steps], ["node"])
        self.assertEqual(steps[0].actions, [])

    def test_the_extras_reuse_the_deps_plans(self):
        step = I.extras_step("macos", ["libreoffice", "tesseract"], which=has("brew"))
        self.assertEqual([a.args for a in step.actions],
                         [["brew", "install", "--cask", "libreoffice"], ["brew", "install", "tesseract"]])
        none = I.extras_step("macos", ["tesseract"], which=has())
        self.assertEqual(none.actions, [])
        self.assertIn("Homebrew", none.notes[0])

    def test_the_launcher_is_only_planned_inside_a_virtual_environment(self):
        with mock.patch.object(sys, "prefix", "/venv"), mock.patch.object(sys, "base_prefix", "/usr"):
            self.assertEqual([a.kind for a in I.launcher_step("macos", "/h").actions], ["launcher", "path"])
        with mock.patch.object(sys, "prefix", "/usr"), mock.patch.object(sys, "base_prefix", "/usr"):
            self.assertIsNone(I.launcher_step("macos", "/h"))

    def test_describe_lists_every_action_in_plain_words(self):
        text = "\n".join(I.describe(I.claude_step("macos", pin=True, home="/h")))
        self.assertIn("download https://claude.ai/install.sh", text)
        self.assertIn(CLAUDE_TESTED, text)
        self.assertIn("add " + os.path.join("/h", ".local", "bin") + " to PATH", text)


class PathTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wcpath")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.out = []

    def test_the_profile_depends_on_the_shell_and_system(self):
        h = "/h"
        j = lambda name: os.path.join(h, name)
        self.assertEqual(I.profile_path("macos", "/bin/zsh", h), j(".zprofile"))
        self.assertEqual(I.profile_path("macos", None, h), j(".zprofile"))
        self.assertEqual(I.profile_path("macos", "/bin/bash", h), j(".bash_profile"))
        self.assertEqual(I.profile_path("ubuntu", "/bin/bash", h), j(".bashrc"))
        self.assertEqual(I.profile_path("linux", "/bin/fish", h), j(".profile"))

    @unittest.skipIf(sys.platform == "win32", "a Unix shell profile and symlinks")
    def test_a_folder_is_added_to_this_window_and_the_profile_once(self):
        env = {"PATH": "/usr/bin", "SHELL": "/bin/zsh"}
        folder = os.path.join(self.home, ".local", "bin")
        self.assertTrue(I.ensure_on_path(folder, "macos", env=env, home=self.home, out=self.out.append))
        self.assertTrue(env["PATH"].startswith(folder + ":"))
        with open(os.path.join(self.home, ".zprofile"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', text)
        self.assertIn(I.PATH_MARK, text)
        again = I.ensure_on_path(folder, "macos", env=env, home=self.home, out=self.out.append)
        self.assertFalse(again)
        with open(os.path.join(self.home, ".zprofile"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    @unittest.skipIf(sys.platform == "win32", "a Unix shell profile and symlinks")
    def test_an_existing_profile_is_kept_and_extended(self):
        profile = os.path.join(self.home, ".zprofile")
        with open(profile, "w", encoding="utf-8") as f:
            f.write("export FOO=1")
        I.ensure_on_path(os.path.join(self.home, ".local", "bin"), "macos", env={"PATH": "", "SHELL": "/bin/zsh"},
                         home=self.home, out=self.out.append)
        with open(profile, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("export FOO=1\n"))
        self.assertIn(I.PATH_MARK, text)

    def test_a_dry_run_changes_nothing(self):
        env = {"PATH": "/usr/bin", "SHELL": "/bin/zsh"}
        I.ensure_on_path("/h/.local/bin", "macos", env=env, home=self.home, out=self.out.append, dry_run=True)
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(os.listdir(self.home), [])
        self.assertIn("would add", " ".join(self.out))

    def test_a_folder_already_on_path_is_left_alone(self):
        env = {"PATH": "/a:/h/.local/bin", "SHELL": "/bin/zsh"}
        I.ensure_on_path("/h/.local/bin", "macos", env=env, home=self.home, out=self.out.append)
        self.assertEqual(env["PATH"], "/a:/h/.local/bin")

    def test_windows_adds_the_folder_to_the_user_path_in_the_registry_once(self):
        reg = FakeRegistry(r"C:\Python;%USERPROFILE%\bin")
        env = {"PATH": ""}
        self.assertTrue(I.ensure_on_path(r"C:\Users\me\.local\bin", "windows", env=env, out=self.out.append,
                                         winreg_module=reg))
        self.assertEqual(reg.value, r"C:\Python;%USERPROFILE%\bin;C:\Users\me\.local\bin")
        self.assertEqual(reg.kind, reg.REG_EXPAND_SZ)
        self.assertFalse(I.ensure_on_path(r"C:\Users\me\.local\bin", "windows", env={"PATH": r"C:\Users\me\.local\bin"},
                                          out=self.out.append, winreg_module=reg))
        self.assertEqual(reg.writes, 1)

    def test_windows_user_path_that_does_not_exist_yet_is_created(self):
        reg = FakeRegistry(None)
        I.ensure_on_path(r"C:\x", "windows", env={"PATH": ""}, out=self.out.append, winreg_module=reg)
        self.assertEqual(reg.value, r"C:\x")

    def test_a_registry_that_refuses_is_reported_not_fatal(self):
        reg = FakeRegistry("")
        reg.deny = True
        I.ensure_on_path(r"C:\x", "windows", env={"PATH": ""}, out=self.out.append, winreg_module=reg)
        self.assertIn("could not change the user PATH", " ".join(self.out))


class FakeRegistry:
    HKEY_CURRENT_USER, KEY_READ, KEY_WRITE, REG_EXPAND_SZ, REG_SZ = "HKCU", 1, 2, 2, 1

    def __init__(self, value):
        self.value, self.kind, self.writes, self.deny = value, 2, 0, False

    def OpenKey(self, *a):
        if self.deny:
            raise PermissionError("denied")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def QueryValueEx(self, key, name):
        if self.value is None:
            raise FileNotFoundError
        return self.value, self.kind

    def SetValueEx(self, key, name, _, kind, value):
        self.value, self.kind, self.writes = value, kind, self.writes + 1


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wclaunch")
        self.addCleanup(shutil.rmtree, self.dir, True)

    @unittest.skipIf(sys.platform == "win32", "a Unix shell profile and symlinks")
    def test_unix_gets_a_link_to_the_program_in_the_environment(self):
        path = I.make_launcher(os.path.join(self.dir, "bin"), "macos", "/venv/bin/whatsclaw", out=lambda m: None)
        self.assertTrue(os.path.islink(path))
        self.assertEqual(os.readlink(path), "/venv/bin/whatsclaw")

    @unittest.skipIf(sys.platform == "win32", "a Unix shell profile and symlinks")
    def test_an_old_launcher_is_replaced(self):
        folder = os.path.join(self.dir, "bin")
        I.make_launcher(folder, "macos", "/old/whatsclaw", out=lambda m: None)
        path = I.make_launcher(folder, "macos", "/new/whatsclaw", out=lambda m: None)
        self.assertEqual(os.readlink(path), "/new/whatsclaw")

    def test_windows_gets_a_cmd_file_that_calls_the_program(self):
        path = I.make_launcher(self.dir, "windows", r"C:\r\.venv\Scripts\whatsclaw.exe", out=lambda m: None)
        self.assertTrue(path.endswith("whatsclaw.cmd"))
        with open(path, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), '@"C:\\r\\.venv\\Scripts\\whatsclaw.exe" %*\r\n')

    def test_a_dry_run_writes_nothing(self):
        folder = os.path.join(self.dir, "bin")
        I.make_launcher(folder, "macos", "/x", out=lambda m: None, dry_run=True)
        self.assertFalse(os.path.exists(folder))


class FetchTests(unittest.TestCase):
    def reply(self, data=b"echo hi\n", final="https://claude.ai/install.sh"):
        class R:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def geturl(s):
                return final

            def read(s, n=-1):
                return data[:n] if n >= 0 else data
        return R()

    def test_a_script_from_the_allowed_host_is_returned(self):
        with mock.patch("urllib.request.urlopen", return_value=self.reply()):
            self.assertEqual(I.fetch("https://claude.ai/install.sh"), b"echo hi\n")

    def test_other_hosts_and_plain_http_are_refused_before_any_request(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            for url in ("http://claude.ai/install.sh", "https://evil.example/install.sh",
                        "https://claude.ai.evil.example/x", "file:///etc/passwd"):
                with self.assertRaises(I.DownloadError, msg=url):
                    I.fetch(url)
            urlopen.assert_not_called()

    def test_a_redirect_to_another_host_is_refused(self):
        with mock.patch("urllib.request.urlopen", return_value=self.reply(final="https://evil.example/x")):
            with self.assertRaises(I.DownloadError):
                I.fetch("https://claude.ai/install.sh")

    def test_an_empty_or_huge_download_is_refused(self):
        for data in (b"  \n", b"x" * (I.MAX_SCRIPT_BYTES + 5)):
            with mock.patch("urllib.request.urlopen", return_value=self.reply(data=data)):
                with self.assertRaises(I.DownloadError):
                    I.fetch("https://claude.ai/install.sh")

    def test_a_network_error_becomes_a_plain_message(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("no route")):
            with self.assertRaises(I.DownloadError) as cm:
                I.fetch("https://claude.ai/install.sh")
        self.assertIn("no route", str(cm.exception))


class RunStepTests(unittest.TestCase):
    def setUp(self):
        self.out = []
        self.dir = tempfile.mkdtemp(prefix="wcrun")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def go(self, step, run=None, fetcher=None, platform="macos", **kw):
        run = run or Recorder()
        ok = I.run_step(step, platform, out=self.out.append, run=run, fetcher=fetcher or (lambda url: b"#!/bin/sh\n"),
                        env=kw.pop("env", {"PATH": "", "SHELL": "/bin/zsh"}), home=self.dir, **kw)
        return ok, run

    def test_commands_run_in_order_and_their_notes_come_after(self):
        step = I.Step("x", "Thing", [I.Action("cmd", ["a", "1"]), I.Action("cmd", ["b"])], ["sign in later"])
        ok, run = self.go(step)
        self.assertTrue(ok)
        self.assertEqual(run.calls, [["a", "1"], ["b"]])
        self.assertEqual(self.out[-1], "  note: sign in later")

    def test_a_failing_command_stops_the_step(self):
        step = I.Step("x", "Thing", [I.Action("cmd", ["a"]), I.Action("cmd", ["b"]), I.Action("path", path="/p")])
        ok, run = self.go(step, run=Recorder(codes=[3]))
        self.assertFalse(ok)
        self.assertEqual(run.calls, [["a"]])
        self.assertIn("exit code 3", " ".join(self.out))

    def test_a_program_that_cannot_start_is_reported(self):
        ok, _ = self.go(I.Step("x", "T", [I.Action("cmd", ["nope"])]), run=Recorder(raises=FileNotFoundError("nope")))
        self.assertFalse(ok)
        self.assertIn("Couldn't start it", " ".join(self.out))

    def test_a_script_is_downloaded_saved_then_run_and_removed(self):
        seen = {}

        def fetcher(url):
            seen["url"] = url
            return b"#!/bin/bash\necho installed\n"

        class Check(Recorder):
            def __call__(s, cmd):
                seen["file"] = cmd[1]
                seen["body"] = open(cmd[1], "rb").read()
                return super().__call__(cmd)

        step = I.Step("c", "Claude", [I.Action("script", ["bash"], "https://claude.ai/install.sh", ["2.1.353"])])
        ok, run = self.go(step, run=Check(), fetcher=fetcher)
        self.assertTrue(ok)
        self.assertEqual(seen["url"], "https://claude.ai/install.sh")
        self.assertEqual(seen["body"], b"#!/bin/bash\necho installed\n")
        self.assertEqual(run.calls[0][0], "bash")
        self.assertEqual(run.calls[0][2:], ["2.1.353"])
        self.assertFalse(os.path.exists(seen["file"]))

    def test_a_powershell_script_is_saved_as_ps1(self):
        seen = {}

        class Check(Recorder):
            def __call__(s, cmd):
                seen["name"] = os.path.basename(cmd[-1])
                return super().__call__(cmd)

        step = I.Step("c", "Claude", [I.Action("script", list(I.POWERSHELL), "https://claude.ai/install.ps1")])
        self.go(step, run=Check(), platform="windows")
        self.assertEqual(seen["name"], "install.ps1")

    def test_a_failed_download_runs_nothing(self):
        def fetcher(url):
            raise I.DownloadError("Could not download it")

        step = I.Step("c", "Claude", [I.Action("script", ["bash"], "https://claude.ai/install.sh")])
        ok, run = self.go(step, fetcher=fetcher)
        self.assertFalse(ok)
        self.assertEqual(run.calls, [])
        self.assertIn("Could not download it", " ".join(self.out))

    def test_a_failing_installer_is_reported(self):
        step = I.Step("c", "Claude", [I.Action("script", ["bash"], "https://claude.ai/install.sh")])
        ok, _ = self.go(step, run=Recorder(codes=[1]))
        self.assertFalse(ok)
        self.assertIn("The installer failed", " ".join(self.out))

    def test_the_shown_command_never_contains_the_downloaded_file_path(self):
        step = I.Step("c", "Claude", [I.Action("script", ["bash"], "https://claude.ai/install.sh")])
        self.go(step)
        self.assertIn("<the downloaded installer>", " ".join(self.out))

    def test_a_step_with_only_notes_cannot_be_installed_here(self):
        ok, run = self.go(I.Step("n", "Node.js", notes=["Get it from nodejs.org"]))
        self.assertFalse(ok)
        self.assertEqual(run.calls, [])
        self.assertIn("nodejs.org", " ".join(self.out))

    def test_a_dry_run_shows_everything_and_does_nothing(self):
        env = {"PATH": "/usr/bin", "SHELL": "/bin/zsh"}
        called = []
        step = I.Step("c", "Claude", [I.Action("script", ["bash"], "https://claude.ai/install.sh"),
                                      I.Action("cmd", ["brew", "install", "x"]), I.Action("path", path="/h/.local/bin")])
        ok, run = self.go(step, fetcher=lambda u: called.append(u), dry_run=True, env=env)
        self.assertTrue(ok)
        self.assertEqual((run.calls, called, env["PATH"]), ([], [], "/usr/bin"))
        text = "\n".join(self.out)
        self.assertIn("[dry run] Claude", text)
        self.assertIn("download https://claude.ai/install.sh", text)
        self.assertIn("brew install x", text)
        self.assertEqual(os.listdir(self.dir), [])

    @unittest.skipIf(sys.platform == "win32", "a Unix shell profile and symlinks")
    def test_the_launcher_action_links_the_given_program(self):
        step = I.Step("l", "Launcher", [I.Action("launcher", path=os.path.join(self.dir, "bin"))])
        ok, _ = self.go(step, exe="/venv/bin/whatsclaw")
        self.assertTrue(ok)
        self.assertEqual(os.readlink(os.path.join(self.dir, "bin", "whatsclaw")), "/venv/bin/whatsclaw")


class SafetyTests(unittest.TestCase):
    def test_only_claude_ai_is_trusted_for_downloads(self):
        self.assertEqual(I.ALLOWED_HOSTS, ("claude.ai",))
        for url in I.CLAUDE_SCRIPT.values():
            self.assertTrue(url.startswith("https://claude.ai/"))

    def test_the_module_never_builds_a_pipe_into_a_shell(self):
        src = open(I.__file__, encoding="utf-8").read()
        self.assertNotIn("shell=True", src)
        self.assertNotIn("| bash", src.replace("# ", ""))


if __name__ == "__main__":
    unittest.main()
