"""Thin client for the WhatsApp Agent Platform API (personal agents)."""
import os
import sys
import time

import requests

from .style import split_message

BASE = "https://api.whatsapp.com/agent/v1"
MAX_TEXT = 4000  # API limit is 4096 characters per text message


class AuthError(RuntimeError):
    """WhatsApp rejected this agent's API key (revoked, rotated or mistyped). Retrying won't help."""


class PollConflict(RuntimeError):
    """Another poller is using the same key (HTTP 409): a second WhatsClaw, or two agents sharing a key."""


class AgentClient:
    def __init__(self, token, base=BASE, session=None):
        self.base = base
        self.http = session or requests.Session()
        self.http.headers["Authorization"] = f"Bearer {token}"

    def poll(self, offset=None, limit=50, timeout=25):
        """Long-poll for updates. Returns the JSON dict, or None on an empty (204) poll."""
        params = {"limit": limit, "timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        r = self.http.get(f"{self.base}/updates", params=params, timeout=timeout + 35)
        if r.status_code == 204:
            return None
        if r.status_code in (400, 401):  # we only send integer parameters, so 400 means an invalid key
            raise AuthError(f"WhatsApp rejected the API key (HTTP {r.status_code}). "
                            "Generate a new key in Chat info > API key and update this agent.")
        if r.status_code == 409:
            raise PollConflict("another process is already polling with this key")
        if r.status_code == 429:
            time.sleep(15)
            return None
        r.raise_for_status()
        return r.json()

    def check(self):
        """Ask WhatsApp, without waiting, whether this key is accepted.

        Returns "ok" or "in_use" (valid, but another process is polling with it right now).
        Raises AuthError for a rejected key. Note that this is a poll: it briefly displaces
        another poller using the same key.
        """
        r = self.http.get(f"{self.base}/updates", params={"limit": 1, "timeout": 0}, timeout=20)
        if r.status_code in (400, 401):
            raise AuthError(f"WhatsApp rejected the API key (HTTP {r.status_code}).")
        if r.status_code == 409:
            return "in_use"
        r.raise_for_status()
        return "ok"

    def send_text(self, to, text):
        # Limits: 12 sends/min, no concurrent sends to one recipient.
        for part in split_message(text, MAX_TEXT):
            r = self.http.post(
                f"{self.base}/messages",
                json={"messaging_product": "whatsapp", "to": to, "type": "text",
                      "text": {"body": part}},
                timeout=60,
            )
            if r.status_code == 429:
                time.sleep(10)
            elif not r.ok:
                print("send failed", r.status_code, r.text, file=sys.stderr)
            time.sleep(1)

    def download_media(self, media_id, max_bytes=20 * 1024 * 1024):
        """Fetch an inbound media file. Returns (bytes, mime_type)."""
        meta = self.http.get(f"{self.base}/media/{media_id}", timeout=30)
        meta.raise_for_status()
        info = meta.json()
        if info.get("file_size", 0) > max_bytes:
            raise ValueError(f"file too large ({info['file_size']} bytes)")
        r = self.http.get(info["url"], timeout=120)
        r.raise_for_status()
        return r.content, info.get("mime_type")

    def send_document(self, to, path, filename, mime):
        """Upload a file (<=16 MB) and send it as a WhatsApp document."""
        if os.path.getsize(path) > 16 * 1024 * 1024:
            raise ValueError("file too large to send (16 MB limit)")
        with open(path, "rb") as f:
            up = self.http.post(f"{self.base}/media", data={"messaging_product": "whatsapp", "type": mime},
                                files={"file": (filename, f, mime)}, timeout=120)
        up.raise_for_status()
        media_id = up.json()["id"]
        r = self.http.post(f"{self.base}/messages",
                           json={"messaging_product": "whatsapp", "to": to, "type": "document",
                                 "document": {"id": media_id, "filename": filename}},
                           timeout=60)
        r.raise_for_status()
        return media_id

    def delete_media(self, media_id):
        """Delete a file WhatsApp holds for this agent. Returns "deleted", "gone" (already expired or unknown) or
        "failed". Never raises: a lost network must not stop the rest of a clean-up."""
        try:
            r = self.http.delete(f"{self.base}/media/{media_id}", timeout=30)
        except Exception:  # noqa: BLE001
            return "failed"
        if r.ok:
            return "deleted"
        return "gone" if r.status_code == 400 else "failed"  # the manual: 400 / code 100 is an unknown or expired id

    def mark_read(self, message_id, typing=True):
        body = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
        if typing:
            body["typing_indicator"] = {"type": "text"}
        self.http.post(f"{self.base}/statuses", json=body, timeout=30)


def iter_messages(update):
    """Yield every inbound message dict from a poll response."""
    for entry in update.get("entry", []):
        for change in entry.get("changes", []):
            yield from change.get("value", {}).get("messages", [])
