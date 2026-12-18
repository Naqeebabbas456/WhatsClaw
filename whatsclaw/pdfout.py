"""Write PDF files natively (no LibreOffice needed) from the same small Markdown subset as DOCX.

Uses fpdf2 with bundled Noto fonts (SIL Open Font License, see fonts/OFL.txt): Noto Sans for Latin, Greek
and Cyrillic, and Noto Naskh Arabic for Arabic, Urdu and Persian. With uharfbuzz installed, right-to-left
text is shaped and ordered correctly. Without it the text still comes out, but Arabic-script letters stay
unjoined, so `shaping_available()` lets callers say so.
"""
import os
import unicodedata

from .formats import blocks

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
FILES = {
    ("Sans", ""): "NotoSans-Regular.ttf",
    ("Sans", "B"): "NotoSans-Bold.ttf",
    ("Naskh", ""): "NotoNaskhArabic-Regular.ttf",
    ("Naskh", "B"): "NotoNaskhArabic-Bold.ttf",
}
SIZES = {1: 20, 2: 16, 3: 14, 4: 12}
MAX_BLOCKS = 5000  # a runaway answer shouldn't build a thousand-page file


class PdfUnavailable(Exception):
    """fpdf2 or a bundled font is missing, so a PDF can't be written here."""


def shaping_available():
    try:
        import uharfbuzz  # noqa: F401
        return True
    except ImportError:
        return False


def is_rtl(text):
    """True when the first letter in `text` is written right to left (Arabic, Urdu, Hebrew...).

    This is the Unicode bidirectional algorithm's own rule for a paragraph's direction, and it's the rule the
    PDF library uses to order the text, so alignment and ordering always agree.
    """
    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind in ("R", "AL"):
            return True
        if kind == "L":
            return False
    return False


def _new_pdf():
    try:
        from fpdf import FPDF
    except ImportError as e:
        raise PdfUnavailable("fpdf2 isn't installed") from e
    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, margin=18)
    for (family, style), name in FILES.items():
        path = os.path.join(FONT_DIR, name)
        if not os.path.isfile(path):
            raise PdfUnavailable(f"font file missing: {name}")
        pdf.add_font(family, style, path)
    if shaping_available():
        pdf.set_text_shaping(True)
    pdf.set_title("")
    return pdf


def _paragraph(pdf, text, size, rtl, indent=0, bold=False, after=2):
    left = pdf.l_margin
    width = pdf.w - pdf.l_margin - pdf.r_margin - indent
    # Naskh letters are drawn smaller than Latin ones at the same point size, so right-to-left text gets a bump.
    family, other, size = ("Naskh", "Sans", size * 1.2) if rtl else ("Sans", "Naskh", size)
    pdf.set_fallback_fonts([other])
    pdf.set_font(family, "B" if bold else "", size)
    pdf.set_x(left if rtl else left + indent)
    pdf.multi_cell(width, size * 0.5, text.replace("**", "") if bold else text, align="R" if rtl else "L",
                   markdown=not bold, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(after)


def markdown_to_pdf(md, dst):
    """Write `md` (headings, bullets, numbered lines, **bold**, paragraphs) to a PDF file at `dst`."""
    pdf = _new_pdf()
    pdf.add_page()
    items = blocks(md)[:MAX_BLOCKS]
    for kind, n, text in items:
        rtl = is_rtl(text)
        if kind == "heading":
            pdf.ln(2)
            _paragraph(pdf, text, SIZES.get(n, 12), rtl, bold=True, after=2)
        elif kind == "bullet":
            _paragraph(pdf, "•  " + text, 11, rtl, indent=4)
        elif kind == "number":
            _paragraph(pdf, f"{n}.  " + text, 11, rtl, indent=4)
        else:
            _paragraph(pdf, text, 11, rtl, after=3)
    if not items:
        pdf.set_font("Sans", "", 11)
        pdf.cell(0, 6, " ")
    pdf.output(dst)
