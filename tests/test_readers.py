import datetime
import os
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

from whatsclaw import filetypes as ft
from whatsclaw import readers as rd
from whatsclaw.docs import extract_full, extract_text

CONTENT_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
              'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
              'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
              'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')


BS = chr(92)  # a backslash, built here so no tool can turn "\\u8364" into a character


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def path(self, name):
        return os.path.join(self.d, name)

    def write_zip(self, name, members):
        p = self.path(name)
        with zipfile.ZipFile(p, "w") as z:
            for k, v in members.items():
                z.writestr(k, v, compress_type=zipfile.ZIP_DEFLATED)
        return p

    def write(self, name, data):
        p = self.path(name)
        with open(p, "wb" if isinstance(data, bytes) else "w") as f:
            f.write(data)
        return p


class XlsxTests(Base):
    def make(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sales"
        ws.append(["Item", "Qty", "Price", "Date"])
        ws.append(["Tea", 3, 2.5, datetime.date(2026, 1, 2)])
        ws.append([])
        ws.append(["Total", "=SUM(B2:B2)"])
        ws2 = wb.create_sheet("Hidden")
        ws2.sheet_state = "hidden"
        ws2["A1"] = "secret?"
        p = self.path("s.xlsx")
        wb.save(p)
        return p

    def test_sheets_rows_columns_and_formulas(self):
        text, note = extract_full(self.make())
        self.assertIn("## Sheet: Sales", text)
        self.assertIn("cols\tA\tB\tC\tD", text)
        self.assertIn("r1\tItem\tQty\tPrice\tDate", text)
        self.assertIn("r2\tTea\t3\t2.5\t2026-01-02", text)
        self.assertNotIn("r3", text)                       # blank row skipped, numbering kept
        self.assertIn("r4\tTotal\t=SUM(B2:B2)", text)     # never calculated, so the formula is shown
        self.assertIn("## Sheet: Hidden (hidden)", text)
        self.assertIn("cells are shown", note)

    def test_wrong_extension_still_read(self):
        p = shutil.copy(self.make(), self.path("report.pdf"))
        self.assertIn("## Sheet: Sales", extract_full(p, "report.pdf")[0])

    def test_row_cap(self):
        import openpyxl
        wb = openpyxl.Workbook()
        for i in range(rd.MAX_SHEET_ROWS + 50):
            wb.active.append([i])
        p = self.path("big.xlsx")
        wb.save(p)
        text, _ = extract_full(p)
        self.assertIn("only the first", text)

    def test_corrupt_xlsx_is_an_error_not_a_crash(self):
        p = self.write_zip("bad.xlsx", {"xl/workbook.xml": "<not-xml"})
        text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("could not read", note)


class PptxTests(Base):
    def test_slides_paragraphs_notes_and_tables(self):
        from pptx import Presentation
        from pptx.util import Inches
        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "Plan"
        s.placeholders[1].text_frame.text = "First point"
        s.placeholders[1].text_frame.add_paragraph().text = "Second point"
        s.notes_slide.notes_text_frame.text = "say hi"
        s2 = prs.slides.add_slide(prs.slide_layouts[5])
        tbl = s2.shapes.add_table(1, 2, Inches(1), Inches(1), Inches(4), Inches(1)).table
        tbl.cell(0, 0).text = "A"
        tbl.cell(0, 1).text = "B"
        p = self.path("d.pptx")
        prs.save(p)
        text, note = extract_full(p)
        self.assertIn("## Slide 1", text)
        self.assertIn("[1.0] Plan", text)
        self.assertIn("Second point", text)
        self.assertIn("Notes: say hi", text)
        self.assertIn("## Slide 2", text)
        self.assertRegex(text, r"\[2\.\d+\] A")
        self.assertIn("[slide.n]", note)


class OdfTests(Base):
    def test_odt(self):
        body = (f'<office:document-content {CONTENT_NS}><office:body><office:text>'
                '<text:h>Title</text:h><text:p>Hello<text:s text:c="2"/>world<text:tab/>x</text:p>'
                '</office:text></office:body></office:document-content>')
        p = self.write_zip("a.odt", {"mimetype": "application/vnd.oasis.opendocument.text", "content.xml": body})
        text, _ = extract_full(p)
        self.assertEqual(text, "Title\nHello  world\tx")

    def test_ods(self):
        body = (f'<office:document-content {CONTENT_NS}><office:body><office:spreadsheet>'
                '<table:table table:name="T"><table:table-row>'
                '<table:table-cell><text:p>a</text:p></table:table-cell>'
                '<table:table-cell><text:p>b</text:p></table:table-cell>'
                '<table:table-cell table:number-columns-repeated="1000"/></table:table-row>'
                '</table:table></office:spreadsheet></office:body></office:document-content>')
        p = self.write_zip("a.ods", {"mimetype": "application/vnd.oasis.opendocument.spreadsheet",
                                     "content.xml": body})
        self.assertEqual(extract_full(p)[0], "## Sheet: T\na\tb")

    def test_odp(self):
        body = (f'<office:document-content {CONTENT_NS}><office:body><office:presentation>'
                '<draw:page><text:p>one</text:p></draw:page><draw:page><text:p>two</text:p></draw:page>'
                '</office:presentation></office:body></office:document-content>')
        p = self.write_zip("a.odp", {"mimetype": "application/vnd.oasis.opendocument.presentation",
                                     "content.xml": body})
        self.assertEqual(extract_full(p)[0], "## Slide 1\none\n## Slide 2\ntwo")

    def test_entities_are_refused(self):
        body = '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
        p = self.write_zip("evil.odt", {"mimetype": "application/vnd.oasis.opendocument.text",
                                        "content.xml": body})
        text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("unsafe", note)


class RtfHtmlTests(Base):
    def test_rtf(self):
        rtf = (r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}{\colortbl;\red0\green0\blue0;}"
               r"\f0 Hello \b world\b0\par Caf\'e9 " + BS + r"u8364? done\par {\*\generator Foo;}End}")
        self.assertEqual(rd.rtf_text(rtf), "Hello world\nCafé € done\nEnd")

    def test_rtf_file(self):
        p = self.write("a.rtf", r"{\rtf1 Hi\par There}")
        self.assertEqual(extract_full(p)[0], "Hi\nThere")

    def test_html_drops_scripts_keeps_structure(self):
        html = ("<html><head><style>p{}</style><script>alert(1)</script></head><body>"
                "<h2>Head</h2><p>One &amp; two</p><ul><li>a</li><li>b</li></ul>"
                "<table><tr><td>x</td><td>y</td></tr></table></body></html>")
        text = rd.html_text(html)
        self.assertNotIn("alert", text)
        self.assertNotIn("p{}", text)
        self.assertIn("## Head", text)
        self.assertIn("One & two", text)
        self.assertIn("- a\n- b", text)
        self.assertIn("x\ty", text)

    def test_html_file_goes_through_the_stripper(self):
        p = self.write("page.html", "<p>Hi <b>there</b></p><script>bad()</script>")
        self.assertEqual(extract_full(p)[0], "Hi there")


