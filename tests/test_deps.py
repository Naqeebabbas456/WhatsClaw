import argparse
import io
import os
import types
import unittest
from unittest import mock

from whatsclaw import compat, deps


def have(*names):
    return lambda n: f"/usr/bin/{n}" if n in names else None


def args(tools=(), install=False, languages=False, yes=False):
    return argparse.Namespace(tools=list(tools), install=install, languages=languages, yes=yes)


UBUNTU = 'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\n'
FEDORA = "NAME=Fedora\nID=fedora\n"
MINT = 'ID=linuxmint\nID_LIKE="ubuntu debian"\n'
ARCH = "ID=arch\n"
ROCKY = 'ID="rocky"\nID_LIKE="rhel centos fedora"\n'
SUSE = 'ID="opensuse-leap"\nID_LIKE="suse opensuse"\n'


class PlatformTests(unittest.TestCase):
    def test_detects_each_system(self):
        self.assertEqual(deps.detect_platform("darwin"), "macos")
        self.assertEqual(deps.detect_platform("win32"), "windows")
        for text, family in ((UBUNTU, "debian"), (FEDORA, "fedora"), (MINT, "debian"), (ARCH, "arch"),
                             (ROCKY, "fedora"), (SUSE, "suse"), ("ID=gentoo\n", "linux"), ("", "linux")):
            self.assertEqual(deps.detect_platform("linux", text), family, text)


class PlanTests(unittest.TestCase):
    def plan(self, platform, tools=deps.TOOLS, **kw):
        kw.setdefault("which", have("brew", "winget", "sudo"))
        kw.setdefault("is_root", False)
        return deps.make_plan(platform, list(tools), **kw)

    def test_macos_uses_homebrew_with_a_cask_for_libreoffice(self):
        p = self.plan("macos")
        self.assertEqual(p.commands, [["brew", "install", "--cask", "libreoffice"], ["brew", "install", "tesseract"],
                                      ["brew", "install", "poppler"]])
        self.assertEqual(self.plan("macos", ["tesseract"], languages=True).commands[-1],
                         ["brew", "install", "tesseract-lang"])

    def test_macos_without_homebrew_explains(self):
        p = self.plan("macos", which=have())
        self.assertFalse(p.runnable)
        self.assertIn("brew.sh", p.notes[0])

    def test_windows_prefers_winget_then_chocolatey(self):
        p = self.plan("windows")
        self.assertEqual([c[4] for c in p.commands],
                         ["TheDocumentFoundation.LibreOffice", "UB-Mannheim.TesseractOCR", "oschwartz10612.Poppler"])
        self.assertTrue(all(c[:3] == ["winget", "install", "-e"] and "--accept-package-agreements" in c
                            for c in p.commands))
        c = self.plan("windows", which=have("choco"))
        self.assertEqual(c.commands[0], ["choco", "install", "-y", "libreoffice-fresh"])
        self.assertFalse(self.plan("windows", which=have()).runnable)

    def test_windows_language_packs_are_a_manual_note(self):
        p = self.plan("windows", ["tesseract"], languages=True)
        self.assertEqual(len(p.commands), 1)
        self.assertIn("traineddata", p.notes[0])

    def test_debian_is_one_apt_command_after_a_refresh(self):
        p = self.plan("debian")
        self.assertEqual(p.commands[0], ["sudo", "apt-get", "update"])
        self.assertEqual(p.commands[1][:4], ["sudo", "apt-get", "install", "-y"])
        for pkg in ("libreoffice-writer", "libreoffice-calc", "libreoffice-impress", "tesseract-ocr", "poppler-utils"):
            self.assertIn(pkg, p.commands[1])
        self.assertNotIn("tesseract-ocr-urd", p.commands[1])

    def test_language_packs_for_urdu_and_arabic(self):
        self.assertIn("tesseract-ocr-urd", self.plan("debian", languages=True).commands[1])
        self.assertIn("tesseract-langpack-urd", self.plan("fedora", languages=True).commands[0])
        self.assertIn("tesseract-data-ara", self.plan("arch", languages=True).commands[0])

    def test_fedora_arch_suse_commands(self):
        self.assertEqual(self.plan("fedora").commands[0][:4], ["sudo", "dnf", "install", "-y"])
        self.assertEqual(self.plan("arch").commands[0][:5], ["sudo", "pacman", "-S", "--needed", "--noconfirm"])
        self.assertIn("libreoffice-fresh", self.plan("arch").commands[0])
        s = self.plan("suse").commands[0]
        self.assertEqual(s[:4], ["sudo", "zypper", "--non-interactive", "install"])
        self.assertIn("poppler-tools", s)

    def test_only_the_requested_tools_are_installed(self):
        c = self.plan("debian", ["libreoffice"]).commands[1]
        self.assertIn("libreoffice-writer", c)
        self.assertNotIn("tesseract-ocr", c)

    def test_root_does_not_use_sudo_and_no_sudo_explains(self):
        self.assertEqual(self.plan("fedora", is_root=True).commands[0][0], "dnf")
        p = self.plan("fedora", which=have())
        self.assertFalse(p.runnable)
        self.assertIn("root", p.notes[0])

    def test_unknown_linux_and_no_tools(self):
        self.assertFalse(self.plan("linux").runnable)
        self.assertEqual(self.plan("debian", []).commands, [])


