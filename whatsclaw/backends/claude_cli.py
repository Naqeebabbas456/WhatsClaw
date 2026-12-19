import json
import os
import re
import subprocess
import threading
import time
import uuid

from .. import claude_tokens as T
from ..compat import agent_env, command, find_binary, run, version_of
from ..modes import MODES
from .base import AllTokensLimited, Backend, BackendError, FriendlyError, SessionLost

STREAM_TOOLS = "Bash,Read,Edit,Write,Glob,Grep"

# The Claude Code version WhatsClaw was built and tested with. Newer versions usually work; `whatsclaw doctor`
# says when yours differs, and docs/installation.md shows how to install exactly this one.
CLAUDE_TESTED = "2.1.353"
# --allow-account-switch (needed to continue a session under another token) first appeared here.
CLAUDE_SWITCH_MIN = (2, 1, 341)


def parse_version(text):
    """(2, 1, 353) from "2.1.353 (Claude Code)", or None."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


class _Failure(BackendError):
    """A run that failed for a reason we recognise: kind is "limit", "auth", "throttle" or None."""

    def __init__(self, message, kind=None, until=None):
        super().__init__(message)
        self.kind, self.until = kind, until

    @property
    def friendly(self):  # the three kinds we recognise have wording a person can read; anything else stays technical
        return self.kind in ("limit", "auth", "throttle")


class ClaudeCLIBackend(Backend):
    """Official, unmodified `claude` CLI signed in as the user.

    With tools = "read" (the default) only the read-only `Read` tool is enabled (to view
    images/PDFs), and Claude Code only allows it inside the session's own folder. With
    tools = "none" every tool is off. Never Bash, Write or Edit.
    """

    name = "claude-cli"
    streaming = True
    model_switch = True
    keeps_history = True
    resume_by_id = True

    def __init__(self, system, cwd, binary="claude", timeout=180, model=None, tools="read", add_dirs=(),
                 claude_pool=None):
        self.system, self.cwd, self.binary, self.timeout = system, cwd, binary, timeout
        self.model, self.tools = model, tools
        self.pool = claude_pool  # a claude_tokens.TokenPool, or None to use the signed-in Claude login
        self._tls = threading.local()
        self._version = None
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

    def installed_version(self):
        """(2, 1, 353) for the installed claude, or None if it can't be told. Asked once, then remembered."""
        if self._version is None:
            self._version = parse_version(version_of(command(self.binary))) or ()
        return self._version or None

    def _can_switch_accounts(self):
        version = self.installed_version()
        return version is None or version >= CLAUDE_SWITCH_MIN  # unknown: try the flag

    def diagnose(self):
        path = find_binary(self.binary)
        if not path:
            return [("fail", f"{self.binary!r} was not found on PATH. Install Claude Code, then run 'claude' once to sign in.")]
        version_text = version_of(command(self.binary))
        out = [("ok", f"found {path}" + (f" ({version_text})" if version_text else ""))]
        version = parse_version(version_text)
        tested = parse_version(CLAUDE_TESTED)
        if version and version != tested:
            out.append(("warn", f"built and tested with Claude Code {CLAUDE_TESTED}; this is {'.'.join(map(str, version))}. "
                                "Newer versions usually work; if replies break after an update, see 'Pinning the Claude "
                                "Code version' in docs/installation.md"))
        if self.pool is None:
            out.append(("warn", "sign-in can't be checked from here; if replies fail, run 'claude' once and sign in"))
            return out
        if version and version < CLAUDE_SWITCH_MIN:
            out.append(("fail", "this Claude Code is too old to continue a session under another token "
                                f"(needs {'.'.join(map(str, CLAUDE_SWITCH_MIN))}+). Update it."))
        rows = self.pool.snapshot()
        if not rows:
            out.append(("warn", "claude_tokens is empty, so the signed-in Claude login is used"))
        level = {"usable": "ok", "limited": "warn", "dead": "fail", "missing": "fail"}
        for line, row in zip(self.pool.describe(), rows):
            out.append((level[row["state"]], f"token {line}"))
        return out

    def online_check(self):
        """One tiny real request per token (for `whatsclaw doctor --online`). Nothing is changed or saved."""
        if self.pool is None:
            return []
        results = []
        for spec in self.pool.specs():
            label = T.label_of(spec)
            try:
                secret = T.read_secret(spec, self.pool.env)
            except LookupError as e:
                results.append(("fail", f"token {label}: {e}"))
                continue
            cmd = [*command(self.binary), "-p", "--tools", "", "--model", "haiku", "--no-session-persistence",
                   "--disable-slash-commands"]
            try:
                r = run(cmd, "Reply with the single word OK.", self.cwd, 90, env=self._env(secret))
            except Exception as e:  # noqa: BLE001
                results.append(("warn", f"token {label}: could not run claude ({type(e).__name__})"))
                continue
            text = (r.stderr.strip() or r.stdout.strip())
            kind, until = T.classify(text)
            if r.returncode == 0 and kind is None:
                results.append(("ok", f"token {label}: Claude accepted it"))
            elif kind == "limit":
                results.append(("warn", f"token {label}: at its usage limit" + (f", back at {T.when(until)}" if until else "")))
            elif kind == "auth":
                results.append(("fail", f"token {label}: Claude rejected it (revoked or expired). Make a new one with "
                                        "'claude setup-token'"))
            else:
                results.append(("warn", f"token {label}: unclear result: {T.redact(text)[:120] or 'exit code ' + str(r.returncode)}"))
        return results

    # -- tokens -----------------------------------------------------------
    def _env(self, secret):
        """The environment for one `claude` run on a token. Only this process receives it; an API key or cloud
        provider setting is removed because it would outrank the token."""
        return agent_env(extra={"CLAUDE_CODE_OAUTH_TOKEN": secret, "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"},
                         drop=T.DROP_FOR_TOKEN)

    def _notice(self, text):
        self._tls.notes = getattr(self._tls, "notes", []) + [text]

    def take_notice(self):
        notes, self._tls.notes = getattr(self._tls, "notes", []), []
        return "\n".join(notes)

    def token_status(self):
        if self.pool is None or not self.pool.specs():
            return None
        return self.pool.describe()

    def _failure(self, text, fallback):
        """The error for a failed run. It reads Claude's own words (they arrive on stdout, with stderr empty, when
        a token is bad) and never repeats a key."""
        text = (text or "").strip()
        kind, until = T.classify(text)
        shown = T.redact(text)[:300]
        if kind == "session":
            return SessionLost(shown or "The saved session can't be continued")
        if kind == "auth":
            shown = ("Claude rejected the login" + (f" ({shown[:120]})" if shown else "") + ". On the computer, run 'claude' "
                     "and sign in again, or make a new token with 'claude setup-token'.")
        elif kind == "throttle":
            shown = "Claude is busy right now (a short slowdown, not your usage limit). Please send that again in a minute."
        return _Failure(shown or fallback, kind, until)

    def _all_limited(self, limited=()):
        pool = self.pool
        until = pool.earliest_reset()
        rows = pool.snapshot()
        add = f"whatsclaw claude-token add {pool.agent}".strip()
        if until:
            wait = max(0, int(until - time.time()))
            span = f"{wait // 3600} h {wait % 3600 // 60} min" if wait >= 3600 else f"{max(1, wait // 60)} min"
            text = (f"Every Claude token for this agent is at its usage limit. The first one is back at {T.when(until)} "
                    f"(in about {span}). To add another token, run this on the computer where WhatsClaw runs: {add}")
        else:
            bad = ", ".join(f"{r['label']} ({'rejected' if r['state'] == 'dead' else 'not found'})" for r in rows)
            text = ("No Claude token can be used right now" + (f": {bad}" if bad else " (none is listed)") +
                    f". Make a new one with 'claude setup-token', then run this on the computer where WhatsClaw runs: {add}")
        return AllTokensLimited(text, until)

    def _with_tokens(self, call, can_retry=lambda: True):
        """Run ``call(env)`` on the first usable token; on a usage limit, rest that token until its reset and carry
        on with the next one. Without tokens it is just ``call(None)`` (the signed-in Claude login)."""
        self.take_notice()
        if self.pool is None or not self.pool.specs():
            return call(None)
        tokens = self.pool.usable()
        if not tokens:
            raise self._all_limited()
        failed = []
        for label, secret in tokens:
            try:
                result = call(self._env(secret))
            except _Failure as e:
                if e.kind == "limit":
                    self.pool.mark_limited(label, e.until)
                    failed.append(f"{label!r} reached its limit")
                elif e.kind == "auth":
                    self.pool.mark_dead(label, "rejected by Claude")
                    failed.append(f"{label!r} was rejected")
                else:
                    raise
                if not can_retry():
                    raise FriendlyError(
                        f"Claude stopped part-way through this task: token {label!r} {'reached its limit' if e.kind == 'limit' else 'was rejected'}. "
                        "Some actions had already run, so I didn't repeat them. Send 'continue' and I'll carry on with the next token.") from None
                continue
            before = self.pool.mark_ok(label)
            if failed:
                self._notice(f"{failed[0][0].upper() + failed[0][1:]}, so I switched to Claude token {label!r}.")
            elif before:
                self._notice(f"Now using Claude token {label!r}.")
            return result
        raise self._all_limited()

    def _resume_flags(self, session_id, fork_from):
        """--resume (or a fork of an older session, whose copy gets session_id) and the account-switch flag."""
        if fork_from:
            flags = ["--resume", fork_from, "--fork-session", "--session-id", session_id]
        else:
            flags = ["--resume", session_id]
        if self.pool is not None and self._can_switch_accounts():
            flags += ["--allow-account-switch"]  # a session started under another token or login still continues
        return flags

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None,
            fork_from=None):
        cmd = [*command(self.binary), "-p", "--tools", "Read" if self.tools == "read" else "",
               "--system-prompt-file", self.prompt_file, "--disable-slash-commands"]
        cmd += self._model_flags(model, effort)
        if session_id:
            cmd += self._resume_flags(session_id, fork_from)
        else:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
            if label:
                cmd += ["--name", label]
        work = workdir or self.cwd
        hints = [os.path.relpath(a.path, work) for a in attachments if a.kind == "image" or a.mime == "application/pdf"]
        if hints and self.tools == "read":
            text += "\n\nView these files with the Read tool: " + ", ".join(hints)

        def once(env):
            r = run(cmd, text, work, self.timeout) if env is None else run(cmd, text, work, self.timeout, env=env)
            out = r.stdout.strip()
            if r.returncode != 0:  # a bad token prints its error on stdout and leaves stderr empty
                raise self._failure(r.stderr.strip() or out, f"claude exited with code {r.returncode}")
            if re.match(r"^\W*you(?:'|\N{RIGHT SINGLE QUOTATION MARK})ve hit your", out, re.I) and len(out) < 300:
                raise self._failure(out, "Claude reached its usage limit")
            return out

        return self._with_tokens(once), session_id

    def ask_stream(self, text, session_id=None, label=None, attachments=(), workdir=None,
                   decide=None, progress=None, handle=None, mode="default", deny_rules=(), model=None,
                   effort=None, fork_from=None):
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
            cmd += self._resume_flags(session_id, fork_from)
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
        started = [False]  # an action has been proposed: repeating the turn on another token could repeat it

        def once(env):
            return self._stream_once(cmd, text, work, env, session_id, decide, progress, handle, started)

        return self._with_tokens(once, can_retry=lambda: not started[0])

    def _stream_once(self, cmd, text, work, env, session_id, decide, progress, handle, started):
        try:
            proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace",
                                    env=env if env is not None else agent_env())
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
                        started[0] = True
                        tool_input = request.get("input") or {}
                        allowed, message = decide(request.get("tool_name", ""), tool_input)
                        answer(event.get("request_id"), {"behavior": "allow", "updatedInput": tool_input} if allowed
                               else {"behavior": "deny", "message": message})
                    else:  # a request we don't handle must still get an answer or the turn would hang
                        send({"type": "control_response", "response": {"subtype": "error", "request_id": event.get("request_id"),
                                                                       "error": "not supported by WhatsClaw"}})
                elif kind == "assistant":
                    for block in (event.get("message") or {}).get("content") or []:
                        if block.get("type") == "tool_use":
                            started[0] = True
                            if progress is not None:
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
            raise self._failure("".join(err)[-300:], "Claude ended without a reply")
        if result.get("is_error"):
            raise self._failure(str(result.get("result") or ""), "Claude reported an error")
        return (result.get("result") or last_text or "").strip(), result.get("session_id") or session_id
