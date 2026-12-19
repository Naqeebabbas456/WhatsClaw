#!/usr/bin/env python3
"""Live check of '!resume ID': make a throwaway Claude session, attach it through WhatsClaw's router with the real
`claude`, and confirm the copy remembers it while the original is untouched. Uses your normal Claude login (haiku,
a handful of tiny requests). Everything it makes, including its entries under ~/.claude/projects, is deleted at the end.

    python3 scripts/live_check_resume.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from whatsclaw import claude_sessions as cs  # noqa: E402
from whatsclaw.backends.claude_cli import ClaudeCLIBackend  # noqa: E402
from whatsclaw.router import Router  # noqa: E402
from whatsclaw.sessions import SessionStore  # noqa: E402


def main():
    base = os.path.realpath(tempfile.mkdtemp(prefix="wc-resume-check-"))
    folders = [os.path.join(base, n) for n in ("origin", "home")]
    for f in folders:
        os.makedirs(f)
    failures = []

    def check(label, ok, detail=""):
        print(("ok   " if ok else "FAIL ") + label + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(label)

    try:
        old = str(uuid.uuid4())
        made = subprocess.run(["claude", "-p", "--model", "haiku", "--tools", "", "--session-id", old], cwd=folders[0],
                              input="Remember the secret word MANGO-42. Reply only: ok", text=True, capture_output=True)
        if made.returncode != 0:
            print("Could not start a Claude session (is `claude` installed and signed in?):", made.stdout.strip()[:200])
            return 2
        backend = ClaudeCLIBackend("Reply in one short line.", folders[1], tools="none", model="haiku")
        store = SessionStore(os.path.join(base, "sessions.json"))
        router = Router(store, backend, os.path.join(base, "ws"), agent_name="check", resume_allowed=lambda: True)
        say = lambda t: router.handle(t).text  # noqa: E731

        check("!resume all lists the session", old[:8] in say("!resume all"))
        attach = say(f"!resume {old[:8]}")
        check("attaching shows a recap", "Last question: Remember the secret word MANGO-42" in attach, attach)
        name = store.last
        check("it is a copy (new id, fork recorded)", store.get(name)["id"] != old and store.get(name).get("fork_of") == old)
        answer = say("What was the secret word? One word.")
        check("the copy remembers the conversation", "MANGO-42" in answer, answer)
        check("the fork is cleared after the first reply", "fork_of" not in store.get(name))
        again = subprocess.run(["claude", "-p", "--model", "haiku", "--tools", "", "--resume", old], cwd=folders[0],
                               input="What was the last thing I asked you? Be brief.", text=True, capture_output=True)
        check("the original did not get the copy's messages", "secret word" in again.stdout.lower()
              and "one word" not in again.stdout.lower(), again.stdout.strip()[:120])
    finally:
        root = cs.projects_root()
        mine = re.sub(r"[^A-Za-z0-9]", "-", base)
        try:
            for entry in os.listdir(root):
                if entry.startswith(mine) and not os.path.islink(os.path.join(root, entry)):
                    shutil.rmtree(os.path.join(root, entry), ignore_errors=True)
        except OSError:
            pass
        shutil.rmtree(base, ignore_errors=True)
    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
