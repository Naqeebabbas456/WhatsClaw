import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

from whatsclaw import filetypes as ft
from whatsclaw import office
from whatsclaw.docs import extract_full

FAKE = """#!{python}
import os, shutil, sys
a = sys.argv[1:]
target = a[a.index("--convert-to") + 1]
outdir = a[a.index("--outdir") + 1]
src = a[-1]
if os.environ.get("FAKE_SOFFICE_FAIL"):
    sys.exit(1)
stem = os.path.splitext(os.path.basename(src))[0]
shutil.copy(os.environ["FAKE_SOFFICE_OUT_" + target.upper()], os.path.join(outdir, stem + "." + target))
"""


@unittest.skipIf(sys.platform == "win32", "uses a Python script as a stand-in for soffice")
class OfficeTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        bindir = os.path.join(self.root, "bin")
        os.makedirs(bindir)
        exe = os.path.join(bindir, "soffice")
        with open(exe, "w") as f:
            f.write(FAKE.format(python=sys.executable))
        os.chmod(exe, 0o755)
        self.env = {"PATH": bindir + os.pathsep + os.environ["PATH"]}

    def legacy(self, name):
        p = os.path.join(self.root, name)
        with open(p, "wb") as f:
            f.write(ft.OLE_MAGIC + b"\0" * 600)
        return p

    def test_available_and_found(self):
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(office.available())
        with mock.patch.dict(os.environ, {"PATH": ""}), mock.patch("os.path.isfile", return_value=False):
            self.assertFalse(office.available())

    def test_old_doc_is_converted_then_read(self):
        import docx
        good = os.path.join(self.root, "converted.docx")
        d = docx.Document()
        d.add_paragraph("From the old file")
        d.save(good)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_SOFFICE_OUT_DOCX": good}):
            text, note = extract_full(self.legacy("old.doc"), "old.doc")
        self.assertIn("From the old file", text)
        self.assertIn("converted from an old Office format", note)

    def test_old_xls_is_converted_to_xlsx(self):
        import openpyxl
        good = os.path.join(self.root, "c.xlsx")
        wb = openpyxl.Workbook()
        wb.active["A1"] = "cell"
        wb.save(good)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_SOFFICE_OUT_XLSX": good}):
            text, _ = extract_full(self.legacy("old.xls"), "old.xls")
        self.assertIn("cell", text)

    def test_a_failed_conversion_is_a_clean_message(self):
        with mock.patch.dict(os.environ, {**self.env, "FAKE_SOFFICE_FAIL": "1"}):
            text, note = extract_full(self.legacy("old.ppt"), "old.ppt")
        self.assertEqual(text, "")
        self.assertIn("could not be converted", note)

    def test_without_libreoffice_the_message_names_it(self):
        with mock.patch.dict(os.environ, {"PATH": ""}), mock.patch("os.path.isfile", return_value=False):
            text, note = extract_full(self.legacy("old.doc"), "old.doc")
        self.assertEqual(text, "")
        self.assertIn("LibreOffice", note)

    def test_convert_raises_when_missing(self):
        with mock.patch.dict(os.environ, {"PATH": ""}), mock.patch("os.path.isfile", return_value=False):
            with self.assertRaises(office.ConvertError):
                office.convert("/x.docx", "pdf", self.root)


if __name__ == "__main__":
    unittest.main()
