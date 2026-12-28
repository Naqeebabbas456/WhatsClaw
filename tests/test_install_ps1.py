import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "install.ps1")
SHELLS = [p for p in (shutil.which("powershell"), shutil.which("pwsh")) if p]   # Windows PowerShell 5.1 and/or 7
ALLOWED_URLS = {"https://www.python.org/downloads/"}
WINDOWS = sys.platform == "win32"


def read():
    with open(SCRIPT, encoding="utf-8") as f:
        return f.read()


def code_lines():
    """The script without comment-based help and # comments."""
    text = re.sub(r"<#.*?#>", "", read(), flags=re.S)
    return [l for l in text.splitlines() if not l.lstrip().startswith("#")]


class TextTests(unittest.TestCase):
    """What the file says: checked everywhere, with no PowerShell needed."""

    def test_it_is_plain_ascii_because_windows_powershell_5_reads_other_characters_as_ansi(self):
        with open(SCRIPT, "rb") as f:
            data = f.read()
        bad = [i for i, b in enumerate(data) if b > 127]
        self.assertEqual(bad, [], "non-ASCII byte at offset %s" % bad[:3])

    def test_it_stops_at_the_first_error_and_is_strict_about_variables(self):
        text = read()
        self.assertIn("$ErrorActionPreference = 'Stop'", text)
        self.assertIn("Set-StrictMode -Version 2.0", text)

    def test_it_never_runs_a_downloaded_string_or_changes_security_settings(self):
        code = "\n".join(code_lines())
        for bad in ("Invoke-Expression", "iex ", "| iex", "DownloadString", "Invoke-WebRequest", "Invoke-RestMethod", "irm ",
                    "Set-ExecutionPolicy", "RunAs", "Add-MpPreference", "Unblock-File", "-Verb"):
            self.assertNotIn(bad, code, bad)

    def test_it_names_only_addresses_it_may_use(self):
        urls = set(re.findall(r"https?://[^\s\"')]+", read()))
        self.assertLessEqual(urls, ALLOWED_URLS, urls)

    def test_it_holds_no_secret(self):
        self.assertNotRegex(read(), r"(ghp_|sk-ant-|wa-)[A-Za-z0-9]{10}")

    def test_setup_runs_attached_to_the_console_so_it_sees_a_terminal(self):
        text = read()
        self.assertRegex(text, r"Start-Process -FilePath \$Exe[^\n]*-NoNewWindow -Wait -PassThru")
        self.assertNotRegex("\n".join(code_lines()), r"&\s+\$p\.WhatsClaw\s+setup")

    def test_it_uses_only_syntax_windows_powershell_5_understands(self):
        code = "\n".join(code_lines())
        self.assertNotIn("??", code)
        self.assertNotIn("&&", code)
        self.assertNotRegex(code, r"\?\s*[^\s]+\s*:")           # the ?: operator
        self.assertNotIn("$IsWindows", code)                    # undefined in 5.1 under strict mode


