#!/usr/bin/env python3
"""Look for secrets and environment leaks in this repository. Standard library only.

    python scripts/check_secrets.py              files in the working tree (tracked, and new ones git doesn't ignore)
    python scripts/check_secrets.py --staged     only what is about to be committed (this is what the pre-commit hook runs)
    python scripts/check_secrets.py --history    every line ever added in any commit, on any branch
    python scripts/check_secrets.py --install-hook   run --staged before every commit (git config core.hooksPath .githooks)

It reports three kinds of problem, and exits 1 if it finds any:

  * text shaped like a key or token (Anthropic, OpenAI, GitHub, AWS, Slack, Google, Stripe, private keys, and
    "api_key = '...'" style assignments);
  * files that should never be committed (.env, *.key, *.pem, sessions.json, WhatsClaw's guard.key, keys/ ...);
  * the real values of YOUR secrets: variables in the environment named like *KEY, *TOKEN, *SECRET or *PASSWORD, and
    the files in ~/.whatsclaw/keys/, searched for in the repository. This catches a key that was pasted in as an
    ordinary-looking string. (--no-env turns it off.)

A secret is never printed: only its kind, the file and line, and the first few characters of key-shaped text. To accept a
finding on purpose, put "secret-scan: allow" on that line, or list a file pattern in .secretscan-ignore. Obvious
placeholders (AAAA..., abcdefg...) are skipped on their own.

A warning (a personal home folder in a path) does not fail the check unless you pass --strict.
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

ALLOW_MARK = "secret-scan: allow"
IGNORE_FILE = ".secretscan-ignore"
MAX_FILE = 1_000_000

# (kind, regex). The first group, if there is one, is the secret itself; otherwise the whole match is.
PATTERNS = [
    ("Anthropic key or token", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("OpenAI key", r"\bsk-(?!ant-)(?:proj-)?[A-Za-z0-9_\-]{40,}"),
    ("GitHub token", r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}"),
    ("AWS access key id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("Google API key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    ("Stripe live key", r"\b[sr]k_live_[0-9A-Za-z]{20,}"),
    ("private key block", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY"),
    ("secret assigned in text",
     r"""(?ix)(?:api[_-]?key|secret|token|passw(?:or)?d|credential)s?["']?\s*[:=]\s*["']([A-Za-z0-9_\-/+=.]{20,})["']"""),
]
COMPILED = [(kind, re.compile(rx)) for kind, rx in PATTERNS]

# Files that should not be in a repository at all (matched on the file name, or on any folder in the path).
SENSITIVE_NAMES = [".env", ".env.*", "*.pem", "*.key", "*.token", "*.p12", "*.pfx", "id_rsa", "id_ed25519", "guard.key",
                   "sessions.json", "settings.json", "state.json", "audit.log", "claude-tokens.json", "*.local.md",
                   ".netrc", ".git-credentials", "credentials.json"]
SENSITIVE_OK = {".env.example", ".env.sample", ".env.template"}
SENSITIVE_DIRS = {"keys", ".ssh", ".aws", ".gnupg", ".whatsclaw"}

ENV_NAME = re.compile(r"(?i)(key|token|secret|passw|credential)")
ENV_SKIP = {"SSH_AUTH_SOCK", "GPG_AGENT_INFO", "KEYCHAIN_PATH", "TERM_SESSION_ID", "XPC_SERVICE_NAME", "PWD", "OLDPWD",
            "LC_ALL", "LANG", "PATH", "HOME", "SHELL", "USER", "LOGNAME", "TMPDIR", "SECURITYSESSIONID"}
PLACEHOLDER_WORDS = ("example", "your", "xxxx", "changeme", "placeholder", "dummy", "fake", "sample", "redacted", "hidden",
                     "not-reach", "must-not", "todo", "<", "${", "os.environ", "getenv")
HOME_PATH = re.compile(r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+)")
HOME_OK = {"you", "me", "user", "username", "name", "your-name", "yourname", "runner", "$user", "shared", "x", "foo", "example"}


class Finding:
    def __init__(self, level, kind, where, preview=""):
        self.level, self.kind, self.where, self.preview = level, kind, where, preview

    def __str__(self):
        tail = f"  [{self.preview}]" if self.preview else ""
        return f"{self.level.upper():7} {self.where}: {self.kind}{tail}"


# ---------------------------------------------------------------------------
# what counts as a placeholder
# ---------------------------------------------------------------------------
def looks_fake(text):
    """True for obvious stand-ins: a run of one character, an alphabet, or placeholder words."""
    low = text.lower()
    if any(w in low for w in PLACEHOLDER_WORDS):
        return True
    tail = re.sub(r"^[a-z]{1,4}[-_](?:[a-z]{2,5}[-_])*(?:\d{2}[-_])?", "", low)
    if len(set(tail)) <= 6:                                  # AAAAAAAA..., 0000...
        return True
    for alphabet in ("abcdefghij", "0123456789", "qwertyuiop"):
        if alphabet in low:
            return True
    return False


def looks_like_name(value):
    """An environment variable name or a plain identifier (token_env = "MY_KEY"), not a secret."""
    return bool(re.fullmatch(r"[A-Z][A-Z0-9_]+", value) or re.fullmatch(r"[a-z][a-z0-9_.\-]*", value)
                or value.startswith(("/", "~", ".", "http")) or re.fullmatch(r"[A-Za-z]+(?:[-_.][A-Za-z]+)+", value))


def has_secret_entropy(value):
    classes = sum(bool(re.search(rx, value)) for rx in (r"[a-z]", r"[A-Z]", r"[0-9]"))
    return len(set(value)) >= 10 and classes >= 2


# ---------------------------------------------------------------------------
# scanning one line
# ---------------------------------------------------------------------------
def scan_line(line, where, known=()):
    """Findings for one line of text. ``known`` is [(label, value)] of the user's own secrets."""
    if ALLOW_MARK in line:
        return []
    found = []
    for kind, rx in COMPILED:
        for m in rx.finditer(line):
            secret = m.group(1) if m.groups() else m.group(0)
            if kind == "secret assigned in text" and (looks_like_name(secret) or not has_secret_entropy(secret)):
                continue
            if kind != "private key block" and looks_fake(secret):
                continue
            found.append(Finding("error", kind, where, secret[:6] + "..." if kind != "private key block" else ""))
    for label, value in known:
        if value in line:
            found.append(Finding("error", f"the value of {label}", where))
    for m in HOME_PATH.finditer(line):
        name = m.group(0).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name not in HOME_OK:
            found.append(Finding("warning", "a personal home folder in a path", where, m.group(0)[:30]))
            break
    return found


