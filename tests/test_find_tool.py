import os
import unittest
from unittest import mock

from whatsclaw import compat


class FindToolTests(unittest.TestCase):
    def test_finds_a_tool_that_is_not_on_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "pdftoppm.exe" if os.name == "nt" else "pdftoppm")
            open(exe, "w").close()
            os.chmod(exe, 0o755)
            with mock.patch.object(compat.shutil, "which", side_effect=lambda n, path=None: exe if path == d else None), \
                    mock.patch.object(compat, "_extra_dirs", return_value=[d]):
                self.assertEqual(compat.find_tool("pdftoppm"), exe)

    def test_missing_tool_is_none(self):
        with mock.patch.object(compat.shutil, "which", return_value=None), \
                mock.patch.object(compat, "_extra_dirs", return_value=["/nowhere"]):
            self.assertIsNone(compat.find_tool("tesseract"))

    def test_windows_search_places_include_the_installers_folders(self):
        env = {"ProgramFiles": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
               "LOCALAPPDATA": r"C:\Users\x\AppData\Local"}
        with mock.patch.object(compat.sys if hasattr(compat, "sys") else __import__("sys"), "platform", "win32"), \
                mock.patch.dict(os.environ, env):
            dirs = compat._extra_dirs("tesseract")
        self.assertTrue(any("Tesseract-OCR" in d for d in dirs))


if __name__ == "__main__":
    unittest.main()
