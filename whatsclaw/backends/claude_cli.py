import json
import os
import subprocess
import threading
import uuid

from ..compat import agent_env, command, find_binary, run, version_of
from ..modes import MODES
from .base import Backend, BackendError

STREAM_TOOLS = "Bash,Read,Edit,Write,Glob,Grep"


class ClaudeCLIBackend(Backend):
    """Official, unmodified `claude` CLI signed in as the user.

    With tools = "read" (the default) only the read-only `Read` tool is enabled (to view
    images/PDFs), and Claude Code only allows it inside the session's own folder. With
    tools = "none" every tool is off. Never Bash, Write or Edit.
    """

    name = "claude-cli"
    streaming = True
    model_switch = True

    def __init__(self, system, cwd, binary="claude", timeout=180, model=None, tools="read", add_dirs=()):
        self.system, self.cwd, self.binary, self.timeout = system, cwd, binary, timeout
        self.model, self.tools = model, tools
        self.add_dirs = [add_dirs] if isinstance(add_dirs, str) else list(add_dirs)
        # The prompt goes in a file: long text with quotes/<tags> breaks as a command-line argument on Windows.
        os.makedirs(cwd, exist_ok=True)
        self.prompt_file = os.path.join(cwd, "system-prompt.txt")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write(system)

    def supports_images(self):
        return self.tools == "read"  # images are viewed with the Read tool

    def _model_flags(self, model, effort):
        """--model and --effort for this turn. A session's own choice beats the agent's default."""
        flags = []
        if model or self.model:
            flags += ["--model", model or self.model]
        if effort:
            flags += ["--effort", effort]
        return flags

    def diagnose(self):
        path = find_binary(self.binary)
        if not path:
            return [("fail", f"{self.binary!r} was not found on PATH. Install Claude Code, then run 'claude' once to sign in.")]
        version = version_of(command(self.binary))
        return [("ok", f"found {path}" + (f" ({version})" if version else "")),
                ("warn", "sign-in can't be checked from here; if replies fail, run 'claude' once and sign in")]

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None):
        cmd = [*command(self.binary), "-p", "--tools", "Read" if self.tools == "read" else "",
               "--system-prompt-file", self.prompt_file, "--disable-slash-commands"]
        cmd += self._model_flags(model, effort)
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

    def ask_stream(self, text, session_id=None, label=None, attachments=(), workdir=None,
                   decide=None, progress=None, handle=None, mode="default", deny_rules=(), model=None,
                   effort=None):
        """Run one turn with tools on. Claude Code pauses at every action that needs permission and asks us over
        its streaming protocol (a can_use_tool request); we answer through ``decide``. User and project settings
        are not loaded, so nobody's saved "always allow" rules can approve something behind the owner's back."""
        if mode not in MODES or not MODES[mode].claude:
            raise BackendError(f"{self.name} can't run in {mode!r} mode")
        cmd = [*command(self.binary), "-p", "--input-format", "stream-json", "--output-format", "stream-json",
               "--verbose", *MODES[mode].claude, "--permission-prompts", "host",
               "--permission-prompt-tool", "stdio", "--setting-sources", "", "--tools", STREAM_TOOLS,
               "--system-prompt-file", self.prompt_file, "--disable-slash-commands"]
        cmd += self._model_flags(model, effort)
        for d in self.add_dirs:
            cmd += ["--add-dir", os.path.expanduser(d)]
        if session_id:
            cmd += ["--resume", session_id]
        else:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
            if label:
                cmd += ["--name", label]
        if deny_rules:  # last: this flag takes a list, so it must not be followed by anything else
            cmd += ["--disallowedTools", *deny_rules]
        work = workdir or self.cwd
        os.makedirs(work, exist_ok=True)
        hints = [os.path.relpath(a.path, work) for a in attachments if a.kind == "image" or a.mime == "application/pdf"]
        if hints:
            text += "\n\nView these files with the Read tool: " + ", ".join(hints)
        try:
            proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace",
                                    env=agent_env())
        except OSError as e:
            raise BackendError(f"could not start {self.binary!r}: {e}") from None
        if handle is not None:
            handle.proc = proc
        err = []
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()

        def send(obj):
            try:
                proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                pass  # the process is gone; the read loop will notice

        def answer(request_id, response):
            send({"type": "control_response", "response": {"subtype": "success", "request_id": request_id,
                                                           "response": response}})

        result, last_text = None, ""
        try:
            send({"type": "user", "message": {"role": "user", "content": text}})
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "control_request":
                    request = event.get("request") or {}
                    if request.get("subtype") == "can_use_tool" and decide is not None:
                        tool_input = request.get("input") or {}
                        allowed, message = decide(request.get("tool_name", ""), tool_input)
                        answer(event.get("request_id"), {"behavior": "allow", "updatedInput": tool_input} if allowed
                               else {"behavior": "deny", "message": message})
                    else:  # a request we don't handle must still get an answer or the turn would hang
                        send({"type": "control_response", "response": {"subtype": "error", "request_id": event.get("request_id"),
                                                                       "error": "not supported by WhatsClaw"}})
                elif kind == "assistant":
                    for block in (event.get("message") or {}).get("content") or []:
                        if block.get("type") == "tool_use" and progress is not None:
                            progress(block.get("name", ""), block.get("input") or {})
                        elif block.get("type") == "text":
                            last_text = block.get("text", last_text)
                elif kind == "result":
                    result = event
                    break
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if handle is not None and handle.cancelled:
            raise BackendError("stopped")
        if result is None:
            raise BackendError(("".join(err)[-300:] or "Claude ended without a reply").strip())
        if result.get("is_error"):
            raise BackendError(str(result.get("result") or "Claude reported an error")[:300])
        return (result.get("result") or last_text or "").strip(), result.get("session_id") or session_id