def sensitive_file(path):
    """A reason this file should not be committed, or None."""
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    if name in SENSITIVE_OK:
        return None
    for pattern in SENSITIVE_NAMES:
        if fnmatch.fnmatch(name, pattern):
            return f"a file that should not be committed ({pattern})"
    for folder in parts[:-1]:
        if folder in SENSITIVE_DIRS:
            return f"a file inside a '{folder}' folder"
    return None


# ---------------------------------------------------------------------------
# the user's own secrets (never printed)
# ---------------------------------------------------------------------------
def known_secrets(env=os.environ, home=None):
    """[(label, value)]: environment variables that look like secrets, and the files in WhatsClaw's keys folder."""
    out = {}
    for name, value in env.items():
        value = (value or "").strip()
        if (ENV_NAME.search(name) and name.upper() not in ENV_SKIP and len(value) >= 12 and len(set(value)) >= 6
                and not value.startswith(("/", "~")) and " " not in value and not looks_fake(value)):
            out.setdefault(value, f"environment variable {name}")
    home = home or os.path.expanduser(env.get("WHATSCLAW_HOME", "~/.whatsclaw"))
    keys = os.path.join(home, "keys")
    if os.path.isdir(keys):
        for fname in sorted(os.listdir(keys)):
            try:
                with open(os.path.join(keys, fname), encoding="utf-8") as f:
                    value = f.read().strip()
            except (OSError, UnicodeDecodeError):
                continue
            if len(value) >= 12 and len(set(value)) >= 6 and "\n" not in value:
                out.setdefault(value, f"the key file {fname}")
    return [(label, value) for value, label in out.items()]


# ---------------------------------------------------------------------------
# git
# ---------------------------------------------------------------------------
def git(*args, root=None, text=True):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=root, capture_output=True,
                       encoding="utf-8" if text else None, errors="replace" if text else None)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args[:2])} failed: {(r.stderr or '').strip()[:200]}")
    return r.stdout


def repo_root(start=None):
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=start, capture_output=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit("This is not a git repository.")
    return r.stdout.strip()


def load_ignores(root):
    try:
        with open(os.path.join(root, IGNORE_FILE), encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        return []


def ignored(path, patterns):
    path = path.replace("\\", "/")
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(os.path.basename(path), p) for p in patterns)


def added_lines(diff_text):
    """(commit, path, line number, text) for every added line in `git log -p` or `git diff` output."""
    commit, path, lineno = "", None, 0
    for raw in diff_text.splitlines():
        if raw.startswith("@@commit "):
            commit = raw.split()[1][:7]
        elif raw.startswith("+++ "):
            path = None if raw.endswith("/dev/null") else raw[6:] if raw.startswith("+++ b/") else raw[4:]
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            yield commit, path, lineno, raw[1:]
            lineno += 1


def is_text(data):
    return b"\0" not in data[:8192]


