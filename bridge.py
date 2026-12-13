"""Bridge: WhatsApp personal agent ("Malik") <-> Claude.

Env vars (never hard-code them):
  WHATSAPP_AGENT_TOKEN  API key from WhatsApp > Settings > Agents > Malik > Chat info > API key
  ANTHROPIC_API_KEY     (optional) Console API key. If unset, replies come from the
                        official `claude` CLI using your own signed-in subscription.
Optional: CLAUDE_MODEL (default claude-sonnet-5-5)
"""
import os
import subprocess
import sys
import time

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


def ask_claude(sender, text):
    h = history.setdefault(sender, [])
    h.append({"role": "user", "content": text})
    del h[:-20]  # keep last 20 turns
    if USE_API:
        resp = claude.messages.create(model=MODEL, max_tokens=1000, system=SYSTEM, messages=h)
        out = "".join(b.text for b in resp.content if b.type == "text")
    else:
        # Official, unmodified Claude Code binary, signed in as you.
        # --tools "" = NO tools: a WhatsApp message must never run commands on this Mac.
        convo = "\n".join(f"{'User' if t['role'] == 'user' else 'Malik'}: {t['content']}" for t in h)
        r = subprocess.run(
            ["claude", "-p", "--tools", "", "--system-prompt", SYSTEM,
             "--no-session-persistence", "--disable-slash-commands"],
            input=convo + "\nMalik:", capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr[:300])
        out = r.stdout.strip()
    h.append({"role": "assistant", "content": out})
    return out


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
                        reply = ask_claude(sender, m["text"]["body"])
                    except Exception as e:  # noqa: BLE001
                        print("claude error", e, file=sys.stderr)
                        reply = "Sorry, I hit an error. Try again in a moment."
                    send(sender, reply)


if __name__ == "__main__":
    main()
