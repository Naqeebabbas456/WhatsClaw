"""Owner approvals for stream sessions: the agent asks, the owner answers over WhatsApp.

Pieces:

* ``parse_answer``  - "yes", "no", "always", "y3", "n 3" ... -> (decision, number)
* ``Policy``        - built-in and configured allow/deny rules, plus per-session "always" memory
* ``Broker``        - one open request at a time; blocks the agent's turn until answered or timed out
* ``Gatekeeper``    - policy + broker + audit log: ``decide(session, tool, input) -> (allowed, message)``
"""
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field

from . import claude_sessions

ANSWER_RE = re.compile(r"^\s*(yes|y|ok|okay|allow|approve|no|n|reject|deny|always|a)\s*#?\s*(\d+)?\s*[.!]*\s*$", re.I)
YES = {"yes", "y", "ok", "okay", "allow", "approve"}
MAX_SHOWN = 2500  # characters of a command/edit shown in an approval request

REJECTED = ("The user rejected this action. Do not retry it or look for a workaround. "
            "Stop now and wait for the user's next instruction.")
TIMED_OUT = ("The user did not answer in time, so the action was not allowed. "
             "Stop now and wait for the user's next instruction.")
BLOCKED = ("This action is blocked by the owner's safety policy and cannot be approved. "
           "Do not retry it. Tell the user what you wanted to do and wait for their instruction.")
STOPPED = "The user stopped this task. Stop now."

# Never allowed, whatever the owner says: too easy to approve by mistake from a phone.
HARD_DENY = [re.compile(p, re.I) for p in (
    r"\bsudo\b", r"\bdoas\b", r"\bmkfs\b", r"\bdd\s+if=", r":\(\)\s*\{", r">\s*/dev/(sd|disk|nvme)",
    r"\brm\s+(-\w+\s+)*-\w*[rf]\w*\s+(-\w+\s+)*(/|~|\$HOME|\*)(\s|$)",
    r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b",
    r"(^|[\s/\"'=])\.(ssh|aws|gnupg)(/|\b)", r"(^|[\s/\"'=])\.env(\.\w+)?(\s|$|[\"'])",
    r"\bid_(rsa|ed25519|ecdsa)\b", r"\bchmod\s+(-\w+\s+)*[0-7]*777\s+/",
)]
# What an agent must never touch or run: WhatsClaw's own settings, secrets and logs, and the command that unlocks
# dangerous mode. The agents' working folders live inside the same folder and stay open. (Case-sensitive on
# purpose: the program is `whatsclaw`; a project folder called WhatsClaw is fine.)
_FILES = (r"(?:config\.toml(?:\.bak)?|guard\.key|keys(?![\w.-])|(?:agents/[^/\s'\"`]+/)?"
          r"(?:settings\.json|sessions\.json|state\.json|audit\.log|run\.lock|live\.token|live\.sock))")
GUARDED = [re.compile(p) for p in (
    r"(^|[\s;&|(/\"'`])whatsclaw(\.exe)?\s+(add|remove|allow-dangerous|disallow-dangerous|allow-send|disallow-send|allow-resume|disallow-resume|deps|doctor|run|list|help|model)\b",
    r"(^|[\s;&|(/\"'`])whatsclaw(\.exe)?[\"']?(\s|$)",   # any use of the whatsclaw program, however its arguments are written
    r"-m\s+whatsclaw\b", r"allow[-_]dangerous", r"dangerous_auth", r"allow[-_]send", r"send_auth", r"allow[-_]resume", r"resume_auth",
    r"guard\.key", r"[/\\]\.claude[/\\]projects", r"live\.(?:token|sock)\b",  # the key and the door of `whatsclaw attach`
    r"\.whatsclaw/" + _FILES, r"\.whatsclaw/?(?=$|[\s;&|\"'`)])",
)]
SHELL_META = re.compile(r"[;&|<>`$\n\\(){}]")


def parse_answer(text):
    """Return (decision, number) with decision 'yes', 'no' or 'always', or None if it isn't an answer."""
    m = ANSWER_RE.match(text or "")
    if not m:
        return None
    word, num = m.group(1).lower(), (int(m.group(2)) if m.group(2) else None)
    if word == "a":
        return ("always", num) if num is not None else None  # a bare "a" is too easy to type by accident
    if word == "always":
        return "always", num
    return ("yes" if word in YES else "no"), num


def describe(tool, tool_input):
    """One readable line (or a few) saying what the agent wants to do."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if tool == "Bash":
        return str(tool_input.get("command", "")).strip()
    path = tool_input.get("file_path") or tool_input.get("path") or ""
    if tool == "Write":
        return f"write file {path} ({len(str(tool_input.get('content', '')))} characters)"
    if tool in ("Edit", "MultiEdit"):
        old, new = str(tool_input.get("old_string", ""))[:200], str(tool_input.get("new_string", ""))[:200]
        return f"edit file {path}" + (f"\n- {old}\n+ {new}" if old or new else "")
    try:
        detail = json.dumps(tool_input, ensure_ascii=False)
    except (TypeError, ValueError):
        detail = str(tool_input)
    return f"use the {tool} tool: {detail[:400]}"


def short(tool, tool_input):
    """A very short progress line for a tool call."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if tool == "Bash":
        return "\U0001F527 " + " ".join(str(tool_input.get("command", "")).split())[:110]
    path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("pattern") or ""
    icon = "✏️" if tool in ("Write", "Edit", "MultiEdit") else "\U0001F4D6"
    return f"{icon} {tool} {path}".strip()[:120]