# ---------------------------------------------------------------------------
# the three modes
# ---------------------------------------------------------------------------
def scan_tree(root, known, patterns):
    findings = []
    listed = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", root=root).split("\0")
    for path in filter(None, listed):
        if ignored(path, patterns) or not os.path.isfile(os.path.join(root, path)):
            continue
        why = sensitive_file(path)
        if why:
            findings.append(Finding("error", why, path))
            continue
        full = os.path.join(root, path)
        if os.path.getsize(full) > MAX_FILE:
            continue
        with open(full, "rb") as f:
            data = f.read()
        if not is_text(data):
            continue
        for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            findings += scan_line(line, f"{path}:{n}", known)
    return findings


def scan_diff(diff_text, known, patterns, names=()):
    findings = []
    for path in names:
        why = sensitive_file(path)
        if why and not ignored(path, patterns):
            findings.append(Finding("error", why, path))
    for commit, path, n, line in added_lines(diff_text):
        if not path or ignored(path, patterns) or sensitive_file(path):
            continue
        where = f"{path}:{n}" + (f" (commit {commit})" if commit else "")
        findings += scan_line(line, where, known)
    return findings


def scan_staged(root, known, patterns):
    names = [n for n in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", root=root).split("\0") if n]
    diff = git("diff", "--cached", "-U0", "--no-color", "--diff-filter=ACMR", root=root)
    return scan_diff(diff, known, patterns, names)


def scan_history(root, known, patterns):
    if not git("rev-list", "-n", "1", "--all", root=root).strip():
        return []
    names = {n for n in git("log", "--all", "--name-only", "--format=", "--diff-filter=AM", "-z", root=root).split("\0") if n}
    diff = git("log", "--all", "-p", "-U0", "--no-color", "--format=@@commit %H", root=root)
    findings = scan_diff(diff, known, patterns, sorted(names))
    seen, unique = set(), []  # the same text on the same line shows up in every commit that kept it
    for f in findings:
        key = (f.kind, re.sub(r" \(commit \w+\)", "", f.where), f.preview)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


# ---------------------------------------------------------------------------
# the commit hook
# ---------------------------------------------------------------------------
HOOK = """#!/bin/sh
# Installed by scripts/check_secrets.py --install-hook. Stops a commit that contains a secret.
# To commit anyway (after checking it is not real): git commit --no-verify
PY=$(command -v python3 || command -v python) || { echo "pre-commit: no python found, secret check skipped" >&2; exit 0; }
exec "$PY" "$(git rev-parse --show-toplevel)/scripts/check_secrets.py" --staged
"""


def install_hook(root, remove=False):
    if remove:
        subprocess.run(["git", "config", "--unset", "core.hooksPath"], cwd=root, capture_output=True)  # fine if unset
        print("The commit check is off. (The file .githooks/pre-commit is still in the repository.)")
        return 0
    folder = os.path.join(root, ".githooks")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "pre-commit")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(HOOK)
    os.chmod(path, 0o755)
    git("config", "core.hooksPath", ".githooks", root=root)
    print("Installed: every 'git commit' now runs the secret check on what is staged.\n"
          "Turn it off with: python scripts/check_secrets.py --remove-hook")
    return 0


# ---------------------------------------------------------------------------
def main(argv=None, env=os.environ, out=print):
    p = argparse.ArgumentParser(description="Find secrets and environment leaks in this repository.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="only what is staged for the next commit")
    mode.add_argument("--history", action="store_true", help="every line ever added, in every commit and branch")
    mode.add_argument("--install-hook", action="store_true", help="check every commit automatically")
    mode.add_argument("--remove-hook", action="store_true", help="stop checking every commit")
    p.add_argument("--no-env", action="store_true", help="don't search for the values of your own environment secrets")
    p.add_argument("--strict", action="store_true", help="warnings fail the check too")
    p.add_argument("--root", help="the repository (default: the one you are in)")
    args = p.parse_args(argv)
    root = repo_root(args.root)
    if args.install_hook or args.remove_hook:
        return install_hook(root, remove=args.remove_hook)
    known = [] if args.no_env else known_secrets(env)
    patterns = load_ignores(root)
    if args.staged:
        findings, what = scan_staged(root, known, patterns), "staged changes"
    elif args.history:
        findings, what = scan_history(root, known, patterns), "the whole history"
    else:
        findings, what = scan_tree(root, known, patterns), "the working tree"
    errors = [f for f in findings if f.level == "error"]
    warnings = [f for f in findings if f.level == "warning"]
    for f in errors + warnings:
        out(str(f))
    checked = f"{len(known)} of your own secret value(s)" if known else "no environment secrets"
    if errors or (warnings and args.strict):
        out(f"\nFound {len(errors)} problem(s) and {len(warnings)} warning(s) in {what} (also looked for {checked}).\n"
            "If it is real: remove it, make a new key (the old one is exposed), and if it was already committed see\n"
            "docs/security.md. If it is a harmless example: add 'secret-scan: allow' to the line, or list the file in "
            f"{IGNORE_FILE}.")
        return 1
    out(f"Clean: no secrets found in {what} (also looked for {checked})." + (f" {len(warnings)} warning(s)." if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
