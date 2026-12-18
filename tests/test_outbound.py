import json
import os
import tempfile
import unittest
from unittest import mock

import docx

from whatsclaw.docs import apply_docx_edits, markdown_to_docx, numbered_docx_text
from whatsclaw.media import Attachment
from whatsclaw.outbound import materialize


def texts(path):
    return [p.text for p in docx.Document(path).paragraphs]


class OutboundTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = self.t.name
        self.src = os.path.join(self.d, "cv.docx")
        d = docx.Document()
        d.add_paragraph("Jane Doe")                       # 0
        p = d.add_paragraph()                             # 1  (bold run, then plain run)
        p.add_run("Skills: ").bold = True
        p.add_run("Excel")
        d.add_paragraph("Old job")                        # 2
        d.save(self.src)
        self.att = Attachment(self.src, "cv.docx", "application/octet-stream", "document")

    def tearDown(self):
        self.t.cleanup()

    def test_replace_keeps_first_run_formatting(self):
        out = os.path.join(self.d, "o.docx")
        n, bad = apply_docx_edits(self.src, [{"op": "replace", "index": 1, "text": "Skills: Python"}], out)
        self.assertEqual((n, bad), (1, []))
        par = docx.Document(out).paragraphs[1]
        self.assertEqual(par.text, "Skills: Python")
        self.assertTrue(par.runs[0].bold)

    def test_insert_delete_and_order_of_consecutive_inserts(self):
        out = os.path.join(self.d, "o.docx")
        apply_docx_edits(self.src, [{"op": "insert_after", "index": 0, "text": "A"},
                                    {"op": "insert_after", "index": 0, "text": "B"},
                                    {"op": "delete", "index": 2}], out)
        self.assertEqual(texts(out), ["Jane Doe", "A", "B", "Skills: Excel"])

    def test_bad_ops_are_reported_not_fatal(self):
        out = os.path.join(self.d, "o.docx")
        n, bad = apply_docx_edits(self.src, [{"op": "replace", "index": 99, "text": "x"},
                                             {"op": "nope", "index": 0}, {"op": "replace", "index": 0, "text": "ok"}], out)
        self.assertEqual(n, 1)
        self.assertEqual(len(bad), 2)
        self.assertEqual(texts(out)[0], "ok")

    def test_original_is_never_modified(self):
        before = open(self.src, "rb").read()
        apply_docx_edits(self.src, [{"op": "delete", "index": 0}], os.path.join(self.d, "o.docx"))
        self.assertEqual(open(self.src, "rb").read(), before)

    def test_materialize_docx_edits(self):
        reply = ('Updated your title.\n<docx_edits file="cv.docx">'
                 + json.dumps([{"op": "replace", "index": 0, "text": "Jane Doe, Senior Engineer"}])
                 + "</docx_edits>")
        text, files = materialize(reply, os.path.join(self.d, "out"), [self.att])
        self.assertEqual(text, "Updated your title.")
        self.assertEqual(files[0].name, "cv-updated.docx")
        self.assertEqual(texts(files[0].path)[0], "Jane Doe, Senior Engineer")

    def test_edits_without_a_docx_or_with_bad_json(self):
        text, files = materialize('<docx_edits>[]</docx_edits>', os.path.join(self.d, "o"), [])
        self.assertEqual(files, [])
        self.assertIn("only edit a .docx", text)
        text, files = materialize('<docx_edits>{oops</docx_edits>', os.path.join(self.d, "o"), [self.att])
        self.assertEqual(files, [])
        self.assertIn("malformed", text)

    def test_new_files_docx_from_markdown_and_a_real_pdf_without_libreoffice(self):
        reply = 'Here.\n<file name="New CV.docx"># Jane\n- built **things**\n1. first</file><file name="cv.pdf">hello</file>'
        with mock.patch("whatsclaw.office.find_soffice", return_value=None):  # no LibreOffice here
            text, files = materialize(reply, os.path.join(self.d, "o"), [])
        self.assertEqual([f.name for f in files], ["New CV.docx", "cv.pdf"])
        self.assertNotIn("can't make", text)
        self.assertEqual(texts(files[0].path), ["Jane", "built things", "first"])
        with open(files[1].path, "rb") as f:
            self.assertTrue(f.read().startswith(b"%PDF"))

    def test_text_files_and_unknown_extension_and_path_traversal(self):
        reply = '<file name="../../notes.md"># hi</file><file name="x.exe">MZ</file>'
        _, files = materialize(reply, os.path.join(self.d, "o"), [])
        self.assertEqual([f.name for f in files], ["notes.md", "x.txt"])
        self.assertTrue(all(os.path.dirname(f.path) == os.path.join(self.d, "o") for f in files))

    def test_plain_reply_is_unchanged_and_file_count_capped(self):
        self.assertEqual(materialize("just text", self.d, []), ("just text", []))
        many = "".join(f'<file name="f{i}.txt">x</file>' for i in range(7))
        text, files = materialize(many, os.path.join(self.d, "o"), [])
        self.assertEqual(len(files), 5)
        self.assertIn("first 5", text)

    def test_numbered_text_matches_edit_indices(self):
        self.assertIn("[2] Old job", numbered_docx_text(self.src))


if __name__ == "__main__":
    unittest.main()
