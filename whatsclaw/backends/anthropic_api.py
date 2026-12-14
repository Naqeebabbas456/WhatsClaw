import base64
import uuid

from .base import Backend, BackendError


class AnthropicAPIBackend(Backend):
    """Claude via the Anthropic API (needs ANTHROPIC_API_KEY). History is kept in memory."""

    name = "anthropic-api"

    def __init__(self, system, model="claude-sonnet-5-5", max_turns=20):
        import anthropic  # imported lazily: only needed in this mode

        self.client = anthropic.Anthropic()
        self.system, self.model, self.max_turns = system, model, max_turns
        self.history = {}

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        session_id = session_id or str(uuid.uuid4())
        h = self.history.setdefault(session_id, [])
        blocks = []
        for a in attachments:
            if a.kind == "image" and a.mime in ("image/jpeg", "image/png", "image/gif", "image/webp"):
                with open(a.path, "rb") as f:
                    data = base64.b64encode(f.read()).decode()
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": a.mime, "data": data}})
        h.append({"role": "user", "content": blocks + [{"type": "text", "text": text}] if blocks else text})
        del h[:-self.max_turns]
        try:
            resp = self.client.messages.create(model=self.model, max_tokens=1000,
                                               system=self.system, messages=h)
        except Exception as e:  # noqa: BLE001
            h.pop()
            raise BackendError(str(e)[:300]) from e
        out = "".join(b.text for b in resp.content if b.type == "text")
        h.append({"role": "assistant", "content": out})
        return out, session_id
