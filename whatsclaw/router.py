"""Turn an incoming chat message into a backend call.

  @name message   -> use (or create) session "name"
  @name           -> switch to session "name"
  message         -> continue the most recently used session
  !sessions       -> list sessions
  !forget name    -> stop resuming a session
  !agents         -> list the agents running on this host
  @name +stream message -> run the session in stream mode: the agent may use tools and asks you to
                           approve each risky action (reply yes / no / always); !stop cancels
  +stream         -> same, for the session you used last (asks you to confirm the first time)
  +chat           -> back to normal chat (no tools) for that session
  !mode name off  -> leave stream mode for a session
  !stream disable -> turn stream mode off for the whole agent
  !help           -> list these commands
"""
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field

from .approvals import parse_answer
from .compat import safe_component
from .media import compose_prompt
from .outbound import materialize
from .replay import History

NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)
STREAM_RE = re.compile(r"^\+stream\b\s*(.*)$", re.S | re.I)
CHAT_RE = re.compile(r"^\+(?:chat|default)\b\s*(.*)$", re.S | re.I)
CONFIRM_SECONDS = 300
MODE_RE = re.compile(r"^!mode\s+@?([A-Za-z0-9_-]{1,30})\s+(off|stream)$", re.I)


HELP = ("@name message - use (or create) the session called name\n"
        "message - continue the last session you used\n"
        "!sessions - list your sessions\n"
        "!forget name - stop resuming a session\n"
        "!agents - list the agents on this host\n"
        "@name +stream message - let the agent use tools; you approve each action (yes / no / always)\n"
        "+stream - stream mode for the session you used last\n"
        "+chat - back to normal chat (no tools)\n"
        "!stop - cancel a running task\n"
        "!mode name off - leave stream mode\n"
        "!stream disable - turn stream mode off for this agent")

STREAM_OFF = ("Stream mode is locked for this agent (allow_stream = false in config.toml). To allow it, remove that "
              "line or set it to true, then restart WhatsClaw.")
ENABLE_PROMPT = ("Stream mode isn't enabled for this agent yet. It lets the agent run commands and edit files on your "
                 "computer, but only after you approve each action, and some things (like sudo) stay blocked. "
                 "Enable it and switch @{name} to stream mode? Reply yes or no.")
STREAM_NOTICE = ("\n\nHeads-up: agent chats are not end-to-end encrypted, so commands and their output pass through "
                 "WhatsApp. Don't run anything that prints passwords or keys. Every risky action will ask you first; "
                 "reply yes / no / always. !stop cancels a task, +chat goes back to normal chat.")


@dataclass
class TurnIO:
    """What a streamed turn needs from the bot: approvals, progress lines and a way to cancel."""
    decide: object   # (session, tool, input) -> (allowed, message)
    progress: object  # (tool, input) -> None
    handle: object = None


@dataclass
class Reply:
    text: str
    files: list = field(default_factory=list)


