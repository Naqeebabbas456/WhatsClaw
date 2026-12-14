import os
import subprocess
import uuid

from .base import Backend, BackendError


class ClaudeCLIBackend(Backend):
    """Official, unmodified `claude` CLI signed in as the user.

    Only the read-only `Read` tool is enabled (to view images/PDFs), and Claude Code
    only allows it inside the session's own folder. No Bash, Write or Edit.
    """

    name = "claude-cli"

    def __init__(self, system, cwd, binary="claude", timeout=180):
        self.system, self.cwd, self.binary, self.timeout = system, cwd, binary, timeout

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        cmd = [self.binary, "-p", "--tools", "Read", "--system-prompt", self.system,
               "--disable-slash-commands"]
        if session_id:
            cmd += ["--resume", session_id]
        else:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
            if label:
                cmd += ["--name", label]
        work = workdir or self.cwd
        hints = [os.path.relpath(a.path, work) for a in attachments if a.kind == "image" or a.mime == "application/pdf"]
        if hints:
            text += "\n\nView these files with the Read tool: " + ", ".join(hints)
        r = subprocess.run(cmd, input=text, capture_output=True, text=True,
                           timeout=self.timeout, cwd=work)
        if r.returncode != 0:
            raise BackendError(r.stderr[:300])
        return r.stdout.strip(), session_id
