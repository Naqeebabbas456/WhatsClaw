import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from tests.test_bot import FakeClient, FakeRouter
from whatsclaw import cli, retention
from whatsclaw.bot import Bot
from whatsclaw.commands import FILES_READ, FILES_WRITE, files_help
from whatsclaw.config import ConfigError, parse_config
from whatsclaw.manage import _files_status
from whatsclaw.state import State

DAY = 86400


class PurgeTests(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.ws, True)

    def make(self, rel, age_days):
        p = os.path.join(self.ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("x")
        t = time.time() - age_days * DAY
        os.utime(p, (t, t))
        return p

    def test_old_files_go_new_files_stay(self):
        old_in, new_in = self.make("work/inbox/old.pdf", 40), self.make("work/inbox/new.pdf", 2)
        old_out = self.make("work/outbox/old.docx", 31)
        old_side = self.make("work/inbox/old.pdf.txt", 45)
        self.assertEqual(retention.purge(self.ws, 30), 3)
        self.assertFalse(os.path.exists(old_in) or os.path.exists(old_out) or os.path.exists(old_side))
        self.assertTrue(os.path.exists(new_in))

    def test_staging_is_cleaned_too(self):
        stale = self.make("_incoming/left-over.png", 60)
        self.assertEqual(retention.purge(self.ws, 30), 1)
        self.assertFalse(os.path.exists(stale))

    def test_only_inbox_and_outbox_are_touched(self):
        history = self.make("work/history.json", 400)
        other = self.make("work/notes/mine.txt", 400)
        self.make("work/inbox/a.txt", 400)
        retention.purge(self.ws, 30)
        self.assertTrue(os.path.exists(history) and os.path.exists(other))

    def test_zero_keeps_everything(self):
        p = self.make("work/inbox/a.txt", 4000)
        self.assertEqual(retention.purge(self.ws, 0), 0)
        self.assertTrue(os.path.exists(p))

    def test_a_missing_folder_is_fine(self):
        self.assertEqual(retention.purge(os.path.join(self.ws, "nope"), 30), 0)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinks_are_never_followed_or_deleted(self):
        target = os.path.join(self.ws, "precious.txt")
        with open(target, "w") as f:
            f.write("keep")
        t = time.time() - 400 * DAY
        os.utime(target, (t, t))
        os.makedirs(os.path.join(self.ws, "work", "inbox"))
        link = os.path.join(self.ws, "work", "inbox", "link.txt")
        os.symlink(target, link)
        retention.purge(self.ws, 30)
        self.assertTrue(os.path.exists(target))
        self.assertTrue(os.path.islink(link))


class ConfigTests(unittest.TestCase):
    def agent(self, **kw):
        return parse_config({"agent": [{"name": "a", "token_env": "T", **kw}]}).agents[0]

    def test_default_is_30_days_and_agents_can_override(self):
        self.assertEqual(self.agent().keep_files_days, 30)
        self.assertEqual(self.agent(keep_files_days=7).keep_files_days, 7)
        self.assertEqual(self.agent(keep_files_days=0).keep_files_days, 0)

    def test_defaults_table_is_inherited(self):
        cfg = parse_config({"defaults": {"keep_files_days": 3}, "agent": [{"name": "a", "token_env": "T"}]})
        self.assertEqual(cfg.agents[0].keep_files_days, 3)

    def test_bad_values_are_rejected(self):
        for bad in (-1, 99999, "30", True, 1.5):
            with self.assertRaises(ConfigError, msg=repr(bad)):
                self.agent(keep_files_days=bad)

    def test_it_is_not_passed_to_the_backend_as_an_option(self):
        self.assertNotIn("keep_files_days", self.agent(keep_files_days=5).options)


class HousekeepingTests(unittest.TestCase):
    def setUp(self):
        self.logs = []

    def bot(self, hk, every=100):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return Bot(FakeClient(), FakeRouter(), State(os.path.join(d, "s.json")), d, now=lambda: 1010,
                   housekeeping=hk, housekeeping_every=every, log=lambda m: self.logs.append(m))

    def test_runs_first_time_then_waits(self):
        calls = []
        b = self.bot(lambda: calls.append(1) or 2)
        b.tidy()
        b.tidy()
        self.assertEqual(len(calls), 1)
        self.assertIn("removed 2 old file(s)", self.logs[0])

    def test_runs_again_after_the_interval(self):
        calls = []
        b = self.bot(lambda: calls.append(1) or 0, every=50)
        with mock.patch("whatsclaw.bot.time.monotonic", side_effect=[1000, 1060]):
            b.tidy()
            b.tidy()
        self.assertEqual(len(calls), 2)

    def test_a_failing_cleanup_never_breaks_the_loop(self):
        b = self.bot(mock.Mock(side_effect=OSError("disk")))
        b.tidy()
        self.assertIn("clean-up failed", self.logs[0])

    def test_no_housekeeping_is_fine(self):
        self.bot(None).tidy()


class FilesHelpTests(unittest.TestCase):
    def test_files_help_lists_what_is_supported(self):
        text = files_help()
        for needle in ("PDF", "Excel (XLSX)", "PowerPoint (PPTX)", "ZIP", "LibreOffice", "16 MB", "30 days"):
            self.assertIn(needle, text)
        self.assertEqual(len([l for l in text.splitlines() if l.startswith("  ")]),
                         len(FILES_READ) + len(FILES_WRITE))

    def test_whatsclaw_help_files_works_and_main_help_mentions_it(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["help", "files"])
        self.assertIn(rc, (0, None))
        self.assertIn("Files you can send me", buf.getvalue())
        self.assertIn("files", cli.TOPICS)
        self.assertIn("help files", cli.epilog("/nowhere"))

    def test_whatsapp_help_mentions_documents(self):
        from whatsclaw.commands import whatsapp_help
        self.assertIn("PDF, Word, Excel", whatsapp_help())


class DoctorFilesTests(unittest.TestCase):
    def run_status(self, soffice, ocr_ok):
        lines = []

        def show(level, message, indent="  "):
            lines.append((level, message))

        with mock.patch("whatsclaw.office.find_soffice", return_value=soffice), \
                mock.patch("whatsclaw.ocr.available", return_value=ocr_ok):
            _files_status(show, lambda *_: None)
        return lines

    def test_everything_present(self):
        lines = self.run_status("/usr/bin/soffice", True)
        self.assertTrue(all(level == "ok" for level, _ in lines), lines)
        self.assertIn("LibreOffice found", " ".join(m for _, m in lines))

    def test_missing_extras_are_warnings_not_failures(self):
        lines = self.run_status(None, False)
        levels = {m.split(":")[0]: l for l, m in lines}
        self.assertEqual(levels["LibreOffice not found"], "warn")
        self.assertEqual([l for l, _ in lines if l == "fail"], [])


if __name__ == "__main__":
    unittest.main()
