# WhatsClaw

Chat with AI coding agents (**Claude**, **Codex**) from your **personal WhatsApp**,
using WhatsApp's third-party Agents feature (Settings > Agents). A small Python
program long-polls the WhatsApp Agent Platform API and answers each message with
the agent backend you choose.

> Unofficial community project. Not affiliated with or endorsed by Meta, Anthropic or OpenAI.
> WhatsApp is a trademark of Meta Platforms, Inc.; Claude of Anthropic, PBC; Codex of OpenAI.
> The name "WhatsClaw" is just a nickname for this bridge.

## Features
- Replies to text messages sent to your agent, with read receipt and typing indicator.
- **Named, persistent sessions.** `@work plan my week` resumes (or creates) the `work` session.
  A message without `@name` continues the most recently used session.
- Commands: `!sessions` (list), `!forget <name>` (stop resuming a session).
- **Send images and documents.** Photos (JPG/PNG/WebP), PDF, DOCX, TXT, MD, CSV and similar
  files are read by the agent. A caption works as the instruction; files sent without text wait
  and join your next message. Add `@name` in the caption to choose the session.
- **Get edited documents back.** Send a CV as DOCX and ask for changes: you receive
  `cv-updated.docx` with your original layout and styles kept (only the edited paragraphs change).
  A PDF (or any other document) comes back as an editable `.docx`. The agent can also send new
  `.docx`, `.md`, `.txt`, `.csv` or `.json` files.
- **Voice notes.** Send a voice note and it is transcribed on your own machine with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (no API key, audio is deleted right
  after). The reply starts with `You said: "..."` so you can spot mistakes. A voice note acts like a typed
  message and follows your last session. The first run downloads the model (about 150 MB for `base`).
- **Reliable replies.** Errors and timeouts never stop the bot; the poll position is saved, so
  messages sent while it was down are answered after a restart (up to 15 minutes old, see below).
- Pluggable backends:

| Backend (`WHATSCLAW_BACKEND`) | Uses | Tools |
|---|---|---|
| `claude-cli` (default) | The unmodified `claude` CLI, signed in as you | Read-only `Read`, limited to the session folder |
| `anthropic-api` (default if `ANTHROPIC_API_KEY` is set) | Anthropic API key | None |
| `codex-cli` | The `codex` CLI (`codex login` or `CODEX_API_KEY`) | Read-only sandbox, **cannot be fully disabled** |

## Setup
Works on **macOS, Linux and Windows** (Python 3.9+). Tests run on all three in CI (`.github/workflows/ci.yml`).

1. In WhatsApp: Settings > Agents > Create an agent, then open the agent's chat >
   Chat info > API key. Copy it.
2. Install a backend CLI and sign in: [Claude Code](https://code.claude.com) (`claude`) and/or
   Codex (`codex login`). Or use an Anthropic API key instead.
3. Install WhatsClaw (add `[voice]` for voice notes, `[api]` for the Anthropic API backend):

   | | macOS / Linux (bash, zsh) | Windows (PowerShell) |
   |---|---|---|
   | Create env | `python3 -m venv .venv` | `py -m venv .venv` |
   | Install | `.venv/bin/pip install -e ".[voice]"` | `.venv\Scripts\pip install -e ".[voice]"` |
   | Set key | ` export WHATSAPP_AGENT_TOKEN='your-key'` | `$env:WHATSAPP_AGENT_TOKEN='your-key'` |
   | Run | `.venv/bin/whatsclaw` | `.venv\Scripts\whatsclaw` |

   (On macOS/Linux a leading space keeps the key out of shell history. In Windows `cmd.exe` use
   `set WHATSAPP_AGENT_TOKEN=your-key`.)
4. Message your agent: `@work remember the code is BLUE-7`, then `what's the code?`.

### Configuration (environment variables)
| Variable | Meaning |
|---|---|
| `WHATSAPP_AGENT_TOKEN` | Required. Your agent's API key. |
| `WHATSCLAW_BACKEND` | `claude-cli`, `anthropic-api` or `codex-cli`. |
| `WHATSCLAW_MODEL` | Optional model id for the API and Codex backends. |
| `ANTHROPIC_API_KEY` | Enables the `anthropic-api` backend by default. |
| `WHATSCLAW_STT` | `off` disables voice notes. |
| `WHATSCLAW_STT_MODEL` | Whisper model: `tiny`, `base` (default), `small`, `medium`... Bigger is more accurate and slower. |
| `WHATSCLAW_STT_LANGUAGE` | Force a language code like `en` or `ur` (default: auto-detect). |
| `WHATSCLAW_MAX_AGE_SECONDS` | Ignore messages older than this after a restart (default `900`). |
| `WHATSCLAW_HOME` | Data folder (default `~/.whatsclaw`): `sessions.json`, `state.json`, `workspaces/<session>/{inbox,outbox}`. |

WhatsClaw only runs while the process is running. Use an always-on machine for 24/7 replies.
A session belongs to the backend that created it; switch backends with a new `@name`.

## Example
- Send your CV (DOCX) with the caption `@cv rewrite my summary and add Python to my skills`.
- Send three photos of a whiteboard, then `@notes turn these into a checklist`.

Limits: images up to 5 MB and documents up to 16 MB (WhatsApp limits), 12 messages per minute.
Not supported yet: video, stickers, XLSX/PPTX, PDF output, DOCX comments/tracked
changes, and hyperlinks inside edited paragraphs are flattened to plain text.

## Adding a backend
Subclass `whatsclaw.backends.base.Backend`, implement `ask(text, session_id, label)`
returning `(reply, session_id)`, and register it in `whatsclaw/backends/__init__.py`.

## Tests
```
.venv/bin/python -m unittest
```
Run on any OS. The Codex backend is tested against a fake `codex` program and the documented
`--json` event format; run it against a real, logged-in Codex before relying on it.

## Security and privacy
- Treat the agent API key like a password. Never commit it. `.env` and `sessions.json` are git-ignored.
- WhatsApp states agent chats are **not end-to-end encrypted**. Do not send secrets.
- Only the account owner can chat with the agent (per WhatsApp's docs).
- **Codex backend:** Codex cannot disable its shell tool. It runs in a read-only sandbox but may
  still read files your user account can read. Use it only with your own account.
- Files you send are stored in `~/.whatsclaw/workspaces/`. Delete old ones yourself; WhatsClaw does not clean them up.
- Documents you send are treated as data, but a malicious document could still try to steer the agent. Don't send files from people you don't trust.
- Limits from the manual: 12 sends/min, 15 polls/min, 4096 characters per text message.

## Claude subscription note
`claude-cli` runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for your own apps. For anything
shared or commercial, use an API key. Check the current terms:
https://code.claude.com/docs/en/legal-and-compliance

## License
MIT
