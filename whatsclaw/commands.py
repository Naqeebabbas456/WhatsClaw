"""Every command WhatsClaw understands, in one place.

`whatsclaw --help`, `whatsclaw help ...` and the `!help` message in WhatsApp are all built from these lists,
so the three can never disagree. Add a command here when you add one to the bot.
"""

# (group, what you type, what it does). Keep each description to one short line.
CHAT = [
    ("Sessions", "@name message", "use (or create) the session called name"),
    ("Sessions", "message", "continue the session you used last"),
    ("Sessions", "@name", "switch to a session without sending a message"),
    ("Sessions", "!sessions", "list your sessions and the current one"),
    ("Sessions", "!forget name", "stop resuming a session (its history stays on disk)"),
    ("Files and voice", "photo / file / voice note", "send it with a caption saying what to do (or send it first, then say)"),
    ("Stream mode: the agent can use tools, you approve each action", "+stream",
     "turn it on for the session you used last (asks you to confirm the first time)"),
    ("Stream mode: the agent can use tools, you approve each action", "@name +stream message",
     "start or switch the session called name in stream mode"),
    ("Stream mode: the agent can use tools, you approve each action", "yes / y / ok",
     "allow the action the agent is asking about"),
    ("Stream mode: the agent can use tools, you approve each action", "no / n",
     "reject it; the agent stops and waits for your next instruction"),
    ("Stream mode: the agent can use tools, you approve each action", "always",
     "allow it, and that exact command again in this session"),
    ("Stream mode: the agent can use tools, you approve each action", "y3 / n3 / a3",
     "the same three answers, naming request number 3"),
    ("Stream mode: the agent can use tools, you approve each action", "!pending", "show the request waiting for your answer"),
    ("Stream mode: the agent can use tools, you approve each action", "!stop", "cancel the running task"),
    ("Stream mode: the agent can use tools, you approve each action", "+chat",
     "back to normal chat (no tools); also @name +chat message"),
    ("Stream mode: the agent can use tools, you approve each action", "!mode name off", "same as +chat for the session called name"),
    ("Stream mode: the agent can use tools, you approve each action", "!stream disable",
     "turn stream mode off for the whole agent"),
    ("Info", "!agents", "list the agents running on this computer"),
    ("Info", "!help", "show this list"),
]

BACKENDS = {
    "claude-cli": "Claude Code, signed in with your Claude login (no API key). Chat and stream mode.",
    "codex-cli": "OpenAI Codex CLI (run 'codex login' first). Chat only; no stream mode yet.",
    "anthropic-api": "The Anthropic API with your own key (pip install -e '.[api]'). Chat only.",
    "command": "Any other command-line agent, described in config.toml (see README). Chat only.",
}

def _groups():
    out = {}
    for group, syntax, text in CHAT:
        out.setdefault(group, []).append((syntax, text))
    return out


def chat_help(indent="  ", column=30):
    """The WhatsApp commands, grouped, for the terminal."""
    lines = []
    for group, items in _groups().items():
        lines.append(f"{group}:")
        for syntax, text in items:
            lines.append(f"{indent}{syntax:<{column}}{text}")
        lines.append("")
    return "\n".join(lines).rstrip()


def whatsapp_help():
    """The same commands as a compact message for the WhatsApp chat."""
    lines = []
    for group, items in _groups().items():
        lines.append(group.split(":")[0].upper() + (" (tools, you approve each action)" if ":" in group else ""))
        lines += [f"{syntax} - {text}" for syntax, text in items]
        lines.append("")
    return "\n".join(lines).rstrip()


def backends_help(available=None, indent="  ", column=16):
    """Agent types you can give `whatsclaw add --backend`."""
    lines = [f"{indent}{name:<{column}}{text}" for name, text in BACKENDS.items()]
    for name in (available or []):
        if name not in BACKENDS:
            lines.append(f"{indent}{name:<{column}}an installed plugin backend")
    return "\n".join(lines)
