"""Write RTF and ODT files natively (no LibreOffice needed) from the same small Markdown subset as DOCX."""
import re
import zipfile
from xml.sax.saxutils import escape

HEADING = re.compile(r"^(#{1,4})\s+(.*)")
BULLET = re.compile(r"^\s*[-*•]\s+(.*)")
NUMBER = re.compile(r"^\s*(\d+)[.)]\s+(.*)")
BOLD = re.compile(r"(\*\*.+?\*\*)")


def blocks(md):
    """[(kind, level_or_number, text)] with kind in heading | bullet | number | para."""
    out = []
    for line in md.splitlines():
        if not line.strip():
            continue
        if m := HEADING.match(line):
            out.append(("heading", len(m.group(1)), m.group(2).strip()))
        elif m := BULLET.match(line):
            out.append(("bullet", 0, m.group(1)))
        elif m := NUMBER.match(line):
            out.append(("number", int(m.group(1)), m.group(2)))
        else:
            out.append(("para", 0, line.strip()))
    return out


def _runs(text):
    """[(is_bold, text)] from **bold** markers."""
    parts = []
    for chunk in BOLD.split(text):
        if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
            parts.append((True, chunk[2:-2]))
        elif chunk:
            parts.append((False, chunk))
    return parts


# ---------- RTF ----------
def _rtf_escape(text):
    out = []
    for ch in text:
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:
            code = ord(ch)
            if code > 0xFFFF:  # outside the BMP: a surrogate pair, each half written as a signed 16-bit number
                code -= 0x10000
                for half in (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)):
                    out.append(f"\\u{half - 65536}?")
            else:
                out.append(f"\\u{code - 65536 if code > 32767 else code}?")
    return "".join(out)


# A bullet is the Unicode escape for U+2022 (8226) with "?" as the fallback. Built from a backslash character
# so no tool or editor can rewrite the "\\u" escape into a literal character.
BULLET_PREFIX = "\\pard\\fi-300\\li600 " + chr(92) + "u8226?" + chr(92) + "tab "


def markdown_to_rtf(md):
    sizes = {1: 40, 2: 32, 3: 28, 4: 24}
    lines = [r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\fswiss Arial;}}\f0\fs24"]
    for kind, n, text in blocks(md):
        body = "".join((r"{\b " if b else "{") + _rtf_escape(t) + "}" for b, t in _runs(text))
        if kind == "heading":
            lines.append(r"\pard\sb200\sa100{\b\fs%d %s}\par" % (sizes.get(n, 24), _rtf_escape(text)))
        elif kind == "bullet":
            lines.append(BULLET_PREFIX + body + r"\par")
        elif kind == "number":
            lines.append(r"\pard\fi-300\li600 %d.\tab %s\par" % (n, body))
        else:
            lines.append(r"\pard\sa120 " + body + r"\par")
    lines.append("}")
    return "\n".join(lines)


# ---------- ODT ----------
NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
      'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
      'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
      'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"')
MANIFEST = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
            'manifest:version="1.2">'
            '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
            '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
            '</manifest:manifest>')


def _odt_inline(text):
    return "".join(f'<text:span text:style-name="B">{escape(t)}</text:span>' if b else escape(t) for b, t in _runs(text))


def markdown_to_odt(md, dst):
    body, items = [], []

    def flush():
        if items:
            body.append("<text:list>" + "".join(f"<text:list-item><text:p>{i}</text:p></text:list-item>"
                                                 for i in items) + "</text:list>")
            items.clear()

    for kind, n, text in blocks(md):
        if kind == "bullet":
            items.append(_odt_inline(text))
            continue
        flush()
        if kind == "heading":
            body.append(f'<text:h text:outline-level="{min(n, 4)}">{escape(text)}</text:h>')
        elif kind == "number":
            body.append(f"<text:p>{n}. {_odt_inline(text)}</text:p>")
        else:
            body.append(f"<text:p>{_odt_inline(text)}</text:p>")
    flush()
    content = ('<?xml version="1.0" encoding="UTF-8"?>'
               f'<office:document-content {NS} office:version="1.2">'
               '<office:automatic-styles><style:style style:name="B" style:family="text">'
               '<style:text-properties fo:font-weight="bold"/></style:style></office:automatic-styles>'
               f'<office:body><office:text>{"".join(body)}</office:text></office:body></office:document-content>')
    with zipfile.ZipFile(dst, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text")  # first and uncompressed
        z.writestr("META-INF/manifest.xml", MANIFEST, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
