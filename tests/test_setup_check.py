import os
import unittest

from whatsclaw import deps
from whatsclaw import setup as S


def fake_status(**found):
    return lambda: {t: found.get(t) for t in deps.TOOLS}


def gather(which=None, platform="macos", py=(3, 12, 1), status=None, voice=True, version=None, home=None, env=None,
           root="/Users/me/WhatsClaw"):
    paths = which or {}
    return S.gather(home=home, env=env if env is not None else {}, which=lambda b: paths.get(b),
                    version=version or (lambda cmd: "1.2.3 (Test)"), status=status or fake_status(),
                    platform=platform, py=py, root=root, find_spec=lambda name: object() if voice else None)


def by_key(items):
    return {i.key: i for i in items}


class GatherTests(unittest.TestCase):
    def test_everything_present(self):
        items = by_key(gather({"claude": "/bin/claude", "codex": "/bin/codex", "brew": "/bin/brew"},
                              status=fake_status(libreoffice="/lo", tesseract="/t", poppler="/p")))
        for key in ("python", "claude", "codex", "libreoffice", "tesseract", "poppler", "voice", "packages"):
            self.assertEqual(items[key].state, "ok", key)
        self.assertEqual(items["agent"].state, "miss")
        self.assertEqual(S.missing_required(list(items.values())), [])

    def test_python_that_is_too_old_is_required_and_has_a_fix_for_each_system(self):
        for platform, word in (("macos", "brew"), ("windows", "winget"), ("linux", "package manager")):
            items = by_key(gather({"claude": "/bin/claude"}, platform=platform, py=(3, 8, 10)))
            self.assertEqual(items["python"].state, "miss")
            self.assertIn(word, items["python"].fix)
            self.assertIn("python", [i.key for i in S.missing_required(list(items.values()))])

    def test_one_ai_program_is_enough(self):
        for only in ("claude", "codex"):
            items = list(gather({only: "/bin/" + only}).__iter__())
            self.assertEqual(S.missing_required(items), [], only)

    def test_no_ai_program_is_a_required_gap_and_names_both_fixes(self):
        items = gather({})
        bad = S.missing_required(items)
        self.assertEqual([i.key for i in bad], ["ai"])
        self.assertIn("claude.ai/install", bad[0].fix)
        self.assertIn("codex", bad[0].fix)

    def test_windows_fixes_use_powershell_and_winget(self):
        items = by_key(gather({}, platform="windows"))
        self.assertIn("install.ps1", items["claude"].fix)
        self.assertIn("@openai/codex", items["codex"].fix)
        self.assertEqual(items["packages"].state, "miss")
        self.assertIn("App Installer", items["packages"].fix)

    def test_windows_package_manager_may_be_winget_or_chocolatey(self):
        for name in ("winget", "choco"):
            self.assertEqual(by_key(gather({name: "C:/x"}, platform="windows"))["packages"].state, "ok", name)

    def test_linux_has_no_package_manager_item(self):
        self.assertNotIn("packages", by_key(gather({}, platform="ubuntu")))

    def test_missing_extras_point_at_deps_and_never_count_as_required(self):
        items = gather({"claude": "/bin/claude"}, voice=False)
        m = by_key(items)
        for key in ("libreoffice", "tesseract", "poppler"):
            self.assertEqual(m[key].fix, "whatsclaw deps --install")
        self.assertIn("faster-whisper", m["voice"].label)
        self.assertEqual(S.missing_required(items), [])

    def test_the_claude_line_shows_the_version_and_the_tested_one(self):
        item = by_key(gather({"claude": "/bin/claude"}, version=lambda cmd: "2.1.358 (Claude Code)"))["claude"]
        self.assertIn("2.1.358", item.detail)
        self.assertIn("tested with", item.detail)

    def test_a_program_that_wont_report_its_version_still_counts_as_installed(self):
        item = by_key(gather({"claude": "/bin/claude"}, version=lambda cmd: None))["claude"]
        self.assertEqual(item.state, "ok")
        self.assertIn("version unknown", item.detail)