class Router:
    def __init__(self, store, backend, workspaces, about=None, stream_enabled=False, stream_locked=True,
                 on_stream_change=None, clock=time.time):
        self.store, self.backend, self.workspaces = store, backend, workspaces
        self.about = about  # callable returning the text for !agents
        self.stream_enabled = stream_enabled  # stream mode is on for this agent
        self.stream_locked = stream_locked    # allow_stream = false: the chat may not turn it on
        self.on_stream_change = on_stream_change  # called with True/False so the choice survives a restart
        self.clock = clock
        self._confirm = None  # (session name, expiry time) while we wait for a yes/no to enable stream mode

    def workspace(self, name):
        return os.path.join(self.workspaces, safe_component(name))

    def _target(self, t):
        """(session name, message body, "stream" / "chat" / None) for an ordinary message."""
        m = NAME_RE.match(t)
        name, body = (m.group(1).lower(), (m.group(2) or "").strip()) if m else (self.store.last, t)
        sm = STREAM_RE.match(body)
        if sm:
            return name, sm.group(1).strip(), "stream"
        cm = CHAT_RE.match(body)
        return (name, cm.group(1).strip(), "chat") if cm else (name, body, None)

    def _set_stream_enabled(self, on):
        self.stream_enabled = on
        if self.on_stream_change:
            self.on_stream_change(on)

    def _finish_enable(self, name, yes):
        if not yes:
            return Reply("OK, stream mode stays off.")
        self._set_stream_enabled(True)
        self.store.set_stream(name, True)
        self.store.set_last(name)
        return Reply(f"Stream mode is enabled, and @{name} is now in stream mode. Send your instruction."
                     + STREAM_NOTICE.format(name=name))

    def is_streaming(self, name):
        return bool(self.stream_enabled and getattr(self.backend, "streaming", False) and self.store.is_stream(name))

    def wants_stream(self, text):
        """True when this message must run as a background stream turn (so approvals can arrive meanwhile)."""
        t = text.strip()
        if not t or t.startswith("!"):
            return False
        name, body, flag = self._target(t)
        if flag == "stream":
            return bool(self.stream_enabled and getattr(self.backend, "streaming", False))
        return flag is None and self.is_streaming(name)

    def handle(self, text, attachments=(), io=None):
        t = text.strip()
        low = t.lower()
        pending, self._confirm = self._confirm, None  # a question is only good for the very next message
        if pending:
            answer = parse_answer(t)
            if self.clock() <= pending[1] and answer and answer[1] is None and answer[0] in ("yes", "no"):
                return self._finish_enable(pending[0], answer[0] == "yes")
        if low in ("!stream disable", "!stream off"):
            self._set_stream_enabled(False)
            return Reply("Stream mode is turned off for this agent (nothing can run commands now). "
                         "Send +stream to turn it on again.")
        if low == "!sessions":
            names = ", ".join(self.store.names()) or "(none yet)"
            return Reply(f"Sessions: {names}\nCurrent: @{self.store.last}\n"
                    f"Backend: {self.backend.name}\n"
                    "Use '@name message' to switch or create one.")
        if low == "!agents":
            return Reply(self.about() if self.about else f"Backend: {self.backend.name}")
        if low == "!help":
            return Reply(HELP)
        if low.startswith("!forget "):
            name = t.split(None, 1)[1].lstrip("@").lower()
            self.store.forget(name)
            History(os.path.join(self.workspace(name), "history.json")).clear()
            return Reply(f"Forgot @{name}. Its history stays on disk, but it won't be resumed.")
        mm = MODE_RE.match(t)
        if mm:
            name, mode = mm.group(1).lower(), mm.group(2).lower()
            if mode == "off":
                self.store.set_stream(name, False)
                return Reply(f"@{name} is back to normal chat (no tools).")
            t = f"@{name} +stream"
        name, body, flag = self._target(t)
        notice = ""
        if flag == "stream":
            if not getattr(self.backend, "streaming", False):
                return Reply(f"The {self.backend.name} backend can't ask for approvals yet, so +stream isn't "
                             "available. Use a claude-cli agent for stream sessions.")
            if not self.stream_enabled:
                if self.stream_locked:
                    return Reply(STREAM_OFF)
                self._confirm = (name, self.clock() + CONFIRM_SECONDS)
                return Reply(ENABLE_PROMPT.format(name=name))
            first = not self.store.is_stream(name)
            self.store.set_stream(name, True)
            if first:
                notice = STREAM_NOTICE.format(name=name)
            if not body:
                self.store.set_last(name)
                return Reply(f"Stream mode is on for @{name}." + notice)
        elif flag == "chat":
            self.store.set_stream(name, False)
            if not body:
                self.store.set_last(name)
                return Reply(f"@{name} is back to normal chat (no tools).")
        elif not body:
            self.store.set_last(name)
            return Reply(f"Switched to @{name}. Your next messages go there.")
        stream = self.is_streaming(name)
        if stream and io is None:
            return Reply("Stream sessions run in the background; please send that again.")
        reply = self._ask(name, body, attachments, io if stream else None)
        reply.text = f"[@{name}] " + reply.text + notice
        return reply

    def _ask(self, name, body, attachments, io=None):
        sess = self.store.get(name)
        if sess and sess["backend"] != self.backend.name:
            return Reply(f"Session @{name} was made with the {sess['backend']} backend but "
                         f"{self.backend.name} is running. Use '!forget {name}' or pick another name.")
        work = self.workspace(name)
        inbox = os.path.join(work, "inbox")
        os.makedirs(inbox, exist_ok=True)
        moved = []
        for a in attachments:  # files arrive in a staging folder; the session workspace owns them
            dest = os.path.join(inbox, os.path.basename(a.path))
            if os.path.abspath(a.path) != os.path.abspath(dest):
                shutil.move(a.path, dest)
                a.path = dest
            moved.append(a)
        sid = sess["id"] if sess else None
        prompt = compose_prompt(body, moved)
        blind = [a.name for a in moved if a.kind == "image"] if not self.backend.supports_images() else []
        if blind:
            prompt += ("\n\n(Note: the user attached image file(s) you cannot view: " + ", ".join(blind) +
                       ". Tell them this agent cannot see images.)")
        history = None
        if not self.backend.resumable:  # the backend can't continue a session: replay the saved chat instead
            history = History(os.path.join(work, "history.json"))
            prompt = history.render(prompt)
        if io is not None:
            text, new_id = self.backend.ask_stream(
                prompt, sid, label=f"whatsclaw-{name}", attachments=moved, workdir=work,
                decide=lambda tool, tool_input: io.decide(name, tool, tool_input), progress=io.progress, handle=io.handle)
        else:
            text, new_id = self.backend.ask(prompt, None if history else sid, label=f"whatsclaw-{name}",
                                            attachments=moved, workdir=work)
        if history:
            new_id = sid or str(uuid.uuid4())
        self.store.put(name, self.backend.name, new_id)  # only saved after a successful reply
        clean, files = materialize(text, os.path.join(work, "outbox"), moved)
        if history:
            names = ", ".join(a.name for a in moved)
            history.append(body or f"(sent {names})", clean)
        return Reply(clean, files)
