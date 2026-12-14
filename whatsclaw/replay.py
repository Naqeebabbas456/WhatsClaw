"""Conversation memory for backends that cannot resume a session themselves.

WhatsClaw saves each exchange and pastes the recent ones in front of the next message.
"""
import json
import os

MAX_TURNS = 20           # exchanges kept in the prompt
MAX_CHARS = 20000        # total size of the replayed history
ENTRY_CHARS = 4000       # each saved message is cut to this length


class History:
    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return [t for t in data if isinstance(t, dict) and "user" in t and "assistant" in t]
        except (OSError, ValueError):
            return []

    def append(self, user, assistant):
        turns = self.load() + [{"user": user[:ENTRY_CHARS], "assistant": assistant[:ENTRY_CHARS]}]
        turns = turns[-MAX_TURNS:]
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(turns, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def clear(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def render(self, new_text):
        """The prompt to send: earlier exchanges (newest kept first when trimming) then the new message."""
        turns, size, kept = self.load(), 0, []
        for t in reversed(turns):
            size += len(t["user"]) + len(t["assistant"])
            if size > MAX_CHARS:
                break
            kept.append(t)
        if not kept:
            return new_text
        lines = ["Conversation so far:"]
        for t in reversed(kept):
            lines += [f"User: {t['user']}", f"Assistant: {t['assistant']}"]
        lines += ["", "Now reply to the user's new message, using the conversation above as context.", "",
                  f"User: {new_text}"]
        return "\n".join(lines)
