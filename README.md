# WhatsClaw

Chat with AI coding agents (**Claude**, **Codex**, or any command-line agent) from your
**personal WhatsApp**, using WhatsApp's third-party Agents feature (Settings > Agents).
One small Python program serves **many agents at once**, each with its own WhatsApp API key,
its own backend, its own sessions and its own files.

> Unofficial community project. Not affiliated with or endorsed by Meta, Anthropic or OpenAI.
> WhatsApp is a trademark of Meta Platforms, Inc.; Claude of Anthropic, PBC; Codex of OpenAI.
> The name "WhatsClaw" is just a nickname for this bridge.

## Features
- **Many agents, one process.** WhatsApp allows 5 agents per account, and many people have two
  accounts, so WhatsClaw is built for about 10. Each agent has its own key and backend (for example
  a Claude agent for writing, a Codex agent for code). One agent failing never stops the others.
- **Named, persistent sessions.** `@work plan my week` resumes (or creates) the `work` session.
  A message without `@name` continues the most recently used session.
- **Images and documents in, edited documents out.** Send a CV as DOCX with "rewrite my summary"
  and get `cv-updated.docx` back with your layout kept. PDFs come back as an editable `.docx`.
- **Voice notes**, transcribed on your own machine with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (no API key; the audio is deleted afterwards).
- **Stream mode: run commands from WhatsApp, with your approval.** `@dev +stream fix the failing test`
  (or just `+stream`) lets a Claude agent use its tools. Every risky action is sent to you first and you answer `yes`, `no`
  or `always`. See [Stream mode](#stream-mode-commands-with-your-approval).
- **Reliable replies.** Errors and timeouts never stop an agent; the poll position is saved, so messages
  sent while it was down are answered after a restart (up to 15 minutes old).
- **Any backend.** Built-in Claude, Codex and Anthropic API support, a `command` backend that adds any
  CLI agent from the config file with no code, and a plugin hook for packaged backends.

## Quick start
Works on **macOS, Linux and Windows** (Python 3.9+). Tests run on all three in CI.

1. In WhatsApp: Settings > Agents > create an agent. Open its chat > Chat info > **API key**.
2. Install a backend and sign in: [Claude Code](https://code.claude.com) (run `claude` once) and/or
   Codex (`codex login`). Or use an Anthropic API key instead.
3. Install WhatsClaw (`[voice]` adds voice notes, `[api]` the Anthropic API backend, `[keyring]` keychain storage):

   | | macOS / Linux | Windows (PowerShell) |
   |---|---|---|
   | Create env | `python3 -m venv .venv` | `py -m venv .venv` |
   | Install | `.venv/bin/pip install -e ".[voice]"` | `.venv\Scripts\pip install -e ".[voice]"` |
   | Command | `.venv/bin/whatsclaw` | `.venv\Scripts\whatsclaw` |

   From a fresh download (GitHub) that is:
   ```
   git clone <repo-url> WhatsClaw && cd WhatsClaw
   python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -e ".[voice]"
   whatsclaw --help                                         # every command, agent type and WhatsApp command
   ```

4. Add each agent (it asks for what it needs and tests the key before saving):
   ```
   whatsclaw add
   whatsclaw add --name coder --backend codex-cli --account work
   ```
5. Check everything, then run:
   ```
   whatsclaw doctor --online
   whatsclaw run
   ```
6. Message the agent in WhatsApp: `@work remember the code is BLUE-7`, then `what's the code?`.

WhatsClaw only answers while it is running. Use an always-on machine for 24/7 replies. Installing it as a
background service is not built in yet; use `launchd`, `systemd`, Task Scheduler, `tmux` or similar.

## Commands
| Command | What it does |
|---|---|
| `whatsclaw add` | Add an agent. Tests the key, refuses a rejected key, a duplicate name or a key another agent already uses. |
| `whatsclaw list` | Agents, account, backend, key source, whether each is running, and session counts. |
| `whatsclaw remove NAME` | Remove an agent. Its saved key and data are deleted only if you ask (`--delete-key`, `--delete-data`). |
| `whatsclaw doctor [NAME...] [--online]` | Checks keys, that each backend's CLI is installed and signed in, and voice support. `--online` also tests keys against WhatsApp. |
| `whatsclaw run [NAME...]` | Run every agent (the default), or only the named ones. |
| `whatsclaw --help` | Every terminal command, the agent types you can add, and every WhatsApp command. `whatsclaw COMMAND --help` shows one command's options. |
| `whatsclaw help [chat\|agents]` | The same, or just the WhatsApp commands (`chat`) or the agent types (`agents`). |
| `whatsclaw --version` | The installed version. |

Running `whatsclaw` with no arguments starts your agents; if nothing is set up yet (a fresh download), it shows the
help and tells you to start with `whatsclaw add`.

In the WhatsApp chat: `@name message` (use or create a session), `!sessions`, `!forget name`,
`!agents` (every agent on this host and its state), `!help`. In stream mode also `@name +stream message`,
`+stream`, `+chat`, `!stop`, `!pending`, `!mode name off` and `!stream disable` (see below).
The full list is also printed by `whatsclaw help chat`, and by sending `!help` to your agent.

## Stream mode: commands with your approval
Normal sessions have no tools: the agent can only talk (and read the files you send). A **stream session**
can also run shell commands, read and edit files, and search, but it must ask you first.

**Turn it on from WhatsApp, no config edit or restart:** send `+stream`. The first time, WhatsClaw asks
"Enable it and switch @main to stream mode? Reply yes or no." Reply `yes` and you're in. Your choice is saved in
`~/.whatsclaw/agents/<name>/settings.json` (never in `config.toml`, which WhatsClaw does not touch), so it
survives restarts. `+chat` goes back to normal chat, and `!stream disable` turns stream mode off for the whole agent.

You can also set it in `config.toml`:

```toml
[[agent]]
name = "dev"
backend = "claude-cli"          # stream mode needs a backend that can ask for approval (claude-cli today)
token_file = "~/.whatsclaw/keys/dev.key"
# allow_stream = true           # true: on from the start. false: LOCKED, the chat can never turn it on.
#                               # unset (the default): off, but you can turn it on from the chat with +stream
approval_timeout = 600          # seconds to wait for your answer; no answer counts as "no"
allow = ["git status", "git diff", "ls"]   # run without asking (whole words from the start, no shell tricks)
deny = ["git push"]             # never allowed
add_dirs = ["~/projects"]       # extra folders the agent may work in (still asks before writing or running)
```

**Lock it** if you don't want anyone with access to your chat to be able to enable it: set `allow_stream = false`.
A `!stream disable` in the chat overrides `allow_stream = true` (until you send `+stream` again).

In WhatsApp:

| You send | What happens |
|---|---|
| `+stream` | Stream mode for the session you used last (asks you to confirm the first time). |
| `@dev +stream fix the failing test` | Starts (or switches) the session `dev` in stream mode. Later messages in it need no flag. |
| `+chat` (or `@dev +chat`) | Back to normal chat, no tools, for that session. |
| `yes` / `y` / `ok` | Allow the open request. |
| `no` / `n` | Reject it. The agent stops and waits for your next instruction. |
| `always` | Allow, and allow that exact command again in this session. |
| `y3` / `n3` / `a3` | The same, naming the request number (a wrong number approves nothing). |
| `!stop` | Cancel the running task. |
| `!pending` | Show the request that is waiting. |
| `!mode dev off` | Same as `+chat` for the session `dev`. |
| `!stream disable` | Turn stream mode off for the whole agent (also stops a running task). |

A request looks like this:
```
🔐 #3 [@dev] wants to:
npm test

Reply yes / no / always
```

How it stays safe:
- **One question at a time.** A bare `yes` always means the request on screen. While one is open, any
  other text just gets a reminder, so a casual "ok" or a new instruction can't approve something.
- **Late answers do nothing.** A timed-out request is a "no"; a numbered answer for a closed request is ignored.
- **Some things are never allowed**, even if you reply yes: `sudo`, `rm -rf` on `/`, `~` or `*`, `curl | sh`,
  anything touching `.ssh`, `.aws`, `.gnupg` or `.env` files, and disk-wipe commands. Your `deny` list adds to this.
- **Your saved Claude settings are not loaded** in stream mode, so a rule like "always allow Bash" in your own
  Claude Code setup can't approve things behind your back.
- **Everything is logged** to `~/.whatsclaw/agents/<name>/audit.log` (what was asked and what happened).
- **Approving runs the command as your user.** WhatsClaw controls what the agent may try; it cannot sandbox
  an approved command. Read each request. Agent chats are not end-to-end encrypted, so commands and their
  output pass through WhatsApp: don't run anything that prints secrets.
- **Enabling from chat means anyone who can message your agent can turn tools on.** WhatsApp only lets you
  chat with your own agent and every action still needs your yes, but if your unlocked phone is taken, enabling
  takes two messages. Set `allow_stream = false` to prevent that.
- Only one stream task runs per agent at a time. Progress is sent in batches (WhatsApp allows 12 messages a minute).

Not available yet: Codex and the `command` and API backends can't ask for approval, so `+stream` is refused
for them with an explanation. Windows is untested.

## Configuration
Settings live in `~/.whatsclaw/config.toml` (override the folder with `WHATSCLAW_HOME`). `whatsclaw add`
writes it for you, or edit it by hand:

```toml
[defaults]
stt = true              # voice notes
stt_model = "base"      # tiny, base, small, medium (bigger = more accurate, slower)
max_parallel = 3        # AI calls running at the same time, across all agents
max_age_seconds = 900   # ignore messages older than this after a restart
tools = "read"          # default for every agent: "read" or "none"

[[agent]]
name = "malik"
account = "personal"        # a label; WhatsApp enforces its own limit of 5 agents per account
backend = "claude-cli"
token_file = "~/.whatsclaw/keys/malik.key"

[[agent]]
name = "coder"
account = "personal"
backend = "codex-cli"
token_env = "CODER_TOKEN"   # the key is read from this environment variable

[[agent]]
name = "docs"
account = "work"
backend = "claude-cli"
tools = "none"
system_prompt = "You are a careful documentation editor."
token_keyring = true        # the key is in the system keychain (pip install keyring)
```

**API keys never go in `config.toml`.** Each agent names exactly one source: `token_env`, `token_file`
(owner-only; WhatsClaw warns if others can read it) or `token_keyring = true`.

Per-agent settings: `name` (lowercase letters, digits, `-`, `_`), `account`, `backend`, `model`,
`system_prompt` (replaces the default persona; the safety rules and file protocol stay), `tools`
(`"read"` lets the agent view images and PDFs inside its own session folder; `"none"` turns tools off),
`stt`. Any other key is passed to the backend as a setting (for example `timeout`, `binary`).

Data for each agent is kept apart in `~/.whatsclaw/agents/<name>/` (`state.json`, `sessions.json`,
`workspaces/<session>/{inbox,outbox}`). Files you send are stored there and are not cleaned up
automatically.

### Backends
| Backend | Uses | Notes |
|---|---|---|
| `claude-cli` (default) | The unmodified `claude` CLI, signed in as you | Only a read-only `Read` tool, limited to the session folder (or no tools with `tools = "none"`). |
| `anthropic-api` | `ANTHROPIC_API_KEY` | No tools. Conversation is saved so it survives restarts. |
| `codex-cli` | The `codex` CLI (`codex login`) | Read-only sandbox, but Codex **cannot disable its shell tool**, so `tools = "none"` can't be enforced. |
| `command` | Any CLI, set up in the config | See below. |
| plugins | Packages that register a backend | See below. |

### The `command` backend: any CLI agent, no code
```toml
[[agent]]
name = "helper"
backend = "command"
token_env = "HELPER_TOKEN"
system_prompt = "Reply in at most two sentences."
run    = ["claude", "-p", "--tools", "", "--disable-slash-commands",
          "--system-prompt-file", "{system_prompt_file}", "--session-id", "{session_id}"]
resume = ["claude", "-p", "--tools", "", "--disable-slash-commands",
          "--system-prompt-file", "{system_prompt_file}", "--resume", "{session_id}"]
```
(That example is the one tested against the real `claude` CLI; it shows how any tool is described.)

- `run` starts a conversation, `resume` continues it. Without `resume`, WhatsClaw replays the saved
  conversation inside each prompt instead.
- Placeholders: `{prompt}`, `{session_id}` (WhatsClaw makes one up, or use `session_id_regex` to read the tool's own id),
  `{workdir}`, `{model}`, `{system_prompt_file}`, and `"{image_paths}"` as an argument on its own (one argument per
  image, after `image_flag` if set). If `{prompt}` is not in the template, the prompt goes to the tool's standard input
  (or force it with `stdin = true`), which is best for long documents.
- `output = "json"` with `reply_field = "path.to.text"` reads the reply from JSON output.
- The tool runs inside the session's own folder, so tools that "continue the latest conversation in this folder"
  (`--continue` and similar) keep each WhatsClaw session separate.
- No shell is used. Chat text is substituted in one pass (it can't inject more placeholders), and a prompt that starts
  with `-` gets a leading space so it can't be read as a flag. On Windows prefer `.exe` programs to `.cmd` shims.
- The tool decides what it may do. Check that it can't change files or run commands you don't want a chat message to trigger.
- If a tool prints its own default system prompt behaviour (for example a stray "[Write: ...]" in replies), give it a
  system prompt file as above.

### Plugin backends
A package can add a backend without changing WhatsClaw. In its `pyproject.toml`:
```toml
[project.entry-points."whatsclaw.backends"]
mybackend = "my_package.module:MyBackend"
```
`MyBackend` subclasses `whatsclaw.backends.base.Backend` and is built as
`MyBackend(system, cwd, model=None, tools="read", **options)`. It declares `resumable`,
`can_restrict_tools` and `supports_images()` so WhatsClaw can adapt. Built-in names can't be replaced.

## The older single-agent setup
Without a `config.toml`, WhatsClaw still runs one agent from environment variables: `WHATSAPP_AGENT_TOKEN`
(required), `WHATSCLAW_BACKEND`, `WHATSCLAW_MODEL`, `ANTHROPIC_API_KEY`, `WHATSCLAW_STT`,
`WHATSCLAW_STT_MODEL`, `WHATSCLAW_STT_LANGUAGE`, `WHATSCLAW_MAX_AGE_SECONDS`. That agent is called `default` and
keeps using the data it already has. When you run `whatsclaw add` for the first time, the old setup is written into
the new `config.toml` as the `default` agent, so nothing stops working. Once `config.toml` exists, the `WHATSCLAW_*`
variables are no longer read.

## How agents stay separate and safe
- **One process per agent.** Each running agent holds a lock file. WhatsApp allows one poller per key, and a second
  process would keep replacing the first, so WhatsClaw refuses to start an agent that is already running elsewhere.
  A crash never leaves a stale lock.
- **One key per agent.** Two agents with the same key are caught at startup.
- **Failures are contained.** A crash restarts only that agent, after a growing delay. A key WhatsApp rejects
  (revoked or rotated) disables only that agent and says why.
- **Limits.** At most `max_parallel` AI calls run at once across all agents. WhatsApp allows 12 messages per minute
  and 15 polls per minute per agent.

## Example
- Send your CV (DOCX) with the caption `@cv rewrite my summary and add Python to my skills`.
- Send three photos of a whiteboard, then `@notes turn these into a checklist`.
- Hold the mic in the `coder` agent's chat: "refactor the parser, explain what you'd change".

Limits: images up to 5 MB and documents up to 16 MB (WhatsApp's limits). Not supported yet: video, stickers,
XLSX/PPTX, PDF output, DOCX comments/tracked changes; hyperlinks inside edited paragraphs become plain text.

## Tests
```
.venv/bin/python -m unittest
```
Runs on any OS. Backends are tested against fake programs and, during development, the real `claude` CLI. The Codex
backend has not been run against a signed-in Codex, and nothing has been run against a live WhatsApp account by the
test suite; try with a spare agent first.

## Security and privacy
- Treat each agent's API key like a password. Never commit it. `keys/`, `.env` and `sessions.json` are git-ignored,
  and `config.toml` holds no keys. If a key is exposed, generate a new one in Chat info > API key.
- WhatsApp states agent chats are **not end-to-end encrypted**. Do not send secrets.
- Only the account owner can chat with an agent (per WhatsApp's docs).
- **Codex:** it cannot disable its shell tool. It runs in a read-only sandbox but may still read files your user account
  can read. Use it only with your own account.
- Documents you send are treated as data, but a malicious document could still try to steer an agent. Don't send
  files from people you don't trust.

## Claude subscription note
`claude-cli` runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for your own apps. For anything
shared or commercial, use an API key. Check the current terms:
https://code.claude.com/docs/en/legal-and-compliance

## License
MIT
