"""Delete one session for good: WhatsClaw's own data, Claude's saved conversation, and the files on WhatsApp.

The work is split in two so nothing is deleted before the person has seen what it is: `plan()` only looks and
lists, `execute()` deletes exactly that list. Every path is checked again right before it is removed.

Safety rules (each has a test):
- Claude's files are removed only for a session that ran in this session's own WhatsClaw folder. A session
  continued from a terminal (!resume ID same) belongs to the terminal work, so it is left alone and said so.
- A path must sit inside the folder it belongs to once links are resolved, and a link is never followed.
- A session id must be a whole UUID.
- Nothing here reads conversation text. The prompt history is rewritten line by line using only the session id.
"""
import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass, field

from . import claude_sessions as cs

HISTORY_MAX = 50 * 1024 * 1024   # a prompt history bigger than this is left alone, not rewritten


def human_size(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


@dataclass
class Item:
    kind: str      # "workspace" | "claude-file" | "claude-folder"
    path: str
    root: str      # the folder this path has to stay inside
    size: int = 0
    files: int = 1


@dataclass
class Plan:
    name: str
    session_id: str = ""
    items: list = field(default_factory=list)
    media_ids: list = field(default_factory=list)
    history_file: str = ""
    history_lines: int = 0
    notes: list = field(default_factory=list)   # things that were looked for and left alone, in plain words

    @property
    def nothing(self):
        return not (self.items or self.media_ids or self.history_lines)


@dataclass
class Result:
    removed: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    media: dict = field(default_factory=lambda: {"deleted": 0, "gone": 0, "failed": 0})
    history_lines: int = 0
    media_done: list = field(default_factory=list)   # ids WhatsApp no longer holds


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def _inside(path, root):
    path, root = _norm(path), _norm(root)
    return path != root and os.path.commonpath([path, root]) == root


def _real_dir(path):
    """True for a real folder: not a link, not a file."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode)


def _tree(path):
    """(files, bytes) under a folder, never following links."""
    files = size = 0
    for base, dirs, names in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(base, d))]
        for n in names:
            try:
                size += os.lstat(os.path.join(base, n)).st_size
                files += 1
            except OSError:
                pass
    return files, size


def plan(name, sess, workspace, workspaces_root, claude_root, media_ids=()):
    """Look at what a delete of this session would remove. Changes nothing."""
    p = Plan(name=name, media_ids=list(media_ids))
    backend = (sess or {}).get("backend", "")
    sid = str((sess or {}).get("id", "")).lower()

    if _real_dir(workspace) and _inside(workspace, workspaces_root):
        files, size = _tree(workspace)
        p.items.append(Item("workspace", workspace, workspaces_root, size, files))
    elif os.path.lexists(workspace):
        p.notes.append("its workspace folder is not where WhatsClaw keeps them, so I left it alone")

    if not sess:
        return p
    if backend == "codex-cli":
        p.notes.append("Codex keeps its own copy of the conversation, which I don't delete yet")
    elif backend in ("anthropic-api", "command"):
        pass  # WhatsClaw's own history was all there was
    elif backend == "claude-cli":
        _plan_claude(p, sid, workspace, claude_root)
    return p


def _plan_claude(p, sid, workspace, claude_root):
    if not cs.is_uuid(sid):
        p.notes.append("it has no saved Claude conversation yet")
        return
    p.session_id = sid
    found = cs.find(sid, claude_root)
    if not found:
        p.notes.append("Claude's saved conversation was already gone")
        return
    config = os.path.dirname(os.path.normpath(claude_root))
    for info in found:
        mine = cs.cwd_of(info)
        if not (mine and _norm(mine) == _norm(workspace)) or not _inside(info.path, claude_root):
            p.notes.append("Claude's own file for this session was started somewhere else (a terminal), "
                           "so I left it alone")
            continue
        p.items.append(Item("claude-file", info.path, claude_root, info.size, 1))
        folder = info.path[:-len(".jsonl")]
        for path, root in ((folder, claude_root), (os.path.join(config, "file-history", sid), config),
                           (os.path.join(config, "session-env", sid), config)):
            if _real_dir(path) and _inside(path, root):
                files, size = _tree(path)
                p.items.append(Item("claude-folder", path, root, size, files))
        _plan_history(p, os.path.join(config, "history.jsonl"), sid)


def _matches(line, sid):
    try:
        d = json.loads(line)
    except ValueError:
        return False
    return isinstance(d, dict) and str(d.get("sessionId", "")).lower() == sid


def _plan_history(p, path, sid):
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > HISTORY_MAX:
            if st.st_size > HISTORY_MAX:
                p.notes.append("Claude's prompt history is too big to rewrite, so its lines for this session stay")
            return
        with open(path, "rb") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    count = sum(1 for line in lines if _matches(line, sid))
    if count:
        p.history_file, p.history_lines = path, count


def describe(p):
    """The confirmation text: what will be deleted, what is left alone, and what can't be deleted."""
    lines = [f"Delete @{p.name} for good?"]
    work = [i for i in p.items if i.kind == "workspace"]
    if work:
        lines.append(f"- WhatsClaw: its history and its files ({work[0].files} files, {human_size(work[0].size)})")
    else:
        lines.append("- WhatsClaw: its history")
    claude = [i for i in p.items if i.kind.startswith("claude")]
    if claude:
        total = sum(i.size for i in claude)
        extra = len(claude) - 1
        more = f" and {extra} related folder{'s' if extra != 1 else ''}" if extra else ""
        lines.append(f"- Claude: the saved conversation{more} ({human_size(total)})")
    if p.history_lines:
        lines.append(f"- Claude's prompt history: {p.history_lines} line{'s' if p.history_lines != 1 else ''}")
    if p.media_ids:
        lines.append(f"- WhatsApp: {len(p.media_ids)} file{'s' if len(p.media_ids) != 1 else ''} "
                     "it sent or received")
    for note in p.notes:
        lines.append(f"- Left alone: {note}")
    lines.append("This can't be undone. The chat messages stay until you delete them in WhatsApp.")
    return "\n".join(lines)


def _unlink_error(func, path, _exc):
    """A read-only file (Windows) or folder (macOS, Linux) blocks removal: make it writable and try once more.
    This only ever runs inside a folder that was already checked to be WhatsClaw's or Claude's own."""
    for target in (path, os.path.dirname(path)):
        try:
            os.chmod(target, os.stat(target).st_mode | stat.S_IWRITE | stat.S_IRUSR | stat.S_IXUSR)
        except OSError:
            pass
    func(path)


def _rmtree(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_unlink_error)
    else:
        shutil.rmtree(path, onerror=_unlink_error)


def _remove(item):
    """Remove one planned item after checking it once more. Raises OSError / ValueError on anything odd."""
    path = item.path
    if not _inside(path, item.root):
        raise ValueError("outside its folder")
    st = os.lstat(path)
    if item.kind == "claude-file":
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a plain file")
        os.remove(path)
        return
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("not a folder")
    _rmtree(path)


def _strip_history(path, sid):
    """Rewrite the prompt history without the lines of one session. Returns how many were removed. If the file
    changes while it is being rewritten (Claude appends to it), nothing is replaced."""
    before = os.stat(path)
    with open(path, "rb") as f:
        lines = f.read().splitlines(keepends=True)
    keep = [line for line in lines if not _matches(line, sid)]
    removed = len(lines) - len(keep)
    if not removed:
        return 0
    tmp = path + ".wc-delete.tmp"
    with open(tmp, "wb") as f:
        f.write(b"".join(keep))
    shutil.copymode(path, tmp)
    after = os.stat(path)
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        os.remove(tmp)
        raise OSError("the prompt history changed while it was being rewritten")
    os.replace(tmp, path)
    return removed


def execute(p, delete_media=None):
    """Delete what `plan()` listed. Each step is separate: one failure is reported and the rest still run."""
    r = Result()
    if delete_media:
        for media_id in p.media_ids:
            outcome = delete_media(media_id)
            r.media[outcome if outcome in r.media else "failed"] += 1
            if outcome in ("deleted", "gone"):
                r.media_done.append(media_id)
    for item in p.items:
        label = {"workspace": "WhatsClaw's files", "claude-file": "Claude's conversation",
                 "claude-folder": "a Claude folder"}[item.kind]
        try:
            _remove(item)
            r.removed.append(label)
        except (OSError, ValueError) as e:
            r.failed.append(f"{label} ({type(e).__name__})")
    if p.history_lines and p.session_id:
        try:
            r.history_lines = _strip_history(p.history_file, p.session_id)
        except OSError as e:
            r.failed.append(f"Claude's prompt history ({type(e).__name__})")
    return r


def summary(p, r):
    """What happened, in plain words, for the reply."""
    lines = []
    if r.removed:
        done = ", ".join(dict.fromkeys(r.removed))
        lines.append(f"Deleted: {done}.")
    if r.history_lines:
        lines.append(f"Removed {r.history_lines} line{'s' if r.history_lines != 1 else ''} from Claude's prompt history.")
    if p.media_ids:
        gone = r.media["deleted"] + r.media["gone"]
        lines.append(f"WhatsApp files: {gone} of {len(p.media_ids)} removed"
                     + (f"; {r.media['failed']} could not be, and they expire on their own within 30 days"
                        if r.media["failed"] else "") + ".")
    if r.failed:
        lines.append("Could not delete: " + ", ".join(r.failed) + ".")
    for note in p.notes:
        lines.append(f"Left alone: {note}.")
    return "\n".join(lines)
