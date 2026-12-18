"""Named session store, persisted as JSON so sessions survive restarts."""
import json
import os


class SessionStore:
    def __init__(self, path):
        self.path = path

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
        self._save(data)

    def put(self, name, backend, session_id):
        data = self._load()
        data["sessions"][name] = {"backend": backend, "id": session_id}
        data["last"] = name
        self._save(data)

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

    def forget(self, name):
        data = self._load()
        data["sessions"].pop(name, None)
        for key in ("stream", "modes", "until", "return", "models", "efforts"):
            data[key].pop(name, None)
        if data["last"] == name:
            data["last"] = "main"
        self._save(data)