class FolderTests(unittest.TestCase):
    def test_synced_or_protected_folders_are_named(self):
        for path, name in (("/Users/me/Downloads/WhatsClaw", "downloads"),
                           ("C:\\Users\\me\\Desktop\\WhatsClaw\\WhatsClaw", "desktop"),
                           ("C:\\Users\\me\\OneDrive - Work\\code", "onedrive - work"),
                           ("/Users/me/Library/Mobile Documents/x", "mobile documents")):
            self.assertEqual(S.risky_folder(path), name, path)

    def test_a_plain_folder_is_fine(self):
        for path in ("/Users/me/WhatsClaw", "C:\\Users\\me\\WhatsClaw", "/home/me/src/whatsclaw"):
            self.assertIsNone(S.risky_folder(path), path)

    def test_the_check_warns_about_a_risky_folder_and_suggests_the_home_folder(self):
        item = by_key(gather({"claude": "/bin/claude"}, root="/Users/me/Downloads/WhatsClaw"))["folder"]
        self.assertEqual(item.state, "warn")
        self.assertIn("home folder", item.fix)

    def test_no_folder_item_when_the_folder_is_fine(self):
        self.assertNotIn("folder", by_key(gather({"claude": "/bin/claude"})))


class AgentTests(unittest.TestCase):
    def test_the_old_single_agent_variable_counts(self):
        self.assertEqual(by_key(gather({}, env={"WHATSAPP_AGENT_TOKEN": "x"}))["agent"].state, "ok")

    def test_agents_in_config_toml_are_counted(self):
        import shutil
        import tempfile
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "a"\ntoken_env = "K1"\n\n[[agent]]\nname = "b"\ntoken_env = "K2"\n')
        item = by_key(gather({}, home=home))["agent"]
        self.assertEqual((item.state, item.detail), ("ok", "2 configured"))


class ReportTests(unittest.TestCase):
    def run_setup(self, which, **kw):
        out = []
        code = S.cmd_setup(type("A", (), {"check": True})(), None, out=out.append, env={}, which=lambda b: which.get(b),
                           version=lambda cmd: "1.0", status=kw.get("status", fake_status()), platform="macos",
                           py=(3, 12, 0), root="/Users/me/WhatsClaw", find_spec=lambda n: object())
        return code, out

    def test_exit_code_is_0_when_the_essentials_are_there_and_1_when_not(self):
        self.assertEqual(self.run_setup({"claude": "/bin/claude"})[0], 0)
        self.assertEqual(self.run_setup({})[0], 1)

    def test_the_report_lists_fixes_and_a_summary(self):
        _, out = self.run_setup({})
        text = "\n".join(out)
        self.assertIn("WhatsClaw setup check (macos)", text)
        self.assertIn("miss Claude Code", text)
        self.assertIn("fix: curl -fsSL https://claude.ai/install.sh | bash", text)
        self.assertIn("Needed before WhatsClaw can work: An AI program.", text)
        self.assertIn("Optional and missing: LibreOffice", text)

    def test_nothing_is_called_a_problem_when_all_is_well(self):
        _, out = self.run_setup({"claude": "/bin/claude", "brew": "/bin/brew"},
                                status=fake_status(libreoffice="/a", tesseract="/b", poppler="/c"))
        text = "\n".join(out)
        self.assertIn("Everything WhatsClaw needs to run is here.", text)
        self.assertNotIn("Optional and missing", text)

    def test_the_agent_is_never_listed_as_an_optional_extra(self):
        _, out = self.run_setup({"claude": "/bin/claude"})
        self.assertNotIn("WhatsApp agent", [x for x in out if x.startswith("Optional")][0])


class CommandLineTests(unittest.TestCase):
    def test_the_check_flag_is_read(self):
        from whatsclaw.cli import build_parser
        self.assertTrue(build_parser().parse_args(["setup", "--check"]).check)
        self.assertFalse(build_parser().parse_args(["setup"]).check)

    def test_it_runs_for_real_without_changing_anything(self):
        import io
        import contextlib
        from whatsclaw.cli import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                main(["setup", "--check"])
                code = 0
            except SystemExit as e:  # main() exits with 1 when something required is missing
                code = e.code
        self.assertIn(code, (0, 1))
        self.assertIn("WhatsClaw setup check", buf.getvalue())


if __name__ == "__main__":
    unittest.main()


class QuietStartTests(unittest.TestCase):
    def test_the_libressl_warning_of_apples_python_is_hidden(self):
        import warnings
        import whatsclaw  # noqa: F401  (importing the package installs the filter)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("default")
            warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL 1\.1\.1\+")
            warnings.warn("urllib3 v2 only supports OpenSSL 1.1.1+, currently the 'ssl' module is compiled with 'LibreSSL 2.8.3'.")
        self.assertEqual(caught, [])
        patterns = [str(f[1].pattern) for f in warnings.filters if f[1] is not None]
        self.assertTrue(any("urllib3 v2 only supports OpenSSL" in p for p in patterns))

    def test_other_warnings_are_not_hidden(self):
        import warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            warnings.warn("something else is wrong")
        self.assertEqual(len(caught), 1)
