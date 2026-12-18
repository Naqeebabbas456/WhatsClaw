"""Read documents the user sends (DOCX, PDF, plain text) into text a model can use."""
import os

MAX_CHARS = 60000


def docx_paragraphs(path):
    """Every paragraph in document order (body and table cells) as python-docx Paragraphs."""
    import docx
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    d = docx.Document(path)
    return d, [Paragraph(p, d) for p in d.element.body.iter(qn("w:p"))]


def numbered_docx_text(path):
    """'[n] text' for each non-empty paragraph; n is the stable index used by edit operations."""
    _, paras = docx_paragraphs(path)
    return "\n".join(f"[{i}] {p.text}" for i, p in enumerate(paras) if p.text.strip())


def pdf_text(path):
    from pypdf import PdfReader

    from .readers import ReadError

    reader = PdfReader(path)
    if reader.is_encrypted:
        try:
            ok = reader.decrypt("")
        except Exception:  # noqa: BLE001
            ok = 0
        if not ok:
            raise ReadError("this PDF is password protected; send an unlocked copy")
    return "\n\n".join((page.extract_text() or "").strip() for page in reader.pages).strip()


BINARY_CLAIMS = {".docx", ".xlsx", ".pptx", ".pdf", ".odt", ".ods", ".odp", ".epub", ".doc", ".xls", ".ppt"}
HARD_MAX = 3000000   # never hold more than this many characters of one document


def extract_full(path, name=None, mime=None):
    """Return (text, note) for the whole document (up to HARD_MAX). `text` is '' when unreadable."""
    from . import filetypes as ft
    from . import readers as rd

    try:
        det = ft.sniff(path, name, mime)
        ext = (det.ext or os.path.splitext(name or path)[1]).lower()
        claimed = os.path.splitext(name or path)[1].lower()
        note = ""
        if det.encrypted:
            return "", "this file is password protected; send an unlocked copy"
        if det.kind in ("text", "unknown") and claimed in BINARY_CLAIMS:
            return "", f"could not read file (not a valid {claimed[1:].upper()})"
        if det.kind == "docx":
            text, note = numbered_docx_text(path), "paragraphs are numbered [n] so edits can target them"
        elif det.kind == "pdf":
            text = pdf_text(path)
            if not text:  # no text layer: probably a scan
                from .ocr import ocr_pdf

                text = ocr_pdf(path)
                note = "text read by OCR from the first pages; it may contain mistakes" if text else ""
                if not text:
                    return "", "no text layer found (probably a scanned PDF)"
        elif det.kind == "xlsx":
            text, note = rd.xlsx_text(path), "cells are shown as rows r<n> with columns A, B, C..."
        elif det.kind == "pptx":
            text, note = rd.pptx_text(path), "paragraphs are numbered [slide.n] so edits can target them"
        elif det.kind in ("odt", "ods", "odp"):
            text = rd.odf_text(path, det.kind)
        elif det.kind == "rtf":
            with open(path, "rb") as f:
                text = rd.rtf_text(f.read(ft.MAX_MEMBER_READ))
        elif det.kind == "html":
            with open(path, "rb") as f:
                text = rd.html_text(f.read(ft.MAX_MEMBER_READ))
        elif det.kind == "epub":
            text = rd.epub_text(path)
        elif det.kind == "eml":
            text = rd.eml_text(path)
        elif det.kind == "zip":
            text = rd.zip_text(path)
        elif det.kind == "text":
            with open(path, "rb") as f:
                text = f.read(ft.MAX_MEMBER_READ).decode("utf-8", "replace")
        elif det.kind == "legacy":
            from . import office

            if not office.available():
                return "", (f"old Office format ({ext or 'binary'}); it needs LibreOffice to read. "
                            "Send it as DOCX, XLSX, PPTX or PDF instead")
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                try:
                    converted = office.convert(path, det.legacy_target, tmp)
                except office.ConvertError as e:
                    return "", f"old Office format ({ext or 'binary'}) could not be converted: {e}"
                text, inner = extract_full(converted)
            note = "converted from an old Office format, so the layout may differ; " + inner if text else inner
            return text[:HARD_MAX], note
        elif det.kind == "image":
            return "", "this is an image, not a document"
        else:
            return "", f"unsupported file type {ext or '(none)'}"
    except rd.ReadError as e:
        return "", str(e)
    except Exception as e:  # noqa: BLE001  (corrupt/encrypted files)
        return "", f"could not read file ({type(e).__name__})"
    return text[:HARD_MAX], note


def extract_text(path, name=None, mime=None, limit=MAX_CHARS):
    """Return (text, note), cut to `limit` characters. `text` is '' when nothing could be extracted."""
    text, note = extract_full(path, name, mime)
    if len(text) > limit:
        text, note = text[:limit], (note + "; " if note else "") + f"truncated to {limit} characters"
    return text, note


# ---------- writing documents ----------
import copy  # noqa: E402
import re  # noqa: E402


def _set_text(par, text):
    """Replace a paragraph's text but keep the formatting of its first run."""
    from docx.oxml.ns import qn

    for h in par._element.findall(qn("w:hyperlink")):
        par._element.remove(h)
    runs = par.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._element.getparent().remove(r._element)
    else:
        par.add_run(text)


def apply_docx_edits(src, ops, dst):
    """Apply edit operations to a copy of `src`, keeping the original layout and styles.

    ops: [{"op": "replace"|"insert_after"|"delete", "index": n, "text": "..."}], where n is the
    [n] number from numbered_docx_text(). Returns (applied_count, [problems]).
    """
    from docx.text.paragraph import Paragraph

    d, paras = docx_paragraphs(src)
    applied, problems, last_insert = 0, [], {}
    for op in ops:
        try:
            i, kind = int(op["index"]), op["op"]
            if i < 0:
                raise IndexError(i)
            par = paras[i]
            if kind == "replace":
                _set_text(par, str(op["text"]))
            elif kind == "delete":
                par._element.getparent().remove(par._element)
            elif kind == "insert_after":
                new = copy.deepcopy(par._element)
                anchor = last_insert.get(i, par._element)  # keep consecutive inserts in order
                anchor.addnext(new)
                last_insert[i] = new
                _set_text(Paragraph(new, par._parent), str(op["text"]))
            else:
                raise ValueError(f"unknown op {kind!r}")
            applied += 1
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as e:
            problems.append(f"{op!r}: {type(e).__name__}")
    d.save(dst)
    return applied, problems


def _add_inline(par, text):
    for chunk in re.split(r"(\*\*.+?\*\*)", text):
        if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
            par.add_run(chunk[2:-2]).bold = True
        elif chunk:
            par.add_run(chunk)


def markdown_to_docx(md, dst):
    """Small Markdown subset -> DOCX: #..#### headings, -/* bullets, 1. numbers, **bold**."""
    import docx

    d = docx.Document()
    for line in md.splitlines():
        if not line.strip():
            continue
        if m := re.match(r"^(#{1,4})\s+(.*)", line):
            d.add_heading(m.group(2).strip(), level=len(m.group(1)))
        elif m := re.match(r"^\s*[-*•]\s+(.*)", line):
            _add_inline(d.add_paragraph(style="List Bullet"), m.group(1))
        elif m := re.match(r"^\s*\d+[.)]\s+(.*)", line):
            _add_inline(d.add_paragraph(style="List Number"), m.group(1))
        else:
            _add_inline(d.add_paragraph(), line.strip())
    d.save(dst)
