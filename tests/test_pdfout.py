import os
import shutil
import tempfile
import unittest
from unittest import mock

from pypdf import PdfReader

from whatsclaw import pdfout
from whatsclaw.docs import extract_text


class PdfWriterTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.path = os.path.join(self.d, "out.pdf")

    def make(self, md):
        pdfout.markdown_to_pdf(md, self.path)
        return PdfReader(self.path)

    def test_bundled_fonts_and_license_ship_with_the_package(self):
        for name in list(pdfout.FILES.values()) + ["OFL.txt"]:
            self.assertTrue(os.path.isfile(os.path.join(pdfout.FONT_DIR, name)), name)

    def test_writes_a_valid_pdf_and_the_text_reads_back(self):
        r = self.make("# Jane Doe\n**Role:** Engineer\n- built **fast** things\n1. first step\nPlain paragraph.")
        text = r.pages[0].extract_text()
        for piece in ("Jane Doe", "Engineer", "fast", "first step", "Plain paragraph"):
            self.assertIn(piece, text)
        self.assertNotIn("**", text)

    def test_our_own_reader_can_read_what_we_wrote(self):
        self.make("# Report\n- alpha\n- beta")
        text, _ = extract_text(self.path, "out.pdf", "application/pdf")
        self.assertIn("alpha", text)
        self.assertIn("beta", text)

    def test_accents_symbols_and_emoji_do_not_crash(self):
        r = self.make("café naïve résumé € 100 — “quotes” ✓ 😀 日本語 Ελληνικά Кириллица")
        self.assertEqual(len(r.pages), 1)

    def test_arabic_script_is_written(self):
        r = self.make("# اردو\nیہ ایک ٹیسٹ ہے۔\n- پہلا نکتہ")
        self.assertTrue(r.pages[0].extract_text().strip())

    def test_direction_follows_the_first_letter(self):
        self.assertTrue(pdfout.is_rtl("اردو text"))
        self.assertTrue(pdfout.is_rtl("12 - اردو"))
        self.assertFalse(pdfout.is_rtl("text اردو"))
        self.assertFalse(pdfout.is_rtl("12345"))
        self.assertFalse(pdfout.is_rtl(""))

    def test_long_unbroken_word_wraps_instead_of_failing(self):
        self.assertEqual(len(self.make("https://example.com/" + "a" * 400).pages), 1)

    def test_long_document_gets_several_pages(self):
        r = self.make("\n".join(f"Line number {i} of a long document" for i in range(200)))
        self.assertGreater(len(r.pages), 2)

    def test_empty_text_still_gives_a_valid_one_page_pdf(self):
        self.assertEqual(len(self.make("").pages), 1)

    def test_a_runaway_answer_is_capped(self):
        with mock.patch.object(pdfout, "MAX_BLOCKS", 10):
            r = self.make("\n".join(f"line {i}" for i in range(500)))
        text = "".join(p.extract_text() for p in r.pages)
        self.assertIn("line 9", text)
        self.assertNotIn("line 11", text)

    def test_missing_font_is_reported_as_unavailable(self):
        with mock.patch.object(pdfout, "FONT_DIR", self.d):
            with self.assertRaises(pdfout.PdfUnavailable):
                pdfout.markdown_to_pdf("x", self.path)


if __name__ == "__main__":
    unittest.main()
