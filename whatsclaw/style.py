"""How replies are written and shown on WhatsApp.

WhatsApp draws only its own light styling (*bold*, _italic_, ~strike~, `code`, "- " lists, "> " quotes).
It does not draw Markdown headings, **double asterisks**, tables or [links](url). Models write Markdown by
habit, so two things work together:

* FORMAT / VOICE: the rules every agent is given, so it writes WhatsApp style in the first place.
* to_whatsapp(): a safety net that fixes the Markdown that slips through, so no stray # or ** reaches the user.

split_message() cuts a long reply at paragraph breaks instead of in the middle of a word.
"""
import re

# ---------- what the agent is told ----------

VOICE = (
    "You are a helpful personal assistant chatting on WhatsApp. Reply in the language the user writes in, "
    "in simple plain words. Lead with the answer in the first line. Keep it short: 1 to 3 lines per "
    "paragraph, a blank line between paragraphs, at most 5 bullets, usually under 1000 characters. Use "
    "*bold* sparingly for the few words that matter, and at most one emoji per section as a marker. If an "
    "answer needs more room, give the short version first and offer a file. "
    "When the user wants to understand something, explain it like a friend: one plain sentence, then a small "
    "real-life story or everyday comparison (a kitchen, a bus ride, a shop), then 2 or 3 key points, then "
    "offer to go deeper. "
)

FORMAT = (
    "In chat messages (not inside files) use only WhatsApp styling: *bold*, _italic_, ~strike~, `inline code`, "
    "``` for code blocks, '- ' bullets, '1. ' numbers and '> ' quotes. Never use # headings, **double "
    "asterisks**, tables, HTML, horizontal rules or [text](url) links: write a heading as *bold* on its own "
    "line and write a link as the bare URL. "
    "WhatsApp has no buttons and many people dislike typing. When you need an answer, ask ONE question at a "
    "time, offer numbered choices ('Reply 1, 2 or 3') or 'Reply yes or no', say which one you recommend, and "
    "put the question last, on its own line. The user can also answer with a voice note. "
)

# ---------- Markdown -> WhatsApp ----------

_FENCE = re.compile(r"```[^\n]*\n.*?(?:```|\Z)", re.S)
_INLINE = re.compile(r"`[^`\n]+`")
_HOLD = re.compile("\x00(\\d+)\x00")

_HR = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[*+•]\s+")
_NUMBER = re.compile(r"^(\s*)(\d{1,2})\)\s+")
_QUOTE = re.compile(r"^(\s*)>(?=[^\s>])")
_TASK = re.compile(r"^(\s*)- \[([ xX])\]\s+")
_SEPARATOR = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")