class CommandTests(unittest.TestCase):
    def run_cmd(self, a, found=None, platform="debian", tty=True, answer="y", run=None):
        out = []
        found = found or {"libreoffice": None, "tesseract": None, "poppler": None}
        run = run or mock.Mock(return_value=types.SimpleNamespace(returncode=0))
        stdin = mock.Mock(isatty=lambda: tty)
        stdout = mock.Mock(isatty=lambda: tty)
        with mock.patch.object(deps, "status", return_value=found), \
                mock.patch.object(deps, "ocr_languages", return_value=[]), \
                mock.patch("builtins.input", return_value=answer):
            code = deps.cmd_deps(a, env={}, stdin=stdin, stdout=stdout, out=out.append, run=run,
                                 which=have("sudo"), platform=platform, is_root=False)
        return code, "\n".join(out), run

    def test_listing_shows_status_and_commands_but_runs_nothing(self):
        code, text, run = self.run_cmd(args())
        self.assertEqual(code, 0)
        self.assertIn("miss LibreOffice", text)
        self.assertIn("sudo apt-get install -y libreoffice-writer", text)
        self.assertIn("whatsclaw deps --install", text)
        run.assert_not_called()

    def test_nothing_to_do_when_everything_is_installed(self):
        found = {t: f"/x/{t}" for t in deps.TOOLS}
        code, text, run = self.run_cmd(args(), found)
        self.assertEqual(code, 0)
        self.assertIn("Nothing to install", text)
        run.assert_not_called()

    def test_install_runs_each_command_after_a_yes(self):
        code, _, run = self.run_cmd(args(install=True), answer="y")
        self.assertEqual([c.args[0][:3] for c in run.call_args_list],
                         [["sudo", "apt-get", "update"], ["sudo", "apt-get", "install"]])

    def test_install_declined_runs_nothing(self):
        code, text, run = self.run_cmd(args(install=True), answer="n")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was installed", text)
        run.assert_not_called()

    def test_yes_flag_skips_the_question(self):
        with mock.patch("builtins.input", side_effect=AssertionError("asked")):
            code, _, run = self.run_cmd(args(install=True, yes=True))
        self.assertEqual(run.call_count, 2)

    def test_an_agent_can_never_install(self):
        out = []
        with mock.patch.object(deps, "status", return_value={t: None for t in deps.TOOLS}), \
                mock.patch.object(deps, "ocr_languages", return_value=[]):
            code = deps.cmd_deps(args(install=True, yes=True), env={"WHATSCLAW_AGENT": "1"},
                                 stdin=mock.Mock(isatty=lambda: True), stdout=mock.Mock(isatty=lambda: True),
                                 out=out.append, run=mock.Mock(), which=have("sudo"), platform="debian",
                                 is_root=False)
        self.assertEqual(code, 1)
        self.assertIn("can't be run by an agent", "\n".join(out))

    def test_install_needs_a_real_terminal(self):
        code, text, run = self.run_cmd(args(install=True, yes=True), tty=False)
        self.assertEqual(code, 1)
        self.assertIn("terminal", text)
        run.assert_not_called()

    def test_a_failing_command_stops_the_rest(self):
        run = mock.Mock(return_value=types.SimpleNamespace(returncode=100))
        code, text, _ = self.run_cmd(args(install=True, yes=True), run=run)
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 1)
        self.assertIn("failed", text)

    def test_unknown_tool_name(self):
        code, text, _ = self.run_cmd(args(tools=["word"]))
        self.assertEqual(code, 2)
        self.assertIn("libreoffice", text)

    def test_only_named_tools(self):
        _, text, _ = self.run_cmd(args(tools=["libreoffice"]))
        self.assertIn("libreoffice-writer", text)
        self.assertNotIn("tesseract-ocr", text)

    def test_languages_for_tesseract_that_is_already_installed(self):
        found = {"libreoffice": "/x", "tesseract": "/x", "poppler": "/x"}
        _, text, _ = self.run_cmd(args(tools=["tesseract"], languages=True), found)
        self.assertIn("tesseract-ocr-urd", text)

    def test_unrecognised_linux_gives_a_note_and_fails(self):
        code, text, _ = self.run_cmd(args(install=True, yes=True), platform="linux")
        self.assertEqual(code, 1)
        self.assertIn("package manager", text)


if __name__ == "__main__":
    unittest.main()
