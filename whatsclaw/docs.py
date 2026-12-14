"""Read documents the user sends (DOCX, PDF, plain text) into text a model can use."""
import os

MAX_CHARS = 60000
TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".yaml", ".yml", ".py",
             ".js", ".ts", ".java", ".c", ".cpp", ".go", ".rs", ".sh", ".tex", ".log", ".rtf"}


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

    return "\n\n".join((page.extract_text() or "").strip() for page in PdfReader(path).pages).strip()


def extract_text(path):
    """Return (text, note). `text` is '' when nothing could be extracted."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".docx":
            text, note = numbered_docx_text(path), "paragraphs are numbered [n] so edits can target them"
        elif ext == ".pdf":
            text, note = pdf_text(path), ""
        elif ext in TEXT_EXTS:
            with open(path, encoding="utf-8", errors="replace") as f:
                text, note = f.read(), ""
        else:
            return "", f"unsupported file type {ext or '(none)'}"
    except Exception as e:  # noqa: BLE001  (corrupt/encrypted files)
        return "", f"could not read file ({type(e).__name__})"
    if len(text) > MAX_CHARS:
        text, note = text[:MAX_CHARS], (note + "; " if note else "") + f"truncated to {MAX_CHARS} characters"
    return text, note
