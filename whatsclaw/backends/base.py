class BackendError(RuntimeError):
    """A backend could not produce a reply."""


class Backend:
    """An AI agent that can hold a resumable conversation.

    `text` already contains any document text. `attachments` (media.Attachment) lets a
    backend pass images natively. `workdir` is this session's own folder.

    ask() returns (reply_text, session_id). Pass session_id=None to start a new
    conversation; pass the id you got back to continue it.
    """

    name = "base"

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        raise NotImplementedError
