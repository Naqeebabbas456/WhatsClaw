import json
import os

from ..compat import command, find_binary, run, version_of
from .base import Backend, BackendError

REPLY_TYPES = ("agent_message", "assistant_message")


def parse_events(stdout):
    """Parse `codex exec --json` JSONL output -> (thread_id, last_reply_text)."""
    thread_id, reply = None, None
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue  # ignore any non-JSON noise
        kind = ev.get("type")
        if kind == "thread.started":
            thread_id = ev.get("thread_id") or thread_id
        elif kind == "item.completed":
            item = ev.get("item") or {}
            if item.get("type") in REPLY_TYPES and item.get("text"):
                reply = item["text"]
        elif kind == "turn.failed":
            raise BackendError(str((ev.get("error") or {}).get("message", "codex turn failed"))[:300])
        elif kind == "error":
            raise BackendError(str(ev.get("message", "codex error"))[:300])
    return thread_id, reply


class CodexCLIBackend(Backend):
    """OpenAI Codex CLI (`codex exec`), signed in with `codex login` or CODEX_API_KEY.

    Codex cannot disable its shell tool, so it runs in a read-only sandbox. It may
    still be able to READ files your user can read. Only use it for your own account.
    """

    name = "codex-cli"
    can_restrict_tools = False  # the shell tool can't be turned off, only sandboxed read-only

    def __init__(self, system, cwd, binary="codex", model=None, timeout=300, tools="read"):
        self.system, self.cwd, self.binary = system, cwd, binary
        self.model, self.timeout, self.tools = model, timeout, tools

    def supports_images(self):
        return True

    def diagnose(self):
        path = find_binary(self.binary)
        if not path:
            return [("fail", f"{self.binary!r} was not found on PATH. Install the Codex CLI, then run 'codex login'.")]
        out = [("ok", f"found {path}" + (f" ({v})" if (v := version_of(command(self.binary))) else ""))]
        try:
            r = run([*command(self.binary), "login", "status"], None, None, 20)
            text = (r.stdout or r.stderr or "").strip()
            if r.returncode != 0 or "not logged in" in text.lower():
                out.append(("fail", "Codex is not signed in: run 'codex login'"))
            else:
                out.append(("ok", "Codex is signed in"))
        except Exception:  # noqa: BLE001
            out.append(("warn", "could not check the Codex sign-in; if replies fail, run 'codex login'"))
        return out

    model_switch = True  # only among the names listed in config.toml; resuming with -m is untested

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None):
        extra = ["-m", model or self.model] if (model or self.model) else []
        for a in attachments:
            if a.kind == "image":
                extra += ["-i", os.path.abspath(a.path)]
        if session_id:
            # `-i` takes several values, so it must be followed by another flag, never by "-".
            cmd = [*command(self.binary), "exec", "resume", session_id, *extra, "--json", "--skip-git-repo-check",
                   "-c", "sandbox_mode=read-only", "-"]
            prompt = text
        else:
            cmd = [*command(self.binary), "exec", *extra, "--json", "--skip-git-repo-check",
                   "--sandbox", "read-only", "-"]
            # Codex has no system-prompt flag, so the persona rides on the first message.
            prompt = f"{self.system}\nDo not run shell commands or read files; just answer.\n\nUser: {text}"
        r = run(cmd, prompt, workdir or self.cwd, self.timeout)
        thread_id, reply = parse_events(r.stdout)
        if r.returncode != 0 or reply is None:
            raise BackendError((r.stderr or "codex returned no reply")[:300])
        sid = session_id or thread_id
        if not sid:
            raise BackendError("codex did not report a thread id")
        return reply.strip(), sid
