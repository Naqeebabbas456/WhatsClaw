"""Poll position and handled-message ids, so a restart or crash never loses or repeats replies."""
import json
import os

KEEP = 200


class State:
    def __init__(self, path):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        self.offset = d.get("offset")
        self.handled = list(d.get("handled", []))[-KEEP:]
        self.owner = d.get("owner") if isinstance(d.get("owner"), str) else None  # who the phone chat is with

    def seen(self, message_id):
        return message_id in self.handled

    def mark(self, message_id):
        self.handled = (self.handled + [message_id])[-KEEP:]
        self.save()

    def set_offset(self, offset):
        self.offset = offset
        self.save()

    def set_owner(self, owner):
        if owner and owner != self.owner:
            self.owner = owner
            self.save()

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"offset": self.offset, "handled": self.handled, "owner": self.owner}, f)
        os.replace(tmp, self.path)
