"""Readers that turn many document types into plain text a model can use.

Every reader returns text or raises ReadError with a message that is safe to show the user.
Nothing here executes a file: macros, scripts and links inside documents are only read as text.
"""
import csv  # noqa: F401  (kept for readers that may need it)
import datetime
import email
import io
import posixpath
import re
import xml.etree.ElementTree as ET
from email import policy
from html.parser import HTMLParser

from . import filetypes as ft


class ReadError(Exception):
    pass


MAX_SHEET_ROWS = 2000
MAX_SHEET_COLS = 60
ZIP_LIST_LIMIT = 200
ZIP_TEXT_BUDGET = 40000
ZIP_MEMBER_TEXT_MAX = 200 * 1024


def _guard(fn):
    """Turn library and archive errors into ReadError."""
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except ReadError:
            raise
        except ft.UnsafeArchive as e:
            raise ReadError(f"unsafe archive: {e}") from e
        except Exception as e:  # noqa: BLE001  (corrupt files raise anything)
            raise ReadError(f"could not read file ({type(e).__name__})") from e
    wrapper.__name__ = fn.__name__
    return wrapper


# ---------- spreadsheets ----------
def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    return re.sub(r"[\t\r\n]+", " ", str(v))


def _sheet_block(title, rows, hidden=False):
    from openpyxl.utils import get_column_letter

    head = f"## Sheet: {title}" + (" (hidden)" if hidden else "")
    width = max((len(r) for _, r in rows), default=0)
    if not rows:
        return head + "\n(empty)"
    lines = [head, "cols\t" + "\t".join(get_column_letter(i + 1) for i in range(width))]
    lines += [f"r{n}\t" + "\t".join(_cell(v) for v in vals) for n, vals in rows]
    return "\n".join(lines)


@_guard
def xlsx_text(path):
    import openpyxl

    # file objects, not paths: openpyxl refuses a path whose extension it does not know (a renamed file)
    fv, ff = open(path, "rb"), open(path, "rb")
    values = openpyxl.load_workbook(fv, read_only=True, data_only=True)
    formulas = openpyxl.load_workbook(ff, read_only=True, data_only=False)
    try:
        blocks = []
        for ws_v, ws_f in zip(values.worksheets, formulas.worksheets):
            rows, truncated = [], False
            for n, (rv, rf) in enumerate(zip(ws_v.iter_rows(values_only=True),
                                             ws_f.iter_rows(values_only=True)), 1):
                if n > MAX_SHEET_ROWS:
                    truncated = True
                    break
                cells = []
                for v, f in zip(rv[:MAX_SHEET_COLS], rf[:MAX_SHEET_COLS]):
                    # a formula that was never calculated has no cached value: show the formula
                    cells.append(f if v is None and isinstance(f, str) and f.startswith("=") else v)
                while cells and cells[-1] in (None, ""):
                    cells.pop()
                if cells:
                    rows.append((n, cells))
            block = _sheet_block(ws_v.title, rows, getattr(ws_v, "sheet_state", "visible") != "visible")
            if truncated:
                block += f"\n... (only the first {MAX_SHEET_ROWS} rows are shown)"
            blocks.append(block)
        return "\n\n".join(blocks)
    finally:
        values.close()
        formulas.close()
        fv.close()
        ff.close()


# ---------- presentations ----------
def pptx_paragraphs(slide):
    """Every text paragraph on a slide in a fixed order (shapes, groups, then table cells).

    The same order is used for reading and for editing, so "[3.5]" always means slide 3, paragraph 5.
    """
    from pptx.shapes.group import GroupShape

    out = []

    def walk(shape):
        if isinstance(shape, GroupShape):
            for s in shape.shapes:
                walk(s)
        elif getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    out.extend(cell.text_frame.paragraphs)
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            out.extend(shape.text_frame.paragraphs)

    for shape in slide.shapes:
        walk(shape)
    return out


@_guard
def pptx_text(path):
    from pptx import Presentation

    prs = Presentation(path)
    out = []
    for n, slide in enumerate(prs.slides, 1):
        out.append(f"## Slide {n}")
        for i, p in enumerate(pptx_paragraphs(slide)):
            if p.text.strip():
                out.append(f"[{n}.{i}] {p.text}")
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                out.append(f"Notes: {notes}")
    return "\n".join(out)


