"""Permission modes for a session: what the agent may do and who decides.

`+chat`     no tools, plain chat (the default for a new session)
`+default`  approval mode: every risky action asks you first (aliases +ask, +stream, +manual)
`+plan`     the agent only explores and writes a plan; nothing runs until you say yes
`+edits`    file edits go through, commands still ask
`+auto`     Claude's own classifier decides, nothing asks you
`+danger`   no permission checks at all (needs `whatsclaw allow-dangerous` in a terminal first)
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    name: str
    aliases: tuple
    tier: str       # which unlock it needs: "none", "ask", "auto" or "danger"
    claude: tuple   # the flags that put the claude CLI in this mode
    asks: bool      # Claude asks the owner before risky actions
    visible: bool   # every tool call is written to the audit log and, with show_tool_calls, sent to the owner
    summary: str


MODES = {m.name: m for m in (
    Mode("chat", ("chat",), "none", (), False, False, "no tools, plain chat"),
    Mode("default", ("default", "ask", "stream", "manual"), "ask", ("--permission-mode", "manual"), True, False,
         "asks you before every risky action"),
    Mode("plan", ("plan",), "ask", ("--permission-mode", "plan"), True, False,
         "explores and writes a plan; nothing runs until you approve it"),
    Mode("edits", ("edits",), "ask", ("--permission-mode", "acceptEdits"), True, True,
         "file edits go through, commands still ask"),
    Mode("auto", ("auto",), "auto", ("--permission-mode", "auto"), False, True,
         "Claude's classifier decides; nothing asks you"),
    Mode("danger", ("danger", "dangerous"), "danger", ("--dangerously-skip-permissions",), False, True,
         "no permission checks at all"),
)}
CHAT, DEFAULT, PLAN, DANGER = "chat", "default", "plan", "danger"
LABELS = {"default": "Stream", "plan": "Plan", "edits": "Edits", "auto": "Auto", "danger": "DANGEROUS", "chat": "Chat"}

_ALIASES = {alias: m.name for m in MODES.values() for alias in m.aliases}
TOKEN_RE = re.compile(r"^\+(" + "|".join(sorted(_ALIASES, key=len, reverse=True)) + r")\b\s*(.*)$", re.S | re.I)


def parse_token(body):
    """'+auto fix it' -> ('auto', 'fix it'); anything else -> None."""
    m = TOKEN_RE.match(body or "")
    return (_ALIASES[m.group(1).lower()], m.group(2).strip()) if m else None


@dataclass
class Tokens:
    """What leads a message: an optional mode, +model NAME, +effort LEVEL (any order), then the real message.
    model and effort are None when not given and "" when the chat asked for the default."""
    mode: str = None
    model: object = None
    effort: object = None
    body: str = ""
    error: str = None


_WORD = re.compile(r"^\+(\w+)\b[ \t]*(.*)$", re.S)
_VALUE = re.compile(r"^(\S+)[ \t]*(.*)$", re.S)


def parse_tokens(body):
    """'+auto +model opus fix it' -> Tokens(mode='auto', model='opus', body='fix it')."""
    from .models import RESET_WORDS
    out, rest = Tokens(), (body or "").strip()
    while True:
        m = _WORD.match(rest)
        if not m:
            break
        word, after = m.group(1).lower(), m.group(2)
        if word in ("model", "effort"):
            v = _VALUE.match(after)
            if not v:
                out.error = f"+{word} needs a name, for example: +{word} " + ("opus" if word == "model" else "high")
                break
            value = v.group(1).lower()
            setattr(out, word, "" if value in RESET_WORDS else value)
            rest = v.group(2)
        elif word in _ALIASES and out.mode is None:
            out.mode, rest = _ALIASES[word], after
        else:
            break
    out.body = rest.strip()
    return out


def resolve(word):
    """A mode name or alias (also 'off' = chat) -> the mode name, or None."""
    word = (word or "").lower().lstrip("+")
    return CHAT if word == "off" else _ALIASES.get(word)


def tag(name, mode, model=None):
    """The prefix of a reply, so you can always see which mode (and which chosen model) answered."""
    parts = [f"@{name}"]
    if mode == DANGER:
        parts.append("\u26A0 DANGER")
    elif mode not in (CHAT, DEFAULT):
        parts.append(f"\u00B7 {mode}")
    if model:
        parts.append(f"\u00B7 {model}")
    return "[" + " ".join(parts) + "]"
