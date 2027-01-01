"""Turn an incoming chat message into a backend call.

  @name message   -> use (or create) session "name"
  @name           -> switch to session "name"
  message         -> continue the most recently used session
  !sessions       -> list sessions
  !resume         -> list your sessions, newest first; !resume 2 or !resume name switches to one with a recap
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
import threading
import time
import uuid
from dataclasses import dataclass, field

from . import claude_sessions as cs
from . import claude_tokens
from . import hub
from . import session_delete as sd
from .approvals import parse_answer
from .backends.base import BackendError, SessionLost
from .commands import whatsapp_help
from .compat import safe_component
from .locks import AgentLock, session_lock_path
from .media import compose_prompt
from . import models as M
from .modes import CHAT, DANGER, DEFAULT, LABELS, MODES, PLAN, parse_tokens, resolve, tag
from .outbound import materialize
from .replay import History

NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)
MODE_RE = re.compile(r"^!mode\s+@?([A-Za-z0-9_-]{1,30})\s+(\+?\w+)$", re.I)
MODE_ONLY_RE = re.compile(r"^!mode\s+(\+?\w+)$", re.I)
RESUME_RE = re.compile(r"^!resume(?:\s+(.*))?$", re.I | re.S)
PLAIN_RESUME_RE = re.compile(r"^resume\s+@?(\S+)\s*$", re.I)  # "resume work": only when that is the whole message
RESUME_LIST = 10
RESUME_ALL = 8
SESSION_NAME_RE = re.compile(r"^[a-z0-9_-]{1,30}$")
TERMINAL_BUSY = ("@{name} is open in a terminal on the computer right now (whatsclaw start), so I can't answer in it from "
                 "here. Close it there, then send your message again.")
RESUME_USAGE = "Usage: !resume (the list), !resume 2, !resume NAME, !resume ID, !resume ID same, !resume ID as NAME"
RESUME_OFF = ("Resuming a Claude session from this computer is turned off. To turn it on, run this yourself in a terminal "
              "on that computer: whatsclaw allow-resume {name}")
CONFIRM_SECONDS = 300
PLAN_SECONDS = 3600
GO = ("go", "go ahead", "run it", "do it")

HELP = whatsapp_help()
SECRET_NOTICE = ("That looks like a secret key or token, so I did not send it to the AI or save it. Please don't paste keys "
                 "in a chat: agent chats on WhatsApp are not end-to-end encrypted. If it was a real key, make a new one. "
                 "To add a Claude token safely, run this on the computer: whatsclaw claude-token add")

SEND_OFF = ("Sending files from this computer is turned off. To turn it on, run this yourself in a terminal on that "
            "computer: whatsclaw allow-send {name}")
SEND_HINT = "To send from any folder, run this yourself on the computer: whatsclaw allow-send {name}"


SEND_NOTE = ('\n\n(WhatsClaw note: sending files that already exist on the user\'s computer is turned ON, and this overrides '
             'anything you said earlier about which files you can send. To send one, put <send file="/full/path/to/file"/> '
             'in your reply, or <send file="NAME.pdf"/> with just the file name and WhatsClaw finds it in the user\'s '
             'folders. It is uploaded straight from there: no copying, no commands, and the user does not need to type '
             'anything. Do not use shell commands to send or search for files, and do not mention this note.)')


CHOICE_TTL, MAX_CHOICES = 600, 8


def _size(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


STREAM_OFF = ("Stream mode is locked for this agent (allow_stream = false in config.toml). To allow it, remove that "
              "line or set it to true, then restart WhatsClaw.")
AUTO_OFF = ("Auto mode is locked for this agent (allow_auto = false in config.toml). To allow it, remove that "
            "line or set it to true, then restart WhatsClaw.")
NO_APPROVALS = ("The {backend} backend can't ask for approvals yet, so permission modes aren't available. "
                "Use a claude-cli agent for +default, +plan, +edits, +auto and +danger.")
ENABLE_PROMPT = ("Stream mode isn't enabled for this agent yet. It lets the agent run commands and edit files on your "
                 "computer, but only after you approve each action, and some things (like sudo) stay blocked. "
                 "Enable it and switch @{name} to {mode} mode? Reply yes or no.")
AUTO_PROMPT = ("Auto mode lets Claude decide by itself which commands and edits are safe, and run them WITHOUT asking "
               "you. You'll see each one listed afterwards, but you can't stop one before it runs. Some things stay "
               "blocked (sudo, ssh keys, WhatsClaw's own settings), but that is a best-effort filter, not a sandbox. "
               "Enable auto mode and switch @{name} to it? Reply yes or no.")
DANGER_LOCKED = ("Dangerous mode is locked. It can't be turned on from WhatsApp: you have to do it yourself, at the "
                 "keyboard of the computer running WhatsClaw. Open a terminal there and run:\n\n"
                 "    whatsclaw allow-dangerous {agent}\n\n"
                 "It asks you to type a code to confirm. After that, send +danger again. (An agent can't run this "
                 "command for you; it is blocked on purpose.)")
STREAM_NOTICE = ("\n\nHeads-up: agent chats are not end-to-end encrypted, so commands and their output pass through "
                 "WhatsApp. Don't run anything that prints passwords or keys. Every risky action will ask you first; "
                 "reply yes / no / always. !stop cancels a task, +chat goes back to normal chat.")
SWITCHED = {
    "plan": "Plan mode is on for @{name}: the agent explores and writes a plan, and nothing runs until you say yes. "
            "Send the task.",
    "edits": "Edits mode is on for @{name}: file edits go through without asking; commands still ask.",
    "auto": "Auto mode is on for @{name}: Claude decides what is safe and runs it without asking you. Every command "
            "is recorded in audit.log. +default goes back to asking, !stop cancels a task.",
    "danger": "\u26A0 DANGEROUS mode is on for @{name} for {minutes} minutes: no permission checks at all. Every "
              "command is recorded in audit.log. +default goes back to asking, !stop cancels a task.",
}


@dataclass
class TurnIO:
    """What a streamed turn needs from the bot: approvals, progress lines, cancelling and an audit record."""
    decide: object    # (session, tool, input) -> (allowed, message)
    progress: object  # (tool, input) -> None
    handle: object = None
    record: object = None  # (session, mode, tool, input) -> None; called for modes where nothing asks first
    visible: bool = False  # set by the router: show every tool call, even after the fact


@dataclass
class Reply:
    text: str
    files: list = field(default_factory=list)


class Router:
    def __init__(self, store, backend, workspaces, about=None, stream_enabled=False, stream_locked=True,
                 on_stream_change=None, clock=time.time, *, agent_name="", auto_enabled=False, auto_locked=True,
                 on_auto_change=None, dangerous_allowed=None, danger_minutes=30, turn_timeout=900, deny_rules=(), models=(), default_model=None,
                 send_allowed=None, send_audit=None, protected=(), send_roots=None, claude_root=None,
                 resume_allowed=None, resume_audit=None, media_deleter=None, delete_audit=None):
        self.store, self.backend, self.workspaces = store, backend, workspaces
        self.about = about  # callable returning the text for !agents
        self.stream_enabled = stream_enabled  # approval modes (+default, +plan, +edits) are on for this agent
        self.stream_locked = stream_locked    # allow_stream = false: the chat may not turn them on
        self.on_stream_change = on_stream_change  # called with True/False so the choice survives a restart
        self.auto_enabled, self.auto_locked, self.on_auto_change = auto_enabled, auto_locked, on_auto_change
        self.dangerous_allowed = dangerous_allowed or (lambda: False)  # only `whatsclaw allow-dangerous` can make this true
        self.agent_name, self.danger_minutes, self.turn_timeout = agent_name, danger_minutes, turn_timeout
        self.deny_rules = list(deny_rules)
        self.models = list(models)  # the model names a chat may pick (empty: the Claude aliases, for Claude backends)
        self.default_model = default_model or (lambda: M.default_for(backend.name))
        self.send_allowed = send_allowed or (lambda: False)  # only `whatsclaw allow-send` can make this true
        self.send_audit = send_audit or (lambda session, action, outcome: None)
        self.protected = list(protected)  # folders !send must never read from (WhatsClaw's own)
        self.send_roots = send_roots  # the folders !send may read from without the switch (None: Desktop, Documents, Downloads)
        self.clock = clock
        self.claude_root = claude_root  # where Claude Code keeps its sessions (None: the usual place)
        self.resume_allowed = resume_allowed or (lambda: False)  # only `whatsclaw allow-resume` can make this true
        self.resume_audit = resume_audit or (lambda session, action, outcome: None)
        self.media_deleter = media_deleter  # id -> "deleted" | "gone" | "failed": removes a file from WhatsApp
        self.delete_audit = delete_audit or (lambda session, action, outcome: None)
        self._pending_delete = None  # (plan, expiry): !delete showed what it would remove, waiting for yes
        self._listed = []  # the session names the last !resume list showed, so "!resume 2" means the same one
        self._confirm = None  # (kind, session, mode, expiry): waiting for a yes/no to enable stream or auto mode
        self._plan = None     # (session, expiry): a plan was shown, waiting for yes to carry it out
        self._choices = None  # (paths, expiry): several files matched a name, waiting for "!send 2"

    def _send(self, raw):
        """`!send PATH`, `!send NAME` or `!send 2` (a pick from a list): you typed it, so WhatsClaw sends the file itself."""
        from .outbound import OutFile, mime_for
        from .sendfiles import expand_roots

        switch = self.send_allowed()
        roots = None if switch else expand_roots(self.send_roots)
        if not switch and not roots:
            return Reply(SEND_OFF.format(name=self.agent_name or "NAME"))
        if not raw.strip():
            return Reply(self._send_help(switch, roots))
        real, why, kind = self._resolve(raw, switch, roots, pick=True)
        if kind == "choose":
            return Reply(why)
        if why:
            self.send_audit(self.store.last, f"!send {raw[:300]}", f"refused: {why}")
            return Reply(why)
        name = os.path.basename(real)
        self.send_audit(self.store.last, f"!send {real}", "sent")
        return Reply(f"Sending {name} ({_size(os.path.getsize(real))}).", [OutFile(real, name, mime_for(name))])

    def _resolve(self, raw, switch, roots, pick):
        """(real path, None, 'ok'), (None, why, 'refused') or (None, a list to choose from, 'choose').

        `raw` is a full path, a bare file name (looked up in the allowed folders, and in the home folder when the
        switch is on), or, when `pick` is true, the number of an entry in the last list we showed."""
        from .sendfiles import bare_name, check, expand_roots, find_by_name, show

        hint = SEND_HINT.format(name=self.agent_name or "NAME")
        text = raw.strip()
        if pick and text.isdigit():
            pending, self._choices = self._choices, None
            if not pending or self.clock() > pending[1]:
                return None, "There's no list to choose from. Send !send followed by a file name or a full path.", "refused"
            n = int(text)
            if not 1 <= n <= len(pending[0]):
                self._choices = pending
                return None, f"Pick a number from 1 to {len(pending[0])}.", "refused"
            real, why = check(pending[0][n - 1], self.protected, roots=roots, hint=hint)
            return real, why, "ok" if real else "refused"
        name = bare_name(text)
        if name is None:
            real, why = check(raw, self.protected, roots=roots, hint=hint)
            return real, why, "ok" if real else "refused"
        home = os.path.realpath(os.path.expanduser("~"))
        folders = list(roots) if roots is not None else [*expand_roots(self.send_roots), home]
        found = []
        for candidate in find_by_name(name, folders):
            real, _ = check(candidate, self.protected, roots=roots)
            if real and real not in found:
                found.append(real)
        if not found:
            where = ", ".join(os.path.basename(f) or f for f in folders) or "the allowed folders"
            return None, (f"I couldn't find a file called {name} in {where}. Send its full path, for example "
                          f"!send ~/Desktop/{name}"), "refused"
        if len(found) == 1:
            return found[0], None, "ok"
        found = found[:MAX_CHOICES]
        self._choices = (found, self.clock() + CHOICE_TTL)
        lines = "\n".join(f"{i}. {show(p)}" for i, p in enumerate(found, 1))
        return None, f"{len(found)} files are called {name}:\n{lines}\nReply !send 1 (or the number you want).", "choose"

    def _send_help(self, switch, roots):
        name = self.agent_name or "NAME"
        if switch:
            return ("Send a file from this computer: !send /full/path/to/file (any folder), or just ask me in plain "
                    "words, for example \"send me my CV\". Turn this off with: whatsclaw disallow-send " + name)
        where = ", ".join(os.path.basename(r) or r for r in roots)
        return (f"!send /full/path/to/file sends a file from these folders: {where}. To send from any folder, and to "
                f"just ask me in plain words, run this yourself on the computer: whatsclaw allow-send {name}")

    def _agent_send(self, session, raw):
        """An agent's <send file="..."/> for a file outside the outbox: only if the owner ran `whatsclaw allow-send`."""
        if not self.send_allowed():
            return None, ("sending files from the computer by asking in words is turned off. You can still type "
                          "!send /full/path/to/file for files in the allowed folders; to turn on asking in words and "
                          f"any folder, run on the computer: whatsclaw allow-send {self.agent_name or 'NAME'}")
        real, why, kind = self._resolve(raw, True, None, pick=False)
        if kind != "choose":
            self.send_audit(session, f"<send> {real or raw[:300]}",
                            "sent (asked for by the agent)" if real else f"refused: {why}")
        return real, why

    def workspace(self, name):
        return os.path.join(self.workspaces, safe_component(name))

    def _target(self, t):
        """(session name, Tokens) for an ordinary message: the mode, model and effort it asks for, and its text."""
        m = NAME_RE.match(t)
        name, body = (m.group(1).lower(), (m.group(2) or "").strip()) if m else (self.store.last, t)
        return name, parse_tokens(body)

    def model_for(self, name):
        """(model, chosen_for_this_session, note). A chosen model that is no longer allowed is dropped, with a note."""
        stored = self.store.model(name)
        if stored:
            ok, _ = M.check(self.backend.name, self.models, stored)
            if ok:
                return ok, True, ""
            self.store.set_model(name, None)
            return self.default_model(), False, f"\n\n(@{name}'s model {stored!r} is no longer allowed, so it uses the default.)"
        return self.default_model(), False, ""

    def _model_status(self, name):
        model, chosen, _ = self.model_for(name)
        effort = self.store.effort(name)
        return (f"@{name}: model {model or 'the CLI default'} ({'chosen for this session' if chosen else 'the default'}); "
                f"effort {effort or 'the default'}.")

    def _models_text(self):
        options = M.allowed(self.backend.name, self.models)
        default = self.default_model()
        text = ("Models you can pick: " + ", ".join(options) + ".") if options else (
            "This agent has no list of models to pick from (the owner can add models = [...] to config.toml).")
        return (f"{text}\nThe default for every session: {default or 'the CLI default'}. Pick one with +model NAME "
                "(or +model default). The owner changes the default with: whatsclaw model NAME")

    def _check_model_tokens(self, tok):
        """An error message if the model/effort in these tokens can't be used, else None. Changes nothing."""
        if tok.model is None and tok.effort is None:
            return None
        if not getattr(self.backend, "model_switch", False):
            return f"The {self.backend.name} backend can't switch models."
        if tok.model:
            ok, err = M.check(self.backend.name, self.models, tok.model)
            if not ok:
                return err
        if tok.effort:
            if self.backend.name != "claude-cli":
                return "Effort can only be set for claude-cli agents."
            ok, err = M.check_effort(tok.effort)
            if not ok:
                return err
        return None

    def _apply_model_tokens(self, name, tok):
        if tok.model is not None:
            self.store.set_model(name, M.check(self.backend.name, self.models, tok.model)[0] if tok.model else None)
        if tok.effort is not None:
            self.store.set_effort(name, tok.effort or None)

    def mode_of(self, name):
        """The session's mode right now. A mode whose permission was withdrawn or ran out counts as approval mode."""
        mode = self.store.mode(name, self.clock())
        if mode not in MODES or mode == CHAT:
            return CHAT
        if not (self.stream_enabled and getattr(self.backend, "streaming", False)):
            return CHAT
        if (mode == "auto" and not self.auto_enabled) or (mode == DANGER and not self.dangerous_allowed()):
            return DEFAULT
        return mode

    def is_streaming(self, name):
        return self.mode_of(name) != CHAT

    def _gate(self, mode):
        """May this mode be entered right now? ('ok', None), ('refuse', message) or ('confirm', kind)."""
        tier = MODES[mode].tier
        if tier == "none":
            return "ok", None
        if not getattr(self.backend, "streaming", False):
            return "refuse", NO_APPROVALS.format(backend=self.backend.name)
        if tier == "danger":
            return ("ok", None) if self.dangerous_allowed() else ("refuse", DANGER_LOCKED.format(agent=self.agent_name or "NAME"))
        if tier == "auto":
            if self.auto_enabled and self.stream_enabled:
                return "ok", None
            return ("refuse", AUTO_OFF) if self.auto_locked else ("confirm", "auto")
        if self.stream_enabled:
            return "ok", None
        return ("refuse", STREAM_OFF) if self.stream_locked else ("confirm", "stream")

    def _plan_answer(self, t):
        """'yes' / 'no' if this message answers a plan that is waiting, else None."""
        if not self._plan or self.clock() > self._plan[1]:
            return None
        if t.lower() in GO:
            return "yes"
        answer = parse_answer(t)
        return answer[0] if answer and answer[1] is None and answer[0] in ("yes", "no") else None

    def wants_stream(self, text):
        """True when this message must run as a background stream turn (so approvals can arrive meanwhile)."""
        t = text.strip()
        if not t or t.startswith("!"):
            return False
        if self._plan_answer(t) == "yes":
            return True
        name, tok = self._target(t)
        if tok.error or (tok.mode is None and not tok.body and (tok.model is not None or tok.effort is not None)):
            return False  # only changes a setting: answered at once
        if tok.mode is None:
            return self.is_streaming(name)
        return tok.mode != CHAT and self._gate(tok.mode)[0] == "ok"

    def _set_stream_enabled(self, on):
        self.stream_enabled = on
        if self.on_stream_change:
            self.on_stream_change(on)

    def _set_auto_enabled(self, on):
        self.auto_enabled = on
        if self.on_auto_change:
            self.on_auto_change(on)

    def _switch(self, name, mode):
        """Put a session in a mode. Returns the one-line message about it."""
        prev = self.store.mode(name, self.clock())
        previous = (prev if prev not in (CHAT, PLAN) else DEFAULT) if mode == PLAN else None
        until = self.clock() + self.danger_minutes * 60 if mode == DANGER else None
        self.store.set_mode(name, mode, until=until, previous=previous)
        self.store.set_last(name)
        if mode == DEFAULT:
            return f"Stream mode is on for @{name}." + (STREAM_NOTICE if prev == CHAT else "")
        return SWITCHED[mode].format(name=name, minutes=self.danger_minutes)

    def _finish_enable(self, kind, name, mode, yes):
        if not yes:
            return Reply(f"OK, {'auto' if kind == 'auto' else 'stream'} mode stays off.")
        self._set_stream_enabled(True)
        if kind == "auto":
            self._set_auto_enabled(True)
        if mode == DEFAULT:
            self._switch(name, mode)
            return Reply(f"Stream mode is enabled, and @{name} is now in stream mode. Send your instruction."
                         + STREAM_NOTICE)
        return Reply(f"Enabled. " + self._switch(name, mode))

    def handle(self, text, attachments=(), io=None):
        t = text.strip()
        low = t.lower()
        if claude_tokens.looks_like_secret(t):  # never passed on, saved or logged
            return Reply(SECRET_NOTICE)
        confirm, self._confirm = self._confirm, None  # a question is only good for the very next message
        if confirm:
            kind, cname, cmode, expiry = confirm
            answer = parse_answer(t)
            if self.clock() <= expiry and answer and answer[1] is None and answer[0] in ("yes", "no"):
                return self._finish_enable(kind, cname, cmode, answer[0] == "yes")
        pending, self._pending_delete = self._pending_delete, None  # like the question above: good for one message only
        if pending:
            answer = parse_answer(t)
            if answer and answer[1] is None and answer[0] in ("yes", "no"):
                if self.clock() > pending[1]:
                    return Reply(f"That question expired, so nothing was deleted. Send !delete {pending[0].name} again.")
                return self._finish_delete(pending[0], answer[0] == "yes")
        plan_answer = self._plan_answer(t)
        plan, self._plan = self._plan, None
        if plan_answer == "no":
            return Reply(f"OK, @{plan[0]} stays in plan mode. Tell me what to change.")
        if plan_answer == "yes":
            name, back = plan[0], self.store.return_mode(plan[0])
            if back in (CHAT, PLAN) or self._gate(back)[0] != "ok":
                back = DEFAULT
            if self._gate(back)[0] == "ok":
                self._switch(name, back)
                t, low = f"@{name} The plan is approved. Carry it out now.", ""
        if low in ("!stream disable", "!stream off"):
            self._set_stream_enabled(False)
            self._set_auto_enabled(False)
            return Reply("Stream mode is turned off for this agent (nothing can run commands now). "
                         "Send +stream to turn it on again.")
        if low == "!sessions":
            names = ", ".join(n + self._in_terminal(n) for n in self.store.names()) or "(none yet)"
            return Reply(f"Sessions: {names}\nCurrent: @{self.store.last}\n"
                         f"Backend: {self.backend.name}\n"
                         "Use '@name message' to switch or create one.")
        resume = self._resume_words(t)
        if resume is not None:
            return self._resume(resume)
        if low == "!agents":
            return Reply(self.about() if self.about else f"Backend: {self.backend.name}")
        if low in ("!token", "!tokens"):
            lines = self.backend.token_status()
            if not lines:
                return Reply("This agent has no Claude tokens set up, so it uses the Claude login on the computer.")
            return Reply("Claude tokens for this agent (tried in this order):\n" + "\n".join(lines) +
                         "\nTo add one, run on the computer: whatsclaw claude-token add")
        if low == "!help":
            return Reply(HELP)
        if low == "!send" or low.startswith("!send ") or low.startswith("!send\n"):
            return self._send(t[5:].strip())
        if low == "!delete" or low.startswith("!delete "):
            return self._delete(t[7:].strip())
        if low.startswith("!forget "):
            name = t.split(None, 1)[1].lstrip("@").lower()
            self.store.forget(name)
            History(os.path.join(self.workspace(name), "history.json")).clear()
            return Reply(f"Forgot @{name}. Its history stays on disk, but it won't be resumed.")
        if low == "!mode":
            name = self.store.last
            mode = self.mode_of(name)
            return Reply(f"@{name} is in {mode} mode: {MODES[mode].summary}.\nSwitch with +chat, +default, +plan, "
                         "+edits, +auto or +danger (or '!mode NAME auto').")
        if low == "!models":
            return Reply(self._models_text())
        if low == "!model" or low.startswith("!model "):
            parts = t.split()[1:]
            if not parts:
                return Reply(self._model_status(self.store.last) + "\nChange it with +model NAME (see !models).")
            if len(parts) == 1:
                value, current = parts[0], self.store.last
                ok, err = M.check(self.backend.name, self.models, value)
                if ok or value.lower() in M.RESET_WORDS:
                    t = f"@{current} +model {value}"
                elif value.lstrip("@").lower() in self.store.known_names():
                    return Reply(self._model_status(value.lstrip("@").lower()))
                else:
                    return Reply(err)
            elif len(parts) == 2:
                t = f"@{parts[0].lstrip('@').lower()} +model {parts[1]}"
            else:
                return Reply("Usage: !model, !model NAME, or !model SESSION NAME")
        mm = MODE_RE.match(t)
        if mm and resolve(mm.group(2)):
            t = f"@{mm.group(1).lower()} +{resolve(mm.group(2))}"
        elif mm:
            return Reply(f"I don't know the mode {mm.group(2)!r}. Modes: chat, default, plan, edits, auto, danger.")
        else:
            mo = MODE_ONLY_RE.match(t)
            if mo and resolve(mo.group(1)):
                t = f"+{resolve(mo.group(1))}"
        name, tok = self._target(t)
        body, mode = tok.body, tok.mode
        if tok.error:
            return Reply(tok.error)
        problem = self._check_model_tokens(tok)
        if problem:
            return Reply(problem)
        settings = tok.model is not None or tok.effort is not None
        notice = ""
        if mode == CHAT:
            self.store.set_mode(name, CHAT)
            self._apply_model_tokens(name, tok)
            if not body:
                self.store.set_last(name)
                return Reply(f"@{name} is back to normal chat (no tools)." + (" " + self._model_status(name) if settings else ""))
        elif mode is not None:
            kind, info = self._gate(mode)
            if kind == "refuse":
                return Reply(info)
            if kind == "confirm":
                self._confirm = (info, name, mode, self.clock() + CONFIRM_SECONDS)
                return Reply((ENABLE_PROMPT if info == "stream" else AUTO_PROMPT).format(name=name, mode=mode))
            message = self._switch(name, mode)
            self._apply_model_tokens(name, tok)
            if not body:
                return Reply(message + ("\n" + self._model_status(name) if settings else ""))
            notice = "\n\n" + message if mode != DEFAULT else message[len(f"Stream mode is on for @{name}."):]
        elif settings:
            self._apply_model_tokens(name, tok)
            if not body:
                self.store.set_last(name)
                return Reply(self._model_status(name))
        elif not body:
            self.store.set_last(name)
            return Reply(f"Switched to @{name}. Your next messages go there.")
        mode = self.mode_of(name)
        if mode != CHAT and io is None:
            return Reply("Stream sessions run in the background; please send that again.")
        model, chosen, stale = self.model_for(name)  # once per turn: it may drop a model that is no longer allowed
        reply = self._ask(name, body, attachments, io if mode != CHAT else None, mode, model)
        reply.text = f"{tag(name, mode, model if chosen else None)}\n\n" + reply.text + notice + stale
        if mode == PLAN:
            back = self.store.return_mode(name)
            self._plan = (name, self.clock() + PLAN_SECONDS)
            reply.text += (f"\n\nNothing has run. Reply yes to carry out this plan (then @{name} goes back to "
                           f"{back if back not in (CHAT, PLAN) else DEFAULT} mode), or tell me what to change.")
        return reply

    # ---- !resume ---------------------------------------------------------------------------------------------

    def _resume_words(self, t):
        """What follows "!resume" (possibly empty) when this message is a resume request, else None. The plain form
        "resume work" counts only when the whole message is "resume" and an existing session name or a whole session
        id, so a sentence like "resume writing my CV" stays an ordinary message."""
        m = RESUME_RE.match(t)
        if m:
            return (m.group(1) or "").strip()
        m = PLAIN_RESUME_RE.match(t)
        if m:
            word = m.group(1)
            if self.store.get(word.lower()) is not None or cs.is_uuid(word):
                return word
        return None

    @staticmethod
    def _since(seconds):
        seconds = max(0, seconds)
        for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
            if seconds >= size:
                n = int(seconds // size)
                return f"{n} {unit}{'' if n == 1 else 's'} ago"
        return "just now"

    def _in_terminal(self, name):
        """' (open in a terminal)' for a session someone has open with whatsclaw start, else nothing."""
        return " (open in a terminal)" if hub.held_by_other(session_lock_path(self.workspace(name))) else ""

    def _ago(self, name):
        at = self.store.used_at(name)
        return "a while ago" if at is None else self._since(self.clock() - at)

    def _saved_turn(self, name):
        """(last question, last answer) WhatsClaw saved for a session, or None."""
        turns = History(os.path.join(self.workspace(name), "history.json")).load()
        if turns:
            return turns[-1]["user"], turns[-1]["assistant"]
        return None

    def _recap(self, name):
        """Short lines about where a session left off: from WhatsClaw's own saved chat, else from Claude's file."""
        saved = self._saved_turn(name)
        if saved:
            question, answer = cs.snippet(saved[0]), cs.snippet(saved[1])
        else:
            question = answer = ""
            sess = self.store.get(name)
            if sess and self.backend.name == "claude-cli":
                found = cs.find(sess["id"], self.claude_root or cs.projects_root())
                if len(found) == 1 and found[0].id == sess["id"]:
                    d = cs.describe(found[0])
                    question, answer = d["last_user"], d["last_assistant"]
        if not (question or answer):
            return "There is no saved preview of it yet."
        lines = []
        if question:
            lines.append(f"Last question: {question}")
        if answer:
            lines.append(f"Last answer: {answer}")
        return "\n".join(lines)

    def _switch_to(self, name):
        self.store.set_last(name)
        mode = self.mode_of(name)
        what = f"{mode} mode" if mode != CHAT else "chat mode (no tools)"
        if self.store.get(name) is None:
            return Reply(f"Switched to @{name} ({what}). It has no conversation yet; your next message starts one.")
        return Reply(f"Switched to @{name} ({what}). Your next messages go there.\n\n{self._recap(name)}")

    def _resume_list(self):
        names = self.store.recent(RESUME_LIST)
        if not names:
            self._listed = []
            return Reply("You have no sessions yet. Send '@name message' to start one.")
        self._listed = names
        lines = ["Your sessions, newest first:"]
        for number, name in enumerate(names, 1):
            current = " (current)" if name == self.store.last else ""
            lines.append(f"{number}. @{name}: {self.mode_of(name)}, {self._ago(name)}{current}{self._in_terminal(name)}")
            saved = self._saved_turn(name)
            if saved and saved[0]:
                lines.append(f'   "{cs.snippet(saved[0], 60)}"')
        lines.append("\nResume one: !resume 2 or !resume NAME.")
        return Reply("\n".join(lines))

    def _resume(self, arg):
        if not arg:
            return self._resume_list()
        parts = arg.split()
        target = parts[0].lstrip("@")
        key = target.lower()
        extra = parts[1:]
        is_name = self.store.get(key) is not None or key in self.store.known_names()
        if cs.looks_like_id(key) and not is_name:  # a session named like hex digits is a name first
            return self._resume_id(key, extra)
        if extra:
            return Reply(RESUME_USAGE)
        if is_name:
            return self._switch_to(key)
        if key == "all":
            return self._resume_all()
        if key.isdigit():
            number = int(key)
            if not self._listed:
                return Reply("Send !resume first to see the numbered list.")
            if not 1 <= number <= len(self._listed):
                return Reply(f"There is no number {number} in the list (1 to {len(self._listed)}). Send !resume to see it again.")
            return self._switch_to(self._listed[number - 1])
        names = ", ".join("@" + n for n in self.store.names()) or "none yet"
        hint = (f" (A Claude session id needs at least {cs.MIN_PREFIX} characters.)"
                if re.fullmatch(r"[0-9a-f-]{3,}", key) else "")
        return Reply(f"I don't know a session called {target!r}. Your sessions: {names}. Send !resume for the list.{hint}")

    def _outside_unavailable(self):
        """A reply when this agent can't list or attach Claude sessions from the computer, else None."""
        if not getattr(self.backend, "resume_by_id", False):
            return Reply(f"The {self.backend.name} backend can't carry on a session from its id. "
                         "Send !resume to list your sessions here, and !resume NAME to switch to one.")
        if not self.resume_allowed():
            return Reply(RESUME_OFF.format(name=self.agent_name or "NAME"))
        return None

    def _resume_all(self):
        refused = self._outside_unavailable()
        if refused:
            return refused
        infos = cs.recent(self.claude_root or cs.projects_root(), RESUME_ALL)
        self.resume_audit("-", "listed Claude sessions on this computer", f"{len(infos)} shown")
        if not infos:
            return Reply("I found no Claude sessions on this computer.")
        lines = ["Claude sessions on this computer, newest first:"]
        for info in infos:
            d = cs.describe(info, cs.LIST_TAIL_BYTES)
            label = cs.snippet(d["title"] or d["last_user"] or "(no preview)", 60)
            where = f" in {d['folder']}" if d["folder"] else ""
            lines.append(f"{info.id[:8]}: {label}{where}, {self._since(self.clock() - info.mtime)}")
        lines.append("\nCarry one on with !resume ID (8 characters are enough). The original is not changed.")
        return Reply("\n".join(lines))

    def _new_session_name(self, wanted, sid):
        """(name, error): the name an attached session gets. A name you ask for must be free; an automatic one is made free."""
        used = set(self.store.known_names())
        if wanted:
            if not SESSION_NAME_RE.match(wanted):
                return None, "A session name can use letters, numbers, - and _ (up to 30 characters)."
            if wanted in used or wanted == "all" or wanted.isdigit():
                return None, f"There is already a session called @{wanted}, or the name can't be used. Pick another name after 'as'."
            return wanted, None
        base = f"resumed-{sid[:6]}"
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base}-{n}"
        return name, None

    def _resume_id(self, key, extra):
        same, wanted, words = False, None, list(extra)
        while words:
            word = words.pop(0).lower()
            if word == "same":
                same = True
            elif word == "as" and words:
                wanted = words.pop(0).lstrip("@").lower()
            else:
                return Reply(RESUME_USAGE)
        if len(key) < cs.MIN_PREFIX:
            return Reply(f"Give at least {cs.MIN_PREFIX} characters of the session id, or a session name from !resume.")
        mine = [n for n in self.store.names() if (self.store.get(n) or {}).get("id", "").startswith(key)]
        if len(mine) == 1:
            if extra:
                return Reply(f"That is your session @{mine[0]}. Send !resume {mine[0]} to switch to it.")
            return self._switch_to(mine[0])
        if len(mine) > 1:
            return Reply("That start matches several of your sessions: " + ", ".join("@" + n for n in mine) + ". Use a name.")
        refused = self._outside_unavailable()
        if refused:
            return refused
        found = cs.find(key, self.claude_root or cs.projects_root())
        if not found:
            return Reply("I can't find a Claude session on this computer that starts with that. "
                         "Send !resume all to see the recent ones.")
        if len(found) > 1:
            lines = ["That matches several Claude sessions. Send more of the id:"]
            for info in found[:5]:
                d = cs.describe(info, cs.LIST_TAIL_BYTES)
                lines.append(f"{info.id[:12]}: {cs.snippet(d['title'] or d['last_user'] or '(no preview)', 50)}, "
                             f"{self._since(self.clock() - info.mtime)}")
            return Reply("\n".join(lines))
        info = found[0]
        name, error = self._new_session_name(wanted, info.id)
        if error:
            return Reply(error)
        new_id = info.id if same else str(uuid.uuid4())
        self.store.put(name, self.backend.name, new_id, fork_of=None if same else info.id)
        self.store.set_mode(name, CHAT)
        self.resume_audit(name, f"attached Claude session {info.id[:8]} ({'continued' if same else 'copied'})", "ok")
        d = cs.describe(info)
        lines = [f"Carried on the Claude session {info.id[:8]} as @{name} "
                 + ("(the same session: new messages are added to it)." if same else "(a copy: the original is not changed)."),
                 "It starts in chat mode (no tools). Send +default to let it work with your approval."]
        if d["title"]:
            lines.append(f"Title: {d['title']}")
        if d["last_user"]:
            lines.append(f"Last question: {d['last_user']}")
        if d["last_assistant"]:
            lines.append(f"Last answer: {d['last_assistant']}")
        notes = []
        if d["folder"]:
            notes.append(f"it began in the folder '{d['folder']}', but here it works in its own WhatsClaw folder")
        if cs.is_long(info):
            notes.append("it is a long conversation, so replies will use more of your Claude limit")
        if notes:
            lines.append("Note: " + "; ".join(notes) + ".")
        return Reply("\n".join(lines))

    def _delete(self, raw):
        """`!delete NAME`: show everything it would remove and wait for yes. Nothing is deleted before that."""
        name = raw.lstrip("@").strip().lower()
        if not SESSION_NAME_RE.match(name):
            return Reply("Say which session to delete for good: !delete NAME   (see !sessions for the names).")
        sess = self.store.get(name)
        plan = sd.plan(name, sess, self.workspace(name), self.workspaces, self.claude_root or cs.projects_root(),
                       self.store.media_of(name))
        if sess is None and plan.nothing:
            return Reply(f"There is no session called @{name}. See !sessions for the names.")
        self._pending_delete = (plan, self.clock() + CONFIRM_SECONDS)
        return Reply(sd.describe(plan) + "\n\nReply yes to delete it, or no to keep it.")

    def _finish_delete(self, plan, yes):
        if not yes:
            return Reply(f"OK, @{plan.name} is kept.")
        result = sd.execute(plan, delete_media=self.media_deleter)
        self.store.forget(plan.name)  # last, so a crash half way leaves the session listed and !delete can be run again
        self._listed = [n for n in self._listed if n != plan.name]
        counts = (f"{len(plan.items)} folder/file item(s), {result.history_lines} history line(s), "
                  f"{result.media['deleted'] + result.media['gone']} of {len(plan.media_ids)} WhatsApp file(s)")
        self.delete_audit(plan.name, f"delete session: {counts}",
                          "failed: " + ", ".join(result.failed) if result.failed else "done")
        text = sd.summary(plan, result) or "Nothing was left to delete."
        return Reply(f"@{plan.name} is gone.\n{text}\nThe chat messages stay until you delete them in the WhatsApp app.")

    def note_media(self, ids):
        """Remember files just sent to WhatsApp (they belong to the session used last)."""
        self.store.add_media(self.store.last, ids)

    def _ask(self, name, body, attachments, io=None, mode=CHAT, model=None):
        """Answer one message in a session. Only one program may use a session at a time: when `whatsclaw start` has it
        open in a terminal, say so instead of writing to the same Claude session from two places."""
        lock = AgentLock(session_lock_path(self.workspace(name)))
        if not lock.acquire():
            return Reply(TERMINAL_BUSY.format(name=name))
        try:
            return self._ask_locked(name, body, attachments, io, mode, model)
        finally:
            lock.release()

    def _ask_locked(self, name, body, attachments, io=None, mode=CHAT, model=None):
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
        self.store.add_media(name, [a.media_id for a in moved if a.media_id])  # so !delete can remove them from WhatsApp
        sid = sess["id"] if sess else None
        prompt = compose_prompt(body, moved)
        blind = [a.name for a in moved if a.kind == "image"] if not self.backend.supports_images() else []
        if blind:
            prompt += ("\n\n(Note: the user attached image file(s) you cannot view: " + ", ".join(blind) +
                       ". Tell them this agent cannot see images.)")
        if self.send_allowed():  # said every turn: an old session may still believe it can only send new files
            prompt += SEND_NOTE
        history = None
        if not self.backend.resumable:  # the backend can't continue a session: replay the saved chat instead
            history = History(os.path.join(work, "history.json"))
            prompt = history.render(prompt)
        # A backend that can resume still keeps a short copy of the chat, so if its saved session is ever lost
        # (removed, or made under another account) the conversation starts again with the last messages.
        memo = History(os.path.join(work, "history.json")) if history is None and getattr(self.backend, "keeps_history", False) else None

        fork = sess.get("fork_of") if sess else None  # the first turn of an attached session is a copy of an older one

        def go(text_in, session):
            extra = {"fork_from": fork} if fork and session is not None and session == sid else {}
            if io is None:
                return self.backend.ask(text_in, None if history else session, label=f"whatsclaw-{name}",
                                        attachments=moved, workdir=work, **self._model_args(name, model), **extra)
            spec = MODES[mode]
            io.visible = spec.visible

            def progress(tool, tool_input):
                io.progress(tool, tool_input)
                if spec.visible and io.record:
                    io.record(name, mode, tool, tool_input)

            timer = None
            if not spec.asks and io.handle is not None:  # nothing waits for you here, so a runaway task needs a limit
                timer = threading.Timer(self.turn_timeout, self._time_out, (io.handle,))
                timer.daemon = True
                timer.start()
            try:
                return self.backend.ask_stream(
                    text_in, session, label=f"whatsclaw-{name}", attachments=moved, workdir=work,
                    decide=lambda tool, tool_input: io.decide(name, tool, tool_input), progress=progress,
                    handle=io.handle, mode=mode, deny_rules=self.deny_rules, **self._model_args(name, model), **extra)
            finally:
                if timer:
                    timer.cancel()

        notes = []
        try:
            try:
                text, new_id = go(prompt, sid)
            except SessionLost:
                if sid is None or memo is None:
                    raise
                notes.append("(I couldn't continue the earlier Claude session, so I started a new one and gave it your last messages.)")
                text, new_id = go(memo.render(prompt), None)
        except BackendError as e:
            if getattr(e, "friendly", False):  # written for the user: show it instead of a generic error
                return Reply(str(e))
            raise
        taken = self.backend.take_notice()
        if taken:
            notes.append(taken)
        if history:
            new_id = sid or str(uuid.uuid4())
        self.store.put(name, self.backend.name, new_id)  # only saved after a successful reply
        clean, files = materialize(text, os.path.join(work, "outbox"), moved,
                                   external=lambda raw: self._agent_send(name, raw))
        log = history or memo
        if log:
            names = ", ".join(a.name for a in moved)
            log.append(body or f"(sent {names})", clean)
        return Reply(clean + ("\n\n" + "\n".join(notes) if notes else ""), files)

    def _model_args(self, name, model):
        """model= and effort= for the backend, only when it can switch (older plugin backends don't know them)."""
        if not getattr(self.backend, "model_switch", False):
            return {}
        return {"model": model, "effort": self.store.effort(name)}

    def _time_out(self, handle):
        handle.reason = f"time limit of {self.turn_timeout // 60} min reached"
        handle.cancel()
