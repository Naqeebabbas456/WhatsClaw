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
    visible: bool   # every tool call is sent to the owner and written to the audit log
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


def resolve(word):
    """A mode name or alias (also 'off' = chat) -> the mode name, or None."""
    word = (word or "").lower().lstrip("+")
    return CHAT if word == "off" else _ALIASES.get(word)


def tag(name, mode):
    """The prefix of a reply, so you can always see which mode answered."""
    if mode == DANGER:
        return f"[@{name} ⚠ DANGER]"
    return f"[@{name}]" if mode in (CHAT, DEFAULT) else f"[@{name} · {mode}]"
