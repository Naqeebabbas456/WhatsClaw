# Models: sonnet by default, switchable per session

[← Back to the README](../README.md#documentation)
Claude agents (`claude-cli` and `anthropic-api`) use **sonnet** unless you change it. Two ways to change it:

**For everyone, from the terminal** (on the computer running WhatsClaw):
```
whatsclaw model                       # show the default for each agent
whatsclaw model opus                  # every Claude agent that has no model of its own
whatsclaw model haiku --agent work    # just the agent called work
whatsclaw model sonnet --all-sessions # also reset sessions that picked their own model
```
It edits `config.toml` (`[defaults] claude_model`, or the agent's `model`) and keeps your comments and a `.bak`.
A running WhatsClaw picks the change up on its next message; no restart. Models: `haiku`, `sonnet`, `opus`,
`fable`, or a full name like `claude-sonnet-5-5`. (`sonnet` and the other aliases always mean the latest of that
kind, so they can change under you; a full name stays fixed.)

**Per session, from WhatsApp:**

| You send | What happens |
|---|---|
| `+model opus` | This session uses opus from now on (the session you used last). |
| `@work +model haiku fix the typo` | Sets the model for `work` and sends the message. |
| `+auto +model opus +effort low fix it` | A mode, a model and an effort can be combined, in any order. |
| `+model default` | Back to the default. |
| `+effort high` | How hard it thinks: `low`, `medium`, `high`, `xhigh`, `max` (`claude-cli` only). |
| `!model` / `!model work haiku` | Show this session's model, or set another session's. |
| `!models` | The models you can pick and the current default. |

Every reply starts with a tag line, like `[@work · auto]` (or `[@work · auto · opus]` once the session picked its own
model), then a blank line, then the answer. The model is kept with the
session across restarts and works in every mode. Switching mid-conversation keeps the conversation (tested with
haiku, sonnet and opus in one session). Bigger models use your Claude plan faster, and `xhigh` / `max` effort costs more.

The order is: the session's own `+model` > the agent's `model` > `[defaults] claude_model` > sonnet.
To limit what a chat can pick, list the names in the agent's section: `models = ["haiku", "sonnet"]`. A model that
is removed from the list falls back to the default, with a note. `codex-cli` and `command` agents have their own
model names, so they can only switch among names you list in `models` (Codex switching is untested).
Agents are not allowed to run `whatsclaw model` themselves.