class EpubEmlZipTests(Base):
    def test_epub_follows_the_spine(self):
        p = self.write_zip("b.epub", {
            "mimetype": "application/epub+zip",
            "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OEBPS/c.opf"/></rootfiles></container>',
            "OEBPS/c.opf": ('<package><manifest><item id="b" href="two.xhtml"/><item id="a" href="one.xhtml"/>'
                            '</manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>'),
            "OEBPS/one.xhtml": "<html><body><p>First</p></body></html>",
            "OEBPS/two.xhtml": "<html><body><p>Second</p></body></html>",
        })
        text, _ = extract_full(p)
        self.assertLess(text.index("First"), text.index("Second"))
        self.assertIn("## Chapter 2", text)

    def test_eml(self):
        p = self.write("m.eml", "From: a@example.com\nTo: b@example.com\nSubject: Hello\n"
                               "Content-Type: text/plain\n\nThe body.\n")
        text, _ = extract_full(p)
        self.assertIn("Subject: Hello", text)
        self.assertTrue(text.endswith("The body."))

    def test_zip_lists_and_reads_text_without_extracting(self):
        p = self.write_zip("pack.zip", {"readme.md": "# Hi", "data.bin": b"\0\1\2", "../evil.txt": "x"})
        text, _ = extract_full(p)
        self.assertIn("Archive with 3 file(s)", text)
        self.assertIn("--- readme.md ---", text)
        self.assertIn("# Hi", text)
        self.assertNotIn("--- ../evil.txt", text)
        self.assertNotIn("--- data.bin", text)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.d), "evil.txt")))

    def test_zip_bomb_is_a_clean_error(self):
        p = self.write_zip("bomb.zip", {"z.txt": b"\0" * (60 * 1024 * 1024)})
        text, note = extract_full(p)
        self.assertEqual(text, "")
        self.assertIn("unsafe archive", note)


class DispatchTests(Base):
    def test_binary_claims_must_be_true(self):
        p = self.write("fake.xlsx", "this is just text")
        text, note = extract_full(p, "fake.xlsx")
        self.assertEqual(text, "")
        self.assertIn("not a valid XLSX", note)

    def test_legacy_office_explains_itself(self):
        p = self.write("old.doc", ft.OLE_MAGIC + b"\0" * 600)
        with mock.patch("whatsclaw.office.find_soffice", return_value=None):  # the answer must not depend on this computer
            text, note = extract_full(p, "old.doc")
        self.assertEqual(text, "")
        self.assertIn("LibreOffice", note)

    def test_encrypted_office(self):
        p = self.write("l.docx", ft.OLE_MAGIC + b"\0" * 100 + ft.ENCRYPTED_MARK)
        self.assertIn("password protected", extract_full(p, "l.docx")[1])

    def test_unknown_binary(self):
        p = self.write("blob.xyz", b"\0\1\2\3" * 100)
        self.assertIn("unsupported file type .xyz", extract_full(p, "blob.xyz")[1])

    def test_extract_text_still_truncates(self):
        p = self.write("big.txt", "a" * 5000)
        text, note = extract_text(p, limit=100)
        self.assertEqual(len(text), 100)
        self.assertIn("truncated", note)


if __name__ == "__main__":
    unittest.main()
