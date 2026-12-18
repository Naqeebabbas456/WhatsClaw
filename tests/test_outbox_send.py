import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from whatsclaw import outbound
from whatsclaw.bot import Bot
from whatsclaw.outbound import materialize, mime_for
from whatsclaw.router import Reply
from whatsclaw.state import State
from tests.test_bot import FakeClient, FakeRouter, msg, upd


class SendTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.out = os.path.join(self.root, "outbox")
        os.makedirs(self.out)

    def put(self, name, data=b"data"):
        p = os.path.join(self.out, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_a_file_in_the_outbox_is_sent_and_the_tag_removed(self):
        self.put("report.pdf", b"%PDF-1.4")
        text, files = materialize('Here you go.\n<send file="outbox/report.pdf"/>', self.out, [])
        self.assertEqual(text, "Here you go.")
        self.assertEqual([(f.name, f.mime) for f in files], [("report.pdf", "application/pdf")])
        self.assertEqual(files[0].path, os.path.realpath(os.path.join(self.out, "report.pdf")))

    def test_bare_names_subfolders_and_the_long_tag_form(self):
        self.put("a.zip")
        self.put("sub/b.xlsx")
        text, files = materialize('<send file="a.zip"></send><send file="outbox/sub/b.xlsx" />', self.out, [])
        self.assertEqual([f.name for f in files], ["a.zip", "b.xlsx"])
        self.assertEqual(text, "Done.")

    def test_paths_outside_the_outbox_are_refused(self):
        secret = os.path.join(self.root, "secret.txt")
        with open(secret, "w") as f:
            f.write("nope")
        for raw in ("../secret.txt", "outbox/../secret.txt", secret, "/etc/passwd", "..\\secret.txt"):
            text, files = materialize(f'<send file="{raw}"/>', self.out, [])
            self.assertEqual(files, [], raw)
            self.assertIn("could not send", text)

    @unittest.skipIf(sys.platform == "win32", "symlinks need privileges on Windows")
    def test_a_symlink_that_leaves_the_outbox_is_refused(self):
        secret = os.path.join(self.root, "secret.txt")
        with open(secret, "w") as f:
            f.write("nope")
        os.symlink(secret, os.path.join(self.out, "link.txt"))
        text, files = materialize('<send file="outbox/link.txt"/>', self.out, [])
        self.assertEqual(files, [])
        self.assertIn("outside the outbox", text)

    def test_missing_directory_and_oversized_files(self):
        text, files = materialize('<send file="outbox/nothing.pdf"/>', self.out, [])
        self.assertEqual(files, [])
        self.assertIn("not in the outbox", text)
        self.put("big.bin")
        with mock.patch("os.path.getsize", return_value=outbound.MAX_SEND_BYTES + 1):
            text, files = materialize('<send file="big.bin"/>', self.out, [])
        self.assertEqual(files, [])
        self.assertIn("16 MB", text)

    def test_the_same_file_twice_is_sent_once(self):
        self.put("x.pdf")
        _, files = materialize('<send file="x.pdf"/><send file="outbox/x.pdf"/>', self.out, [])
        self.assertEqual(len(files), 1)

    def test_a_directory_is_not_a_file(self):
        os.makedirs(os.path.join(self.out, "folder"))
        _, files = materialize('<send file="folder"/>', self.out, [])
        self.assertEqual(files, [])

    def test_mime_types(self):
        self.assertEqual(mime_for("a.PDF"), "application/pdf")
        self.assertTrue(mime_for("a.xlsx").endswith("spreadsheetml.sheet"))
        self.assertEqual(mime_for("a.csv"), "text/csv")
        self.assertEqual(mime_for("a.zip"), "application/zip")
        self.assertEqual(mime_for("noextension"), "application/octet-stream")

    def test_send_works_together_with_generated_files(self):
        self.put("x.pdf")
        text, files = materialize('<file name="n.txt">hi</file><send file="x.pdf"/>', self.out, [])
        self.assertEqual({f.name for f in files}, {"n.txt", "x.pdf"})


class PacingTests(unittest.TestCase):
    def test_files_are_spaced_out(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        client = FakeClient()
        bot = Bot(client, FakeRouter(), State(os.path.join(d, "s.json")), d, now=lambda: 1010, file_gap=3)
        files = [outbound.OutFile("/x", n, "text/plain") for n in ("a.txt", "b.txt", "c.txt")]
        with mock.patch("whatsclaw.bot.time.sleep") as sleep:
            bot.deliver("user:1", Reply("here", files))
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [3, 3])  # between files, not before the first
        self.assertEqual(len(client.sent), 4)


if __name__ == "__main__":
    unittest.main()
