# Security and privacy

[← Back to the README](../README.md#documentation)

Found a flaw? Report it privately: see [SECURITY.md](../SECURITY.md). How the repository itself is protected is in
[For maintainers](maintainers.md).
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

# Deleting a session

`!delete NAME` in chat, or `whatsclaw sessions delete NAME` in a terminal, removes one session for good. It lists
everything first and waits for your `yes` (in a terminal you type the session's name). It can't be undone.

| What | Removed? |
|---|---|
| WhatsClaw's history and the session's folder (`inbox/`, `outbox/`, saved files) | Yes |
| Claude's saved conversation for that session, its related folders (`file-history`, `session-env`) and its lines in `~/.claude/history.jsonl` | Yes, but only if the session started in WhatsClaw's own folder |
| Files WhatsClaw sent to or received from WhatsApp for that session (up to 200, kept for 30 days) | Yes, through WhatsApp's media delete |
| The messages in your WhatsApp chat | **No.** WhatsApp gives agents no way to delete messages. Delete them in the app. |
| Anything stored on Anthropic's servers | **No.** `claude purge` itself says it acts on this computer only; check your account's data settings. |
| Codex's own copy of a conversation | No (not supported yet) |

- **A terminal session is never deleted.** If you carried on a computer session with `!resume ID same`, Claude's file
  belongs to your terminal work, so only WhatsClaw's side is removed, and the reply says so.
- **Only whole session ids, only inside the right folder.** A path must stay inside Claude's folder after links are
  resolved, links are never followed, and every path is checked again just before it is removed.
- **Agents can't do it.** `whatsclaw` commands are blocked for agents. It needs a person at a terminal, and the chat
  version refuses while a task is running.
- **It tells you what failed.** One failed step is reported and the rest still run. A WhatsApp file that could not be
  removed expires on its own within 30 days.
- **The audit log** gets one line with counts. It never holds conversation text.
- **One small risk.** Claude Code appends to `history.jsonl`. If it changes while WhatsClaw rewrites it, nothing is
  replaced and you are told, so no line is lost.

# Live terminal: whatsclaw attach

`whatsclaw attach terminal` opens a window on one session of a running agent (here `@terminal`, the name you made in
WhatsApp) so you can watch it from the computer and type into it. Leave the name out to follow the whole agent. Typed
text goes to that session, and the window shows only that session's messages, replies, tools and approvals. The session stays inside `whatsclaw run`; the terminal is only a view and a keyboard. Leaving it (Ctrl+D or
`/detach`) closes the window and nothing else.

- **Who can connect.** Only you, on this computer. The agent listens on a Unix socket (`live.sock`) in its own folder,
  and every connection must present a secret token (`live.token`). Both are readable by your user only, and the token
  changes every time WhatsClaw starts. Both disappear when it stops.
- **Agents are kept out.** An agent that could read the token could type into your session as you. Commands naming
  `live.token` or `live.sock` are refused in every mode, Claude's own deny rules cover them too, `whatsclaw attach` needs a
  person at a real terminal, and agents can't run any `whatsclaw` command. This is a barrier, not a sandbox: in `+danger`
  mode an agent has your user's permissions.
- **What a terminal can do.** Send messages into the session, answer approvals, stop the running task. It can't turn on
  dangerous mode or sending files, because those need a code typed at a terminal, as before.
- **What it sees.** The terminal always shows every tool the agent runs, even when the chat hides them (`show_tool_calls`),
  and every approval question. Messages and replies are not end-to-end encrypted on WhatsApp's side, as always.
- **Phone and terminal share one session.** One chat turn runs at a time, whichever side started it; the other is told it
  is busy. Approval questions go to both, and the first answer wins. `--quiet` keeps your typing and its replies off the
  phone, but approval questions still reach it, so none is left unseen.
- **Logging.** The audit log records that a terminal attached or detached, never what was typed.
- **Turn it off.** `live_socket = false` for an agent (or under `[defaults]`) means no socket is ever opened.
- **Limits.** macOS and Linux only for now (Windows has no Unix sockets in Python's standard library). Up to 8 terminals
  at once. A terminal that falls far behind is disconnected, and attaching again shows the last events.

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