@unittest.skipUnless(SHELLS, "needs PowerShell (Windows PowerShell or pwsh)")
class PowerShellTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcps")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def ps(self, shell, *args, env=None, cwd=None):
        cmd = [shell, "-NoProfile", "-NonInteractive"]
        if os.path.basename(shell).lower().startswith("powershell"):
            cmd += ["-ExecutionPolicy", "Bypass"]
        full = dict(os.environ, **(env or {}))
        return subprocess.run([*cmd, *args], capture_output=True, text=True, env=full, cwd=cwd or self.dir,
                              stdin=subprocess.DEVNULL, timeout=120)

    def call(self, shell, snippet, env=None):
        """Load the script's functions (dot-sourcing does not start it) and run a snippet."""
        return self.ps(shell, "-Command", f". '{SCRIPT}'; {snippet}", env=env)

    def fake_project(self):
        # a new folder every time: a test runs it once per PowerShell (Windows has two), and they must not share one
        folder = os.path.join(tempfile.mkdtemp(dir=self.dir), "WhatsClaw")
        os.makedirs(os.path.join(folder, "whatsclaw"))
        open(os.path.join(folder, "pyproject.toml"), "w").close()
        shutil.copy(SCRIPT, os.path.join(folder, "install.ps1"))
        return folder

    def each(self):
        for shell in SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                yield shell

    def test_the_file_parses(self):
        for shell in self.each():
            snippet = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                       f"'{SCRIPT}',[ref]$t,[ref]$e); if ($e) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}")
            r = self.ps(shell, "-Command", snippet)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_help_prints_what_it_does_and_changes_nothing(self):
        for shell in self.each():
            folder = self.fake_project()
            r = self.ps(shell, "-File", os.path.join(folder, "install.ps1"), "-Help")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("WhatsClaw installer for Windows", r.stdout)
            self.assertIn("never asks for administrator rights", r.stdout)
            self.assertEqual(sorted(os.listdir(folder)), ["install.ps1", "pyproject.toml", "whatsclaw"])

    def test_risky_folders_are_recognised(self):
        for shell in self.each():
            for path, want in ((r"C:\Users\me\Downloads\WhatsClaw", "True"), (r"C:\Users\me\Desktop\WhatsClaw\WhatsClaw", "True"),
                               (r"C:\Users\me\OneDrive - Work\code", "True"), ("/Users/me/iCloud Drive/x", "True"),
                               (r"C:\Users\me\WhatsClaw", "False"), (r"C:\Users\me\Documents\WhatsClaw", "False"),
                               (r"D:\src\whatsclaw", "False")):
                r = self.call(shell, f"Test-RiskyFolder '{path}'")
                self.assertEqual(r.stdout.strip(), want, f"{path}: {r.stdout}{r.stderr}")

    def test_a_good_python_is_found_and_a_bad_one_is_not(self):
        for shell in self.each():
            good = self.call(shell, "$p = Find-Python; $p.Command", env={"WHATSCLAW_PYTHON": sys.executable})
            self.assertEqual(good.stdout.strip(), sys.executable, good.stderr)
            none = self.call(shell, "if ($null -eq (Find-Python)) { 'none' } else { 'found' }",
                             env={"WHATSCLAW_PYTHON": os.path.join(self.dir, "no-such-python")})
            self.assertEqual(none.stdout.strip(), "none", none.stderr)
            self.assertEqual(self.call(shell, f"Test-PythonOk '{sys.executable}'").stdout.strip(), "True")
            self.assertEqual(self.call(shell, "Test-PythonOk 'definitely-not-a-program'").stdout.strip(), "False")

    def test_yes_or_no_without_a_keyboard_takes_the_default(self):
        for shell in self.each():
            self.assertEqual(self.call(shell, "Read-YesNo 'q' $true").stdout.strip(), "True")
            self.assertEqual(self.call(shell, "Read-YesNo 'q' $false").stdout.strip(), "False")

    def test_a_flaky_step_is_retried_and_a_dead_one_gives_up(self):
        for shell in self.each():
            env = {"WHATSCLAW_RETRY_WAIT": "0"}
            flaky = self.call(shell, "$script:n = 0; Invoke-Retry 3 { $script:n++; return ($script:n -ge 3) }", env=env)
            self.assertEqual(flaky.stdout.strip().splitlines()[-1], "True", flaky.stdout + flaky.stderr)
            dead = self.call(shell, "Invoke-Retry 2 { return $false }", env=env)
            self.assertEqual(dead.stdout.strip().splitlines()[-1], "False")

    def test_the_mac_spellings_work_too(self):
        for shell in self.each():
            r = self.ps(shell, "-Command",
                        f". '{SCRIPT}' --dry-run --yes --minimal --skip-ai --pin-claude '--extra'; "
                        "(Get-SetupArguments) -join ' '; $script:IsDryRun")
            lines = r.stdout.strip().splitlines()
            self.assertEqual(lines[-2], "--dry-run --yes --minimal --skip-ai --pin-claude --extra", r.stdout + r.stderr)
            self.assertEqual(lines[-1], "True")

    def test_dash_dash_help_and_dash_dash_dry_run_behave_like_the_switches(self):
        for shell in self.each():
            folder = self.fake_project()
            script = os.path.join(folder, "install.ps1")
            helped = self.ps(shell, "-File", script, "--help")
            self.assertEqual(helped.returncode, 0, helped.stderr)
            self.assertIn("WhatsClaw installer for Windows", helped.stdout)
            dry = self.ps(shell, "-File", script, "--dry-run", env={"WHATSCLAW_PYTHON": sys.executable})
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn("[dry run]", dry.stdout)
            self.assertNotIn(".venv", os.listdir(folder))

    def test_setup_arguments_are_built_from_the_switches_and_the_rest(self):
        for shell in self.each():
            r = self.ps(shell, "-Command",
                        f". '{SCRIPT}' -DryRun -Minimal -SkipAi -PinClaude '--extra'; (Get-SetupArguments) -join ' '")
            self.assertEqual(r.stdout.strip().splitlines()[-1], "--dry-run --minimal --skip-ai --pin-claude --extra", r.stdout + r.stderr)

    def test_run_from_the_wrong_folder_it_explains_and_stops(self):
        for shell in self.each():
            alone = os.path.join(self.dir, "alone")
            os.makedirs(alone, exist_ok=True)
            shutil.copy(SCRIPT, alone)
            r = self.ps(shell, "-File", os.path.join(alone, "install.ps1"))
            self.assertEqual(r.returncode, 1)
            self.assertIn("Run this from the WhatsClaw folder", r.stdout + r.stderr)

    def test_a_python_that_is_too_old_is_reported_and_nothing_is_created(self):
        for shell in self.each():
            folder = self.fake_project()
            # a dry run, so that a computer which has winget is never really asked to install Python by a test
            r = self.ps(shell, "-File", os.path.join(folder, "install.ps1"), "-DryRun",
                        env={"WHATSCLAW_PYTHON": os.path.join(self.dir, "no-such-python")})
            self.assertIn("Python 3.9 or newer", r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(folder, ".venv")))

    def test_a_dry_run_creates_nothing_and_exits_cleanly(self):
        for shell in self.each():
            folder = self.fake_project()
            r = self.ps(shell, "-File", os.path.join(folder, "install.ps1"), "-DryRun", env={"WHATSCLAW_PYTHON": sys.executable})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("[dry run] would create .venv", r.stdout)
            self.assertFalse(os.path.exists(os.path.join(folder, ".venv")))

    @unittest.skipIf(WINDOWS, "the stand-in program is a shell script")
    def test_a_dry_run_hands_its_flags_to_setup_and_shows_its_output(self):
        for shell in self.each():
            folder = self.fake_project()
            bin_dir = os.path.join(folder, ".venv", "bin")
            os.makedirs(bin_dir, exist_ok=True)
            fake = os.path.join(bin_dir, "whatsclaw")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "fake whatsclaw: $@"\nexit 0\n')
            os.chmod(fake, 0o755)
            r = self.ps(shell, "-File", os.path.join(folder, "install.ps1"), "-DryRun", "-Minimal", "-SkipAi",
                        env={"WHATSCLAW_PYTHON": sys.executable})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("fake whatsclaw: setup --dry-run --minimal --skip-ai", r.stdout)

    @unittest.skipIf(WINDOWS, "the stand-in program is a shell script")
    def test_the_exit_code_of_setup_becomes_the_exit_code_of_the_installer(self):
        for shell in self.each():
            folder = self.fake_project()
            bin_dir = os.path.join(folder, ".venv", "bin")
            os.makedirs(bin_dir, exist_ok=True)
            fake = os.path.join(bin_dir, "whatsclaw")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nexit 7\n")
            os.chmod(fake, 0o755)
            r = self.ps(shell, "-File", os.path.join(folder, "install.ps1"), "-DryRun", env={"WHATSCLAW_PYTHON": sys.executable})
            self.assertEqual(r.returncode, 7, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
