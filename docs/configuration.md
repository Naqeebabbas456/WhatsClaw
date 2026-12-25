# Configuration

[← Back to the README](../README.md#documentation)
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
`stt`, `claude_tokens`, `live_socket` (`false` stops a terminal from attaching with `whatsclaw attach`; on by default,
and it can also go under `[defaults]`). Any other key is passed to the backend as a setting (for example `timeout`, `binary`).

`claude_tokens` (claude-cli agents only, at most three, set per agent and never inherited from `[defaults]`) lists
Claude tokens to use one after another, each as `"env:VARIABLE_NAME"` or `"file:/path/to/file"`:
`claude_tokens = ["file:~/.whatsclaw/keys/work-claude-1.token", "env:CLAUDE_TOKEN_2"]`. The tokens themselves never go
in this file. `whatsclaw claude-token add` edits it for you. See [Claude tokens](installation.md#claude-tokens).

Data for each agent is kept apart in `~/.whatsclaw/agents/<name>/` (`state.json`, `sessions.json`,
`workspaces/<session>/{inbox,outbox}`). Files you send are stored there and are not cleaned up
automatically.

## Backends
| Backend | Uses | Notes |
|---|---|---|
| `claude-cli` (default) | The unmodified `claude` CLI, signed in as you | Only a read-only `Read` tool, limited to the session folder (or no tools with `tools = "none"`). |
| `anthropic-api` | `ANTHROPIC_API_KEY` | No tools. Conversation is saved so it survives restarts. |
| `codex-cli` | The `codex` CLI (`codex login`) | Read-only sandbox, but Codex **cannot disable its shell tool**, so `tools = "none"` can't be enforced. |
| `command` | Any CLI, set up in the config | See below. |
| plugins | Packages that register a backend | See below. |

## The `command` backend: any CLI agent, no code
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

## Plugin backends
A package can add a backend without changing WhatsClaw. In its `pyproject.toml`:
```toml
[project.entry-points."whatsclaw.backends"]
mybackend = "my_package.module:MyBackend"
```
`MyBackend` subclasses `whatsclaw.backends.base.Backend` and is built as
`MyBackend(system, cwd, model=None, tools="read", **options)`. It declares `resumable`,
`can_restrict_tools` and `supports_images()` so WhatsClaw can adapt. Built-in names can't be replaced.

# The older single-agent setup
Without a `config.toml`, WhatsClaw still runs one agent from environment variables: `WHATSAPP_AGENT_TOKEN`
(required), `WHATSCLAW_BACKEND`, `WHATSCLAW_MODEL`, `ANTHROPIC_API_KEY`, `WHATSCLAW_STT`,
`WHATSCLAW_STT_MODEL`, `WHATSCLAW_STT_LANGUAGE`, `WHATSCLAW_MAX_AGE_SECONDS`. That agent is called `default` and
keeps using the data it already has. When you run `whatsclaw add` for the first time, the old setup is written into
the new `config.toml` as the `default` agent, so nothing stops working. Once `config.toml` exists, the `WHATSCLAW_*`
variables are no longer read.

# How agents stay separate and safe
- **One process per agent.** Each running agent holds a lock file. WhatsApp allows one poller per key, and a second
  process would keep replacing the first, so WhatsClaw refuses to start an agent that is already running elsewhere.
  A crash never leaves a stale lock.
- **One key per agent.** Two agents with the same key are caught at startup.
- **Failures are contained.** A crash restarts only that agent, after a growing delay. A key WhatsApp rejects
  (revoked or rotated) disables only that agent and says why.
- **Limits.** At most `max_parallel` AI calls run at once across all agents. WhatsApp allows 12 messages per minute
  and 15 polls per minute per agent.
