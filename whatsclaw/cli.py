"""Entry point: python -m whatsclaw"""
import os
import sys
import time

from .backends import BackendError, make_backend
from .router import Router
from .sessions import SessionStore
from .whatsapp import AgentClient, iter_messages

SYSTEM = (
    "You are a helpful personal assistant chatting on WhatsApp. "
    "Keep replies short and plain text (no markdown tables). "
    "Never ask the user for passwords or sensitive data: this chat is not end-to-end encrypted."
)


def main():
    token = os.environ.get("WHATSAPP_AGENT_TOKEN")
    if not token:
        sys.exit("Set WHATSAPP_AGENT_TOKEN (WhatsApp > Settings > Agents > your agent > Chat info > API key).")
    home = os.path.expanduser(os.environ.get("WHATSCLAW_HOME", "~/.whatsclaw"))
    os.makedirs(home, exist_ok=True)
    default = "anthropic-api" if os.environ.get("ANTHROPIC_API_KEY") else "claude-cli"
    backend = make_backend(os.environ.get("WHATSCLAW_BACKEND", default), SYSTEM, home,
                           model=os.environ.get("WHATSCLAW_MODEL") or os.environ.get("CLAUDE_MODEL"))
    if backend.name == "codex-cli":
        print("WARNING: Codex cannot disable its shell tool. It runs read-only but may be able to "
              "read files your user can read. Use only with your own WhatsApp account.", file=sys.stderr)
    router = Router(SessionStore(os.path.join(home, "sessions.json")), backend)
    client = AgentClient(token)
    print(f"WhatsClaw running with backend: {backend.name} (data in {home}). Ctrl+C to stop.")

    offset = None  # first poll without an offset = only NEW messages (skips the 30-day backlog)
    while True:
        try:
            update = client.poll(offset)
        except Exception as e:  # noqa: BLE001
            print("poll error:", e, file=sys.stderr)
            time.sleep(5)
            continue
        if update is None:
            continue
        offset = update["next_offset"]
        for m in iter_messages(update):
            sender = m["from"]
            if m["type"] != "text":
                client.send_text(sender, "I can only read text messages for now.")
                continue
            client.mark_read(m["id"])
            try:
                reply = router.handle(m["text"]["body"])
            except (BackendError, OSError) as e:
                print("backend error:", e, file=sys.stderr)
                reply = "Sorry, I hit an error. Try again in a moment."
            client.send_text(sender, reply)


if __name__ == "__main__":
    main()
