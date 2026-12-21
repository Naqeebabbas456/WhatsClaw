#!/usr/bin/env python3
"""Live check of '!delete': make two throwaway Claude sessions through WhatsClaw's router with the real `claude`,
delete one with '!delete NAME' + 'yes', and confirm its files and its prompt-history lines are gone while the other
session is untouched. Uses your normal Claude login (haiku, a few tiny requests). Everything it makes is removed at
the end, including its entries under ~/.claude/projects and its lines in ~/.claude/history.jsonl.

    python3 scripts/live_check_delete.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from whatsclaw import claude_sessions as cs  # noqa: E402
from whatsclaw import session_delete as sd  # noqa: E402
from whatsclaw.backends.claude_cli import ClaudeCLIBackend  # noqa: E402
from whatsclaw.router import Router  # noqa: E402
from whatsclaw.sessions import SessionStore  # noqa: E402


def history_lines(config, sid):
    """How many lines of Claude's prompt history belong to one session (only the id is read)."""
    try:
        with open(os.path.join(config, "history.jsonl"), "rb") as f:
            return sum(1 for line in f.read().splitlines() if sd._matches(line, sid))
    except OSError:
        return 0


def main():
    base = os.path.realpath(tempfile.mkdtemp(prefix="wc-delete-check-"))
    os.makedirs(os.path.join(base, "home"))
    root = cs.projects_root()
    config = os.path.dirname(root)
    failures, ids = [], []

    def check(label, ok, detail=""):
        print(("ok   " if ok else "FAIL ") + label + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(label)

    try:
        backend = ClaudeCLIBackend("Reply in one short line.", os.path.join(base, "home"), tools="none", model="haiku")
        store = SessionStore(os.path.join(base, "sessions.json"))
        removed_media = []
        router = Router(store, backend, os.path.join(base, "ws"), agent_name="check",
                        media_deleter=lambda i: (removed_media.append(i), "deleted")[1])
        say = lambda t: router.handle(t).text  # noqa: E731

        first = say("@del-a Remember the word KIWI-7. Reply only: ok")
        if not store.get("del-a"):
            print("Could not talk to Claude (is `claude` installed and signed in?):", first[:200])
            return 2
        say("@del-b Remember the word PLUM-9. Reply only: ok")
        a, b = store.get("del-a")["id"], store.get("del-b")["id"]
        ids += [a, b]
        store.add_media("del-a", ["fake-media-1", "fake-media-2"])
        check("both sessions have a saved Claude conversation", bool(cs.find(a, root)) and bool(cs.find(b, root)))

        ask = say("!delete del-a")
        check("the question lists Claude's conversation and WhatsApp files",
              "Claude: the saved conversation" in ask and "WhatsApp: 2 files" in ask, ask)
        check("asking deletes nothing", bool(cs.find(a, root)) and os.path.isdir(router.workspace("del-a")))
        lines_a, lines_b = history_lines(config, a), history_lines(config, b)
        total = sum(1 for _ in open(os.path.join(config, "history.jsonl"), "rb")) if os.path.exists(
            os.path.join(config, "history.jsonl")) else 0

        done = say("yes")
        check("it says it is gone", "@del-a is gone." in done, done)
        check("Claude's conversation for it is gone", cs.find(a, root) == [])
        check("its WhatsClaw folder is gone", not os.path.exists(router.workspace("del-a")))
        check("it is no longer a session", store.names() == ["del-b"], str(store.names()))
        check("its WhatsApp files were removed", removed_media == ["fake-media-1", "fake-media-2"], str(removed_media))
        check("its prompt-history lines are gone", history_lines(config, a) == 0)
        if lines_a:
            after = sum(1 for _ in open(os.path.join(config, "history.jsonl"), "rb"))
            check("no other prompt-history line was touched", after == total - lines_a, f"{total} -> {after}")
        check("the other session is untouched",
              bool(cs.find(b, root)) and os.path.isdir(router.workspace("del-b")) and history_lines(config, b) == lines_b)
        still = say("@del-b What was the word? One word.")
        check("the other session still remembers", "PLUM-9" in still, still)
        gone = subprocess.run(["claude", "-p", "--model", "haiku", "--tools", "", "--resume", a], cwd=os.path.join(base, "home"),
                              input="hi", text=True, capture_output=True)
        check("Claude can no longer resume the deleted session", gone.returncode != 0 or "no conversation" in
              (gone.stdout + gone.stderr).lower(), (gone.stdout + gone.stderr).strip()[:120])
    finally:
        try:
            mine = re.sub(r"[^A-Za-z0-9]", "-", base)
            for entry in os.listdir(root):
                if entry.startswith(mine) and not os.path.islink(os.path.join(root, entry)):
                    shutil.rmtree(os.path.join(root, entry), ignore_errors=True)
            for sid in ids:
                for sub in ("file-history", "session-env"):
                    shutil.rmtree(os.path.join(config, sub, sid), ignore_errors=True)
                hist = os.path.join(config, "history.jsonl")
                if os.path.exists(hist) and history_lines(config, sid):
                    sd._strip_history(hist, sid)
        except OSError:
            pass
        shutil.rmtree(base, ignore_errors=True)
    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
