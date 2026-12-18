class BackendError(RuntimeError):
    """A backend could not produce a reply."""


class TurnHandle:
    """Lets another thread cancel a running streamed turn (for !stop)."""

    def __init__(self):
        self.proc = None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.kill()


class Backend:
    """An AI agent that can answer chat messages.

    Every backend is built as ``Backend(system, cwd, model=None, tools="read", **options)``, where
    ``options`` are the extra keys from the agent's section of config.toml.

    ask() returns (reply_text, session_id). Pass session_id=None to start a new conversation and the
    id you got back to continue it. ``text`` already contains any document text; ``attachments``
    (media.Attachment) lets a backend pass images natively; ``workdir`` is this session's own folder.

    Capability flags let WhatsClaw adapt to what a backend can do:

    * ``resumable``: ask() can continue an earlier conversation from its id. If False, WhatsClaw
      replays the saved conversation inside each prompt instead (see replay.py) and always passes
      session_id=None.
    * ``can_restrict_tools``: the backend honours ``tools = "none"``. If False, a warning is shown.
    * ``supports_images()``: images are passed to the model.
    * ``streaming``: the backend implements ask_stream(), which lets the agent run tools while asking the
      owner for approval (``@name +stream``).
    """

    name = "base"
    resumable = True
    can_restrict_tools = True
    streaming = False

    def supports_images(self):
        return False

    def diagnose(self):
        """Self-check for `whatsclaw doctor`: a list of (level, message), level "ok", "warn" or "fail"."""
        return []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        raise NotImplementedError

    def ask_stream(self, text, session_id=None, label=None, attachments=(), workdir=None,
                   decide=None, progress=None, handle=None):
        """Like ask(), but the agent may use tools. Before each risky action call ``decide(tool, input)``,
        which returns (allowed, message_for_the_agent). ``progress(tool, input)`` reports each tool call and
        ``handle`` (TurnHandle) lets !stop cancel the turn."""
        raise NotImplementedError
