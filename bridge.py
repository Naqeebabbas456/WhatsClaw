"""WhatsClaw: bridge between a WhatsApp personal agent and Claude.

Env vars (never hard-code them):
  WHATSAPP_AGENT_TOKEN  API key from WhatsApp > Settings > Agents > Malik > Chat info > API key
  ANTHROPIC_API_KEY     (optional) Console API key. If unset, replies come from the
                        official `claude` CLI using your own signed-in subscription.
Optional: CLAUDE_MODEL (default claude-sonnet-5-5)
"""
import json
import os
import re
import subprocess
import sys
import time
import uuid

import requests

BASE = "https://api.whatsapp.com/agent/v1"
TOKEN = os.environ["WHATSAPP_AGENT_TOKEN"]
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
H = {"Authorization": f"Bearer {TOKEN}"}
SYSTEM = (
    "You are Malik, a helpful personal assistant chatting on WhatsApp. "
    "Keep replies short and plain text (no markdown tables). "
    "Never ask the user for passwords or sensitive data: this chat is not end-to-end encrypted."
)

USE_API = bool(os.environ.get("ANTHROPIC_API_KEY"))
if USE_API:
    import anthropic
    claude = anthropic.Anthropic()
history = {}  # sender id -> list of {"role", "content"}; in memory only


def send(to, text):
    # Manual: 12 sends/min, text max 4096 chars, no concurrent sends to one recipient.
    for i in range(0, len(text), 4000):
        r = requests.post(
            f"{BASE}/messages",
            headers={**H, "Content-Type": "application/json"},
            json={"messaging_product": "whatsapp", "to": to, "type": "text",
                  "text": {"body": text[i:i + 4000]}},
            timeout=60,
        )
        if r.status_code == 429:
            time.sleep(10)
        elif not r.ok:
            print("send failed", r.status_code, r.text, file=sys.stderr)
        time.sleep(1)


def mark_read_typing(msg_id):
    requests.post(
        f"{BASE}/statuses",
        headers={**H, "Content-Type": "application/json"},
        json={"messaging_product": "whatsapp", "status": "read",
              "message_id": msg_id, "typing_indicator": {"type": "text"}},
        timeout=30,
    )


SESS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions.json")
NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)


def load_sessions():
    try:
        with open(SESS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"last": "main", "ids": {}}


def save_sessions(d):
    with open(SESS_FILE, "w") as f:
        json.dump(d, f, indent=2)


def ask_claude(name, text):
    """Send text to the named, persistent Claude session (created on first use)."""
    d = load_sessions()
    d["last"] = name
    sid = d["ids"].get(name)
    if USE_API:  # API mode: in-memory history per session name
        h = history.setdefault(name, [])
        h.append({"role": "user", "content": text})
        del h[:-20]
        resp = claude.messages.create(model=MODEL, max_tokens=1000, system=SYSTEM, messages=h)
        out = "".join(b.text for b in resp.content if b.type == "text")
        h.append({"role": "assistant", "content": out})
        save_sessions(d)
        return out
    # Official, unmodified Claude Code binary, signed in as you.
    # --tools "" = NO tools: a WhatsApp message must never run commands on this Mac.
    cmd = ["claude", "-p", "--tools", "", "--system-prompt", SYSTEM, "--disable-slash-commands"]
    if sid:
        cmd += ["--resume", sid]
    else:
        sid = str(uuid.uuid4())
        cmd += ["--session-id", sid, "--name", f"malik-{name}"]
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=180,
                       cwd=os.path.dirname(os.path.abspath(__file__)))
    if r.returncode != 0:
        raise RuntimeError(r.stderr[:300])
    d["ids"][name] = sid  # only remember the session once it really worked
    save_sessions(d)
    return r.stdout.strip()


def handle(text):
    """Parse '@name message', '!sessions', '!forget name'. No prefix = last-used session."""
    t = text.strip()
    d = load_sessions()
    if t.lower() == "!sessions":
        names = sorted(d["ids"]) or ["(none yet)"]
        return "Sessions: " + ", ".join(names) + f"\nCurrent: @{d['last']}\nUse '@name message' to switch or create one."
    if t.lower().startswith("!forget "):
        n = t.split(None, 1)[1].lstrip("@")
        d["ids"].pop(n, None)
        if d["last"] == n:
            d["last"] = "main"
        save_sessions(d)
        return f"Forgot @{n} (its history stays on disk, but I won't resume it)."
    m = NAME_RE.match(t)
    if m:
        name, body = m.group(1).lower(), (m.group(2) or "").strip()
        if not body:
            d["last"] = name
            save_sessions(d)
            return f"Switched to @{name}. Your next messages go there."
        return f"[@{name}] " + ask_claude(name, body)
    name = d["last"]
    return f"[@{name}] " + ask_claude(name, t)


def main():
    # First poll with no offset = only NEW messages (skips the 30-day backlog,
    # so Malik won't answer old messages).
    offset = None
    while True:
        params = {"limit": 50, "timeout": 25}
        if offset is not None:
            params["offset"] = offset
        try:
            r = requests.get(f"{BASE}/updates", headers=H, params=params, timeout=60)
        except requests.RequestException as e:
            print("poll error", e, file=sys.stderr)
            time.sleep(5)
            continue
        if r.status_code == 204:
            continue  # timeout, nothing new; re-poll with the same offset
        if r.status_code == 429:
            time.sleep(15)
            continue
        if not r.ok:
            print("poll failed", r.status_code, r.text, file=sys.stderr)
            time.sleep(10)
            continue
        data = r.json()
        offset = data["next_offset"]
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for m in change["value"].get("messages", []):
                    sender = m["from"]
                    if m["type"] != "text":
                        send(sender, "I can only read text messages for now.")
                        continue
                    mark_read_typing(m["id"])
                    try:
                        reply = handle(m["text"]["body"])
                    except Exception as e:  # noqa: BLE001
                        print("claude error", e, file=sys.stderr)
                        reply = "Sorry, I hit an error. Try again in a moment."
                    send(sender, reply)


if __name__ == "__main__":
    main()
