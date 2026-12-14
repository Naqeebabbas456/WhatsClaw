"""Turn an incoming chat message into a backend call.

  @name message   -> use (or create) session "name"
  @name           -> switch to session "name"
  message         -> continue the most recently used session
  !sessions       -> list sessions
  !forget name    -> stop resuming a session
"""
import os
import re
import shutil
from dataclasses import dataclass, field

from .compat import safe_component
from .media import compose_prompt
from .outbound import materialize

NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)


@dataclass
class Reply:
    text: str
    files: list = field(default_factory=list)


class Router:
    def __init__(self, store, backend, workspaces):
        self.store, self.backend, self.workspaces = store, backend, workspaces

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
        if low.startswith("!forget "):
            name = t.split(None, 1)[1].lstrip("@").lower()
            self.store.forget(name)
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
        text, new_id = self.backend.ask(compose_prompt(body, moved), sid, label=f"whatsclaw-{name}",
                                        attachments=moved, workdir=work)
        self.store.put(name, self.backend.name, new_id)  # only saved after a successful reply
        clean, files = materialize(text, os.path.join(work, "outbox"), moved)
        return Reply(clean, files)
