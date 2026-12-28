"""install.cmd: the one Windows starter. It only hands over to install.ps1 with the right PowerShell settings."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "install.cmd")
WINDOWS = sys.platform == "win32"


def raw():
    with open(SCRIPT, "rb") as f:
        return f.read()


def text():
    return raw().decode("ascii")


class TextTests(unittest.TestCase):
    """What the file says: checked on every system."""

    def test_it_is_plain_ascii_with_windows_line_endings(self):
        data = raw()
        self.assertEqual([i for i, b in enumerate(data) if b > 127], [])
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), "every line must end in CRLF")
        self.assertTrue(data.endswith(b"\r\n"))

    def test_git_keeps_it_that_way(self):
        with open(os.path.join(ROOT, ".gitattributes"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?m)^\*\.cmd\s+text\s+eol=crlf\s*$")

    def test_it_uses_no_labels_or_goto_so_it_survives_unix_line_endings(self):
        for line in text().splitlines():
            if line.lower().startswith("rem "):
                continue
            self.assertFalse(line.lstrip().startswith(":"), line)
            self.assertNotRegex(line, r"(?i)\bgoto\b")
            self.assertNotRegex(line, r"(?i)\bcall\s+:")

    def test_it_runs_install_ps1_next_to_itself_with_every_argument(self):
        t = text()
        self.assertIn('set "WC_SCRIPT=%~dp0install.ps1"', t)
        self.assertRegex(t, r'"%WC_PS%" -NoProfile -ExecutionPolicy Bypass -File "%WC_SCRIPT%" %\*')
        self.assertIn("exit /b %WC_CODE%", t)

    def test_it_prefers_the_windows_powershell_that_ships_with_windows(self):
        self.assertIn(r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe", text())

    def test_it_keeps_the_window_open_after_a_double_click_unless_told_not_to(self):
        t = text()
        self.assertIn("WHATSCLAW_NO_PAUSE", t)
        self.assertIn("pause", t)

    def test_it_changes_no_security_setting_and_downloads_nothing(self):
        t = text()
        for bad in ("Set-ExecutionPolicy", "RunAs", "-Verb", "http", "curl", "bitsadmin", "reg add", "setx", "netsh"):
            self.assertNotIn(bad, t, bad)

    def test_it_holds_no_secret(self):
        self.assertNotRegex(text(), r"(ghp_|sk-ant-|wa-)[A-Za-z0-9]{10}")

    def test_the_options_it_documents_match_install_ps1(self):
        with open(os.path.join(ROOT, "install.ps1"), encoding="ascii") as f:
            ps1 = f.read()
        for opt in ("--dry-run", "--yes", "--minimal", "--skip-ai", "--pin-claude", "--help"):
            self.assertIn(opt, text())
            self.assertIn(f"'{opt}'", ps1, f"install.ps1 doesn't understand {opt}")


@unittest.skipUnless(WINDOWS, "runs cmd.exe")
class WindowsTests(unittest.TestCase):
    """Really run it, in a folder whose name has a space in it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wc cmd ")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def folder(self, project=True, with_ps1=True):
        folder = os.path.join(self.dir, "Wh C")
        os.makedirs(folder)
        shutil.copy(SCRIPT, folder)
        if with_ps1:
            shutil.copy(os.path.join(ROOT, "install.ps1"), folder)
        if project:
            os.makedirs(os.path.join(folder, "whatsclaw"))
            open(os.path.join(folder, "pyproject.toml"), "w").close()
        return folder

    def run_cmd(self, folder, *args, pause=False, timeout=120):
        env = dict(os.environ, WHATSCLAW_PYTHON=sys.executable)
        if not pause:
            env["WHATSCLAW_NO_PAUSE"] = "1"
        return subprocess.run([os.path.join(folder, "install.cmd"), *args], capture_output=True, text=True, env=env,
                              cwd=self.dir, stdin=subprocess.DEVNULL, timeout=timeout)

    def test_help_works_with_both_spellings(self):
        folder = self.folder()
        for opt in ("--help", "-Help"):
            r = self.run_cmd(folder, opt)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("WhatsClaw installer for Windows", r.stdout)

    def test_a_dry_run_shows_the_steps_and_changes_nothing(self):
        folder = self.folder()
        for opt in ("--dry-run", "-DryRun"):
            r = self.run_cmd(folder, opt)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("[dry run]", r.stdout)
        self.assertEqual(sorted(os.listdir(folder)), ["install.cmd", "install.ps1", "pyproject.toml", "whatsclaw"])

    def test_the_exit_code_of_install_ps1_comes_back(self):
        r = self.run_cmd(self.folder(project=False), "--dry-run")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Run this from the WhatsClaw folder", r.stdout + r.stderr)

    def test_a_missing_install_ps1_is_explained(self):
        r = self.run_cmd(self.folder(with_ps1=False), "--help")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("install.ps1", r.stdout + r.stderr)

    def test_after_a_double_click_style_start_it_waits_for_a_key(self):
        folder = self.folder()
        try:
            out = self.run_cmd(folder, "--help", pause=True, timeout=45).stdout
        except subprocess.TimeoutExpired as e:   # waiting for a key is exactly what it should do
            out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        self.assertIn("Press any key", out)


if __name__ == "__main__":
    unittest.main()
