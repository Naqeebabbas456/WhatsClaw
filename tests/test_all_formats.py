import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

from whatsclaw import formats, readers
from whatsclaw.docs import extract_full
from whatsclaw.outbound import MIMES, materialize

MD = "# Report\nIntro with **bold** words.\n- first point\n- second point\n1. step one\nCafé € éè {braces} back\\slash"


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.out = os.path.join(self.d, "out")


class NativeFormatTests(Base):
    def test_rtf_round_trips_through_our_reader(self):
        rtf = formats.markdown_to_rtf(MD)
        text = readers.rtf_text(rtf)
        for needle in ("Report", "Intro with bold words.", "first point", "second point", "1.", "step one",
                       "Café € éè {braces} back\\slash"):
            self.assertIn(needle, text)

    def test_rtf_bullets_are_real_bullets(self):
        text = readers.rtf_text(formats.markdown_to_rtf("- one\n- two"))
        self.assertEqual(text, chr(0x2022) + "\tone\n" + chr(0x2022) + "\ttwo")
        formats.markdown_to_rtf("- x").encode("ascii")

    def test_rtf_is_plain_ascii_and_balanced(self):
        rtf = formats.markdown_to_rtf("emoji \U0001F600 and اردو")
        rtf.encode("ascii")  # would raise if a raw non-ASCII character slipped through
        body = rtf.replace("\\{", "").replace("\\}", "")
        self.assertEqual(body.count("{"), body.count("}"))
        self.assertIn("\U0001F600", readers.rtf_text(rtf))
        self.assertIn("اردو", readers.rtf_text(rtf))

    def test_odt_is_a_valid_package_and_round_trips(self):
        p = os.path.join(self.d, "a.odt")
        formats.markdown_to_odt(MD, p)
        with zipfile.ZipFile(p) as z:
            first = z.infolist()[0]
            self.assertEqual((first.filename, first.compress_type), ("mimetype", zipfile.ZIP_STORED))
            self.assertEqual(z.read("mimetype"), b"application/vnd.oasis.opendocument.text")
            self.assertIn("META-INF/manifest.xml", z.namelist())
        text, _ = extract_full(p)
        for needle in ("Report", "Intro with bold words.", "first point", "second point", "1. step one", "Café € éè"):
            self.assertIn(needle, text)

    def test_odt_escapes_markup(self):
        p = os.path.join(self.d, "b.odt")
        formats.markdown_to_odt("a < b & c > d </text:p><x/>", p)
        self.assertIn("a < b & c > d </text:p><x/>", extract_full(p)[0])


class WiredFormatTests(Base):
    def test_rtf_and_odt_need_no_libreoffice(self):
        with mock.patch("whatsclaw.office.find_soffice", return_value=None):
            text, files = materialize('<file name="a.rtf">hi</file><file name="b.odt">hi</file>', self.out, [])
        self.assertEqual([(f.name, f.mime) for f in files], [("a.rtf", MIMES[".rtf"]), ("b.odt", MIMES[".odt"])])
        self.assertNotIn("can't make", text)
        self.assertIn("hi", extract_full(files[0].path)[0])
        self.assertIn("hi", extract_full(files[1].path)[0])

    def test_without_libreoffice_each_convertible_format_falls_back_to_its_base(self):
        reply = "".join(f'<file name="x{e[1:]}{e}">## T\n- a</file>' for e in (".pdf", ".doc", ".xls", ".ods", ".ppt"))
        with mock.patch("whatsclaw.office.find_soffice", return_value=None):
            text, files = materialize(reply, self.out, [])
        # PDF no longer needs LibreOffice: it is written here
        self.assertEqual([f.name for f in files], ["xpdf.pdf", "xdoc.docx", "xxls.xlsx", "xods.xlsx", "xppt.pptx"])
        self.assertNotIn("can't make PDFs", text)
        self.assertIn("can't make .doc files", text)
        self.assertIn("editable .xlsx", text)
        self.assertIn("editable .pptx", text)


@unittest.skipIf(sys.platform == "win32", "uses a Python script as a stand-in for soffice")
class ConvertedFormatTests(Base):
    def fake_soffice(self):
        bindir = os.path.join(self.d, "bin")
        os.makedirs(bindir)
        exe = os.path.join(bindir, "soffice")
        with open(exe, "w") as f:
            f.write(f'''#!{sys.executable}
import os, sys, zipfile
a = sys.argv[1:]
target = a[a.index("--convert-to") + 1]
src = a[-1]
outdir = a[a.index("--outdir") + 1]
with zipfile.ZipFile(src) as z:       # prove the input was the right base format
    base = "word/document.xml" if "word/document.xml" in z.namelist() else "xl/workbook.xml" if "xl/workbook.xml" in z.namelist() else "ppt/presentation.xml"
stem = os.path.splitext(os.path.basename(src))[0]
open(os.path.join(outdir, stem + "." + target), "wb").write(("FAKE-" + target + "-from-" + base).encode())
''')
        os.chmod(exe, 0o755)
        return mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ["PATH"]})

    def test_every_format_is_converted_from_the_right_base(self):
        expect = {".doc": "word/document.xml", ".xls": "xl/workbook.xml",
                  ".ods": "xl/workbook.xml", ".ppt": "ppt/presentation.xml", ".odp": "ppt/presentation.xml"}
        with self.fake_soffice():
            for ext, base in expect.items():
                text, files = materialize(f'<file name="Doc{ext}">## T\n- a</file>', self.out, [])
                self.assertEqual([f.name for f in files], [f"Doc{ext}"], ext)
                self.assertEqual(files[0].mime, MIMES[ext], ext)
                with open(files[0].path, "rb") as f:
                    self.assertEqual(f.read().decode(), f"FAKE-{ext[1:]}-from-{base}", ext)
                self.assertNotIn("can't make", text)


class MimeTests(unittest.TestCase):
    def test_legacy_office_mimes(self):
        self.assertEqual(MIMES[".doc"], "application/msword")
        self.assertEqual(MIMES[".xls"], "application/vnd.ms-excel")
        self.assertEqual(MIMES[".ppt"], "application/vnd.ms-powerpoint")


if __name__ == "__main__":
    unittest.main()
