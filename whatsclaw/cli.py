"""Entry point: python -m whatsclaw"""
import importlib.util
import os
import sys
import threading

from .backends import make_backend
from .outbound import PROTOCOL
from .bot import Bot
from .router import Router
from .sessions import SessionStore
from .state import State
from .stt import Transcriber
from .whatsapp import AgentClient

SYSTEM = (
    "You are a helpful personal assistant chatting on WhatsApp. "
    "Keep replies short and plain text (no markdown tables). "
    "Never ask the user for passwords or sensitive data: this chat is not end-to-end encrypted. "
    "Always give your complete final answer in ONE message. Never say you will get back to the user "
    "or are 'working on it': you cannot send a second message later. " + PROTOCOL
)


def _preload(transcriber):
    try:
        transcriber.load()
        print("Voice model ready.")
    except Exception as e:  # noqa: BLE001
        print("Voice model failed to load:", e, file=sys.stderr)


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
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
    workspaces = os.path.join(home, "workspaces")
    router = Router(SessionStore(os.path.join(home, "sessions.json")), backend, workspaces)
    client = AgentClient(token)
    state = State(os.path.join(home, "state.json"))
    max_age = int(os.environ.get("WHATSCLAW_MAX_AGE_SECONDS", "900"))
    transcriber = None
    if os.environ.get("WHATSCLAW_STT", "on") != "off":
        if importlib.util.find_spec("faster_whisper"):
            transcriber = Transcriber(os.environ.get("WHATSCLAW_STT_MODEL", "base"),
                                      language=os.environ.get("WHATSCLAW_STT_LANGUAGE") or None)
            # Load (and on first run download) the model now, so the first voice note isn't slow.
            threading.Thread(target=lambda: _preload(transcriber), daemon=True).start()
        else:
            print("Voice notes are disabled: pip install -e '.[voice]' to enable them.", file=sys.stderr)
    print(f"WhatsClaw running with backend: {backend.name} (data in {home}). Ctrl+C to stop.")
    # First ever run: no saved offset = only NEW messages. After that we resume where we
    # stopped, so messages that arrived while the program was down still get answered
    # (messages older than WHATSCLAW_MAX_AGE_SECONDS are skipped).
    Bot(client, router, state, os.path.join(workspaces, "_incoming"), max_age=max_age,
        transcriber=transcriber).run()


if __name__ == "__main__":
    main()
