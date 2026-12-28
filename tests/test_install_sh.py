import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "install.sh")
BASH = shutil.which("bash")
ALLOWED_URLS = {"https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh",
                "https://www.python.org/downloads/"}


def read():
    with open(SCRIPT, encoding="utf-8") as f:
        return f.read()


@unittest.skipIf(sys.platform == "win32" or not BASH, "needs bash (macOS, Linux)")
class InstallShTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wcsh")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def sh(self, code, env=None, cwd=None):
        """Run a bash snippet that has loaded the script's functions (the script does not start itself then)."""
        full = dict(os.environ, **(env or {}))
        return subprocess.run([BASH, "-c", f'source "{SCRIPT}"; {code}'], capture_output=True, text=True, env=full,
                              cwd=cwd or self.dir, timeout=60)

    def fake_project(self):
        """A folder that looks enough like WhatsClaw for the script to accept it, holding a copy of the script."""
        folder = os.path.join(self.dir, "WhatsClaw")
        os.makedirs(os.path.join(folder, "whatsclaw"))
        open(os.path.join(folder, "pyproject.toml"), "w").close()
        shutil.copy(SCRIPT, os.path.join(folder, "install.sh"))
        return folder

    def run_script(self, folder, *args, env=None):
        full = dict(os.environ, WHATSCLAW_PYTHON=sys.executable)
        full.update(env or {})   # a test may replace WHATSCLAW_PYTHON
        return subprocess.run([BASH, os.path.join(folder, "install.sh"), *args], capture_output=True, text=True,
                              env=full, cwd=self.dir, stdin=subprocess.DEVNULL, timeout=60)

    def fake_windows_shell(self):
        """A bin folder where `uname` says Git Bash and `powershell.exe` records how it was called."""
        bin_dir = os.path.join(self.dir, "winbin")
        os.makedirs(bin_dir)
        record = os.path.join(self.dir, "called.txt")
        for name, body in (("uname", 'echo "MINGW64_NT-10.0-22631"'),
                           ("powershell.exe", f'printf "%s\\n" "$@" > "{record}"; exit 7')):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + body + "\n")
            os.chmod(path, 0o755)
        return bin_dir, record

    def test_in_git_bash_on_windows_it_hands_over_to_the_windows_installer(self):
        folder = self.fake_project()
        shutil.copy(os.path.join(ROOT, "install.ps1"), folder)
        bin_dir, record = self.fake_windows_shell()
        r = self.run_script(folder, "--dry-run", "--yes", env={"PATH": bin_dir + os.pathsep + os.environ["PATH"]})
        self.assertEqual(r.returncode, 7, "the Windows installer's exit code must come back unchanged: " + r.stdout + r.stderr)
        self.assertIn("handing over to the Windows installer", r.stdout)
        with open(record) as f:
            args = f.read().split()
        self.assertEqual(args[:5], ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(folder, "install.ps1")])
        self.assertEqual(args[5:], ["--dry-run", "--yes"])
        self.assertNotIn(".venv", os.listdir(folder), "nothing of the Mac installer may run on Windows")

    def test_on_a_mac_or_linux_it_does_not_hand_over(self):
        folder = self.fake_project()
        bin_dir, record = self.fake_windows_shell()
        os.remove(os.path.join(bin_dir, "uname"))   # keep the real uname
        r = self.run_script(folder, "--dry-run", env={"PATH": bin_dir + os.pathsep + os.environ["PATH"]})
        self.assertNotIn("handing over", r.stdout)
        self.assertFalse(os.path.exists(record), "powershell.exe must not be called outside Windows")

    # -- the file itself --------------------------------------------------------------------------------------
    def test_the_syntax_is_valid(self):
        r = subprocess.run([BASH, "-n", SCRIPT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_it_stops_on_the_first_error_and_is_executable(self):
        text = read()
        self.assertTrue(text.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", text)
        self.assertTrue(os.stat(SCRIPT).st_mode & stat.S_IXUSR, "git should store install.sh as executable")

    def test_it_uses_nothing_newer_than_the_bash_that_ships_with_macos(self):
        text = read()
        for bad in ("declare -A", "mapfile", "readarray", "&>>", "|&", "coproc", "${!"):
            self.assertNotIn(bad, text, bad)
        self.assertIsNone(re.search(r"\$\{[A-Za-z_]+(,,|\^\^)\}", text), "case changes need bash 4")

    def test_it_never_runs_sudo_or_pipes_a_download_into_a_shell(self):
        code = "\n".join(l for l in read().splitlines() if not l.lstrip().startswith("#"))
        for line in code.splitlines():   # sudo may be named in advice to the person, never run
            if re.search(r"\bsudo\b", line):
                self.assertTrue(line.strip().startswith(("say ", "die ")) or ' die "' in line, line)
        self.assertNotRegex(code, r"\|\s*(ba|z)?sh\b")
        self.assertNotIn("eval \"$(curl", code)
        self.assertNotRegex(code, r"curl[^\n|]*\|(?!\|)")   # a single pipe after curl, not the shell's ||

    def test_it_only_names_addresses_it_is_allowed_to_download_from(self):
        urls = set(re.findall(r"https?://[^\s\"')]+", read()))
        self.assertLessEqual(urls, ALLOWED_URLS | {"https://claude.ai/install.sh"}, urls)
        self.assertTrue(all(u.startswith("https://") for u in urls))

    def test_it_holds_no_secret(self):
        self.assertNotRegex(read(), r"(ghp_|sk-ant-|wa-)[A-Za-z0-9]{10}")

    # -- the functions ----------------------------------------------------------------------------------------
    def test_help_prints_what_it_does_and_changes_nothing(self):
        folder = self.fake_project()
        r = self.run_script(folder, "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WhatsClaw installer", r.stdout)
        self.assertIn("never uses sudo", r.stdout)
        self.assertEqual(sorted(os.listdir(folder)), ["install.sh", "pyproject.toml", "whatsclaw"])

    def test_risky_folders_are_recognised(self):
        for path in ("/Users/me/Downloads/WhatsClaw", "/Users/me/Desktop", "/Users/me/OneDrive - Work/x",
                     "/Users/me/Library/Mobile Documents/com~apple~CloudDocs/x", "/Users/me/iCloud Drive/x"):
            self.assertEqual(self.sh(f'risky_folder "{path}"').returncode, 0, path)
        for path in ("/Users/me/WhatsClaw", "/home/me/src/whatsclaw", "/Users/me/Documents/WhatsClaw"):
            self.assertEqual(self.sh(f'risky_folder "{path}"').returncode, 1, path)

    def test_a_good_python_is_found_and_a_bad_one_is_not(self):
        self.assertEqual(self.sh("find_python", {"WHATSCLAW_PYTHON": sys.executable}).stdout.strip(), sys.executable)
        old = os.path.join(self.dir, "oldpython")
        with open(old, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(old, 0o755)
        self.assertEqual(self.sh("find_python", {"WHATSCLAW_PYTHON": old}).returncode, 1)
        self.assertEqual(self.sh("find_python", {"WHATSCLAW_PYTHON": "/no/such/python"}).returncode, 1)

    def test_yes_or_no_without_a_terminal_takes_the_default(self):
        self.assertEqual(self.sh('ask_yes_no "q" y').returncode, 0)
        self.assertEqual(self.sh('ask_yes_no "q" n').returncode, 1)
        self.assertEqual(self.sh('ASSUME_YES=1; ask_yes_no "q" n').returncode, 1)   # --yes means the default, not "yes"
        self.assertEqual(self.sh('ASSUME_YES=1; ask_yes_no "q" y').returncode, 0)

    def test_a_flaky_command_is_retried_and_a_dead_one_gives_up(self):
        counter = os.path.join(self.dir, "count")
        flaky = f'n=$(cat "{counter}" 2>/dev/null || echo 0); echo $((n+1)) > "{counter}"; [ "$n" -ge 2 ]'
        r = self.sh(f'retry 3 bash -c \'{flaky}\'', {"WHATSCLAW_RETRY_WAIT": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sh("retry 2 false", {"WHATSCLAW_RETRY_WAIT": "0"}).returncode, 1)

    # -- running it -------------------------------------------------------------------------------------------
    def test_run_from_the_wrong_folder_it_explains_and_stops(self):
        alone = os.path.join(self.dir, "alone")
        os.makedirs(alone)
        shutil.copy(SCRIPT, alone)
        r = self.run_script(alone)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Run this from the WhatsClaw folder", r.stderr)

    def test_a_python_that_is_too_old_is_reported_and_nothing_is_created(self):
        folder = self.fake_project()
        old = os.path.join(self.dir, "oldpython")
        with open(old, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(old, 0o755)
        # say "Linux" whatever this computer is, so the answer is the same everywhere: no Python and no Homebrew to offer
        bin_dir = os.path.join(self.dir, "linuxbin")
        os.makedirs(bin_dir)
        uname = os.path.join(bin_dir, "uname")
        with open(uname, "w") as f:
            f.write("#!/bin/sh\necho Linux\n")
        os.chmod(uname, 0o755)
        env = {"WHATSCLAW_PYTHON": old, "PATH": bin_dir + os.pathsep + os.environ["PATH"]}
        r = self.run_script(folder, "--yes", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Python 3.9 or newer", r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(folder, ".venv")))

    def test_a_dry_run_creates_nothing_and_passes_the_flags_on(self):
        folder = self.fake_project()
        bin_dir = os.path.join(folder, ".venv", "bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "whatsclaw")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho "fake whatsclaw: $@"\n')
        os.chmod(fake, 0o755)
        r = self.run_script(folder, "--dry-run", "--minimal", "--skip-ai")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[dry run] would create .venv", r.stdout)
        self.assertIn("fake whatsclaw: setup --dry-run --minimal --skip-ai", r.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(folder, ".venv"))), ["bin"])

    def test_yes_is_passed_on_to_setup_as_well(self):
        folder = self.fake_project()
        bin_dir = os.path.join(folder, ".venv", "bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "whatsclaw")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho "fake whatsclaw: $@"\n')
        os.chmod(fake, 0o755)
        r = self.run_script(folder, "--dry-run", "--yes")
        self.assertIn("setup --yes --dry-run", r.stdout.replace("setup --dry-run --yes", "setup --yes --dry-run"))


if __name__ == "__main__":
    unittest.main()
