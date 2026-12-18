"""Optional OCR for scanned PDFs. Needs `pdftoppm` (poppler) and `tesseract` on the PATH; returns '' without them."""
import glob
import os
import subprocess
import tempfile

from .compat import agent_env, find_tool

MAX_PAGES = 10
DPI = 150
PAGE_TIMEOUT = 120


def available():
    return bool(find_tool("pdftoppm") and find_tool("tesseract"))


def ocr_pdf(path, lang=None, max_pages=MAX_PAGES):
    """Text of the first `max_pages` pages, or '' when OCR is not installed or finds nothing."""
    if not available():
        return ""
    lang = lang or os.environ.get("WHATSCLAW_OCR_LANG", "eng")
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            subprocess.run([find_tool("pdftoppm"), "-r", str(DPI), "-png", "-l", str(max_pages), path,
                            os.path.join(tmp, "p")], capture_output=True, timeout=PAGE_TIMEOUT * 2,
                           env=agent_env(), check=True)
        except (subprocess.SubprocessError, OSError):
            return ""
        for n, png in enumerate(sorted(glob.glob(os.path.join(tmp, "p*.png"))), 1):
            try:
                r = subprocess.run([find_tool("tesseract"), png, "stdout", "-l", lang], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=PAGE_TIMEOUT, env=agent_env())
            except (subprocess.SubprocessError, OSError):
                continue
            text = r.stdout.strip()
            if text:
                out.append(f"## Page {n}\n{text}")
    return "\n\n".join(out)
