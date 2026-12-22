import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

from whatsclaw import ocr
from whatsclaw.docs import MAX_CHARS, extract_full
from whatsclaw.media import Attachment, compose_prompt, session_path


def blank_pdf(path, password=None):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    if password:
        w.encrypt(password, algorithm="RC4-128")
    with open(path, "wb") as f:
        w.write(f)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.inbox = os.path.join(self.root, "inbox")
        os.makedirs(self.inbox)

    def att(self, name, data, kind="document", mime="application/octet-stream"):
        p = os.path.join(self.inbox, name)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return Attachment(p, name, mime, kind)


class LongDocumentTests(Base):
    def test_a_long_document_is_cut_but_saved_in_full(self):
        a = self.att("big.txt", "line\n" * 30000)  # 150,000 characters
        out = compose_prompt("summarise", [a])
        self.assertIn("only the first %d of 150000 characters" % MAX_CHARS, out)
        self.assertIn("inbox/big.txt.txt", out)
        with open(a.path + ".txt", encoding="utf-8") as f:
            self.assertEqual(len(f.read()), 150000)
        self.assertLess(len(out), MAX_CHARS + 2000)

    def test_a_short_document_has_no_sidecar(self):
        a = self.att("s.txt", "short")
        compose_prompt("x", [a])
        self.assertFalse(os.path.exists(a.path + ".txt"))

    def test_session_path_is_relative_to_the_session_folder(self):
        self.assertEqual(session_path(self.att("a.pdf", b"x")), "inbox/a.pdf")


class UnreadableFileTests(Base):
    def test_an_unreadable_file_is_described_not_dropped(self):
        a = self.att("blob.xyz", b"\0\1\2" * 100)
        out = compose_prompt("what is this?", [a])
        self.assertIn('Document "blob.xyz"', out)
        self.assertIn("could not be read as text", out)
        self.assertIn("inbox/blob.xyz", out)
        self.assertIn("tell the user plainly", out)

    def test_password_protected_pdf(self):
        p = os.path.join(self.inbox, "locked.pdf")
        blank_pdf(p, "secret")
        text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("password protected", note)

    def test_a_pdf_with_an_empty_password_still_opens(self):
        p = os.path.join(self.inbox, "open.pdf")
        blank_pdf(p, "")
        text, note = extract_full(p)
        self.assertNotIn("password", note)

    def test_scanned_pdf_without_ocr_says_so(self):
        p = os.path.join(self.inbox, "scan.pdf")
        blank_pdf(p)
        with mock.patch("whatsclaw.ocr.available", return_value=False):
            text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("scanned", note)
        out = compose_prompt("read it", [self.att("scan2.pdf", open(p, "rb").read())])
        self.assertIn("inbox/scan2.pdf", out)


@unittest.skipIf(sys.platform == "win32", "uses shell-script stand-ins for the OCR programs")
class OcrTests(Base):
    def fake_tools(self, tesseract_out="HELLO FROM A SCAN"):
        bin_dir = os.path.join(self.root, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "pdftoppm"), "w") as f:
            f.write('#!/bin/sh\nfor last; do :; done\n# args end with: <pdf> <prefix>\n'
                    'prefix="$last"\ntouch "${prefix}-1.png" "${prefix}-2.png"\n')
        with open(os.path.join(bin_dir, "tesseract"), "w") as f:
            f.write(f'#!/bin/sh\necho "{tesseract_out} $(basename $1)"\n' if tesseract_out else "#!/bin/sh\nexit 0\n")
        for n in ("pdftoppm", "tesseract"):
            os.chmod(os.path.join(bin_dir, n), 0o755)
        return mock.patch.dict(os.environ, {"PATH": bin_dir + os.pathsep + os.environ["PATH"]})

    def test_ocr_text_is_used_and_labelled(self):
        p = os.path.join(self.inbox, "scan.pdf")
        blank_pdf(p)
        with self.fake_tools():
            self.assertTrue(ocr.available())
            text, note = extract_full(p)
        self.assertIn("## Page 1", text)
        self.assertIn("HELLO FROM A SCAN p-1.png", text)
        self.assertIn("## Page 2", text)
        self.assertIn("OCR", note)

    def test_ocr_that_finds_nothing_falls_back_to_the_message(self):
        p = os.path.join(self.inbox, "scan.pdf")
        blank_pdf(p)
        with self.fake_tools(tesseract_out=""):
            text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("scanned", note)

    def test_without_the_programs_ocr_is_off(self):
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertFalse(ocr.available())
            self.assertEqual(ocr.ocr_pdf("/nonexistent.pdf"), "")


if __name__ == "__main__":
    unittest.main()
