"""Turn a model reply into text plus files to send back.

The model can include, anywhere in its reply:

  <file name="Name.docx"> ...markdown... </file>        a new file (docx is built from Markdown;
                                                         md/txt/csv/json/xml/html are sent as-is)
  <docx_edits file="cv.docx"> [ {"op":"replace","index":3,"text":"..."} ] </docx_edits>
                                                         edit a DOCX the user sent, keeping its layout

Everything outside the tags is the chat message.
"""
import json
import os
import re
from dataclasses import dataclass

from .docs import apply_docx_edits, markdown_to_docx
from .media import safe_name

PROTOCOL = (
    "You can send files back to the user. To send a NEW file, write "
    '<file name="Name.docx">content in Markdown</file> (.docx is built from Markdown; .md .txt .csv .json '
    "are sent as written; you cannot make PDFs, so use .docx). To EDIT a .docx the user sent, write "
    '<docx_edits file="their-file.docx">[{"op":"replace","index":3,"text":"new text"},'
    '{"op":"insert_after","index":7,"text":"extra line"},{"op":"delete","index":9}]</docx_edits> '
    "using the [n] paragraph numbers you were given; this keeps their formatting. For a PDF or other "
    "document, return the full updated content as a new .docx file. Put a short summary of what you "
    "changed outside the tags. Never describe a file you did not actually include."
)

FILE_RE = re.compile(r'<file\s+name="([^"]+)"\s*>(.*?)</file>', re.S)
EDIT_RE = re.compile(r'<docx_edits(?:\s+file="([^"]*)")?\s*>(.*?)</docx_edits>', re.S)
TEXT_EXTS = {".md": "text/markdown", ".txt": "text/plain", ".csv": "text/csv",
             ".json": "application/json", ".xml": "text/xml", ".html": "text/html"}
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_FILES = 3


@dataclass
class OutFile:
    path: str
    name: str
    mime: str


def materialize(text, outdir, attachments=()):
    """Return (chat_text, [OutFile]). Never raises on bad model output; explains problems instead."""
    notes, files = [], []
    os.makedirs(outdir, exist_ok=True)
    docs_in = [a for a in attachments if a.name.lower().endswith(".docx")]

    for m in EDIT_RE.finditer(text):
        target, body = m.group(1), m.group(2).strip()
        src = next((a for a in docs_in if a.name == target), docs_in[-1] if docs_in else None)
        if src is None:
            notes.append("I can only edit a .docx you sent in this chat.")
            continue
        try:
            ops = json.loads(body)
            if isinstance(ops, dict):
                ops = ops.get("ops", [ops])
        except ValueError:
            notes.append("My edit instructions were malformed, so no file was produced.")
            continue
        name = os.path.splitext(src.name)[0] + "-updated.docx"
        dst = os.path.join(outdir, name)
        applied, problems = apply_docx_edits(src.path, ops, dst)
        files.append(OutFile(dst, name, DOCX_MIME))
        if problems:
            notes.append(f"{len(problems)} edit(s) could not be applied.")

    for m in FILE_RE.finditer(text):
        raw, body = m.group(1), m.group(2).strip("\n")
        name = safe_name(raw, "file.txt")
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if ext == ".pdf":
            name, ext = stem + ".docx", ".docx"
            notes.append("I can't make PDFs, so I made an editable .docx instead.")
        elif ext != ".docx" and ext not in TEXT_EXTS:
            name, ext = stem + ".txt", ".txt"
        dst = os.path.join(outdir, name)
        if ext == ".docx":
            markdown_to_docx(body, dst)
            files.append(OutFile(dst, name, DOCX_MIME))
        else:
            with open(dst, "w", encoding="utf-8") as f:
                f.write(body)
            files.append(OutFile(dst, name, TEXT_EXTS[ext]))

    clean = re.sub(r"\n{3,}", "\n\n", EDIT_RE.sub("", FILE_RE.sub("", text))).strip()
    if len(files) > MAX_FILES:
        notes.append(f"Only the first {MAX_FILES} files were sent.")
        files = files[:MAX_FILES]
    if notes:
        clean = (clean + "\n\n" + " ".join(notes)).strip()
    return clean or ("Done." if files else ""), files
