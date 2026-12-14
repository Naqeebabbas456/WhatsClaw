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