def protected_patterns(home):
    """Patterns for WhatsClaw's sensitive files inside its home folder, and for the folder itself. The agents'
    working folders (home/agents/NAME/workspaces/...) are deliberately not covered."""
    base = re.escape(os.path.abspath(os.path.expanduser(str(home))).replace("\\", "/"))
    return [re.compile(base + "/" + _FILES, re.I), re.compile(base + r"/?(?=$|[\s;&|\"'`)])", re.I)]


class Policy:
    """Decides ask / allow / deny before the owner is bothered."""

    def __init__(self, allow=(), deny=(), protected=()):
        self.protected = [rx for p in protected if str(p).strip() for rx in protected_patterns(p)]
        self.protected.append(re.compile(re.escape(os.path.abspath(claude_sessions.projects_root()).replace("\\", "/")), re.I))
        self.allow = [a.strip() for a in allow if str(a).strip()]
        self.deny = [d.strip().lower() for d in deny if str(d).strip()]
        self._always = {}  # session -> set of exact summaries the owner chose "always" for
        self._lock = threading.Lock()

    def check(self, session, tool, tool_input, summary):
        low = summary.lower()
        if (any(p.search(summary) for p in HARD_DENY) or any(g.search(summary) for g in GUARDED)
                or any(d in low for d in self.deny) or any(rx.search(summary.replace("\\", "/")) for rx in self.protected)):
            return "deny"
        if tool == "Bash" and not SHELL_META.search(summary):
            # an allow entry matches whole words from the start: "git status" allows "git status -s" but not "git statusx"
            if any(summary == a or summary.startswith(a + " ") for a in self.allow):
                return "allow"
        with self._lock:
            if summary in self._always.get(session, ()):
                return "allow"
        return "ask"

    def remember(self, session, summary):
        with self._lock:
            self._always.setdefault(session, set()).add(summary)


@dataclass
class Request:
    number: int
    session: str
    summary: str
    event: threading.Event = field(default_factory=threading.Event)
    decision: str = None


class Broker:
    """Holds the single open approval request and matches the owner's replies to it."""

    def __init__(self, timeout=600, send=None):
        self.timeout, self.send = timeout, send
        self._gate = threading.Lock()  # one request open at a time, so a bare "yes" is never ambiguous
        self._lock = threading.Lock()
        self._open = None
        self._counter = 0

    @property
    def pending(self):
        with self._lock:
            return self._open

    def ask(self, session, summary):
        """Block until the owner answers. Returns 'yes', 'always', 'no', 'timeout' or 'stopped'."""
        with self._gate:
            with self._lock:
                self._counter += 1
                req = self._open = Request(self._counter, session, summary)
            try:
                text = summary if len(summary) <= MAX_SHOWN else (
                    summary[:MAX_SHOWN] + f"\n... ({len(summary) - MAX_SHOWN} more characters not shown)")
                # In a code block, so a command such as ls *.py is shown exactly as written, not styled.
                self.send(f"\U0001F510 #{req.number} [@{session}] wants to:\n```{text.replace('```', chr(39) * 3)}```\n\n"
                          f"Reply yes / no / always")
                answered = req.event.wait(self.timeout)
            finally:
                with self._lock:
                    self._open = None
            return req.decision if answered and req.decision else "timeout"

    def intercept(self, text):
        """Called for every incoming message. None = not an approval matter; a string = handled (send it if non-empty)."""
        with self._lock:
            req = self._open
            parsed = parse_answer(text)
            if req is None:
                if parsed and parsed[1] is not None:
                    return f"No approval #{parsed[1]} is open."
                return None  # a plain "yes"/"no" is just normal chat when nothing is waiting
            if text.strip().startswith("!"):
                return None
            if parsed is None:
                return f"Approval #{req.number} is waiting. Reply yes or no (or send !stop to cancel the task)."
            decision, number = parsed
            if number is not None and number != req.number:
                return f"The open request is #{req.number}, not #{number}. Reply yes or no for #{req.number}."
            req.decision = decision
            req.event.set()
            return {"yes": f"Allowed #{req.number}.", "always": f"Allowed #{req.number} (and the same command from now on in @{req.session}).",
                    "no": f"Rejected #{req.number}. Waiting for your next instruction."}[decision]

    def cancel(self):
        with self._lock:
            req = self._open
            if req:
                req.decision = "stopped"
                req.event.set()


class Audit:
    """Append-only JSON-lines log of every request and what happened to it."""

    def __init__(self, path):
        self.path = path

    def write(self, **fields):
        fields["time"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(fields, ensure_ascii=False) + "\n")
        except OSError:
            pass  # logging must never break a task


