"""Which model a session uses, and which names are allowed.

Claude backends (claude-cli, anthropic-api) default to `sonnet`. A session can switch with `+model NAME` and
`+effort LEVEL`; the owner sets the default for everyone with `whatsclaw model NAME`. Other backends have their
own model names, so they only switch among names the owner lists in config.toml (`models = [...]`).
"""
import re

ALIASES = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT = "sonnet"
CLAUDE_BACKENDS = ("claude-cli", "anthropic-api")
# The API needs full names; the claude CLI takes the short aliases itself. Update this table when models change.
API_IDS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "fable": "claude-fable-5-2"}
FULL_NAME = re.compile(r"^claude-[a-z0-9][a-z0-9._-]{2,60}$")
RESET_WORDS = ("default", "reset")


def is_claude(backend):
    return backend in CLAUDE_BACKENDS


def allowed(backend, listed=()):
    """The model names a chat may pick for this agent: the owner's list, else the four aliases (Claude backends only)."""
    if listed:
        return [str(m) for m in listed]
    return list(ALIASES) if is_claude(backend) else []


def check(backend, listed, name):
    """(canonical name, None) when the chat may use it, else (None, message for the chat)."""
    options = allowed(backend, listed)
    for option in options:
        if option.lower() == str(name).strip().lower():
            return option, None
    if not options:
        return None, ("This agent has no list of models to choose from. The owner can add models = [...] to its "
                      "section in config.toml.")
    return None, f"I don't know the model {name!r}. Choose one of: {', '.join(options)} (or 'default')."


def check_effort(level):
    level = str(level).strip().lower()
    if level in EFFORTS:
        return level, None
    return None, f"I don't know the effort {level!r}. Choose one of: {', '.join(EFFORTS)} (or 'default')."


def check_terminal(backend, name):
    """For `whatsclaw model NAME`: a person is typing, so any alias or full Claude name is fine."""
    name = str(name).strip()
    if not name or any(c.isspace() for c in name):
        return None, "Give one model name, for example: sonnet"
    if is_claude(backend):
        if name.lower() in ALIASES:
            return name.lower(), None
        if FULL_NAME.match(name.lower()):
            return name, None
        return None, f"{name!r} is not a Claude model. Use one of {', '.join(ALIASES)} or a full name like claude-sonnet-5-5."
    return name, None


def default_for(backend, agent_model=None, claude_default=None):
    """The model an agent uses when a session hasn't picked one."""
    if is_claude(backend):
        return agent_model or claude_default or DEFAULT
    return agent_model or None


def api_id(model):
    return API_IDS.get(str(model).lower(), model)
