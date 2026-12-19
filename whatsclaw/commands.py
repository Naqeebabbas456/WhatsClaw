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
    ("Sessions", "!resume", "list your sessions, newest first, with a numbered list"),
    ("Sessions", "!resume 2 / !resume name", "switch to a session from the list, with a short recap (nothing is sent to the AI)"),
    ("Sessions", "resume name", "the same, as plain words (only when the whole message is resume plus a session name)"),
    ("Sessions", "!resume all", "list recent Claude sessions on the computer (after whatsclaw allow-resume)"),
    ("Sessions", "!resume ID", "carry on one of them in the chat as a copy (add 'same' to continue it itself, 'as NAME' to name it)"),
    ("Sessions", "!forget name", "stop resuming a session (its history stays on disk)"),
    ("Files and voice", "photo / file / voice note", "send it with a caption saying what to do (or send it first, then say)"),
    ("Files and voice", "PDF, Word, Excel, PowerPoint...", "I read them; ask for changes and I send back an edited copy"),
    ("Files and voice", "!send /path/to/file", "send me a file from the computer (a full path or just its name; Desktop, Documents and Downloads, any folder after whatsclaw allow-send)"),
    ("Modes: what the agent may do", "+chat", "no tools, plain chat (every new session starts here)"),
    ("Modes: what the agent may do", "+default / +ask / +stream", "approval mode: every risky action asks you first"),
    ("Modes: what the agent may do", "+plan", "only explore and write a plan; reply yes to carry it out"),
    ("Modes: what the agent may do", "+edits", "file edits go through, commands still ask"),
    ("Modes: what the agent may do", "+auto", "Claude decides what is safe; nothing asks you (asks you to confirm once)"),
    ("Modes: what the agent may do", "+danger", "no permission checks; locked until you run whatsclaw allow-dangerous"),
    ("Modes: what the agent may do", "@name +mode message", "start or switch the session called name in that mode"),
    ("Modes: what the agent may do", "!mode", "show this session's mode"),
    ("Modes: what the agent may do", "!mode name auto", "set a session's mode (chat, default, plan, edits, auto, danger)"),
    ("Modes: what the agent may do", "!stream disable", "turn every tool mode off for the whole agent"),
    ("Approvals: answer when the agent asks", "yes / y / ok", "allow the action the agent is asking about"),
    ("Approvals: answer when the agent asks", "no / n", "reject it; the agent stops and waits for your next instruction"),
    ("Approvals: answer when the agent asks", "always", "allow it, and that exact command again in this session"),
    ("Approvals: answer when the agent asks", "y3 / n3 / a3", "the same three answers, naming request number 3"),
    ("Approvals: answer when the agent asks", "!pending", "show the request waiting for your answer"),
    ("Approvals: answer when the agent asks", "!stop", "cancel the running task"),
    ("Models: pick the model for a session", "+model NAME", "use haiku, sonnet, opus or fable for this session (sonnet is the default)"),
    ("Models: pick the model for a session", "@name +model NAME message", "the same for the session called name, and send a message"),
    ("Models: pick the model for a session", "+model default", "go back to the default model"),
    ("Models: pick the model for a session", "+effort LEVEL", "how hard it thinks: low, medium, high, xhigh or max (claude-cli only)"),
    ("Models: pick the model for a session", "!model", "show this session's model and effort"),
    ("Models: pick the model for a session", "!model name MODEL", "set another session's model"),
    ("Models: pick the model for a session", "!models", "list the models you can pick and the default"),
    ("Info", "!agents", "list the agents running on this computer"),
    ("Info", "!token", "show which Claude token this agent is using and which are at their limit"),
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


def modes_help(indent="  ", column=12):
    """The permission modes, from modes.py, for the terminal."""
    from .modes import MODES
    lines = []
    for mode in MODES.values():
        needs = {"danger": "  [locked: whatsclaw allow-dangerous]", "auto": "  [asks you to confirm once]"}.get(mode.tier, "")
        lines.append(f"{indent}+{mode.aliases[0]:<{column}}{mode.summary}{needs}")
    return "\n".join(lines)


def whatsapp_help():
    """The same commands as a compact message for the WhatsApp chat."""
    lines = []
    for group, items in _groups().items():
        lines.append(f"*{group.split(':')[0]}*")
        lines += [f"- `{syntax}`: {text}" for syntax, text in items]
        lines.append("")
    return "\n".join(lines).rstrip()


def backends_help(available=None, indent="  ", column=16):
    """Agent types you can give `whatsclaw add --backend`."""
    lines = [f"{indent}{name:<{column}}{text}" for name, text in BACKENDS.items()]
    for name in (available or []):
        if name not in BACKENDS:
            lines.append(f"{indent}{name:<{column}}an installed plugin backend")
    return "\n".join(lines)


FILES_READ = [
    ("PDF", "text is read; a scan is read with OCR if installed; a password-protected PDF is refused"),
    ("Word (DOCX), OpenDocument (ODT)", "read; DOCX can be edited and sent back with its layout kept"),
    ("Excel (XLSX), OpenDocument (ODS), CSV, TSV", "read as rows and columns; XLSX can be edited and sent back"),
    ("PowerPoint (PPTX), OpenDocument (ODP)", "read slide by slide; PPTX can be edited and sent back"),
    ("RTF, HTML, EPUB, e-mail (EML), plain text, code, JSON, XML", "read as text"),
    ("ZIP", "the file list is shown and its text files are read; nothing is unpacked or run"),
    ("Old DOC, XLS, PPT", "read only if LibreOffice is installed on this computer"),
    ("Images (JPG, PNG, WebP)", "looked at by agents that can see images"),
    ("Voice notes", "turned into text on this computer (needs the voice extra)"),
    ("Anything else", "saved and described to the agent, with a clear message that it could not be read"),
]
FILES_WRITE = [
    ("DOCX, XLSX, PPTX", "new files, or an edited copy of one you sent"),
    ("RTF, ODT, PDF", "made on this computer, no extra software needed (a PDF is rebuilt from the text, so the original layout is not kept)"),
    ("DOC, XLS, PPT, ODS, ODP", "made through LibreOffice if installed; otherwise you get an editable DOCX, XLSX or PPTX and a note saying why"),
    ("MD, TXT, CSV, JSON, XML, HTML", "sent as written"),
    ("Any file the agent saved", "up to 16 MB, when it can write files (approval and auto modes)"),
]
FILES_INSTALL = "LibreOffice and OCR are optional. On this computer, 'whatsclaw deps' shows what is missing and how to install it."


def files_help(indent="  "):
    """What WhatsClaw can read and send back, for `whatsclaw help files`."""
    def block(rows):
        return "\n".join(f"{indent}{kind}: {what}" for kind, what in rows)

    return ("Files you can send me:\n" + block(FILES_READ) + "\n\nFiles I can send back:\n" + block(FILES_WRITE) +
            "\n\nLimits: 16 MB per file, up to 5 files per reply. Old files are deleted after 30 days "
            "(keep_files_days in config.toml; 0 keeps them).\n" + FILES_INSTALL)
