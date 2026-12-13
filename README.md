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
- Pluggable backends:

| Backend (`WHATSCLAW_BACKEND`) | Uses | Tools |
|---|---|---|
| `claude-cli` (default) | The unmodified `claude` CLI, signed in as you | Disabled |
| `anthropic-api` (default if `ANTHROPIC_API_KEY` is set) | Anthropic API key | None |
| `codex-cli` | The `codex` CLI (`codex login` or `CODEX_API_KEY`) | Read-only sandbox, **cannot be fully disabled** |

## Setup
1. In WhatsApp: Settings > Agents > Create an agent, then open the agent's chat >
   Chat info > API key. Copy it.
2. Install:
   ```
   python3 -m venv .venv
   .venv/bin/pip install -e .          # add ".[api]" for the Anthropic API backend
   ```
3. Run (a leading space keeps the key out of shell history):
   ```
    export WHATSAPP_AGENT_TOKEN='your-agent-key'
   .venv/bin/whatsclaw                  # or: .venv/bin/python -m whatsclaw
   ```
4. Message your agent: `@work remember the code is BLUE-7`, then `what's the code?`.

### Configuration (environment variables)
| Variable | Meaning |
|---|---|
| `WHATSAPP_AGENT_TOKEN` | Required. Your agent's API key. |
| `WHATSCLAW_BACKEND` | `claude-cli`, `anthropic-api` or `codex-cli`. |
| `WHATSCLAW_MODEL` | Optional model id for the API and Codex backends. |
| `ANTHROPIC_API_KEY` | Enables the `anthropic-api` backend by default. |
| `WHATSCLAW_HOME` | Data folder (default `~/.whatsclaw`, holds `sessions.json`). |

WhatsClaw only runs while the process is running. Use an always-on machine for 24/7 replies.
A session belongs to the backend that created it; switch backends with a new `@name`.

## Adding a backend
Subclass `whatsclaw.backends.base.Backend`, implement `ask(text, session_id, label)`
returning `(reply, session_id)`, and register it in `whatsclaw/backends/__init__.py`.

## Tests
```
.venv/bin/python -m unittest
```
The Codex backend is tested against a fake `codex` executable and the documented
`--json` event format; run it against a real, logged-in Codex before relying on it.

## Security and privacy
- Treat the agent API key like a password. Never commit it. `.env` and `sessions.json` are git-ignored.
- WhatsApp states agent chats are **not end-to-end encrypted**. Do not send secrets.
- Only the account owner can chat with the agent (per WhatsApp's docs).
- **Codex backend:** Codex cannot disable its shell tool. It runs in a read-only sandbox but may
  still read files your user account can read. Use it only with your own account.
- Limits from the manual: 12 sends/min, 15 polls/min, 4096 characters per text message.

## Claude subscription note
`claude-cli` runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for your own apps. For anything
shared or commercial, use an API key. Check the current terms:
https://code.claude.com/docs/en/legal-and-compliance

## License
MIT
