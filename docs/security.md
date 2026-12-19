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

# Checking for leaked secrets
The repository has its own checker, `scripts/check_secrets.py` (standard library only; needs Python and git):

```
python scripts/check_secrets.py              # the files in the working tree
python scripts/check_secrets.py --staged     # only what is about to be committed
python scripts/check_secrets.py --history    # every line ever added, in every commit and branch
python scripts/check_secrets.py --install-hook   # run --staged before every commit
```

It looks for three things, and exits 1 if it finds any:

- **Key-shaped text:** Anthropic, OpenAI, GitHub, AWS, Slack, Google and Stripe keys, private keys, and `api_key = "..."` style
  assignments. Obvious placeholders (`AAAA...`, `abcdefg...`, "your-key-here") and names like `token_env = "MY_KEY"` are skipped.
- **Files that should never be committed:** `.env`, `*.key`, `*.token`, `*.pem`, `sessions.json`, `settings.json`, `guard.key`,
  `audit.log`, anything in a `keys/` or `.ssh/` folder (`.env.example` is fine).
- **Your own secrets, by value:** every environment variable named like `*KEY`, `*TOKEN`, `*SECRET` or `*PASSWORD`, and every
  file in `~/.whatsclaw/keys/`, is searched for in the repository. This catches a real key that was pasted in as an
  ordinary-looking string. Use `--no-env` to skip it. Values are never printed.

A secret is never printed: only the kind, the file and line, and the first few characters of key-shaped text. A harmless
example can be accepted with `secret-scan: allow` on its line, or by listing the file in `.secretscan-ignore`. A personal
home folder in a path is only a warning (`--strict` makes it fail).

`--install-hook` makes git run the staged check before every commit (it sets `core.hooksPath` to `.githooks`); a commit
with a secret is refused, and `git commit --no-verify` skips the check when you are sure. GitHub Actions also runs the
file and history checks on every push and pull request (`.github/workflows/secrets.yml`).

**If a real secret was committed:** treat it as exposed. Make a new key first (WhatsApp: Chat info > API key; Claude:
`claude setup-token`), then remove it from the history (for example with `git filter-repo`) and force-push. Anyone who
already cloned or forked the repository may still have it, which is why the new key matters more than the cleanup.

# Resuming Claude sessions from your computer

`!resume` and `!resume NAME` only touch sessions WhatsClaw made, so they are always on. Carrying on a session you
started yourself in a terminal (`!resume all`, `!resume ID`) is off until you run `whatsclaw allow-resume` yourself.

Why it is a switch: Claude Code keeps every conversation you have in it under `~/.claude/projects`, including private
things and any key you ever pasted. A recap shows the end of one, and agent chats are not end-to-end encrypted. With
the switch off, a stranger holding your unlocked phone can't browse them.

- **Only you can turn it on.** `whatsclaw allow-resume` refuses unless it runs at a real terminal, outside any agent,
  and asks you to type a code. The setting carries a signature that only this computer can make, so editing
  `settings.json` or `config.toml` by hand unlocks nothing (`whatsclaw doctor` says so). `whatsclaw disallow-resume`
  turns it off from anywhere.
- **Agents are kept out.** An agent can't run `allow-resume`, and its file tools and commands are refused for
  Claude's own session folder, so it can't read old conversations itself.
- **A copy, not the original.** `!resume ID` forks the session: your terminal session is not changed, and the two can't
  write to one file at once. `!resume ID same` continues the original instead.
- **Starts with no tools.** A carried-on session is in chat mode until you pick a mode with `+default`, `+plan` and so on.
- **Strict ids.** Only a whole id, or its first 8 characters or more, is looked up, by listing Claude's session folder.
  Nothing you type is used as a path, and links are ignored. Every list and attach is written to `audit.log`.
- **Recaps hide keys.** Text shaped like a key or token is replaced with `[hidden]`. That is a best-effort filter, not a
  complete one.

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
