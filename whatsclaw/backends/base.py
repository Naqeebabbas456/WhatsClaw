class BackendError(RuntimeError):
    """A backend could not produce a reply."""


class FriendlyError(BackendError):
    """A failure whose message is written for the user and is safe to show in the chat (no keys, no raw output)."""

    friendly = True


class SessionLost(BackendError):
    """The saved session can't be continued (it was removed, or belongs to another account)."""


class AllTokensLimited(FriendlyError):
    """Every Claude token of the agent is at its usage limit (or rejected). ``until`` is when the first returns."""

    def __init__(self, message, until=None):
        super().__init__(message)
        self.until = until


class TurnHandle:
    """Lets another thread cancel a running streamed turn (for !stop)."""

    def __init__(self):
        self.proc = None
        self.cancelled = False
        self.reason = None  # why it was cancelled, when it wasn't the owner (for example a time limit)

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
    model_switch = False  # ask() and ask_stream() accept model= and effort=, so a session can pick its own model
    resume_by_id = False  # a chat can attach a session made outside WhatsClaw (!resume ID); ask() then accepts fork_from=
    keeps_history = False  # WhatsClaw saves the chat so a lost session can be started again with the recent turns

    def take_notice(self):
        """A one-line note about something that happened during the last turn (for example a token switch), or ""."""
        return ""

    def token_status(self):
        """Lines describing the Claude tokens in use, or None when the backend has no such thing."""
        return None

    def supports_images(self):
        return False

    def diagnose(self):
        """Self-check for `whatsclaw doctor`: a list of (level, message), level "ok", "warn" or "fail"."""
        return []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None):
        """``model`` and ``effort`` are only passed when ``model_switch`` is True; they override the agent's own."""
        raise NotImplementedError

    def ask_stream(self, text, session_id=None, label=None, attachments=(), workdir=None,
                   decide=None, progress=None, handle=None, mode="default", deny_rules=(), model=None,
                   effort=None):
        """Like ask(), but the agent may use tools. ``mode`` is one of whatsclaw.modes.MODES. Before each risky
        action call ``decide(tool, input)``, which returns (allowed, message_for_the_agent) (not called in modes
        where the agent never asks). ``progress(tool, input)`` reports each tool call, ``handle`` (TurnHandle)
        lets !stop cancel the turn, and ``deny_rules`` are things the agent must never do in any mode."""
        raise NotImplementedError