class Gatekeeper:
    def __init__(self, policy, broker, audit=None):
        self.policy, self.broker, self.audit = policy, broker, audit
        self.notify = lambda text: None  # set per turn by the bot

    def _log(self, session, tool, summary, outcome):
        if self.audit:
            self.audit.write(session=session, tool=tool, action=summary[:2000], outcome=outcome)

    def record(self, session, mode, tool, tool_input):
        """Log an action in a mode where nothing asked first (auto, edits, dangerous)."""
        self._log(session, tool, describe(tool, tool_input), f"ran ({mode} mode)")

    def decide(self, session, tool, tool_input):
        """Return (allowed, message_for_the_agent)."""
        summary = describe(tool, tool_input)
        verdict = self.policy.check(session, tool, tool_input, summary)
        if verdict == "deny":
            self._log(session, tool, summary, "blocked by policy")
            self.notify(f"⛔ Blocked by policy [@{session}]: {summary[:300]}")
            return False, BLOCKED
        if verdict == "allow":
            self._log(session, tool, summary, "allowed (rule)")
            return True, ""
        self.broker.send = self.notify
        answer = self.broker.ask(session, summary)
        self._log(session, tool, summary, {"yes": "allowed", "always": "allowed (always)", "no": "rejected",
                                           "timeout": "timed out", "stopped": "stopped"}[answer])
        if answer in ("yes", "always"):
            if answer == "always" and len(summary) <= MAX_SHOWN:
                self.policy.remember(session, summary)
            return True, ""
        if answer == "timeout":
            self.notify(f"Approval timed out after {int(self.broker.timeout)}s, so it was rejected.")
            return False, TIMED_OUT
        return False, STOPPED if answer == "stopped" else REJECTED


def claude_deny_rules(home, extra=()):
    """Deny rules for the claude CLI (--disallowedTools). They matter most in the modes where Claude never asks
    us (auto, dangerous, edits), because there our own policy is not consulted. Best-effort patterns, not a sandbox.
    Only WhatsClaw's sensitive files are covered: the agents' working folders sit inside the same folder and stay open."""
    def path(p):  # Claude's rule syntax: ~/x is under the home folder, //x is absolute
        p = os.path.abspath(os.path.expanduser(p)).replace("\\", "/")
        user = os.path.expanduser("~").replace("\\", "/")
        return "~" + p[len(user):] if p == user or p.startswith(user + "/") else "/" + p
    h = path(home)
    name = os.path.basename(h.rstrip("/")) or "whatsclaw"
    rules = ["Bash(sudo *)", "Bash(doas *)", "Bash(mkfs*)", "Bash(dd if=*)", "Bash(rm -rf /*)", "Bash(rm -rf ~*)",
             "Bash(rm -rf $HOME*)", "Bash(*| sh)", "Bash(*| bash)", "Bash(*| zsh)",
             "Bash(whatsclaw *)", "Bash(*whatsclaw allow*)", "Bash(*allow-dangerous*)", "Bash(*allow_dangerous*)",
             "Bash(*/whatsclaw *)", "Bash(*/whatsclaw)", "Bash(*dangerous_auth*)", "Bash(*allow-send*)", "Bash(*allow_send*)", "Bash(*send_auth*)", "Bash(*allow-resume*)", "Bash(*allow_resume*)", "Bash(*resume_auth*)",
             "Bash(*.claude/projects*)", "Bash(*guard.key*)", "Bash(*-m whatsclaw*)"]
    for target in ("config.toml*", "keys*", "agents/*/settings.json*", "agents/*/sessions.json*",
                   "agents/*/state.json*", "agents/*/audit.log*", "settings.json*", "sessions.json*", "state.json*",
                   "audit.log*", "agents/*/live.token*", "agents/*/live.sock*"):
        rules.append(f"Bash(*{name}/{target})")
    rules += ["Bash(*live.token*)", "Bash(*live.sock*)"]  # the key and the door of `whatsclaw attach`, wherever they are named
    changed = ["config.toml*", "guard.key", "keys/**", "*.json", "*.log", "*.lock", "agents/*/*.json", "agents/*/*.log",
               "agents/*/*.lock", "agents/*/live.*"]
    secret = ["guard.key", "keys/**", "settings.json", "agents/*/settings.json", "agents/*/live.token"]
    rules += [f"{tool}({h}/{target})" for tool in ("Edit", "Write") for target in changed]
    rules += [f"Read({h}/{target})" for target in secret]
    sessions = path(claude_sessions.projects_root())  # everything ever typed to Claude Code lives here
    rules += [f"{tool}({sessions}/**)" for tool in ("Read", "Edit", "Write")]
    for target in ("**/.ssh/**", "**/.aws/**", "**/.gnupg/**", "**/.env", "**/.env.*"):
        rules += [f"Read({target})", f"Edit({target})", f"Write({target})"]
    rules += [f"Bash({d.strip()}*)" for d in extra if str(d).strip()]
    return rules