# ---------- OpenDocument ----------
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _odf_inline(el):
    parts = [el.text or ""]
    for ch in el:
        t = _local(ch.tag)
        if t == "s":
            parts.append(" " * min(int(next(iter(ch.attrib.values()), "1") or 1), 80))
        elif t == "tab":
            parts.append("\t")
        elif t == "line-break":
            parts.append("\n")
        else:
            parts.append(_odf_inline(ch))
        parts.append(ch.tail or "")
    return "".join(parts)


def _attr(el, name):
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return None


@_guard
def odf_text(path, kind):
    with ft.open_zip(path) as zf:
        root = ET.fromstring(ft.read_member(zf, "content.xml"))
    out, slide = [], [0]

    def sheet(table):
        out.append(f"## Sheet: {_attr(table, 'name') or ''}")
        for row in table.iter():
            if _local(row.tag) != "table-row":
                continue
            cells = []
            for c in row:
                if _local(c.tag) not in ("table-cell", "covered-table-cell"):
                    continue
                text = "\n".join(_odf_inline(p) for p in c if _local(p.tag) == "p")
                rep = min(int(_attr(c, "number-columns-repeated") or 1), 3 if not text else 50)
                cells += [re.sub(r"[\t\r\n]+", " ", text)] * rep
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                out.append("\t".join(cells[:MAX_SHEET_COLS]))

    def walk(el):
        t = _local(el.tag)
        if t == "table" and kind == "ods":
            sheet(el)
        elif t in ("h", "p"):
            text = _odf_inline(el).strip()
            if text:
                out.append(text)
        elif t == "page" and kind == "odp":
            slide[0] += 1
            out.append(f"## Slide {slide[0]}")
            for ch in el:
                walk(ch)
        else:
            for ch in el:
                walk(ch)

    walk(root)
    return "\n".join(out)


# ---------- RTF ----------
_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "headerl", "headerr",
             "footerl", "footerr", "footnote", "themedata", "colorschememapping", "latentstyles",
             "datastore", "generator", "listtable", "listoverridetable", "rsidtbl", "xmlnstbl", "object"}


