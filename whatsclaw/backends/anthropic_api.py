import base64
import json
import os
import uuid

from ..models import api_id
from .base import Backend, BackendError


class AnthropicAPIBackend(Backend):
    """Claude via the Anthropic API (needs ANTHROPIC_API_KEY). Has no tools at all.

    The conversation is saved in the session's folder so it survives restarts. Images are sent
    to the model for the current message only; later turns see a short placeholder.
    """

    name = "anthropic-api"

    def __init__(self, system, model=None, max_turns=20, cwd=None, tools="read"):
        import anthropic  # imported lazily: only needed in this mode

        self.client = anthropic.Anthropic()
        self.system, self.model, self.max_turns = system, model or "claude-sonnet-5-5", int(max_turns)
        self.cwd = cwd
        self.history = {}

    def supports_images(self):
        return True

    def diagnose(self):
        if os.environ.get("ANTHROPIC_API_KEY"):
            return [("ok", "ANTHROPIC_API_KEY is set")]
        return [("fail", "ANTHROPIC_API_KEY is not set (create a key at console.anthropic.com)")]

    def _path(self, session_id, workdir):
        folder = workdir or self.cwd
        return os.path.join(folder, f"history-{session_id}.json") if folder else None

    def _load(self, session_id, workdir):
        if session_id not in self.history:
            path, saved = self._path(session_id, workdir), []
            if path and os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        saved = json.load(f)
                except (OSError, ValueError):
                    saved = []
            self.history[session_id] = saved
        return self.history[session_id]

    def _save(self, session_id, workdir):
        path = self._path(session_id, workdir)
        if not path:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.history[session_id], f, ensure_ascii=False)
        os.replace(tmp, path)

    model_switch = True

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None):
        session_id = session_id or str(uuid.uuid4())
        h = self._load(session_id, workdir)
        blocks = []
        for a in attachments:
            if a.kind == "image" and a.mime in ("image/jpeg", "image/png", "image/gif", "image/webp"):
                with open(a.path, "rb") as f:
                    data = base64.b64encode(f.read()).decode()
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": a.mime, "data": data}})
        messages = h[-(self.max_turns - 1):] if self.max_turns > 1 else []
        messages = messages + [{"role": "user", "content": blocks + [{"type": "text", "text": text}] if blocks else text}]
        try:
            resp = self.client.messages.create(model=api_id(model or self.model), max_tokens=1000,
                                               system=self.system, messages=messages)
        except Exception as e:  # noqa: BLE001
            raise BackendError(str(e)[:300]) from e
        out = "".join(b.text for b in resp.content if b.type == "text")
        saved_text = text + "".join(f"\n[image: {a.name}]" for a in attachments if a.kind == "image")
        h.append({"role": "user", "content": saved_text})
        h.append({"role": "assistant", "content": out})
        del h[:-self.max_turns]
        self._save(session_id, workdir)
        return out, session_id
