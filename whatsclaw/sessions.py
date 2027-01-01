"""Named session store, persisted as JSON so sessions survive restarts."""
import json
import os
import time


class SessionStore:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data.setdefault("last", "main")
        data.setdefault("sessions", {})
        data.setdefault("stream", {})   # older files: {name: true} meant approval mode
        data.setdefault("modes", {})
        data.setdefault("until", {})    # name -> time a dangerous session expires
        data.setdefault("return", {})   # name -> the mode to go back to after a plan is approved
        data.setdefault("models", {})   # name -> model chosen with +model
        data.setdefault("efforts", {})  # name -> effort chosen with +effort
        data.setdefault("used", {})     # name -> when it was last used (seconds); older files have none
        data.setdefault("pending", {})  # name -> {"id", "at"}: opened in a terminal, not yet known to have a conversation
        data.setdefault("media", {})    # name -> [{"id", "at"}]: WhatsApp files sent or received, so !delete can remove them
        return data

    def _save(self, data):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)

    @property
    def last(self):
        return self._load()["last"]

    def get(self, name):
        """Return {"backend": ..., "id": ...} or None."""
        return self._load()["sessions"].get(name)

    def names(self):
        return sorted(self._load()["sessions"])

    def set_last(self, name):
        data = self._load()
        data["last"] = name
        data["used"][name] = self.clock()
        self._save(data)

    def put(self, name, backend, session_id, fork_of=None):
        """Save a conversation. `fork_of` is an older session id the first turn must be forked from: session_id
        is then the id the fork will get, and the entry loses `fork_of` as soon as a turn succeeds (put without it)."""
        data = self._load()
        entry = {"backend": backend, "id": session_id}
        if fork_of:
            entry["fork_of"] = fork_of
        data["sessions"][name] = entry
        data["last"] = name
        data["used"][name] = self.clock()
        self._save(data)

    def used_at(self, name):
        """When the session was last used (seconds), or None for a session from before WhatsClaw kept this."""
        value = self._load()["used"].get(name)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def recent(self, limit=None):
        """Session names with a conversation, the most recently used first. Names with no known time come last, A to Z."""
        data = self._load()
        names = list(data["sessions"])
        times = data["used"]

        def stamp(n):
            v = times.get(n)
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        known = sorted((n for n in names if stamp(n) is not None), key=lambda n: (-stamp(n), n))
        rest = sorted(n for n in names if stamp(n) is None)
        out = known + rest
        return out[:limit] if limit else out

    def mode(self, name, now=None):
        """The session's mode: 'chat' (no tools) unless it was switched. An expired dangerous session is 'default'."""
        data = self._load()
        mode = data["modes"].get(name) or ("default" if data["stream"].get(name) else "chat")
        until = data["until"].get(name)
        if mode == "danger" and until is not None and now is not None and now > until:
            return "default"
        return mode

    def set_mode(self, name, mode, until=None, previous=None):
        data = self._load()
        data["stream"].pop(name, None)
        if mode == "chat":
            data["modes"].pop(name, None)
        else:
            data["modes"][name] = mode
        data["until"].pop(name, None)
        if until is not None:
            data["until"][name] = until
        if previous is not None:
            data["return"][name] = previous
        self._save(data)

    def return_mode(self, name):
        return self._load()["return"].get(name, "default")

    def is_stream(self, name):
        return self.mode(name) != "chat"

    def set_stream(self, name, on):
        self.set_mode(name, "default" if on else "chat")

    def model(self, name):
        return self._load()["models"].get(name)

    def effort(self, name):
        return self._load()["efforts"].get(name)

    def set_model(self, name, model):
        data = self._load()
        (data["models"].__setitem__(name, model) if model else data["models"].pop(name, None))
        self._save(data)

    def set_effort(self, name, effort):
        data = self._load()
        (data["efforts"].__setitem__(name, effort) if effort else data["efforts"].pop(name, None))
        self._save(data)

    def known_names(self):
        """Every session name WhatsClaw has anything for: a conversation, a mode, a model or an effort."""
        data = self._load()
        return sorted(set(data["sessions"]) | set(data["modes"]) | set(data["models"]) | set(data["efforts"]))

    def chosen_models(self):
        return dict(self._load()["models"])

    def clear_models(self):
        """Forget every session's own model, so they all use the default. Returns how many were set."""
        data = self._load()
        count = len(data["models"])
        data["models"] = {}
        self._save(data)
        return count

    MEDIA_KEEP = 200            # at most this many ids per session
    MEDIA_DAYS = 30             # WhatsApp drops a file after 30 days, so an older id is not worth keeping

    def add_media(self, name, ids):
        """Remember WhatsApp media ids used in a session (newest kept, ids older than 30 days dropped)."""
        ids = list(dict.fromkeys(i for i in ids if isinstance(i, str) and i))
        if not ids:
            return
        data = self._load()
        now = self.clock()
        kept = [m for m in data["media"].get(name, [])
                if isinstance(m, dict) and now - m.get("at", 0) < self.MEDIA_DAYS * 86400 and m.get("id") not in ids]
        kept += [{"id": i, "at": now} for i in ids]
        data["media"][name] = kept[-self.MEDIA_KEEP:]
        self._save(data)

    def media_of(self, name):
        """The media ids remembered for a session, oldest first."""
        return [m["id"] for m in self._load()["media"].get(name, []) if isinstance(m, dict) and m.get("id")]

    def drop_media(self, name, ids):
        data = self._load()
        gone = set(ids)
        data["media"][name] = [m for m in data["media"].get(name, []) if m.get("id") not in gone]
        if not data["media"][name]:
            data["media"].pop(name, None)
        self._save(data)

    def pending(self, name):
        """{"id", "at"} of a session opened in a terminal that nothing has confirmed yet, or None."""
        return self._load()["pending"].get(name)

    def pending_names(self):
        return sorted(self._load()["pending"])

    def set_pending(self, name, session_id):
        """Remember the id of a session `whatsclaw start` just opened. It is not a session the chat can use yet (the
        conversation may never be written); it only lets the next start find the conversation after a crash."""
        data = self._load()
        data["pending"][name] = {"id": session_id, "at": self.clock()}
        self._save(data)

    def clear_pending(self, name):
        data = self._load()
        if data["pending"].pop(name, None) is not None:
            self._save(data)

    def forget(self, name):
        data = self._load()
        data["sessions"].pop(name, None)
        for key in ("stream", "modes", "until", "return", "models", "efforts", "used", "media", "pending"):
            data[key].pop(name, None)
        if data["last"] == name:
            data["last"] = "main"
        self._save(data)
