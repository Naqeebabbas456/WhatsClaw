"""A backend for any command-line AI agent, configured entirely in config.toml.

    [[agent]]
    name = "aider"
    backend = "command"
    run    = ["aider", "--yes", "--message", "{prompt}"]                       # new conversation
    resume = ["aider", "--yes", "--restore-chat-history", "--message", "{prompt}"]   # optional

The command runs without a shell, in the session's own folder, so a tool that "continues the
latest conversation in this folder" (--continue, --restore-chat-history ...) keeps each
WhatsClaw session separate. The agent's own settings go in the same table:

    run, resume        argument lists. Placeholders: {prompt} {session_id} {workdir} {model}
                       {system_prompt_file}. An element that is exactly {image_paths} becomes one
                       argument per attached image (after `image_flag` if that is set).
    stdin              send the prompt on stdin instead of in an argument. Default: yes when the
                       template has no {prompt}. Use it for long documents.
    output             "text" (default): the reply is stdout.  "json": the reply is the field named
                       by `reply_field` (dotted path, e.g. "result" or "items.0.text") of the last
                       JSON object on stdout.
    session_id_regex   if the tool picks its own session id, a regex whose first group captures it
                       from the output. Otherwise WhatsClaw makes one up and offers it as {session_id}.
    image_flag         e.g. "-i": repeated before each image path.
    timeout            seconds (default 300).

Without `resume`, the backend is not resumable and WhatsClaw replays the saved conversation in each
prompt instead. Message text is only ever substituted in a single pass, so it can't inject more
placeholders, and a prompt that starts with "-" gets a leading space so it can't be read as a flag.
On Windows, prefer .exe programs over .cmd shims, which re-parse special characters in arguments.
"""
import json
import os
import re
import uuid

from ..compat import command, find_binary, run
from .base import Backend, BackendError

PLACEHOLDERS = ("prompt", "session_id", "workdir", "model", "system_prompt_file", "image_paths")
_TOKEN = re.compile(r"\{([a-z_]+)\}")
MAX_ARG_BYTES = 30000 if os.name == "nt" else 120000  # Windows: ~32K total; Linux: 128K per argument


def _placeholders(template):
    return {m for arg in template for m in _TOKEN.findall(arg)}


def _check_template(label, template):
    if not isinstance(template, (list, tuple)) or not template or not all(isinstance(a, str) for a in template):
        raise ValueError(f"backend 'command': {label} must be a non-empty list of strings, "
                         f"e.g. {label} = [\"mytool\", \"{{prompt}}\"]")
    unknown = _placeholders(template) - set(PLACEHOLDERS)
    if unknown:
        raise ValueError(f"backend 'command': unknown placeholder {{{sorted(unknown)[0]}}} in {label}; "
                         f"use: {', '.join('{' + p + '}' for p in PLACEHOLDERS)}")
    if "image_paths" in _placeholders(template) and "{image_paths}" not in template:
        raise ValueError("backend 'command': {image_paths} must be an argument on its own")


