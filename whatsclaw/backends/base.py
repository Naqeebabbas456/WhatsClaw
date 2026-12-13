class BackendError(RuntimeError):
    """A backend could not produce a reply."""


class Backend:
    """An AI agent that can hold a resumable conversation.

    ask() returns (reply_text, session_id). Pass session_id=None to start a new
    conversation; pass the id you got back to continue it.
    """

    name = "base"

    def ask(self, text, session_id=None, label=None):
        raise NotImplementedError
