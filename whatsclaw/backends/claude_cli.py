import subprocess
import uuid

from .base import Backend, BackendError


class ClaudeCLIBackend(Backend):
    """Official, unmodified `claude` CLI signed in as the user.

    Built-in tools are disabled (--tools "") so a chat message can never run
    commands on the host.
    """

    name = "claude-cli"

    def __init__(self, system, cwd, binary="claude", timeout=180):
        self.system, self.cwd, self.binary, self.timeout = system, cwd, binary, timeout

    def ask(self, text, session_id=None, label=None):
        cmd = [self.binary, "-p", "--tools", "", "--system-prompt", self.system,
               "--disable-slash-commands"]
        if session_id:
            cmd += ["--resume", session_id]
        else:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
            if label:
                cmd += ["--name", label]
        r = subprocess.run(cmd, input=text, capture_output=True, text=True,
                           timeout=self.timeout, cwd=self.cwd)
        if r.returncode != 0:
            raise BackendError(r.stderr[:300])
        return r.stdout.strip(), session_id
