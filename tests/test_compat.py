import os
import sys
import tempfile
import unittest

from whatsclaw.compat import command, run, safe_component
from whatsclaw.media import safe_name
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore


class CompatTest(unittest.TestCase):
    def test_reserved_windows_names_are_escaped(self):
        for n in ("con", "NUL", "com1", "Aux.docx", "lpt9.txt"):
            self.assertTrue(safe_component(n).startswith("_"), n)
        self.assertEqual(safe_component("report"), "report")
        self.assertEqual(safe_component("cv. "), "cv")

    def test_filenames_with_either_path_separator(self):
        self.assertEqual(safe_name("C:\\Users\\me\\cv.docx", "f"), "cv.docx")
        self.assertEqual(safe_name("../../etc/passwd", "f"), "passwd")
        self.assertEqual(safe_name("CON.pdf", "f"), "_CON.pdf")
        self.assertEqual(safe_name("", "fallback.jpg"), "fallback.jpg")

    def test_session_named_like_a_windows_device_gets_a_valid_folder(self):
        with tempfile.TemporaryDirectory() as d:
            r = Router(SessionStore(os.path.join(d, "s.json")), None, os.path.join(d, "ws"))
            self.assertEqual(os.path.basename(r.workspace("con")), "_con")
            self.assertEqual(os.path.basename(r.workspace("work")), "work")

    def test_command_accepts_lists_and_resolves_names(self):
        self.assertEqual(command([sys.executable, "x.py"]), [sys.executable, "x.py"])
        self.assertEqual(command("definitely-not-installed-xyz"), ["definitely-not-installed-xyz"])
        self.assertTrue(os.path.exists(command("python3" if os.name != "nt" else "python")[0]))

    def test_unicode_round_trip_through_a_subprocess(self):
        code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
        r = run([sys.executable, "-c", code], "caf\u00e9 \u0645\u0644\u06a9 \U0001F399", None, 30)
        self.assertEqual(r.stdout, "caf\u00e9 \u0645\u0644\u06a9 \U0001F399")


if __name__ == "__main__":
    unittest.main()
