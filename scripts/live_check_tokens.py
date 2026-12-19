"""Live check that a Claude session carries on across two different tokens (it makes a few tiny real requests).

Make two tokens with `claude setup-token` (your own, ideally from two different accounts), put them in the
environment yourself, and run:

    CLAUDE_TOKEN_1='...' CLAUDE_TOKEN_2='...' python scripts/live_check_tokens.py

It starts a conversation on token 1, continues the same session on token 2, then asks what it was told at the start.
Only the names CLAUDE_TOKEN_1 and CLAUDE_TOKEN_2 are ever printed, never a token. Nothing is saved in WhatsClaw's folders.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from whatsclaw import claude_tokens as T  # noqa: E402
from whatsclaw.backends.base import BackendError  # noqa: E402
from whatsclaw.backends.claude_cli import ClaudeCLIBackend  # noqa: E402


def main():
    missing = [n for n in ("CLAUDE_TOKEN_1", "CLAUDE_TOKEN_2") if not os.environ.get(n)]
    if missing:
        print("Set " + " and ".join(missing) + " first (see the top of this file).")
        return 2
    with tempfile.TemporaryDirectory() as scratch:
        def backend(*names):
            pool = T.TokenPool([f"env:{n}" for n in names], os.path.join(scratch, f"{'-'.join(names)}.json"), agent="check")
            return ClaudeCLIBackend("Reply in one short line.", os.path.join(scratch, "agent"), tools="none", model="haiku",
                                    claude_pool=pool)
        try:
            first = backend("CLAUDE_TOKEN_1")
            _, sid = first.ask("Remember this word: PINEAPPLE. Reply with just OK.")
            print("1. Started a session on CLAUDE_TOKEN_1: ok")
            second = backend("CLAUDE_TOKEN_2")
            text, same = second.ask("What word did I ask you to remember? Reply with just the word.", session_id=sid)
        except BackendError as e:
            print("FAILED:", T.redact(str(e)))
            return 1
        print(f"2. Continued it on CLAUDE_TOKEN_2: {'ok' if same == sid else 'got a different session id'}")
        ok = "pineapple" in text.lower()
        print(f"3. It remembered the word: {'YES' if ok else 'NO (' + T.redact(text)[:60] + ')'}")
        return 0 if ok and same == sid else 1


if __name__ == "__main__":
    sys.exit(main())
