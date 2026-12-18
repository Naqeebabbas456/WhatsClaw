"""Work out what a file really is (by content, not just its name) and open archives safely.

WhatsApp filenames can be missing or wrong, so a renamed .xlsx or a document sent with no extension
must still be recognised. Nothing here ever runs a file: it only looks at bytes.
"""
import os
import zipfile
from dataclasses import dataclass

# Archive safety limits (zip bombs, endless entries).
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_TOTAL = 200 * 1024 * 1024      # total uncompressed size
MAX_ZIP_RATIO = 300                    # uncompressed / compressed, per archive
MAX_MEMBER_READ = 25 * 1024 * 1024     # bytes we ever read from one member

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ENCRYPTED_MARK = "EncryptedPackage".encode("utf-16-le")

TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".toml", ".ini",
             ".cfg", ".conf", ".log", ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".h", ".cpp",
             ".cs", ".go", ".rs", ".rb", ".php", ".sh", ".bat", ".ps1", ".sql", ".css", ".tex", ".r",
             ".swift", ".kt", ".lua", ".vue", ".srt", ".vtt", ".ics", ".vcf"}
HTML_EXTS = {".html", ".htm", ".xhtml"}
LEGACY_EXTS = {".doc": "docx", ".xls": "xlsx", ".ppt": "pptx", ".dot": "docx", ".xlt": "xlsx",
               ".pps": "pptx", ".wps": "docx"}
ODF_MIMES = {"application/vnd.oasis.opendocument.text": "odt",
             "application/vnd.oasis.opendocument.spreadsheet": "ods",
             "application/vnd.oasis.opendocument.presentation": "odp"}
ODF_EXTS = {".odt": "odt", ".ods": "ods", ".odp": "odp"}
MACRO_EXTS = {".docm", ".xlsm", ".pptm", ".dotm", ".xlsb"}


@dataclass
class Detected:
    kind: str          # pdf docx xlsx pptx odt ods odp epub zip rtf html eml legacy text image unknown
    ext: str           # the extension we believe (with dot, lower case)
    encrypted: bool = False
    macro: bool = False
    legacy_target: str = ""   # for kind == "legacy": docx | xlsx | pptx (what LibreOffice would make)


def _head(path, n=4096):
    with open(path, "rb") as f:
        return f.read(n)


def looks_like_text(head):
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        # a multi-byte character cut by our 4 KB window is still text
        return e.start >= len(head) - 3


def zip_kind(zf):
    """What an OOXML / ODF / EPUB zip is, from its inner structure."""
    names = set(zf.namelist())
    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"
    if "ppt/presentation.xml" in names:
        return "pptx"
    if "mimetype" in names:
        try:
            mime = zf.read("mimetype")[:100].decode("ascii", "ignore").strip()
        except (KeyError, RuntimeError, OSError):
            mime = ""
        if mime in ODF_MIMES:
            return ODF_MIMES[mime]
        if mime == "application/epub+zip":
            return "epub"
    if "META-INF/container.xml" in names:
        return "epub"
    return "zip"


def sniff(path, name=None, mime=None):
    """Identify `path`. `name` and `mime` are the sender's claims and only break ties."""
    ext = os.path.splitext(name or path)[1].lower()
    head = _head(path)
    if head.startswith(b"%PDF"):
        return Detected("pdf", ".pdf")
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        try:
            with zipfile.ZipFile(path) as zf:
                kind = zip_kind(zf)
        except (zipfile.BadZipFile, OSError):
            return Detected("unknown", ext)
        macro = ext in MACRO_EXTS
        out_ext = {"docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx", "odt": ".odt", "ods": ".ods",
                   "odp": ".odp", "epub": ".epub", "zip": ".zip"}[kind]
        return Detected(kind, ext if macro and ext else out_ext, macro=macro)
    if head.startswith(OLE_MAGIC):
        with open(path, "rb") as f:
            data = f.read(2 * 1024 * 1024)
        if ENCRYPTED_MARK in data:
            return Detected("legacy", ext, encrypted=True, legacy_target=LEGACY_EXTS.get(ext, "docx"))
        return Detected("legacy", ext, legacy_target=LEGACY_EXTS.get(ext, "docx"))
    if head.lstrip().startswith(b"{\\rtf"):
        return Detected("rtf", ".rtf")
    if head[:8] in (b"\x89PNG\r\n\x1a\n",) or head[:3] == b"\xff\xd8\xff" or head[:4] == b"RIFF" or head[:6] in (b"GIF87a", b"GIF89a"):
        return Detected("image", ext)
    if looks_like_text(head):
        low = head.lstrip().lower()
        if ext in HTML_EXTS or low.startswith((b"<!doctype html", b"<html")):
            return Detected("html", ext if ext in HTML_EXTS else ".html")
        if low.startswith((b"from:", b"received:", b"return-path:", b"mime-version:", b"delivered-to:")) \
                or ext == ".eml":
            return Detected("eml", ".eml")
        return Detected("text", ext or ".txt")
    return Detected("unknown", ext)


class UnsafeArchive(Exception):
    pass


def open_zip(path):
    """Open a zip after checking it is not a bomb; raises UnsafeArchive otherwise."""
    zf = zipfile.ZipFile(path)
    try:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise UnsafeArchive(f"archive has too many entries ({len(infos)})")
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if total > MAX_ZIP_TOTAL:
            raise UnsafeArchive("archive expands to too much data")
        if total / packed > MAX_ZIP_RATIO and total > 5 * 1024 * 1024:
            raise UnsafeArchive("archive looks like a zip bomb")
        if any(i.flag_bits & 0x1 for i in infos):
            raise UnsafeArchive("archive is password protected")
    except Exception:
        zf.close()
        raise
    return zf


def safe_member_name(name):
    """False for names that could escape a folder (we never extract to disk, but we never trust them)."""
    norm = name.replace("\\", "/")
    return not (norm.startswith("/") or ".." in norm.split("/") or (len(norm) > 1 and norm[1] == ":"))


def read_member(zf, name, limit=MAX_MEMBER_READ):
    """Read at most `limit` bytes of a member; refuse XML that declares entities (billion-laughs)."""
    with zf.open(name) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise UnsafeArchive(f"{name} is too large to read")
    if name.lower().endswith((".xml", ".opf", ".rels", ".xhtml", ".html", ".htm")) and b"<!ENTITY" in data:
        raise UnsafeArchive(f"{name} declares XML entities")
    return data
