# WhatsClaw

Chat with Claude from your **personal WhatsApp** using WhatsApp's third-party
Agents feature (Settings > Agents). A small Python script long-polls the
WhatsApp Agent Platform API and answers each message with Claude.

> Unofficial community project. Not affiliated with or endorsed by Meta or Anthropic.
> WhatsApp is a trademark of Meta Platforms, Inc. Claude is a trademark of Anthropic, PBC.
> The name "WhatsClaw" is just a nickname for this bridge.

## Features
- Replies to text messages sent to your agent, with read receipt + typing indicator.
- **Named, persistent sessions**: `@work plan my week` resumes (or creates) the `work` session.
  A message without `@name` continues the most recently used session.
- Commands: `!sessions` (list), `!forget <name>` (stop resuming a session).
- Two backends:
  - **Claude Code CLI** (default): uses your own signed-in `claude` login.
    Built-in tools are disabled, so chat messages cannot run commands on your machine.
  - **Anthropic API**: set `ANTHROPIC_API_KEY` to use a Claude Console key instead.

## Setup
1. In WhatsApp: Settings > Agents > Create an agent, then open the agent's chat >
   Chat info > API key. Copy the key.
2. Install:
   ```
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Run (a leading space keeps the key out of shell history):
   ```
    export WHATSAPP_AGENT_TOKEN='your-agent-key'
   .venv/bin/python bridge.py
   ```
   Optional: `ANTHROPIC_API_KEY` (API mode), `CLAUDE_MODEL` (API mode model id).
4. Message your agent. Try `@work remember the code is BLUE-7`, then `what's the code?`.

The script only runs while the process is running. Run it on an always-on machine if you want 24/7 replies.

## Security and privacy
- Treat the agent API key like a password. Never commit it. `.env` and `sessions.json` are git-ignored.
- WhatsApp states that agent chats are **not end-to-end encrypted**. Do not send secrets.
- Only the account owner can chat with the agent (per WhatsApp's docs).
- Rate limits from the manual: 12 sends/min, 15 polls/min, 4096 characters per text message.

## Claude subscription note
The default backend runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for use in your own apps. For
anything shared or commercial, use an API key. Check the current terms yourself:
https://code.claude.com/docs/en/legal-and-compliance

## License
MIT