def dig(obj, path):
    """Follow a dotted path through dicts and lists; None if any step is missing."""
    for part in path.split("."):
        if isinstance(obj, list):
            try:
                obj = obj[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            return None
    return obj


def json_reply(stdout, field):
    """The `field` value from the last JSON document in stdout (one object, or JSON lines)."""
    candidates = [stdout.strip()] + stdout.strip().splitlines()[::-1]
    for chunk in candidates:
        try:
            value = dig(json.loads(chunk), field)
        except ValueError:
            continue
        if isinstance(value, str) and value.strip():
            return value
    return None


class CommandBackend(Backend):
    name = "command"
    can_restrict_tools = False  # whatever the command's tool can do, it can do

    def __init__(self, system, cwd, model=None, tools="read", run=None, resume=None, stdin=None, output="text",
                 reply_field=None, session_id_regex=None, image_flag=None, timeout=300, max_arg_bytes=None):
        _check_template("run", run)
        if resume is not None:
            _check_template("resume", resume)
        if output not in ("text", "json"):
            raise ValueError("backend 'command': output must be \"text\" or \"json\"")
        if output == "json" and not reply_field:
            raise ValueError("backend 'command': output = \"json\" needs reply_field = \"path.to.reply\"")
        self.regex = None
        if session_id_regex:
            try:
                self.regex = re.compile(session_id_regex)
            except re.error as e:
                raise ValueError(f"backend 'command': bad session_id_regex ({e})") from None
            if self.regex.groups < 1:
                raise ValueError("backend 'command': session_id_regex needs one (capture group)")
        self.system, self.cwd, self.model, self.tools = system, cwd, model, tools
        self.run_template, self.resume_template = list(run), list(resume) if resume else None
        self.stdin, self.output, self.reply_field = stdin, output, reply_field
        self.image_flag, self.timeout = image_flag, float(timeout)
        self.max_arg_bytes = int(max_arg_bytes or MAX_ARG_BYTES)
        self.resumable = self.resume_template is not None
        self._uses_prompt_file = "system_prompt_file" in _placeholders(self.run_template + (self.resume_template or []))
        self.prompt_file = os.path.join(cwd, "system-prompt.txt")
        if self._uses_prompt_file:
            os.makedirs(cwd, exist_ok=True)
            with open(self.prompt_file, "w", encoding="utf-8") as f:
                f.write(system)

    def supports_images(self):
        return "{image_paths}" in self.run_template

    def diagnose(self):
        out = []
        for label, template in (("run", self.run_template), ("resume", self.resume_template)):
            if template is None:
                continue
            path = find_binary(template[0])
            out.append(("ok", f"{label}: found {path}") if path else
                       ("fail", f"{label}: {template[0]!r} was not found on PATH"))
        if not self.resumable:
            out.append(("ok", "no resume template: WhatsClaw replays the saved conversation in each prompt"))
        return out

    def _expand(self, template, values, images):
        out = []
        for arg in template:
            if arg == "{image_paths}":
                for path in images:
                    out += [self.image_flag, path] if self.image_flag else [path]
                continue
            if "{model}" in arg and not values["model"]:
                # No model configured: leave the whole option out ("--model", "{model}" or "--model={model}").
                if arg == "{model}" and out and out[-1].startswith("-"):
                    out.pop()
                if arg == "{model}" or arg.startswith("-"):
                    continue
            out.append(_TOKEN.sub(lambda m: values.get(m.group(1), m.group(0)), arg))
        return out

    model_switch = True  # only among the names listed in config.toml

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, model=None, effort=None):
        work = workdir or self.cwd
        resuming = bool(session_id) and self.resume_template is not None
        template = self.resume_template if resuming else self.run_template
        if not resuming:
            # A new conversation: introduce the persona unless the tool takes a system prompt file.
            if not self._uses_prompt_file:
                text = f"{self.system}\n\n{text}"
        sid = session_id if resuming else (str(uuid.uuid4()) if self.regex is None else "")
        wants_stdin = self.stdin if self.stdin is not None else "prompt" not in _placeholders(template)
        prompt = text
        if not wants_stdin and prompt.startswith("-"):
            prompt = " " + prompt  # never let a chat message look like a command-line flag
        values = {"prompt": prompt, "session_id": sid, "workdir": os.path.abspath(work),
                  "model": model or self.model or "", "system_prompt_file": os.path.abspath(self.prompt_file)}
        images = [os.path.abspath(a.path) for a in attachments if a.kind == "image"]
        argv = self._expand(template, values, images)
        size = sum(len(a.encode("utf-8")) for a in argv)
        if size > self.max_arg_bytes:
            raise BackendError("That message is too long to pass to this agent on the command line. "
                               "Send less text, or set stdin = true for this agent.")
        cmd = [*command(argv[0]), *argv[1:]]
        r = run(cmd, text if wants_stdin else None, work, self.timeout)
        if r.returncode != 0:
            raise BackendError((r.stderr or r.stdout or f"command exited with {r.returncode}").strip()[:300])
        reply = r.stdout
        if self.output == "json":
            reply = json_reply(r.stdout, self.reply_field)
            if reply is None:
                raise BackendError(f"no text found at {self.reply_field!r} in the command's JSON output")
        if self.regex is not None and not resuming:
            m = self.regex.search(r.stdout) or self.regex.search(r.stderr or "")
            if not m:
                raise BackendError("could not find the session id in the command's output (session_id_regex)")
            sid = m.group(1)
            if self.output == "text":
                reply = reply.replace(m.group(0), "", 1)
        reply = reply.strip()
        if not reply:
            raise BackendError("the command produced no reply")
        return reply, (sid if self.resumable else None)
