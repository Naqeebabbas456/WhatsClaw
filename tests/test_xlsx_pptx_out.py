import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

from whatsclaw import office, sheets, slides
from whatsclaw.docs import extract_full
from whatsclaw.media import Attachment
from whatsclaw.outbound import materialize


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.out = os.path.join(self.d, "outbox")

    def p(self, name):
        return os.path.join(self.d, name)


class NewXlsxTests(Base):
    def test_markdown_tables_become_sheets_with_numbers(self):
        md = ("## Sales\n| Item | Qty | Price |\n|---|---|---|\n| Tea | 3 | 2.50 |\n| Coffee | 10 | 4 |\n\n"
              "## Notes\nname,comment\nbob,\"hi, there\"\n")
        dst = self.p("n.xlsx")
        sheets.markdown_to_xlsx(md, dst)
        import openpyxl
        wb = openpyxl.load_workbook(dst)
        self.assertEqual(wb.sheetnames, ["Sales", "Notes"])
        ws = wb["Sales"]
        self.assertEqual([c.value for c in ws[1]], ["Item", "Qty", "Price"])
        self.assertEqual([c.value for c in ws[2]], ["Tea", 3, 2.5])
        self.assertTrue(ws["A1"].font.bold)
        self.assertEqual([c.value for c in wb["Notes"][2]], ["bob", "hi, there"])

    def test_text_that_looks_like_a_formula_stays_text(self):
        dst = self.p("f.xlsx")
        sheets.markdown_to_xlsx("name,value\n=cmd|' /c calc'!A1,@SUM(1)\n-5,+7\n", dst)
        import openpyxl
        ws = openpyxl.load_workbook(dst).active
        self.assertEqual(ws["A2"].data_type, "s")
        self.assertEqual(ws["B2"].data_type, "s")
        self.assertEqual(ws["A3"].value, -5)          # real numbers stay numbers
        self.assertEqual(ws["A2"].value, "=cmd|' /c calc'!A1")

    def test_sheet_names_are_cleaned_and_unique(self):
        taken = []
        for raw in ("Q1/Q2", "Q1Q2", "x" * 50, "", "Sheet"):
            taken.append(sheets.sheet_name(raw, taken))
        self.assertEqual(taken[0], "Q1Q2")
        self.assertEqual(taken[1], "Q1Q2 2")
        self.assertLessEqual(len(taken[2]), 31)
        self.assertEqual(len(set(t.lower() for t in taken)), 5)

    def test_csv_output_is_defused(self):
        out = sheets.csv_safe('a,b\n=1+1,-5\n"@x",plain\n+cmd,3.5\n')
        self.assertEqual(out, "a,b\n'=1+1,-5\n'@x,plain\n'+cmd,3.5\n")


