"""Look at Claude Code's own saved sessions so a chat can resume one and show a short recap.

Claude Code keeps every conversation as <id>.jsonl under ~/.claude/projects/<folder>/. This module only reads
those files: it never writes, never follows links, and never opens a path someone typed (only ids that look like
ids are looked up, by listing the folders itself). Anything that looks like a key or token is masked before
text from a session is shown.
"""
import json
import os
import re
import stat
from collections import namedtuple

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ID_PART_RE = re.compile(r"^[0-9a-f][0-9a-f-]{7,35}$")  # a whole id, or the start of one (at least 8 characters)
MIN_PREFIX = 8
TAIL_BYTES = 1_000_000        # how much of the end of a file is read to find the last messages
LIST_TAIL_BYTES = 250_000     # a smaller look, for listings of many sessions
RECAP_CHARS = 300
LONG_BYTES = 1_500_000        # a session file this big is a long conversation: replies will use more of the limit

Info = namedtuple("Info", "id path mtime size")

_NOISE = ("<command-", "<local-command", "<system-reminder", "<user-prompt-submit-hook", "<bash-")
_MASKS = [re.compile(p) for p in (
    r"sk-ant-[A-Za-z0-9_\-]{8,}", r"sk-[A-Za-z0-9_\-]{20,}", r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}", r"xox[abprs]-[A-Za-z0-9-]{10,}", r"AIza[0-9A-Za-z_\-]{30,}", r"sk_(?:live|test)_[A-Za-z0-9]{16,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)\b(?:api[_-]?key|token|secret|passw(?:or)?d)\b\s*[:=]\s*\S+",
)]


def is_uuid(text):
    return bool(UUID_RE.match((text or "").strip().lower()))


def looks_like_id(text):
    """A whole session id or the start of one: 8 to 36 characters of hex and dashes."""
    return bool(ID_PART_RE.match((text or "").strip().lower()))


def projects_root(env=None):
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, "projects")


def mask(text):
    out = text or ""
    for pattern in _MASKS:
        out = pattern.sub("[hidden]", out)
    return out


def snippet(text, limit=RECAP_CHARS):
    """One tidy line: keys masked, white space collapsed, cut to `limit` characters."""
    flat = re.sub(r"\s+", " ", mask(text)).strip()
    return flat if len(flat) <= limit else flat[:max(0, limit - 1)].rstrip() + "…"


def _sessions(root):
    try:
        folders = sorted(os.listdir(root))
    except OSError:
        return
    for folder in folders:
        directory = os.path.join(root, folder)
        try:
            if os.path.islink(directory) or not os.path.isdir(directory):
                continue
            files = os.listdir(directory)
        except OSError:
            continue
        for name in files:
            sid = name[:-6]
            if not name.endswith(".jsonl") or not UUID_RE.match(sid):
                continue
            path = os.path.join(directory, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):  # a link, folder or anything else is ignored
                yield Info(sid, path, st.st_mtime, st.st_size)


def find(text, root):
    """Sessions whose id is `text` or starts with it (at least 8 characters), newest first. Empty when it isn't an id."""
    text = (text or "").strip().lower()
    if not looks_like_id(text):
        return []
    found = [s for s in _sessions(root) if s.id.startswith(text)]
    return sorted(found, key=lambda s: (-s.mtime, s.id))


def recent(root, limit=10):
    """The newest sessions on this computer, ignoring empty files."""
    found = sorted((s for s in _sessions(root) if s.size > 0), key=lambda s: (-s.mtime, s.id))
    return found[:limit]


def _tail(info, limit):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(info.path, flags)
    except OSError:
        return []
    try:
        with os.fdopen(fd, "rb") as f:
            start = max(0, info.size - limit)
            f.seek(start)
            data = f.read(limit)
    except OSError:
        return []
    lines = data.split(b"\n")
    return lines[1:] if start > 0 else lines  # the first line of a cut-off read is partial


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def describe(info, limit=TAIL_BYTES):
    """What a session is about, from the end of its file: {title, folder, last_user, last_assistant}. Anything
    unreadable comes back empty; the format belongs to Claude Code and can change, and that must never break a chat."""
    title = custom = folder = last_user = last_assistant = ""
    for raw in _tail(info, limit):
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        kind = d.get("type")
        if kind == "custom-title":
            custom = d.get("customTitle") or d.get("title") or custom
        elif kind == "ai-title":
            title = d.get("aiTitle") or d.get("title") or title
        elif kind in ("user", "assistant") and not d.get("isSidechain"):
            if isinstance(d.get("cwd"), str) and d["cwd"]:
                folder = os.path.basename(d["cwd"].replace("\\", "/").rstrip("/"))
            message = d.get("message")
            text = _text_of(message.get("content") if isinstance(message, dict) else None).strip()
            if not text:
                continue
            if kind == "user":
                if not (d.get("isMeta") or d.get("isCompactSummary") or text.startswith(_NOISE)):
                    last_user = text
            else:
                last_assistant = text
    return {"title": snippet(custom or title, 80), "folder": snippet(folder, 40),
            "last_user": snippet(last_user), "last_assistant": snippet(last_assistant)}


def cwd_of(info, limit=LIST_TAIL_BYTES):
    """The folder a session ran in, as its file records it (the newest line that says), or "" when unknown."""
    for raw in reversed(_tail(info, limit)):
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("cwd"), str) and d["cwd"]:
            return d["cwd"]
    return ""


def is_long(info):
    return info.size >= LONG_BYTES
