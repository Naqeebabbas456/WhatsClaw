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
