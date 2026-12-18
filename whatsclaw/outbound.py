"""Turn a model reply into text plus files to send back.

The model can include, anywhere in its reply:

  <file name="Name.docx"> ...markdown... </file>        a new file (docx, pdf, xlsx and pptx are built from
                                                         Markdown; md/txt/csv/json/xml/html are sent as-is)
  <docx_edits file="cv.docx"> [ {"op":"replace","index":3,"text":"..."} ] </docx_edits>
  <xlsx_edits file="data.xlsx"> [ {"op":"set","cell":"B2","value":42} ] </xlsx_edits>
  <pptx_edits file="deck.pptx"> [ {"op":"replace","slide":3,"index":5,"text":"..."} ] </pptx_edits>
                                                         edit a file the user sent, keeping its layout
  <send file="outbox/report.pdf"/>                       send a file you already wrote into outbox/

Everything outside the tags is the chat message.
"""
import json
import logging
import mimetypes
import os
import re
import unicodedata
from dataclasses import dataclass

from .docs import apply_docx_edits, markdown_to_docx
from .media import safe_name

log = logging.getLogger(__name__)

PROTOCOL = (
    "You can send files back to the user. To send a NEW file, write "
    '<file name="Name.ext">content</file>. The content is Markdown for .docx and .pdf (# headings, - bullets, '
    "**bold**); for .xlsx a Markdown table or CSV rows, where '## Sheet name' starts each sheet; for .pptx "
    "'## Slide title' then '- bullets' (a line 'Notes: ...' adds speaker notes); .md .txt .csv .json .xml "
    ".html are sent as written. To give a file back in the same format the user sent, name it with that "
    "extension: .pdf .odt .rtf .doc (Markdown like .docx), .ods .xls (like .xlsx), .odp .ppt (like .pptx). To EDIT a file the user sent while keeping its layout, use the numbers you "
    "were shown: for .docx "
    '<docx_edits file="x.docx">[{"op":"replace","index":3,"text":"new"},{"op":"insert_after","index":7,'
    '"text":"extra"},{"op":"delete","index":9}]</docx_edits> with the [n] paragraph numbers; for .xlsx '
    '<xlsx_edits file="x.xlsx">[{"op":"set","sheet":"Sheet1","cell":"B2","value":42},'
    '{"op":"formula","cell":"B10","formula":"=SUM(B2:B9)"},{"op":"append_row","values":["a",1]},'
    '{"op":"add_sheet","name":"Totals"},{"op":"delete_row","row":4}]</xlsx_edits> with the cell addresses '
    "(rows r<n>, columns A, B, C); for .pptx "
    '<pptx_edits file="x.pptx">[{"op":"replace","slide":3,"index":5,"text":"new"},'
    '{"op":"add_slide","title":"T","bullets":["a","b"]},{"op":"delete_slide","slide":4}]</pptx_edits> '
    "with the [slide.n] numbers. A PDF cannot be edited in place: return its updated content as a new "
    ".docx or .pdf file. Put a short summary of what you changed outside the tags. Never describe a file "
    "you did not actually include. If you can write files, you may also send any file you saved in the "
    'outbox/ folder with <send file="outbox/NAME"/> (any type, up to 16 MB). A file from elsewhere on the computer '
    "can be sent only when the user has turned that on: then each message tells you so, and you use "
    '<send file="/full/path/to/file"/>. Otherwise tell the user to send !send /full/path/to/file in the chat (after '
    "running whatsclaw allow-send on the computer), and do not search other folders for a way around this."
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FILE_RE = re.compile(r'<file\s+name="([^"]+)"\s*>(.*?)</file>', re.S)
EDIT_RE = re.compile(r'<docx_edits(?:\s+file="([^"]*)")?\s*>(.*?)</docx_edits>', re.S)
XLSX_EDIT_RE = re.compile(r'<xlsx_edits(?:\s+file="([^"]*)")?\s*>(.*?)</xlsx_edits>', re.S)
PPTX_EDIT_RE = re.compile(r'<pptx_edits(?:\s+file="([^"]*)")?\s*>(.*?)</pptx_edits>', re.S)
TEXT_EXTS = {".md": "text/markdown", ".txt": "text/plain", ".csv": "text/csv",
             ".json": "application/json", ".xml": "text/xml", ".html": "text/html"}
MAX_FILES = 5
# Formats made by building a DOCX/XLSX/PPTX first and converting it with LibreOffice: ext -> (base format).
# PDF is written by the built-in writer first; this entry is only its fallback.
CONVERT = {".pdf": "docx", ".doc": "docx", ".xls": "xlsx", ".ppt": "pptx", ".ods": "xlsx", ".odp": "pptx"}
NATIVE_DOC = {".rtf", ".odt"}   # written without LibreOffice
MAX_SEND_BYTES = 16 * 1024 * 1024
SEND_RE = re.compile(r'<send\s+file="([^"]+)"\s*/?>(?:\s*</send>)?')
MIMES = {".pdf": "application/pdf", ".docx": DOCX_MIME, ".doc": "application/msword",
         ".xls": "application/vnd.ms-excel", ".ppt": "application/vnd.ms-powerpoint",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         ".odt": "application/vnd.oasis.opendocument.text",
         ".ods": "application/vnd.oasis.opendocument.spreadsheet",
         ".odp": "application/vnd.oasis.opendocument.presentation",
         ".zip": "application/zip", ".epub": "application/epub+zip", ".rtf": "application/rtf",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
         ".webp": "image/webp", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg"}


@dataclass
class OutFile:
    path: str
    name: str
    mime: str


def mime_for(name):
    ext = os.path.splitext(name)[1].lower()
    return MIMES.get(ext) or TEXT_EXTS.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def _inside(raw, folder):
    """True when `raw` is an absolute path that lies inside `folder` (a full path to a file in the outbox)."""
    try:
        path, box = os.path.realpath(os.path.expanduser(raw.strip())), os.path.realpath(folder)
    except (OSError, ValueError):
        return False
    return path == box or path.startswith(box + os.sep)


def resolve_outbox_file(raw, outdir):
    """The real path of `raw` if it is a regular file inside `outdir`, else (None, why)."""
    raw = raw.strip().replace("\\", "/")
    rel = raw[len("outbox/"):] if raw.startswith("outbox/") else raw
    box = os.path.realpath(outdir)
    path = os.path.realpath(os.path.join(box, rel))
    if path != box and not path.startswith(box + os.sep):
        return None, "that path is outside the outbox folder"
    if not os.path.isfile(path):
        return None, "that file is not in the outbox folder"
    if os.path.getsize(path) > MAX_SEND_BYTES:
        return None, "it is over WhatsApp's 16 MB limit"
    return path, ""


def _ops(body):
    ops = json.loads(body)
    if isinstance(ops, dict):
        ops = ops.get("ops", [ops])
    if not isinstance(ops, list):
        raise ValueError("ops must be a list")
    return ops


def _apply_edits(regex, ext, mime, text, attachments, outdir, applier, notes, files, extra_note=None):
    """Run every <..._edits> block of one type against the matching file the user sent."""
    sources = [a for a in attachments if a.name.lower().endswith(ext)]
    for m in regex.finditer(text):
        target, body = m.group(1), m.group(2).strip()
        src = next((a for a in sources if a.name == target), sources[-1] if sources else None)
        if src is None:
            notes.append(f"I can only edit a {ext} file you sent in this chat.")
            continue
        try:
            ops = _ops(body)
        except ValueError:
            notes.append("My edit instructions were malformed, so no file was produced.")
            continue
        name = os.path.splitext(src.name)[0] + "-updated" + ext
        dst = os.path.join(outdir, name)
        try:
            applied, problems = applier(src.path, ops, dst)
        except Exception as e:  # noqa: BLE001  (a damaged file must not break the reply)
            notes.append(f"I could not edit {src.name} ({type(e).__name__}).")
            continue
        files.append(OutFile(dst, name, mime))
        if problems:
            notes.append(f"{len(problems)} edit(s) could not be applied.")
        if extra_note:
            hint = extra_note(src.path)
            if hint:
                notes.append(hint)


def _lossy_note(path):
    from .sheets import lossy_parts

    lost = lossy_parts(path)
    return (f"Note: the original had {', '.join(lost)}, which may be missing from the edited copy."
            if lost else "")


def _build_base(base, body, dst):
    from .sheets import markdown_to_xlsx
    from .slides import markdown_to_pptx

    {"docx": markdown_to_docx, "xlsx": markdown_to_xlsx, "pptx": markdown_to_pptx}[base](body, dst)


def _write_pdf(body, outdir, stem, notes, files):
    """Write a PDF with the built-in writer. Returns False (and writes nothing) if it can't, so the caller falls back."""
    from . import pdfout

    dst = os.path.join(outdir, stem + ".pdf")
    try:
        pdfout.markdown_to_pdf(body, dst)
    except Exception as e:  # PdfUnavailable, a font problem or a layout failure: never lose the reply over it
        log.warning("built-in PDF writer failed: %s", e)
        if os.path.exists(dst):
            os.remove(dst)
        return False
    files.append(OutFile(dst, stem + ".pdf", MIMES[".pdf"]))
    if not pdfout.shaping_available() and any(
            unicodedata.bidirectional(c) in ("R", "AL") for c in body):
        notes.append("Note: right-to-left letters (Arabic, Urdu) won't join correctly in this PDF because "
                     "the text-shaping package isn't installed (pip install uharfbuzz).")
    return True


def _new_file(raw, body, outdir, notes, files):
    from . import office
    from .formats import markdown_to_odt, markdown_to_rtf
    from .sheets import csv_safe

    name = safe_name(raw, "file.txt")
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    if ext == ".pdf":  # written here, so it works on any computer; LibreOffice is only a fallback
        if _write_pdf(body, outdir, stem, notes, files):
            return
    if ext in CONVERT:  # the same format the user sent, made by converting through LibreOffice
        import tempfile

        base = CONVERT[ext]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_base = os.path.join(tmp, f"{stem}.{base}")
                _build_base(base, body, tmp_base)
                dst = office.convert(tmp_base, ext[1:], outdir)
            files.append(OutFile(dst, stem + ext, MIMES[ext]))
            return
        except office.ConvertError as e:
            why = "LibreOffice isn't installed" if not office.available() else str(e)
            kind = "PDFs" if ext == ".pdf" else f"{ext} files"
            notes.append(f"I can't make {kind} here ({why}), so I made an editable .{base} instead.")
            name, ext = f"{stem}.{base}", f".{base}"
    elif ext not in (".docx", ".xlsx", ".pptx") and ext not in NATIVE_DOC and ext not in TEXT_EXTS:
        name, ext = stem + ".txt", ".txt"
    dst = os.path.join(outdir, name)
    if ext in (".docx", ".xlsx", ".pptx"):
        _build_base(ext[1:], body, dst)
        files.append(OutFile(dst, name, MIMES[ext]))
    elif ext == ".rtf":
        with open(dst, "w", encoding="ascii") as f:
            f.write(markdown_to_rtf(body))
        files.append(OutFile(dst, name, MIMES[".rtf"]))
    elif ext == ".odt":
        markdown_to_odt(body, dst)
        files.append(OutFile(dst, name, MIMES[".odt"]))
    else:
        with open(dst, "w", encoding="utf-8") as f:
            f.write(csv_safe(body) if ext == ".csv" else body)
        files.append(OutFile(dst, name, TEXT_EXTS[ext]))


PLACEHOLDER_PATHS = {"/full/path/to/file", "NAME.pdf"}  # the examples in the instructions
_ABSOLUTE = re.compile(r"^(/|~|[A-Za-z]:[\\/])")


def materialize(text, outdir, attachments=(), external=None):
    """Return (chat_text, [OutFile]). Never raises on bad model output; explains problems instead.

    `external(raw_path) -> (real_path, None) or (None, why)` decides whether a <send file="/abs/path"/> that points
    outside the outbox may be sent (the user must have turned that on). Without it, only the outbox is sendable."""
    from .sheets import apply_xlsx_edits
    from .slides import apply_pptx_edits

    notes, files = [], []
    os.makedirs(outdir, exist_ok=True)

    _apply_edits(EDIT_RE, ".docx", DOCX_MIME, text, attachments, outdir, apply_docx_edits, notes, files)
    _apply_edits(XLSX_EDIT_RE, ".xlsx", MIMES[".xlsx"], text, attachments, outdir, apply_xlsx_edits, notes, files,
                 _lossy_note)
    _apply_edits(PPTX_EDIT_RE, ".pptx", MIMES[".pptx"], text, attachments, outdir, apply_pptx_edits, notes, files)

    for m in FILE_RE.finditer(text):
        try:
            _new_file(m.group(1), m.group(2).strip("\n"), outdir, notes, files)
        except Exception as e:  # noqa: BLE001
            notes.append(f"I could not make {os.path.basename(m.group(1))} ({type(e).__name__}).")

    sent = set()
    for m in SEND_RE.finditer(text):
        raw = m.group(1)
        if raw.strip() in PLACEHOLDER_PATHS:  # an example from the instructions, echoed back: not a real request
            continue
        from_computer = external is not None and bool(_ABSOLUTE.match(raw.strip())) and not _inside(raw, outdir)
        if from_computer:
            path, why = external(raw)
        else:
            path, why = resolve_outbox_file(raw, outdir)
            if path is None and external is not None and "/" not in raw and "\\" not in raw:
                # not in the outbox, and only a name: look it up on the computer (in the allowed folders)
                path, why = external(raw)
                from_computer = path is not None
        label = os.path.basename(m.group(1).replace("\\", "/")) or "file"
        if path is None:
            notes.append(f"I could not send {label}: {why}.")
        elif path not in sent:
            sent.add(path)
            # a file you already own keeps its own name (spaces, brackets); files made here get a cleaned one
            name = os.path.basename(path) if from_computer else safe_name(os.path.basename(path), "file")
            files.append(OutFile(path, name, mime_for(name)))

    clean = text
    for rx in (FILE_RE, EDIT_RE, XLSX_EDIT_RE, PPTX_EDIT_RE, SEND_RE):
        clean = rx.sub("", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    if len(files) > MAX_FILES:
        notes.append(f"Only the first {MAX_FILES} files were sent.")
        files = files[:MAX_FILES]
    if notes:
        clean = (clean + "\n\n" + " ".join(notes)).strip()
    return clean or ("Done." if files else ""), files
