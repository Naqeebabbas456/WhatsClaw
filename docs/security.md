# Security and privacy

[← Back to the README](../README.md#documentation)
- Treat each agent's API key like a password. Never commit it. `keys/`, `.env` and `sessions.json` are git-ignored,
  and `config.toml` holds no keys. If a key is exposed, generate a new one in Chat info > API key.
- WhatsApp states agent chats are **not end-to-end encrypted**. Do not send secrets.
- Only the account owner can chat with an agent (per WhatsApp's docs).
- **Codex:** it cannot disable its shell tool. It runs in a read-only sandbox but may still read files your user account
  can read. Use it only with your own account.
- Documents you send are treated as data, but a malicious document could still try to steer an agent. Don't send
  files from people you don't trust. Files are stored in `~/.whatsclaw/agents/<agent>/workspaces/` until
  `keep_files_days` removes them.

# Claude subscription note
`claude-cli` runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for your own apps. For anything
shared or commercial, use an API key. Check the current terms:
https://code.claude.com/docs/en/legal-and-compliance

# Claude tokens
An agent can use tokens from `claude setup-token` instead of the Claude login on the computer (see
[Installation](installation.md#claude-tokens)). What to know:

- **The terms.** Anthropic's page says the subscription login is meant for ordinary use of Claude Code and its own
  apps, that plan limits assume ordinary, individual use, and that developers may not collect, store or pass on
  Claude.ai credentials. It does not say whether a `setup-token` token counts, and it does not mention switching to
  another token after a limit. So use only **your own** tokens, for **your own** agent; never someone else's, and never
  for other people. For anything shared or commercial, use an API key. `whatsclaw claude-token add` shows this warning
  and asks you to type `yes`.
- **One at a time.** Tokens are used in order, and the next one only after Claude says the current one has reached its
  usage limit. WhatsClaw does not spread load or run tokens in parallel. A short "busy" slowdown never switches tokens.
- **Where a token lives.** In a file under `~/.whatsclaw/keys/` that only you can read, or in an environment variable
  you set. Never in `config.toml`, the state file (`claude-tokens.json` holds only names, reset times and a short
  one-way mark), `audit.log`, error messages or chat replies. Only the `claude` program started for that turn receives
  it, and an API key or cloud-provider setting in your environment is removed for that run, because it would outrank
  the token.
- **Hidden from agents.** Variables that hold WhatsClaw's own secrets (a WhatsApp key, the token variables) are removed
  from every program an agent starts, and Claude Code hides its token from the commands it runs. Agents can't read
  `~/.whatsclaw/keys/`, and can't run `whatsclaw claude-token`. These are barriers, not a sandbox: in `+danger` mode an
  agent has your user's permissions.
- **Keys in chat.** A message that contains something shaped like an Anthropic key or token (`sk-ant-...`) is not
  sent to the AI or saved. Agent chats are not end-to-end encrypted, so if one was pasted, make a new one.
- **Revoking.** I found no documented way to revoke a `setup-token` token. They last about a year. If one leaks, remove
  it with `whatsclaw claude-token remove`, and ask Anthropic (`/feedback` in Claude Code) how to revoke it.