_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*([^)\s]+)[^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
_BOLD3 = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_BOLD_US = re.compile(r"(?<![\w_])__(?=\S)(.+?)(?<=\S)__(?![\w_])")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")

_DONE = "\N{WHITE HEAVY CHECK MARK}"
_OPEN = "\N{WHITE LARGE SQUARE}"


def _cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def _strong(cell):
    return cell if _HOLD.fullmatch(cell) else f"**{cell}**"  # a cell that is only inline code stays plain


def _table(lines):
    """A Markdown table as a list: one bullet per row for two columns, a small block per row for more."""
    head = _cells(lines[0])
    rows = [_cells(x) for x in lines[2:]]
    out = []
    for row in rows:
        row = row + [""] * (len(head) - len(row))
        if len(head) == 2:
            out.append(f"- {_strong(row[0])}: {row[1]}" if row[0] else f"- {row[1]}")
            continue
        out.append(_strong(row[0]) if row[0] else "")
        for name, value in zip(head[1:], row[1:]):
            if value:
                out.append(f"- {name}: {value}" if name else f"- {value}")
        out.append("")
    return out


def _tables(lines):
    out, i = [], 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and _SEPARATOR.match(lines[i + 1]) \
                and "-" in lines[i + 1] and "|" in lines[i + 1]:
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            out.extend(_table(lines[i:j]))
            i = j
        else:
            out.append(lines[i])
            i += 1
    return out


def _plain(text):
    return re.sub(r"[*_~]+", "", text).strip()


def _inline(line):
    line = _IMAGE.sub(lambda m: m.group(2), line)

    def link(m):
        label, url = m.group(1).strip(), m.group(2)
        return url if label == url or label.startswith(("http://", "https://")) else f"{label} ({url})"

    line = _LINK.sub(link, line)
    line = _BOLD3.sub(r"*\1*", line)
    line = _BOLD.sub(r"*\1*", line)
    line = _BOLD_US.sub(r"*\1*", line)
    line = _STRIKE.sub(r"~\1~", line)
    return re.sub(r"<br\s*/?>", "\n", line, flags=re.I)


def to_whatsapp(text):
    """Turn Markdown into what WhatsApp can draw. Code is left alone and running it twice changes nothing."""
    if not text:
        return text
    held = []

    def keep(piece):
        held.append(piece)
        return f"\x00{len(held) - 1}\x00"

    def fence(m):
        block = m.group(0)
        body = block.split("\n", 1)[1] if "\n" in block else ""
        body = body[:-3] if body.endswith("```") else body
        return keep("```\n" + body.rstrip("\n") + "\n```")

    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = _FENCE.sub(fence, text)
    text = _INLINE.sub(lambda m: keep(m.group(0)), text)

    out = []
    for line in _tables(text.split("\n")):
        if _HR.match(line):
            out.append("")
            continue
        m = _HEADING.match(line)
        if m:
            if out and out[-1].strip():
                out.append("")
            out.append(f"*{_plain(_inline(m.group(1)))}*")
            continue
        line = _TASK.sub(lambda t: f"{t.group(1)}- {_OPEN if t.group(2) == ' ' else _DONE} ", line)
        line = _BULLET.sub(r"\1- ", line)
        line = _NUMBER.sub(r"\1\2. ", line)
        line = _QUOTE.sub(r"\1> ", line)
        out.append(_inline(line).rstrip())

    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")
    return _HOLD.sub(lambda m: held[int(m.group(1))], text)


# ---------- long replies ----------

def _blocks(text):
    """Paragraphs. A blank line inside a code block does not end the paragraph."""
    blocks, cur, inside = [], [], False
    for line in text.split("\n"):
        if line.count("```") % 2:
            inside = not inside
        if not line.strip() and not inside:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _hard(line, size):
    """A single line longer than a message, cut at a space when there is one."""
    pieces = []
    while len(line) > size:
        cut = line.rfind(" ", 0, size)
        cut = cut if cut > size // 2 else size
        pieces.append(line[:cut].rstrip())
        line = line[cut:].lstrip()
    return pieces + [line]


def _split_block(block, limit):
    if len(block) <= limit:
        return [block]
    out, cur, size, inside = [], [], 0, False
    lines = [p for line in block.split("\n") for p in _hard(line, limit - 8)]
    for line in lines:
        reserve = 4 if inside else 0  # room to close a code block that is cut here
        if cur and size + len(line) + 1 + reserve > limit:
            out.append("\n".join(cur) + ("\n```" if inside else ""))
            cur, size = (["```"], 4) if inside else ([], 0)
        cur.append(line)
        size += len(line) + 1
        if line.count("```") % 2:
            inside = not inside
    if cur:
        out.append("\n".join(cur))
    return out


def split_message(text, limit=4000):
    """Pieces of at most `limit` characters, cut between paragraphs where possible."""
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for block in _blocks(text):
        for piece in _split_block(block, limit):
            if not cur:
                cur = piece
            elif len(cur) + 2 + len(piece) <= limit:
                cur += "\n\n" + piece
            else:
                chunks.append(cur)
                cur = piece
    if cur:
        chunks.append(cur)
    return chunks or [text[:limit]]
