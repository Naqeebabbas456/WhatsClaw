import os
import tempfile
import unittest

import docx

from whatsclaw.docs import extract_text
from whatsclaw.media import Attachment, compose_prompt, safe_name


def make_pdf(path, text):
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            None, b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objs[3] = b"<</Length %d>>\nstream\n" % len(stream) + stream + b"\nendstream"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    open(path, "wb").write(out)


class DocsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.d.cleanup()

    def test_docx_paragraphs_are_numbered_including_tables(self):
        path = os.path.join(self.d.name, "cv.docx")
        d = docx.Document()
        d.add_paragraph("Jane Doe")
        d.add_paragraph("")
        t = d.add_table(rows=1, cols=1)
        t.cell(0, 0).text = "Skills: Python"
        d.save(path)
        text, note = extract_text(path)
        self.assertIn("[0] Jane Doe", text)
        self.assertIn("Skills: Python", text)
        self.assertNotIn("[1]", text)  # empty paragraph skipped, index kept stable
        self.assertIn("numbered", note)

    def test_pdf_text(self):
        path = os.path.join(self.d.name, "a.pdf")
        make_pdf(path, "Hello PDF")
        self.assertIn("Hello PDF", extract_text(path)[0])

    def test_text_file_and_unsupported(self):
        p = os.path.join(self.d.name, "n.md")
        open(p, "w").write("# hi")
        self.assertEqual(extract_text(p)[0], "# hi")
        x = os.path.join(self.d.name, "s.xlsx")
        open(x, "wb").write(b"x")
        self.assertEqual(extract_text(x)[0], "")

    def test_corrupt_docx_does_not_raise(self):
        p = os.path.join(self.d.name, "bad.docx")
        open(p, "wb").write(b"not a zip")
        text, note = extract_text(p)
        self.assertEqual(text, "")
        self.assertIn("could not read", note)

    def test_compose_prompt(self):
        p = os.path.join(self.d.name, "n.txt")
        open(p, "w").write("BODY")
        out = compose_prompt("fix", [Attachment(p, "n.txt", "text/plain", "document"),
                                     Attachment("/x.png", "x.png", "image/png", "image")])
        self.assertIn("BODY", out)
        self.assertIn('Image "x.png"', out)
        self.assertEqual(compose_prompt("plain", []), "plain")

    def test_safe_name(self):
        self.assertEqual(safe_name("../../etc/pass wd?.pdf", "f"), "pass wd_.pdf")
        self.assertEqual(safe_name(None, "fallback.jpg"), "fallback.jpg")


if __name__ == "__main__":
    unittest.main()
