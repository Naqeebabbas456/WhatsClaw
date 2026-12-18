"""Create and edit PPTX files from the model's instructions."""
import re

from .readers import pptx_paragraphs


def _set_paragraph_text(par, text):
    """Replace a paragraph's text but keep the formatting of its first run."""
    from pptx.oxml.ns import qn

    for tag in ("a:br", "a:fld"):
        for el in par._p.findall(qn(tag)):
            par._p.remove(el)
    runs = par.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        par.add_run().text = text


def parse_slides(md):
    """[{title, lines:[(level, text)], notes}] from Markdown: '#'/'##' starts a slide, '-' makes bullets."""
    slides, cur = [], None
    for line in md.splitlines():
        if re.match(r"^#{1,2}\s+\S", line):
            cur = {"title": re.sub(r"^#{1,2}\s+", "", line).strip(), "lines": [], "notes": []}
            slides.append(cur)
        elif not line.strip():
            continue
        else:
            if cur is None:
                cur = {"title": "", "lines": [], "notes": []}
                slides.append(cur)
            if re.match(r"^\s*notes?:\s*", line, re.I):
                cur["notes"].append(re.sub(r"^\s*notes?:\s*", "", line, flags=re.I))
                continue
            m = re.match(r"^(\s*)[-*•]\s+(.*)", line)
            level = min(len(m.group(1)) // 2, 4) if m else 0
            cur["lines"].append((level, (m.group(2) if m else line.strip())))
    return slides


def _fill(slide, title, lines, notes):
    if slide.shapes.title is not None:
        slide.shapes.title.text = title
    body = next((p for p in slide.placeholders if p.placeholder_format.idx == 1), None)
    if body is not None and lines:
        tf = body.text_frame
        tf.text = lines[0][1]
        tf.paragraphs[0].level = lines[0][0]
        for level, text in lines[1:]:
            par = tf.add_paragraph()
            par.text = text
            par.level = level
    if notes:
        slide.notes_slide.notes_text_frame.text = "\n".join(notes)


def markdown_to_pptx(md, dst):
    from pptx import Presentation

    prs = Presentation()
    slides = parse_slides(md) or [{"title": "", "lines": [], "notes": []}]
    for n, s in enumerate(slides):
        title_slide = n == 0 and s["title"] and len(s["lines"]) <= 1 and len(slides) > 1
        layout = prs.slide_layouts[0 if title_slide else 1]
        slide = prs.slides.add_slide(layout)
        if title_slide:
            slide.shapes.title.text = s["title"]
            if s["lines"] and len(slide.placeholders) > 1:
                slide.placeholders[1].text = s["lines"][0][1]
            if s["notes"]:
                slide.notes_slide.notes_text_frame.text = "\n".join(s["notes"])
        else:
            _fill(slide, s["title"], s["lines"], s["notes"])
    prs.save(dst)


def apply_pptx_edits(src, ops, dst):
    """ops: replace (slide, index, text) / add_slide (title, bullets, notes) / delete_slide (slide)."""
    from pptx import Presentation

    prs = Presentation(src)
    applied, problems = 0, []
    for op in ops:
        try:
            kind = op["op"]
            if kind == "replace":
                n, i = int(op["slide"]), int(op["index"])
                if n < 1 or i < 0:
                    raise IndexError(n)
                _set_paragraph_text(pptx_paragraphs(prs.slides[n - 1])[i], str(op["text"]))
            elif kind == "add_slide":
                slide = prs.slides.add_slide(prs.slide_layouts[1])
                bullets = [(0, str(b)) for b in op.get("bullets", [])]
                _fill(slide, str(op.get("title", "")), bullets, [str(op["notes"])] if op.get("notes") else [])
            elif kind == "delete_slide":
                n = int(op["slide"])
                if n < 1 or n > len(prs.slides):
                    raise IndexError(n)
                ids = prs.slides._sldIdLst
                sld = list(ids)[n - 1]
                prs.part.drop_rel(sld.rId)
                ids.remove(sld)
            else:
                raise ValueError(f"unknown op {kind!r}")
            applied += 1
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as e:
            problems.append(f"{op!r}: {type(e).__name__}")
    prs.save(dst)
    return applied, problems