class EditXlsxTests(Base):
    def make(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Data"
        ws.append(["Item", "Qty"])
        ws.append(["Tea", 3])
        ws.append(["Gin", 1])
        ws["D1"] = "=SUM(B2:B3)"
        src = self.p("d.xlsx")
        wb.save(src)
        return src

    def test_set_formula_append_add_sheet_delete(self):
        src = self.make()
        ops = [{"op": "set", "cell": "B2", "value": "42"},
               {"op": "formula", "sheet": "Data", "cell": "B5", "formula": "SUM(B2:B3)"},
               {"op": "append_row", "values": ["Rum", "7"]},
               {"op": "add_sheet", "name": "Totals"},
               {"op": "delete_row", "sheet": "Data", "row": 3}]
        dst = self.p("o.xlsx")
        applied, problems = sheets.apply_xlsx_edits(src, ops, dst)
        self.assertEqual((applied, problems), (5, []))
        import openpyxl
        wb = openpyxl.load_workbook(dst)
        self.assertEqual(wb.sheetnames, ["Data", "Totals"])
        ws = wb["Data"]
        self.assertEqual(ws["B2"].value, 42)
        column_a = [c.value for c in ws["A"]]
        self.assertIn("Rum", column_a)
        self.assertNotIn("Gin", column_a)              # row 3 was deleted
        self.assertEqual(ws["D1"].value, "=SUM(B2:B3)")  # untouched formulas survive

    def test_bad_ops_are_reported_not_fatal(self):
        src = self.make()
        ops = [{"op": "set", "cell": "ZZZZ9", "value": 1}, {"op": "set", "sheet": "Nope", "cell": "A1", "value": 1},
               {"op": "explode"}, {"op": "set", "cell": "A1", "value": "ok"}, {"op": "delete_row", "row": 0},
               {"op": "set", "cell": "A99999999", "value": 1}]
        applied, problems = sheets.apply_xlsx_edits(src, ops, self.p("o.xlsx"))
        self.assertEqual(applied, 1)
        self.assertEqual(len(problems), 5)

    def test_set_text_that_looks_like_a_formula_stays_text(self):
        src = self.make()
        sheets.apply_xlsx_edits(src, [{"op": "set", "cell": "A2", "value": "=1+1"}], self.p("o.xlsx"))
        import openpyxl
        self.assertEqual(openpyxl.load_workbook(self.p("o.xlsx"))["Data"]["A2"].data_type, "s")

    def test_lossy_parts_are_detected(self):
        src = self.p("c.xlsx")
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("xl/workbook.xml", "<x/>")
            z.writestr("xl/charts/chart1.xml", "<x/>")
            z.writestr("xl/media/img.png", b"x")
        self.assertEqual(sheets.lossy_parts(src), ["charts", "images"])


class PptxTests(Base):
    def make(self):
        from pptx import Presentation
        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "Old title"
        s.placeholders[1].text_frame.text = "Bullet one"
        s.placeholders[1].text_frame.paragraphs[0].runs[0].font.bold = True
        s2 = prs.slides.add_slide(prs.slide_layouts[1])
        s2.shapes.title.text = "Second"
        src = self.p("d.pptx")
        prs.save(src)
        return src

    def test_markdown_to_slides(self):
        dst = self.p("n.pptx")
        slides.markdown_to_pptx("# Deck\nSubtitle\n\n## Agenda\n- one\n  - nested\n- two\nNotes: say hi\n", dst)
        text, _ = extract_full(dst)
        self.assertIn("Deck", text)
        self.assertIn("Subtitle", text)
        self.assertIn("## Slide 2", text)
        self.assertIn("one", text)
        self.assertIn("nested", text)
        self.assertIn("Notes: say hi", text)

    def test_replace_keeps_formatting_and_numbers_match_reading(self):
        src = self.make()
        shown, _ = extract_full(src)
        self.assertIn("[1.0] Old title", shown)
        self.assertIn("[1.1] Bullet one", shown)
        dst = self.p("o.pptx")
        applied, problems = slides.apply_pptx_edits(src, [{"op": "replace", "slide": 1, "index": 1, "text": "Changed"}], dst)
        self.assertEqual((applied, problems), (1, []))
        from pptx import Presentation
        runs = Presentation(dst).slides[0].placeholders[1].text_frame.paragraphs[0].runs
        self.assertEqual([r.text for r in runs], ["Changed"])
        self.assertTrue(runs[0].font.bold)

    def test_add_and_delete_slides(self):
        src = self.make()
        dst = self.p("o.pptx")
        applied, problems = slides.apply_pptx_edits(
            src, [{"op": "add_slide", "title": "New", "bullets": ["a", "b"], "notes": "n"},
                  {"op": "delete_slide", "slide": 1}], dst)
        self.assertEqual((applied, problems), (2, []))
        text, _ = extract_full(dst)
        self.assertNotIn("Old title", text)
        self.assertIn("Second", text)
        self.assertIn("New", text)
        self.assertEqual(text.count("## Slide"), 2)

    def test_bad_ops(self):
        src = self.make()
        applied, problems = slides.apply_pptx_edits(
            src, [{"op": "replace", "slide": 9, "index": 0, "text": "x"}, {"op": "replace", "slide": 0, "index": 0, "text": "x"},
                  {"op": "delete_slide", "slide": 7}, {"op": "nope"}], self.p("o.pptx"))
        self.assertEqual((applied, len(problems)), (0, 4))


class WiringTests(Base):
    def att(self, path):
        return Attachment(path, os.path.basename(path), "application/octet-stream", "document")

    def test_xlsx_edit_block_returns_an_updated_copy_with_a_warning(self):
        import openpyxl
        src = self.p("data.xlsx")
        wb = openpyxl.Workbook()
        wb.active["A1"] = "old"
        wb.save(src)
        with zipfile.ZipFile(src, "a") as z:
            z.writestr("xl/charts/chart1.xml", "<x/>")
        reply = ('Fixed it.<xlsx_edits file="data.xlsx">'
                 + json.dumps([{"op": "set", "cell": "A1", "value": "new"}]) + "</xlsx_edits>")
        text, files = materialize(reply, self.out, [self.att(src)])
        self.assertEqual([f.name for f in files], ["data-updated.xlsx"])
        self.assertIn("Fixed it.", text)
        self.assertIn("charts", text)
        self.assertEqual(openpyxl.load_workbook(files[0].path).active["A1"].value, "new")

    def test_pptx_edit_block_and_wrong_type_message(self):
        text, files = materialize('<pptx_edits>[]</pptx_edits><xlsx_edits>[]</xlsx_edits>', self.out, [])
        self.assertEqual(files, [])
        self.assertIn("only edit a .pptx", text)
        self.assertIn("only edit a .xlsx", text)

    def test_a_damaged_source_does_not_break_the_reply(self):
        bad = self.p("bad.xlsx")
        with open(bad, "w") as f:
            f.write("not a zip")
        text, files = materialize('Done.<xlsx_edits>[{"op":"set","cell":"A1","value":1}]</xlsx_edits>',
                                  self.out, [self.att(bad)])
        self.assertEqual(files, [])
        self.assertIn("could not edit bad.xlsx", text)

    def test_new_xlsx_pptx_and_csv_files(self):
        reply = ('<file name="t.xlsx">a,b\n1,2</file><file name="d.pptx">## Hi\n- x</file>'
                 '<file name="e.csv">n,v\n=bad,1</file>')
        text, files = materialize(reply, self.out, [])
        self.assertEqual([f.name for f in files], ["t.xlsx", "d.pptx", "e.csv"])
        self.assertTrue(files[0].mime.endswith("spreadsheetml.sheet"))
        self.assertTrue(files[1].mime.endswith("presentationml.presentation"))
        with open(files[2].path) as f:
            self.assertIn("'=bad", f.read())

    def test_a_broken_new_file_is_explained(self):
        with mock.patch("whatsclaw.sheets.markdown_to_xlsx", side_effect=RuntimeError("boom")):
            text, files = materialize('<file name="t.xlsx">a</file>', self.out, [])
        self.assertEqual(files, [])
        self.assertIn("could not make t.xlsx", text)


@unittest.skipIf(sys.platform == "win32", "uses a Python script as a stand-in for soffice")
class PdfTests(Base):
    def fake_soffice(self, fail=False):
        bindir = os.path.join(self.d, "bin")
        os.makedirs(bindir, exist_ok=True)
        exe = os.path.join(bindir, "soffice")
        with open(exe, "w") as f:
            f.write(f'''#!{sys.executable}
import os, sys
a = sys.argv[1:]
if {fail!r}:
    sys.exit(1)
outdir = a[a.index("--outdir") + 1]
stem = os.path.splitext(os.path.basename(a[-1]))[0]
open(os.path.join(outdir, stem + ".pdf"), "wb").write(b"%PDF-1.4 fake")
''')
        os.chmod(exe, 0o755)
        return mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ["PATH"]})

    def test_pdf_is_written_here_without_calling_libreoffice(self):
        with self.fake_soffice(fail=True):  # would fail if it were used
            text, files = materialize('<file name="Report.pdf"># Title\n- point</file>', self.out, [])
        self.assertEqual([(f.name, f.mime) for f in files], [("Report.pdf", "application/pdf")])
        with open(files[0].path, "rb") as f:
            self.assertTrue(f.read().startswith(b"%PDF"))
        self.assertNotIn("can't make PDFs", text)

    def test_if_the_builtin_writer_fails_libreoffice_is_the_fallback(self):
        with mock.patch("whatsclaw.pdfout.markdown_to_pdf", side_effect=RuntimeError("boom")), self.fake_soffice():
            text, files = materialize('<file name="Report.pdf"># Title\n- point</file>', self.out, [])
        self.assertEqual([f.name for f in files], ["Report.pdf"])
        with open(files[0].path, "rb") as f:
            self.assertTrue(f.read().startswith(b"%PDF"))
        self.assertEqual(os.listdir(self.out), ["Report.pdf"])

    def test_if_both_fail_the_reply_becomes_a_docx_with_a_reason(self):
        with mock.patch("whatsclaw.pdfout.markdown_to_pdf", side_effect=RuntimeError("boom")), \
                mock.patch("whatsclaw.office.find_soffice", return_value=None):
            text, files = materialize('<file name="Report.pdf">hello</file>', self.out, [])
        self.assertEqual([f.name for f in files], ["Report.docx"])
        self.assertIn("can't make PDFs", text)
        self.assertEqual(os.listdir(self.out), ["Report.docx"])


if __name__ == "__main__":
    unittest.main()
