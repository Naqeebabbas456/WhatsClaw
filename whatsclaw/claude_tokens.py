"""Claude Code login tokens made with ``claude setup-token``, used one after another.

An agent may list up to three tokens in config.toml::

    claude_tokens = ["env:CLAUDE_TOKEN_1", "file:~/.whatsclaw/keys/work-claude-2.token"]

They are tried in order. When Claude says one has reached its usage limit, WhatsClaw remembers when it resets
and carries on with the next token, in the same session. When the reset has passed, the earlier token is used
again. Tokens are never written to config.toml, to the state file, to the audit log or to a chat message: only
their labels are (the variable name, or the file name).

Anthropic's terms say plan limits assume ordinary, individual use. Use tokens that belong to you, the owner of
the agent. This is for carrying on after a limit, not for spreading load: tokens are used one at a time.
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time

MAX_TOKENS = 3
FALLBACK_WAIT = 30 * 60   # seconds a limited token rests when its message gives no reset time

SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Variables that would make `claude` ignore the token (an API key or a cloud provider outranks it).
DROP_FOR_TOKEN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                  "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_OAUTH_TOKEN")


# ---------------------------------------------------------------------------
# Keeping secrets out of text
# ---------------------------------------------------------------------------
def looks_like_secret(text):
    """True when a chat message contains something shaped like an Anthropic key or token."""
    return bool(SECRET_RE.search(text or ""))


def redact(text):
    """The text with any Anthropic-looking key or token removed."""
    return SECRET_RE.sub("[hidden key]", text or "")


# ---------------------------------------------------------------------------
# The list in config.toml
# ---------------------------------------------------------------------------
def parse_spec(spec):
    """("env", NAME) or ("file", PATH) from "env:NAME" / "file:PATH". Raises ValueError with a plain message."""
    if not isinstance(spec, str) or ":" not in spec:
        raise ValueError(f"{spec!r} must look like \"env:NAME\" or \"file:PATH\"")
    kind, _, rest = spec.partition(":")
    kind, rest = kind.strip().lower(), rest.strip()
    if kind == "env" and _ENV_NAME.match(rest):
        return "env", rest
    if kind == "file" and rest:
        return "file", rest
    raise ValueError(f"{spec!r} must look like \"env:NAME\" (a variable name) or \"file:PATH\"")


def label_of(spec):
    """A name safe to show: the variable name, or the file's name without its folder."""
    kind, rest = parse_spec(spec)
    return rest if kind == "env" else os.path.basename(os.path.expanduser(rest).replace("\\", "/")) or rest


def check_specs(specs):
    """Validate the claude_tokens setting. Returns the list; raises ValueError."""
    if not isinstance(specs, list):
        raise ValueError("claude_tokens must be a list, for example [\"env:CLAUDE_TOKEN_1\"]")
    if len(specs) > MAX_TOKENS:
        raise ValueError(f"claude_tokens can hold at most {MAX_TOKENS} tokens (you listed {len(specs)})")
    seen = set()
    for spec in specs:
        parse_spec(spec)
        label = label_of(spec)
        if label in seen:
            raise ValueError(f"two tokens would both be called {label!r}; give the files different names")
        seen.add(label)
    return specs


def read_secret(spec, env=os.environ):
    """The token itself. Raises LookupError with a message that never contains it."""
    kind, rest = parse_spec(spec)
    if kind == "env":
        value = (env.get(rest) or "").strip()
        if not value:
            raise LookupError(f"environment variable {rest} is not set")
        return value
    path = os.path.expanduser(rest)
    try:
        with open(path, encoding="utf-8") as f:
            value = f.read().strip()
    except OSError as e:
        raise LookupError(f"cannot read {os.path.basename(path)} ({e.strerror})") from None
    if not value:
        raise LookupError(f"{os.path.basename(path)} is empty")
    return value


