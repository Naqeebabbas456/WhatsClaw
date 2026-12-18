"""Optional conversions through LibreOffice: old Office formats to modern ones, and DOCX to PDF.

Everything here is skipped cleanly when LibreOffice is not installed.
"""
import os
import shutil
import subprocess
import sys
import tempfile

from .compat import agent_env

TIMEOUT = 150
_WINDOWS = (r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe")
_MAC = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


class ConvertError(Exception):
    pass


def find_soffice():
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for path in ((_MAC,) if sys.platform == "darwin" else _WINDOWS if sys.platform == "win32" else ()):
        if os.path.isfile(path):
            return path
    return None


def available():
    return find_soffice() is not None


def convert(src, target, outdir):
    """Convert `src` to `target` ('docx', 'xlsx', 'pptx', 'pdf') inside `outdir`. Returns the new path."""
    exe = find_soffice()
    if not exe:
        raise ConvertError("LibreOffice is not installed")
    os.makedirs(outdir, exist_ok=True)
    with tempfile.TemporaryDirectory() as profile:  # a private profile, so a running LibreOffice can't block us
        cmd = [exe, f"-env:UserInstallation={_file_url(profile)}", "--headless", "--norestore",
               "--convert-to", target, "--outdir", outdir, src]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=TIMEOUT, env=agent_env())
        except subprocess.TimeoutExpired as e:
            raise ConvertError("LibreOffice took too long") from e
        except OSError as e:
            raise ConvertError(f"could not run LibreOffice ({type(e).__name__})") from e
    out = os.path.join(outdir, os.path.splitext(os.path.basename(src))[0] + "." + target)
    if r.returncode != 0 or not os.path.isfile(out):
        raise ConvertError("LibreOffice could not convert the file")
    return out


def _file_url(path):
    path = os.path.abspath(path).replace("\\", "/")
    return "file:///" + path.lstrip("/")
