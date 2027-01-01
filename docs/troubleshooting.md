# Troubleshooting

[← Back to the README](../README.md#documentation)

Start here: **`whatsclaw doctor --online`**. It checks each agent's key against WhatsApp, that the AI program is
installed and signed in, voice support, and the optional converters, and it says what to fix. It never prints your key.

## The agent does not reply

Work through these in order:

1. **Is WhatsClaw running?** The `whatsclaw run` window must be open and the computer awake. See [Keeping WhatsClaw running](installation.md#keeping-whatsclaw-running).
2. **Is the key still valid?** Run `whatsclaw doctor --online`. If WhatsApp rejects the key (for example you
   generated a new one), only that agent stops and says why. Copy the new key from Chat info > API key, then run
   `whatsclaw remove NAME` and `whatsclaw add` again.
3. **Is another copy running?** WhatsApp allows one poller per key. WhatsClaw refuses to start an agent that is already
   running somewhere else. Close the other `whatsclaw run` first (check `whatsclaw list --agents`).
4. **Was it down for a while?** After a restart WhatsClaw answers messages up to 15 minutes old and skips older ones.
   Change this with `max_age_seconds` under `[defaults]`.
5. **Did the AI fail?** You get "Sorry, I hit an error" in the chat and details in the terminal. Run `claude` (or
   `codex`) by hand to see whether it works and is signed in.

## `claude` is not found, or not signed in

Run `whatsclaw setup`: it installs [Claude Code](https://code.claude.com) if it is missing, puts its folder on your `PATH`
and tells you how to sign in. Or install it yourself and run `claude` once to sign in. `whatsclaw doctor` shows whether
it finds the program. If you installed it somewhere unusual, put it on your `PATH`.

## Install and setup problems

`whatsclaw setup --check` shows what is installed and what is missing. Most of these are fixed by running the installer or
`whatsclaw setup` again, which only does what is still missing.

| What you see | What it means | What to do |
|---|---|---|
| `The term 'claude' is not recognized` (PowerShell) | Claude Code is not installed, or its folder (`%USERPROFILE%\.local\bin`) is not on your PATH | Run `whatsclaw setup`. It installs it and adds the folder to PATH. Then open a new PowerShell window |
| `whatsclaw` is not recognized right after installing | PATH changes only reach windows opened afterwards | Open a new window, or use the full path the installer printed at the end |
| `environment variable WHATSCLAW_NAME_TOKEN is not set` | The key was saved as an environment variable (`env`), which you never set | `whatsclaw remove NAME --yes`, then `whatsclaw setup`. It saves the key in a file |
| The Claude token disappeared after re-adding an agent | Removing an agent also drops its token list | Add it again: `whatsclaw claude-token add NAME` (setup offers it) |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | PowerShell's execution policy blocks the activate script | You do not need it. After setup, run `whatsclaw` in a new window, or call `.venv\Scripts\whatsclaw.exe` by path |
| `running scripts is disabled on this system` when you run `install.ps1` | PowerShell's execution policy | Run `.\install.cmd` instead: it starts the script with the setting that one run needs and changes nothing permanent |
| The `install.cmd` window closes before you can read it | It was started some other way than a double-click, or the window closed after an error | Open PowerShell in the folder and run `.\install.cmd` there; the output stays on screen |
| `python` is not recognized, or opens the Microsoft Store | Python is not installed (the Store shortcut is not Python) | Run the installer: it offers Python 3.12 through winget. Or install it from python.org and tick "Add python.exe to PATH" |
| `LibreOffice not found`, `OCR not available` | The optional extras are not installed | `whatsclaw setup` offers them, or run `whatsclaw deps --install` |
| `built and tested with Claude Code 2.1.353; this is 2.1.358` | Claude Code updates itself | Harmless. Newer versions usually work. See [pinning the version](installation.md#pinning-the-claude-code-version) if replies break |
| `Operation not permitted` in Downloads or Desktop | macOS protects those folders | Move the WhatsClaw folder to your home folder, see [below](#macos-says-operation-not-permitted) |
| Files locked or odd errors inside OneDrive, Desktop or iCloud | Cloud sync holds files open | Move the folder out, for example to `C:\Users\you\WhatsClaw` |
| A long urllib3 / LibreSSL warning on every command | Apple's own Python was built with LibreSSL | Hidden since this version: `git pull`, then run the command again |
| pip cannot download packages | No internet, a proxy or a firewall | Check the connection and run the installer again. To see pip's own message: `.venv\Scripts\python -m pip install -e .` (Mac: `.venv/bin/python`) |
| `This command needs a real terminal` | `whatsclaw setup` was started with no keyboard attached (a pipe, a script, an agent) | Run it yourself in a terminal window |

## "Every Claude token for this agent is at its usage limit"

Claude Code stops when a plan's usage limit is reached, and the message says when it resets. WhatsClaw tells you when
the first token comes back. To keep going sooner, add another of your own tokens:
`whatsclaw claude-token add NAME` (see [Claude tokens](installation.md#claude-tokens)). `whatsclaw claude-token list`
shows each token's state. A task that was cut off part-way is not repeated on another token (some of its actions had
already run); send "continue" and it carries on with the next one.

## "Claude rejected the login"

The token is revoked, expired or wrong, or the Claude login on the computer has lapsed. Make a new token with
`claude setup-token` and add it again, or run `claude` once and sign in. `whatsclaw doctor --online` tests each token.
A token replaced under the same name is tried again automatically.

## "I couldn't continue the earlier Claude session"

Claude Code's saved copy of a conversation was removed, or it can't be continued. WhatsClaw started a new session and
gave it your last messages, so the conversation carries on. Older messages are not remembered.

## macOS says "Operation not permitted"

macOS blocks Terminal from reading some folders (Desktop, Documents, Downloads) until you allow it.

1. Open **System Settings > Privacy & Security > Files & Folders** (or **Full Disk Access**) and switch on your terminal app.
2. **Quit the terminal completely** (Cmd+Q, not just the window) and open it again. Permissions apply at launch.
3. If it still fails, remove the terminal from the list, add it again, and restart your Mac.

This also affects `!send` for files in those folders.

## "Stream mode is off", "locked" or `+danger` will not turn on

- `+default`, `+plan`, `+edits`: send the mode. The first time WhatsClaw asks "Enable it? Reply yes or no". If it says it is
  **locked**, your config has `allow_stream = false`; remove that line to allow switching from chat.
- `+auto` asks its own, stronger question first.
- `+danger` cannot be switched on from WhatsApp. Run `whatsclaw allow-dangerous NAME` in a **separate terminal window**.
  See [Permission modes](modes.md#dangerous-mode-you-unlock-it-yourself-at-the-keyboard).
- Modes work only on Claude agents (`claude-cli`). Codex and the other backends refuse them.

## Voice notes are not understood

- Install the voice extra: `pip install -e ".[voice]"`.
- The first start downloads the speech model (about 150 MB). Wait a minute before the first voice note.
- "I couldn't hear any speech" means the note was silent or too noisy. For more accuracy set `stt_model = "small"` under `[defaults]`.
- Voice notes are turned off if `stt = false`.

## `whatsclaw start` says the session is busy, or WhatsApp says it is "open in a terminal"

A session can be used by one program at a time. While `whatsclaw start NAME` has `@NAME` open, a WhatsApp message to it gets
that reply; close Claude Code (Ctrl+D or `/exit`) and send it again. If `start` itself says busy, the bridge is answering a
message in that session or another terminal has it open; wait a moment and try again. The lock goes away by itself if a
program dies.

## I started a session in a terminal and the window crashed

The conversation is still on the computer. Run `whatsclaw list`: a session whose window closed unexpectedly shows as
"not saved". `whatsclaw resume NAME` (or `whatsclaw start NAME`) carries on from it. If the name was never recorded at all,
find the conversation's id and link it: `whatsclaw resume NAME --id ID` (8 or more characters of the id). That works only for
a conversation that began in that session's own folder; for any other, run `whatsclaw allow-resume` once and send
`!resume ID` in the chat.

## A scanned PDF can't be read

The PDF is a picture of text. Install the OCR programs with `whatsclaw deps --install` (Tesseract and Poppler). For
Urdu or Arabic add `--languages` and set `WHATSCLAW_OCR_LANG=urd+eng`.

## I asked for DOC, XLS or PPT and got DOCX, XLSX or PPTX

Those three old formats need LibreOffice, and without it WhatsClaw sends the new format and tells you why.
Install it with `whatsclaw deps --install`. PDF, RTF and ODT replies work without it.

## A PDF reply shows empty boxes

The built-in PDF writer covers Latin, Greek, Cyrillic, Arabic, Urdu and Persian. Chinese, Japanese, Korean, Hebrew,
Devanagari and emoji show as boxes. Ask for DOCX in that case.

## Replies arrive in several pieces, or messages are slow

WhatsApp allows 4096 characters per message and 12 messages per minute per agent. WhatsClaw cuts long replies
between paragraphs. If an agent is chatty, ask it to keep answers short.

## I want to see which commands the agent ran

Only the answer and the questions that need your yes or no reach the chat. Every action is written to
`~/.whatsclaw/agents/NAME/audit.log`. To also see each one live, set `show_tool_calls = true` for the agent.

## My Mac goes quiet when I close the lid

A MacBook sleeps when the lid closes, and WhatsClaw stops with it. Keep the lid open (and use
`caffeinate -i whatsclaw run`), or run WhatsClaw on a computer that stays on.

## Windows

Windows is the least tested. CI runs the whole test suite there, under Windows PowerShell 5.1 and PowerShell 7, and
`whatsclaw doctor --online` has passed on a real Windows 11 computer with WhatsApp. Everyday chatting has had far less use
there than on a Mac. See [Install and setup problems](#install-and-setup-problems) above. If something fails,
[open an issue](https://github.com/Naqeebabbas456/WhatsClaw/issues) with the error text (not your key).

## I deleted a session but the messages are still in my chat

`!delete` removes WhatsClaw's data, Claude's saved conversation and the files on WhatsApp, but WhatsApp gives agents no
way to delete chat messages. Delete them in the WhatsApp app. See [Deleting a session](security.md#deleting-a-session).

## Where is everything stored?

In `~/.whatsclaw/` (change it with the `WHATSCLAW_HOME` environment variable): `config.toml`, `keys/`, and one folder
per agent in `agents/NAME/` with its sessions, files and `audit.log`.

## Still stuck?

Run `whatsclaw doctor --online` and open an [issue](https://github.com/Naqeebabbas456/WhatsClaw/issues) with its
output. Remove anything that looks like a key first.
