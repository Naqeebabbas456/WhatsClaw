import io
import os
import shutil
import tempfile
import unittest
import zipfile

from whatsclaw import filetypes as ft


def make_zip(path, members, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression) as z:
        for name, data in members.items():
            z.writestr(name, data)


class SniffTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def p(self, name, data=b""):
        path = os.path.join(self.d, name)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode) as f:
            f.write(data)
        return path

    def zipped(self, name, members):
        path = os.path.join(self.d, name)
        make_zip(path, members)
        return path

    def test_office_zips_are_told_apart_by_content(self):
        self.assertEqual(ft.sniff(self.zipped("a", {"word/document.xml": "<x/>"})).kind, "docx")
        self.assertEqual(ft.sniff(self.zipped("b", {"xl/workbook.xml": "<x/>"})).kind, "xlsx")
        self.assertEqual(ft.sniff(self.zipped("c", {"ppt/presentation.xml": "<x/>"})).kind, "pptx")
        self.assertEqual(ft.sniff(self.zipped("d", {"notes.txt": "hi"})).kind, "zip")

    def test_a_wrong_extension_does_not_fool_it(self):
        path = self.zipped("report.pdf", {"xl/workbook.xml": "<x/>"})
        self.assertEqual(ft.sniff(path, "report.pdf").kind, "xlsx")
        self.assertEqual(ft.sniff(path, "report.pdf").ext, ".xlsx")

    def test_a_file_with_no_extension_is_still_recognised(self):
        path = self.zipped("noext", {"word/document.xml": "<x/>"})
        self.assertEqual(ft.sniff(path, "noext").kind, "docx")

    def test_odf_and_epub(self):
        for mime, kind in ft.ODF_MIMES.items():
            self.assertEqual(ft.sniff(self.zipped(kind, {"mimetype": mime})).kind, kind)
        self.assertEqual(ft.sniff(self.zipped("e", {"mimetype": "application/epub+zip"})).kind, "epub")

    def test_pdf_rtf_and_text(self):
        self.assertEqual(ft.sniff(self.p("x", b"%PDF-1.4 ...")).kind, "pdf")
        self.assertEqual(ft.sniff(self.p("y", b"{\\rtf1\\ansi hi}")).kind, "rtf")
        self.assertEqual(ft.sniff(self.p("n.md", "# hi")).kind, "text")
        self.assertEqual(ft.sniff(self.p("page.html", "<html><body>x</body></html>")).kind, "html")
        self.assertEqual(ft.sniff(self.p("page", "<!DOCTYPE html><p>x")).kind, "html")
        self.assertEqual(ft.sniff(self.p("m.eml", "From: a@b.c\nSubject: hi\n\nbody")).kind, "eml")

    def test_text_cut_in_the_middle_of_a_character_is_still_text(self):
        data = ("é" * 3000).encode("utf-8")  # 6000 bytes; the 4096-byte window may split a character
        self.assertEqual(ft.sniff(self.p("u.txt", data)).kind, "text")

    def test_legacy_office_and_its_target(self):
        path = self.p("old.xls", ft.OLE_MAGIC + b"\x00" * 600)
        det = ft.sniff(path, "old.xls")
        self.assertEqual((det.kind, det.legacy_target, det.encrypted), ("legacy", "xlsx", False))
        self.assertEqual(ft.sniff(path, "old.doc").legacy_target, "docx")

    def test_encrypted_office_is_flagged(self):
        path = self.p("locked.xlsx", ft.OLE_MAGIC + b"\x00" * 100 + ft.ENCRYPTED_MARK + b"\x00" * 50)
        self.assertTrue(ft.sniff(path, "locked.xlsx").encrypted)

    def test_macro_files_are_flagged_and_keep_their_extension(self):
        path = self.zipped("m.xlsm", {"xl/workbook.xml": "<x/>"})
        det = ft.sniff(path, "m.xlsm")
        self.assertTrue(det.macro)
        self.assertEqual((det.kind, det.ext), ("xlsx", ".xlsm"))

    def test_unknown_binary_and_corrupt_zip(self):
        self.assertEqual(ft.sniff(self.p("blob.bin", b"\x00\x01\x02\xff" * 50)).kind, "unknown")
        self.assertEqual(ft.sniff(self.p("bad.zip", b"PK\x03\x04garbage")).kind, "unknown")

    def test_an_image_is_an_image(self):
        self.assertEqual(ft.sniff(self.p("i", b"\x89PNG\r\n\x1a\n" + b"\0" * 20)).kind, "image")


class ArchiveSafetyTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_zip_bomb_is_refused(self):
        path = os.path.join(self.d, "bomb.zip")
        make_zip(path, {"zeros.txt": b"\0" * (60 * 1024 * 1024)})
        with self.assertRaises(ft.UnsafeArchive):
            ft.open_zip(path)

    def test_too_many_entries_is_refused(self):
        path = os.path.join(self.d, "many.zip")
        make_zip(path, {f"f{i}.txt": "x" for i in range(ft.MAX_ZIP_ENTRIES + 5)})
        with self.assertRaises(ft.UnsafeArchive):
            ft.open_zip(path)

    def test_an_ordinary_zip_opens(self):
        path = os.path.join(self.d, "ok.zip")
        make_zip(path, {"a.txt": "hello"})
        with ft.open_zip(path) as zf:
            self.assertEqual(ft.read_member(zf, "a.txt"), b"hello")

    def test_xml_entities_are_refused(self):
        path = os.path.join(self.d, "x.zip")
        make_zip(path, {"content.xml": b'<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'})
        with ft.open_zip(path) as zf, self.assertRaises(ft.UnsafeArchive):
            ft.read_member(zf, "content.xml")

    def test_member_size_is_capped(self):
        path = os.path.join(self.d, "big.zip")
        make_zip(path, {"a.txt": b"x" * 5000})
        with ft.open_zip(path) as zf, self.assertRaises(ft.UnsafeArchive):
            ft.read_member(zf, "a.txt", limit=1000)

    def test_unsafe_member_names(self):
        for bad in ("../x", "/etc/passwd", "a/../../b", "C:/x", "..\\x"):
            self.assertFalse(ft.safe_member_name(bad), bad)
        for good in ("a/b.txt", "x.txt", "dir/sub/file.md"):
            self.assertTrue(ft.safe_member_name(good), good)


if __name__ == "__main__":
    unittest.main()
