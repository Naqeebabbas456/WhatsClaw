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
        data.setdefault("stream", {})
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

    def is_stream(self, name):
        return bool(self._load()["stream"].get(name))

    def set_stream(self, name, on):
        data = self._load()
        if on:
            data["stream"][name] = True
        else:
            data["stream"].pop(name, None)
        self._save(data)

    def forget(self, name):
        data = self._load()
        data["sessions"].pop(name, None)
        data["stream"].pop(name, None)
        if data["last"] == name:
            data["last"] = "main"
        self._save(data)
