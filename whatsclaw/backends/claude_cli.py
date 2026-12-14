import os
import uuid

from ..compat import command, find_binary, run, version_of
from .base import Backend, BackendError


class ClaudeCLIBackend(Backend):
    """Official, unmodified `claude` CLI signed in as the user.

    With tools = "read" (the default) only the read-only `Read` tool is enabled (to view
    images/PDFs), and Claude Code only allows it inside the session's own folder. With
    tools = "none" every tool is off. Never Bash, Write or Edit.
    """

    name = "claude-cli"

    def __init__(self, system, cwd, binary="claude", timeout=180, model=None, tools="read"):
        self.system, self.cwd, self.binary, self.timeout = system, cwd, binary, timeout
        self.model, self.tools = model, tools
        # The prompt goes in a file: long text with quotes/<tags> breaks as a command-line argument on Windows.
        os.makedirs(cwd, exist_ok=True)
        self.prompt_file = os.path.join(cwd, "system-prompt.txt")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write(system)

    def supports_images(self):
        return self.tools == "read"  # images are viewed with the Read tool

    def diagnose(self):
        path = find_binary(self.binary)
        if not path:
            return [("fail", f"{self.binary!r} was not found on PATH. Install Claude Code, then run 'claude' once to sign in.")]
        version = version_of(command(self.binary))
        return [("ok", f"found {path}" + (f" ({version})" if version else "")),
                ("warn", "sign-in can't be checked from here; if replies fail, run 'claude' once and sign in")]

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        cmd = [*command(self.binary), "-p", "--tools", "Read" if self.tools == "read" else "",
               "--system-prompt-file", self.prompt_file, "--disable-slash-commands"]
        if self.model:
            cmd += ["--model", self.model]
        if session_id:
            cmd += ["--resume", session_id]
        else:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
            if label:
                cmd += ["--name", label]
        work = workdir or self.cwd
        hints = [os.path.relpath(a.path, work) for a in attachments if a.kind == "image" or a.mime == "application/pdf"]
        if hints and self.tools == "read":
            text += "\n\nView these files with the Read tool: " + ", ".join(hints)
        r = run(cmd, text, work, self.timeout)
        if r.returncode != 0:
            raise BackendError(r.stderr[:300])
        return r.stdout.strip(), session_id
