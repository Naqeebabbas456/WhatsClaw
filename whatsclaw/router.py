"""Turn an incoming chat message into a backend call.

  @name message   -> use (or create) session "name"
  @name           -> switch to session "name"
  message         -> continue the most recently used session
  !sessions       -> list sessions
  !forget name    -> stop resuming a session
  !agents         -> list the agents running on this host
  !help           -> list these commands
"""
import os
import re
import shutil
import uuid
from dataclasses import dataclass, field

from .compat import safe_component
from .media import compose_prompt
from .outbound import materialize
from .replay import History

NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)


HELP = ("@name message - use (or create) the session called name\n"
        "message - continue the last session you used\n"
        "!sessions - list your sessions\n"
        "!forget name - stop resuming a session\n"
        "!agents - list the agents on this host")


@dataclass
class Reply:
    text: str
    files: list = field(default_factory=list)


class Router:
    def __init__(self, store, backend, workspaces, about=None):
        self.store, self.backend, self.workspaces = store, backend, workspaces
        self.about = about  # callable returning the text for !agents

    def workspace(self, name):
        return os.path.join(self.workspaces, safe_component(name))

    def handle(self, text, attachments=()):
        t = text.strip()
        low = t.lower()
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
        m = NAME_RE.match(t)
        if m:
            name, body = m.group(1).lower(), (m.group(2) or "").strip()
            if not body:
                self.store.set_last(name)
                return Reply(f"Switched to @{name}. Your next messages go there.")
        else:
            name, body = self.store.last, t
        reply = self._ask(name, body, attachments)
        reply.text = f"[@{name}] " + reply.text
        return reply

    def _ask(self, name, body, attachments):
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
