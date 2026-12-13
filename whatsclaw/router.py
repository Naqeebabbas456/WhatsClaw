"""Turn an incoming chat message into a backend call.

  @name message   -> use (or create) session "name"
  @name           -> switch to session "name"
  message         -> continue the most recently used session
  !sessions       -> list sessions
  !forget name    -> stop resuming a session
"""
import re

NAME_RE = re.compile(r"^@([A-Za-z0-9_-]{1,30})(?:\s+(.*))?$", re.S)


class Router:
    def __init__(self, store, backend):
        self.store = store
        self.backend = backend

    def handle(self, text):
        t = text.strip()
        low = t.lower()
        if low == "!sessions":
            names = ", ".join(self.store.names()) or "(none yet)"
            return (f"Sessions: {names}\nCurrent: @{self.store.last}\n"
                    f"Backend: {self.backend.name}\n"
                    "Use '@name message' to switch or create one.")
        if low.startswith("!forget "):
            name = t.split(None, 1)[1].lstrip("@").lower()
            self.store.forget(name)
            return f"Forgot @{name}. Its history stays on disk, but it won't be resumed."
        m = NAME_RE.match(t)
        if m:
            name, body = m.group(1).lower(), (m.group(2) or "").strip()
            if not body:
                self.store.set_last(name)
                return f"Switched to @{name}. Your next messages go there."
        else:
            name, body = self.store.last, t
        return f"[@{name}] " + self._ask(name, body)

    def _ask(self, name, body):
        sess = self.store.get(name)
        if sess and sess["backend"] != self.backend.name:
            return (f"Session @{name} was made with the {sess['backend']} backend but "
                    f"{self.backend.name} is running. Use '!forget {name}' or pick another name.")
        sid = sess["id"] if sess else None
        reply, new_id = self.backend.ask(body, sid, label=f"whatsclaw-{name}")
        self.store.put(name, self.backend.name, new_id)  # only saved after a successful reply
        return reply
