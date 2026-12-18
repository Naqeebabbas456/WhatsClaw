"""`!send PATH`: send a file that already exists on this computer, straight from WhatsApp.

It is off until you run `whatsclaw allow-send` yourself at a terminal (see guard.py). When it is on, the command
is typed by you in the chat, so no agent is involved and nothing is copied. A short list of secrets is never
sent, whatever you ask: ssh, aws and gpg folders, .env files, private keys, and WhatsClaw's own settings.
That list is a best-effort filter, not a complete one.
"""
import os
import sys
import time

MAX_BYTES = 16 * 1024 * 1024
BLOCKED_DIRS = {".ssh", ".aws", ".gnupg", ".kube", ".azure", "keychains"}
BLOCKED_NAMES = {".netrc", ".git-credentials", ".npmrc", ".pypirc", "guard.key", "authorized_keys", "known_hosts"}
BLOCKED_PREFIXES = (".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")
DEFAULT_ROOTS = ("~/Desktop", "~/Documents", "~/Downloads")
# Looking a file up by its name alone: how far and how long to search, and what never to walk into.
MAX_DEPTH, MAX_SCANNED, MAX_SECONDS, MAX_MATCHES = 4, 30000, 3.0, 8
SKIP_DIRS = {"node_modules", "library", "venv", "__pycache__", "site-packages", "appdata", "$recycle.bin", "windows"}
QUOTES = "\"'“”‘’`"


def _unquote(arg):
    """`arg` without quotes and shell escapes (`\\ ` becomes a space), but still not made into a path."""
    s = (arg or "").strip().strip(QUOTES).strip()
    if sys.platform == "win32":
        return s
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(s[i + 1])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def bare_name(arg):
    """The file name if `arg` is only a name (no folder, no ~), else None. Such a name is looked up in the folders."""
    s = _unquote(arg)
    if not s or s.startswith("~") or "/" in s or "\\" in s or os.path.isabs(s) or (len(s) > 1 and s[1] == ":"):
        return None
    return s


def find_by_name(name, folders, now=time.monotonic):
    """Real paths of files called `name` (any letter case) inside `folders`, searching a few levels deep.
    Hidden and system folders are skipped, links to folders are not followed, and the search stops after a few
    seconds, so a huge disk can't hang the chat."""
    want = name.lower()
    found, seen, scanned = [], set(), [0]
    deadline = now() + MAX_SECONDS

    def walk(folder, depth):
        if depth > MAX_DEPTH or len(found) > MAX_MATCHES or now() > deadline or scanned[0] > MAX_SCANNED:
            return
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            return
        for e in entries:
            scanned[0] += 1
            try:
                if e.is_dir(follow_symlinks=False):
                    if not e.name.startswith(".") and e.name.lower() not in SKIP_DIRS:
                        walk(e.path, depth + 1)
                elif e.name.lower() == want and e.is_file():
                    real = os.path.realpath(e.path)
                    if real not in seen:
                        seen.add(real)
                        found.append(real)
            except OSError:
                continue

    for folder in folders:
        walk(folder, 0)
    return found[:MAX_MATCHES + 1]


def show(path):
    """A path with the home folder written as ~ (shorter in a chat message)."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def parse_path(arg):
    """The path as the user typed it: quotes removed, `\\ ` (a shell-escaped space) turned into a space, ~ expanded.
    A relative path is taken from the home folder."""
    s = (arg or "").strip().strip(QUOTES).strip()
    if sys.platform != "win32":
        out, i = [], 0
        while i < len(s):
            if s[i] == "\\" and i + 1 < len(s):
                out.append(s[i + 1])
                i += 2
            else:
                out.append(s[i])
                i += 1
        s = "".join(out)
    s = os.path.expanduser(s)
    return s if os.path.isabs(s) else os.path.join(os.path.expanduser("~"), s)


def _blocked_part(path):
    """Why `path` may never be sent, or None."""
    parts = [p for p in os.path.normpath(path).replace("\\", "/").split("/") if p]
    lowered = [p.lower() for p in parts]
    for p in lowered[:-1]:
        if p in BLOCKED_DIRS:
            return f"it is inside a {p} folder"
    name = lowered[-1] if lowered else ""
    if name in BLOCKED_NAMES or name in BLOCKED_DIRS:
        return f"{name} holds secrets"
    if name.startswith(BLOCKED_PREFIXES):
        return "it looks like a private key or an .env file"
    return None


def expand_roots(roots):
    """The real folders for `send_roots` (None means the default three). Folders that don't exist are dropped."""
    roots = DEFAULT_ROOTS if roots is None else roots
    out = []
    for r in roots:
        path = os.path.realpath(os.path.expanduser(str(r).strip()))
        if os.path.isdir(path) and path not in out:
            out.append(path)
    return out


def _inside(path, folders):
    path = os.path.normcase(path)
    return any(path == f or path.startswith(f + os.sep) for f in (os.path.normcase(x) for x in folders))


def check(raw, protected=(), max_bytes=MAX_BYTES, roots=None, hint=""):
    """(real path, None) if the file may be sent, or (None, why not).

    `roots` limits where the file may be (the state without `whatsclaw allow-send`); None allows anywhere.
    `hint` is added to the refusal for a file outside them, to say how to allow it."""
    path = parse_path(raw)
    if not raw or not raw.strip():
        return None, "Tell me which file: !send /full/path/to/file (a path from your home folder also works)."
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        return None, "That isn't a valid path."
    for candidate in (os.path.abspath(path), real):  # the name you typed AND where a link really points
        why = _blocked_part(candidate)
        if why:
            return None, f"I won't send that: {why}."
    for folder in protected:
        folder = os.path.realpath(folder)
        if real == folder or real.startswith(folder + os.sep):
            return None, "I won't send that: it is part of WhatsClaw's own settings."
    if roots is not None and not _inside(real, roots):
        where = ", ".join(os.path.basename(r) or r for r in roots) or "no folders"
        return None, f"That file isn't in an allowed folder ({where}). {hint}".strip()
    if os.path.isdir(real):
        return None, f"{os.path.basename(real) or real} is a folder. Send a file inside it (for several, zip the folder first)."
    if not os.path.isfile(real):
        return None, f"I can't find {path}. Check the spelling, or that the folder name has no extra spaces."
    try:
        size = os.path.getsize(real)
        with open(real, "rb") as f:  # reading one byte proves this program may open it (macOS can say no)
            f.read(1)
    except OSError as e:
        return None, f"I found it but can't read it ({e.strerror or type(e).__name__}). On a Mac, give Terminal access to that folder in System Settings > Privacy & Security."
    if size == 0:
        return None, "That file is empty, so there is nothing to send."
    if size > max_bytes:
        return None, f"That file is {size / 1048576:.1f} MB; WhatsApp allows {max_bytes // 1048576} MB per file."
    return real, None
