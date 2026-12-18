import os
import shutil
import tempfile
import unittest
from unittest import mock

from whatsclaw import pdfout
from whatsclaw.outbound import materialize


class PdfSendTests(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.out, True)

    def test_a_pdf_reply_is_a_real_pdf_with_the_right_mime(self):
        with mock.patch("whatsclaw.office.find_soffice", return_value=None):
            text, files = materialize('Done.\n<file name="CV updated.pdf"># Sam\n- skill</file>', self.out, [])
        self.assertEqual([(f.name, f.mime) for f in files], [("CV updated.pdf", "application/pdf")])
        self.assertEqual(text.strip(), "Done.")
        with open(files[0].path, "rb") as f:
            self.assertTrue(f.read().startswith(b"%PDF"))

    def test_note_when_shaping_is_missing_and_text_is_right_to_left(self):
        with mock.patch.object(pdfout, "shaping_available", return_value=False):
            text, files = materialize('<file name="u.pdf">یہ ٹیسٹ ہے</file>', self.out, [])
        self.assertEqual([f.name for f in files], ["u.pdf"])
        self.assertIn("uharfbuzz", text)

    def test_no_note_for_latin_text_when_shaping_is_missing(self):
        with mock.patch.object(pdfout, "shaping_available", return_value=False):
            text, _ = materialize('<file name="a.pdf">plain english</file>', self.out, [])
        self.assertNotIn("uharfbuzz", text)

    def test_a_failed_write_leaves_no_half_written_file(self):
        def boom(md, dst):
            open(dst, "wb").write(b"%PDF-broken")
            raise RuntimeError("boom")

        with mock.patch.object(pdfout, "markdown_to_pdf", side_effect=boom), \
                mock.patch("whatsclaw.office.find_soffice", return_value=None):
            _, files = materialize('<file name="a.pdf">x</file>', self.out, [])
        self.assertEqual([f.name for f in files], ["a.docx"])
        self.assertEqual(os.listdir(self.out), ["a.docx"])


if __name__ == "__main__":
    unittest.main()