def fingerprint(secret):
    """A short one-way mark of a token, so a replaced token is noticed. It can't be turned back into the token."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Reading what Claude said
# ---------------------------------------------------------------------------
_THROTTLE = re.compile(r"temporarily limiting|not your usage limit|temporary capacity|overloaded|\(429\)", re.I)
_LIMIT = re.compile(r"hit your[^.\n·]{0,40}limit|usage limit|session limit|weekly limit|limit reached", re.I)
_AUTH = re.compile(r"oauth token (?:revoked|has expired)|oauth access token|invalid bearer|invalid api key|"
                   r"failed to authenticate|authentication_error|invalid authentication|please run /login|"
                   r"not logged in|\b401\b", re.I)
_SESSION = re.compile(r"no conversation found|session was started with", re.I)
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_RESET = re.compile(r"resets?\s+(?:(mon|tue|wed|thu|fri|sat|sun)[a-z]*\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)", re.I)


def parse_reset(text, now=None):
    """When a limit resets, as epoch seconds, from "resets 3:45pm" or "resets Mon 12:00am" (local time).
    None when the message gives no time."""
    m = _RESET.search(text or "")
    if not m:
        return None
    now = time.time() if now is None else now
    day, hour, minute, half = m.group(1), int(m.group(2)), int(m.group(3) or 0), m.group(4).lower()
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour = hour % 12 + (12 if half == "pm" else 0)
    base = datetime.datetime.fromtimestamp(now)
    target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day:
        target += datetime.timedelta(days=(_DAYS.index(day.lower()[:3]) - target.weekday()) % 7)
    if target.timestamp() <= now:
        target += datetime.timedelta(days=7 if day else 1)
    return target.timestamp()


def classify(text, now=None):
    """(kind, reset_epoch) for text Claude printed when a run failed.

    kind is "throttle" (a short busy spell: never a reason to switch), "limit" (the plan's usage limit),
    "auth" (the token is revoked, expired or wrong), "session" (the saved session can't be continued) or None.
    """
    text = text or ""
    if _THROTTLE.search(text):  # checked first: its wording includes the words "usage limit"
        return "throttle", None
    if _SESSION.search(text):
        return "session", None
    if _AUTH.search(text):
        return "auth", None
    if _LIMIT.search(text):
        return "limit", parse_reset(text, now) or (time.time() if now is None else now) + FALLBACK_WAIT
    return None, None


def when(epoch, now=None):
    """"3:45pm", "Mon 12:00am": a reset time for a person, in local time."""
    now = time.time() if now is None else now
    dt = datetime.datetime.fromtimestamp(epoch)
    clock = dt.strftime("%I:%M%p").lstrip("0").lower()
    if dt.date() == datetime.datetime.fromtimestamp(now).date():
        return clock
    return f"{dt.strftime('%a')} {clock}"


# ---------------------------------------------------------------------------
# The pool
# ---------------------------------------------------------------------------
class TokenPool:
    """The tokens of one agent and what is known about each. ``specs`` is a list, or a function returning the
    current list (so `whatsclaw claude-token add` takes effect without a restart). State lives in ``state_path``
    and holds no secrets."""

    def __init__(self, specs, state_path, env=os.environ, clock=time.time, agent=""):
        self._specs, self.state_path, self.env, self.clock, self.agent = specs, state_path, env, clock, agent
        self._lock = threading.Lock()

    def specs(self):
        value = self._specs() if callable(self._specs) else self._specs
        return list(value or [])

    # -- state file -------------------------------------------------------
    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data):
        os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.state_path)

    def _entry(self, data, label, secret):
        """This token's saved state; wiped if the token itself has been replaced."""
        tokens = data.setdefault("tokens", {})
        entry = tokens.get(label) or {}
        if secret is not None and entry.get("fp") not in (None, fingerprint(secret)):
            entry = {}
        if secret is not None:
            entry["fp"] = fingerprint(secret)
        tokens[label] = entry
        return entry

    # -- reading ----------------------------------------------------------
    def snapshot(self):
        """[{label, state, until, detail}] for every listed token; state is usable, limited, dead or missing."""
        data, now, rows = self._load(), self.clock(), []
        for spec in self.specs():
            label = label_of(spec)
            try:
                secret = read_secret(spec, self.env)
            except LookupError as e:
                rows.append({"label": label, "state": "missing", "until": None, "detail": str(e), "spec": spec})
                continue
            entry = self._entry(data, label, secret)
            if entry.get("dead"):
                rows.append({"label": label, "state": "dead", "until": None, "detail": entry.get("reason", ""), "spec": spec})
            elif entry.get("limited_until", 0) > now:
                rows.append({"label": label, "state": "limited", "until": entry["limited_until"], "detail": "", "spec": spec})
            else:
                rows.append({"label": label, "state": "usable", "until": None, "detail": "", "spec": spec})
        return rows

    def usable(self):
        """[(label, secret)] to try now, in config order."""
        out = []
        with self._lock:
            by_label = {row["label"]: row for row in self.snapshot()}
            for spec in self.specs():
                label = label_of(spec)
                if by_label[label]["state"] == "usable":
                    out.append((label, read_secret(spec, self.env)))
        return out

    def earliest_reset(self):
        times = [r["until"] for r in self.snapshot() if r["state"] == "limited"]
        return min(times) if times else None

    def active(self):
        return self._load().get("active")

    # -- changing it ------------------------------------------------------
    def _update(self, label, **changes):
        with self._lock:
            data = self._load()
            spec = next((s for s in self.specs() if label_of(s) == label), None)
            try:
                secret = read_secret(spec, self.env) if spec else None
            except LookupError:
                secret = None
            entry = self._entry(data, label, secret)
            for key, value in changes.items():
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
            self._save(data)

    def mark_limited(self, label, until):
        self._update(label, limited_until=until)

    def mark_dead(self, label, reason):
        self._update(label, dead=True, reason=redact(reason)[:120])

    def mark_ok(self, label):
        """Called after a good reply. Returns the label that was in use before, if it was a different one."""
        with self._lock:
            data = self._load()
            before = data.get("active")
            data["active"] = label
            self._save(data)
        return before if before and before != label else None

    def describe(self):
        """Plain-text lines for `!token`, `whatsclaw claude-token list` and `doctor`. Never shows a token."""
        rows, active, lines = self.snapshot(), self.active(), []
        for i, row in enumerate(rows, 1):
            state = {"usable": "ready", "limited": f"at its limit until {when(row['until'])}" if row["until"] else "at its limit",
                     "dead": "rejected" + (f" ({row['detail']})" if row["detail"] else ""),
                     "missing": f"not found ({row['detail']})"}[row["state"]]
            lines.append(f"{i}. {row['label']}: {state}" + (" (in use)" if row["label"] == active and row["state"] == "usable" else ""))
        return lines
