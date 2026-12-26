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
   running somewhere else. Close the other `whatsclaw run` first (check `whatsclaw list`).
4. **Was it down for a while?** After a restart WhatsClaw answers messages up to 15 minutes old and skips older ones.
   Change this with `max_age_seconds` under `[defaults]`.
5. **Did the AI fail?** You get "Sorry, I hit an error" in the chat and details in the terminal. Run `claude` (or
   `codex`) by hand to see whether it works and is signed in.

## `claude` is not found, or not signed in

Install [Claude Code](https://code.claude.com) and run `claude` once to sign in. `whatsclaw doctor` shows whether it
finds the program. If you installed it somewhere unusual, put it on your `PATH`.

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

## `whatsclaw attach` says WhatsClaw isn't running, or can't attach

`attach` joins an agent that is already running, so start `whatsclaw run` first (in another terminal window). Then:
- **"No agents configured" when you attach:** you set up the single agent with `WHATSAPP_AGENT_TOKEN`, and this window doesn't have it. Attaching doesn't need the key, so update to this version: it finds the running agent by itself. Starting the bridge still needs the key.
- **"isn't running for this agent":** the agent is stopped, is still starting, or is disabled. `whatsclaw doctor` says
  whether live terminals are on, and how many are attached now.
- **"has no session called @name":** `attach` takes a session, the `@name` you made in WhatsApp, not an agent. The message
  lists the agent's sessions (`!sessions` in the chat shows them too). To pick an agent, use `--agent NAME`.
- **"turned off":** `live_socket = false` is set for that agent. Remove it, then restart `whatsclaw run`.
- **"too long for a Unix socket":** set `WHATSCLAW_HOME` to a shorter folder path.
- **Windows:** not supported yet, because Python's standard library has no Unix sockets there. The rest of WhatsClaw works.
- **"can't be run by an agent" or "needs a real terminal":** run it yourself in a normal terminal window, not from
  inside an agent or a script.
- **A window left open somewhere:** `whatsclaw detach`, or send `!detach` in WhatsApp.

## Windows

Windows is the least tested. CI runs the tests there, but nobody has run WhatsClaw against WhatsApp on Windows yet. If
something fails, [open an issue](https://github.com/Naqeebabbas456/WhatsClaw/issues) with the error text (not your key).

## I deleted a session but the messages are still in my chat

`!delete` removes WhatsClaw's data, Claude's saved conversation and the files on WhatsApp, but WhatsApp gives agents no
way to delete chat messages. Delete them in the WhatsApp app. See [Deleting a session](security.md#deleting-a-session).

## Where is everything stored?

In `~/.whatsclaw/` (change it with the `WHATSCLAW_HOME` environment variable): `config.toml`, `keys/`, and one folder
per agent in `agents/NAME/` with its sessions, files and `audit.log`.

## Still stuck?

Run `whatsclaw doctor --online` and open an [issue](https://github.com/Naqeebabbas456/WhatsClaw/issues) with its
output. Remove anything that looks like a key first.