def rtf_text(data):
    s = data.decode("latin-1") if isinstance(data, bytes) else data
    out, stack, skipping, uc, pending = [], [], False, 1, 0
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "{":
            stack.append((skipping, uc))
            i += 1
        elif c == "}":
            skipping, uc = stack.pop() if stack else (False, 1)
            i += 1
        elif c == "\\":
            nxt = s[i + 1] if i + 1 < n else ""
            if nxt in "\\{}":
                if not skipping and not pending:
                    out.append(nxt)
                pending = max(pending - 1, 0) if pending else 0
                i += 2
            elif nxt == "'":
                if not skipping and not pending:
                    try:
                        out.append(bytes([int(s[i + 2:i + 4], 16)]).decode("cp1252", "replace"))
                    except ValueError:
                        pass
                pending = max(pending - 1, 0) if pending else 0
                i += 4
            elif nxt == "*":
                skipping = True
                i += 2
            elif nxt == "~":
                out.append(" " if not skipping else "")
                i += 2
            elif nxt.isalpha():
                m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", s[i:i + 40])
                word, param = m.group(1), m.group(2)
                i += m.end()
                if word in _RTF_SKIP:
                    skipping = True
                elif word == "uc" and param:
                    uc = int(param)
                elif word == "u" and param and not skipping:
                    code = int(param)
                    out.append(chr(code + 65536 if code < 0 else code))
                    pending = uc
                elif word in ("par", "line", "sect", "page") and not skipping:
                    out.append("\n")
                elif word == "tab" and not skipping:
                    out.append("\t")
                elif word in ("cell", "row") and not skipping:
                    out.append("\t" if word == "cell" else "\n")
            else:
                i += 2
        elif c in "\r\n":
            i += 1
        else:
            if not skipping:
                if pending:
                    pending -= 1
                else:
                    out.append(c)
            i += 1
    text = "".join(out)
    try:  # \u escapes write characters outside the BMP as two halves; join them back into one character
        text = text.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        pass
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---------- HTML ----------
class _Text(HTMLParser):
    BLOCKS = {"p", "div", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table",
              "ul", "ol", "blockquote", "pre", "header", "footer", "li"}
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def newline(self):
        if self.out and not "".join(self.out[-2:]).endswith("\n"):
            self.out.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCKS:
            self.newline()
            if tag == "li":
                self.out.append("- ")
            elif tag[0] == "h" and len(tag) == 2:
                self.out.append("#" * int(tag[1]) + " ")
        elif tag in ("td", "th"):
            self.out.append("\t")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCKS:
            self.newline()

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_text(data):
    s = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    p = _Text()
    p.feed(s)
    p.close()
    text = re.sub(r"[ \r\f\v]+", " ", "".join(p.out))
    text = re.sub(r" ?\t ?", "\t", re.sub(r" ?\n ?", "\n", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---------- EPUB ----------
@_guard
def epub_text(path):
    with ft.open_zip(path) as zf:
        opf_path = None
        try:
            container = ET.fromstring(ft.read_member(zf, "META-INF/container.xml"))
            for el in container.iter():
                if _local(el.tag) == "rootfile" and _attr(el, "full-path"):
                    opf_path = _attr(el, "full-path")
                    break
        except (KeyError, ET.ParseError):
            pass
        order = []
        if opf_path and ft.safe_member_name(opf_path):
            opf = ET.fromstring(ft.read_member(zf, opf_path))
            manifest = {_attr(e, "id"): _attr(e, "href") for e in opf.iter() if _local(e.tag) == "item"}
            base = posixpath.dirname(opf_path)
            for e in opf.iter():
                if _local(e.tag) == "itemref" and manifest.get(_attr(e, "idref")):
                    order.append(posixpath.normpath(posixpath.join(base, manifest[_attr(e, "idref")])))
        if not order:
            order = sorted(n for n in zf.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")))
        names = set(zf.namelist())
        parts = []
        for n, name in enumerate((x for x in order if x in names and ft.safe_member_name(x)), 1):
            text = html_text(ft.read_member(zf, name))
            if text:
                parts.append(f"## Chapter {n}\n{text}")
            if sum(len(p) for p in parts) > 400000:
                break
        return "\n\n".join(parts)


# ---------- e-mail ----------
@_guard
def eml_text(path):
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=policy.default)
    head = [f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Date", "Subject") if msg[h]]
    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        content = body.get_content()
        text = html_text(content) if body.get_content_type() == "text/html" else content
    names = [p.get_filename() or "(unnamed)" for p in msg.iter_attachments()]
    out = "\n".join(head) + "\n\n" + text.strip()
    if names:
        out += "\n\nAttachments (not opened): " + ", ".join(names[:30])
    return out.strip()


# ---------- zip ----------
@_guard
def zip_text(path):
    out, budget = [], ZIP_TEXT_BUDGET
    with ft.open_zip(path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        out.append(f"Archive with {len(infos)} file(s):")
        for i in infos[:ZIP_LIST_LIMIT]:
            out.append(f"  {i.filename} ({i.file_size} bytes)")
        if len(infos) > ZIP_LIST_LIMIT:
            out.append(f"  ... and {len(infos) - ZIP_LIST_LIMIT} more")
        for i in infos:
            ext = posixpath.splitext(i.filename)[1].lower()
            if ext not in ft.TEXT_EXTS or not ft.safe_member_name(i.filename) or budget <= 0:
                continue
            if i.file_size > ZIP_MEMBER_TEXT_MAX:
                continue
            try:
                text = ft.read_member(zf, i.filename, ZIP_MEMBER_TEXT_MAX).decode("utf-8", "replace")
            except ft.UnsafeArchive:
                continue
            text = text[:budget]
            budget -= len(text)
            out += ["", f"--- {i.filename} ---", text]
    out.append("\n(Files inside the archive are only listed or shown as text; nothing was extracted or run.)")
    return "\n".join(out)
