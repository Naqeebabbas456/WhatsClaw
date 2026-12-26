#!/usr/bin/env python3
"""Live check of the live terminal: a real WhatsClaw bot, the real socket and a terminal client, over a real `claude`
session. WhatsApp is faked (nothing is sent anywhere). It checks that a message typed in the terminal and a message
from the "phone" go into the SAME Claude session (the second one can recall a word given in the first), that each
side sees the other's messages and the replies, that quiet keeps replies off the phone, and that detaching leaves the
session working. Uses your normal Claude login (haiku, a few tiny requests) and removes what it makes, including the
saved Claude conversation.

    python3 scripts/live_check_terminal.py
"""
import os
import re
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from whatsclaw import claude_sessions as cs  # noqa: E402
from whatsclaw import livesocket as L  # noqa: E402
from whatsclaw import session_delete as sd  # noqa: E402
from whatsclaw.backends.claude_cli import ClaudeCLIBackend  # noqa: E402
from whatsclaw.bot import Bot  # noqa: E402
from whatsclaw.router import Router  # noqa: E402
from whatsclaw.sessions import SessionStore  # noqa: E402
from whatsclaw.state import State  # noqa: E402


class Phone:
    """A stand-in for WhatsApp: remembers what the bot sent."""

    def __init__(self):
        self.sent = []

    def send_text(self, to, text):
        self.sent.append(text)

    def send_document(self, *a, **k):
        return None

    def mark_read(self, *a, **k):
        pass

    def poll(self, offset):
        time.sleep(0.05)


def history_lines(config, sid):
    """How many lines of Claude's prompt history belong to one session (only the id is read)."""
    try:
        with open(os.path.join(config, "history.jsonl"), "rb") as f:
            return sum(1 for line in f.read().splitlines() if sd._matches(line, sid))
    except OSError:
        return 0


def wait_for(cond, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def phone_message(mid, text):
    m = {"from": "user:1", "id": mid, "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}
    return {"entry": [{"changes": [{"value": {"messages": [m]}}]}], "next_offset": 1}


def events_until(client, predicate, limit=60):
    got = []
    for _ in range(limit):
        msg = client.read()
        if msg is None:
            break
        if "event" in msg:
            got.append(msg["event"])
            if predicate(msg["event"]):
                break
    return got


def main():
    if not hasattr(L.socket, "AF_UNIX"):
        print("This check needs Unix sockets (macOS or Linux).")
        return 2
    base = os.path.realpath(tempfile.mkdtemp(prefix="wc-term-"))
    root, failures, ids = cs.projects_root(), [], []

    def check(label, ok, detail=""):
        print(("ok   " if ok else "FAIL ") + label + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(label)

    stop = threading.Event()
    thread = None
    client = None
    try:
        data = os.path.join(base, "agent")
        os.makedirs(os.path.join(data, "home"))
        backend = ClaudeCLIBackend("Reply in one short line.", os.path.join(data, "home"), tools="none", model="haiku")
        store = SessionStore(os.path.join(data, "sessions.json"))
        router = Router(store, backend, os.path.join(data, "ws"), agent_name="check")
        phone = Phone()
        bot = Bot(phone, router, State(os.path.join(data, "state.json")), os.path.join(data, "stage"), max_age=900,
                  typing_every=3600, stop=stop, log=lambda m: print("  log:", m))
        bot.live = L.LiveServer(data, bot.hub, agent="check", on_say=bot.terminal_say, on_stop=bot.terminal_stop)
        thread = threading.Thread(target=bot.run, daemon=True)
        thread.start()
        if not wait_for(lambda: os.path.exists(bot.live.sock_path), 10):
            print("The live socket did not open.")
            return 2
        check("the socket and token are owner-only",
              all(os.stat(p).st_mode & 0o077 == 0 for p in (bot.live.sock_path, bot.live.token_path)))

        client = L.LiveClient(data, replay=0)
        # 1. the phone starts a session and gives it a secret word
        bot.process(phone_message("1", "@term Remember the word KUMQUAT-4. Reply only: ok"))
        if not store.get("term"):
            print("Could not talk to Claude (is `claude` installed and signed in?):", phone.sent[-1][:200] if phone.sent else "")
            return 2
        ids.append(store.get("term")["id"])
        seen = events_until(client, lambda e: e["kind"] == "reply")
        check("the terminal saw the phone's message and the reply",
              [e["kind"] for e in seen][:2] == ["message", "reply"] and seen[0]["source"] == "phone", str(seen)[:300])

        # 2. the terminal asks about the word: same session, so it knows it
        phone.sent.clear()
        client.send({"say": "What was the word I gave you? Reply with just the word."})
        seen = events_until(client, lambda e: e["kind"] == "reply")
        answer = seen[-1]["text"] if seen else ""
        check("a message typed in the terminal reaches the same Claude session", "KUMQUAT-4" in answer.upper(), answer[:200])
        check("the phone got the echo and the reply", wait_for(lambda: len(phone.sent) >= 2, 10) and
              phone.sent[0].startswith("\U0001F4BB") and "KUMQUAT" in phone.sent[-1].upper(), str(phone.sent)[:300])

        # 3. quiet keeps it off the phone
        quiet = L.LiveClient(data, replay=0, quiet=True)
        try:
            phone.sent.clear()
            quiet.send({"say": "Reply with just the word: pong"})
            events_until(quiet, lambda e: e["kind"] == "reply")
            check("a quiet terminal keeps its messages and replies off the phone", phone.sent == [], str(phone.sent)[:200])
        finally:
            quiet.close()

        # 4. detach leaves the session working for the phone
        client.send({"detach": True})
        check("detaching closes the window", wait_for(lambda: bot.live.clients == 0, 5))
        phone.sent.clear()
        bot.process(phone_message("2", "What was the word? Reply with just the word."))
        check("the phone session still works after a detach",
              wait_for(lambda: any("KUMQUAT" in t.upper() for t in phone.sent), 90), str(phone.sent)[:300])
        client.close()
        client = None

        stop.set()
        thread.join(10)
        thread = None
        check("stopping removes the socket and the token",
              not os.path.exists(os.path.join(data, L.SOCKET_NAME)) and not os.path.exists(os.path.join(data, L.TOKEN_NAME)))
    finally:
        stop.set()
        if client is not None:
            client.close()
        if thread is not None:
            thread.join(5)
        try:  # remove the saved Claude conversations and history lines this made
            config = os.path.dirname(root)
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
    print()
    print("All checks passed." if not failures else f"{len(failures)} check(s) FAILED.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
