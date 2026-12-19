# Permission modes: tools, with you in control

[← Back to the README](../README.md#documentation)
Normal sessions (`+chat`) have no tools: the agent can only talk (and read the files you send). A session can
be switched to a mode where the agent runs commands and edits files. The mode decides who approves what:

| Send | Mode | Who decides |
|---|---|---|
| `+chat` | Chat | Nothing runs. Every new session starts here. |
| `+default` (also `+ask`, `+stream`) | Approval | **You**, before every risky action: reply `yes`, `no` or `always`. |
| `+plan` | Plan | Nothing runs. The agent explores and writes a plan; reply `yes` to carry it out. |
| `+edits` | Edits | File edits go through (and are logged); commands still ask you. |
| `+auto` | Auto | **Claude's own classifier.** Nothing asks you; every command is written to `audit.log`. |
| `+danger` | Dangerous | **Nobody.** No permission checks. Needs `whatsclaw allow-dangerous` first (below). |

Use them as `+plan` (the session you used last) or `@dev +auto fix the failing test`. `!mode` shows the current
mode and `!mode dev plan` sets one. Claude backends only (`claude-cli`); Codex and the other backends refuse them.

**Turning on approval modes from WhatsApp:** send `+default` (or any of `+plan`, `+edits`). The first time,
WhatsClaw asks "Enable it? Reply yes or no". Your choice is saved in `~/.whatsclaw/agents/<name>/settings.json`
(never in `config.toml`, which WhatsClaw does not touch). `+auto` asks its own, stronger question, because
nothing asks you afterwards. `!stream disable` turns every tool mode off for the agent.

**Plan mode** is temporary. `+plan` remembers the mode the session was in; after you reply `yes` (or `go`) the
session returns to it, and the agent carries out the plan. Anything else you send is feedback, and the plan is
revised. Plan mode itself runs nothing (Claude Code saves the plan text in its own `~/.claude/plans` folder).

## Dangerous mode: you unlock it yourself, at the keyboard
`+danger` skips every permission check, so it **cannot be switched on from WhatsApp**. If you try, WhatsClaw
replies with the command to run on the computer that runs WhatsClaw:
```
whatsclaw allow-dangerous dev          # shows a warning and asks you to type a code
whatsclaw disallow-dangerous dev       # locks it again
```
The command writes the unlock into the agent's `settings.json` and sets `allow_dangerous = true` in
`config.toml` (everything else in that file, comments included, stays as it was; a `config.toml.bak` is kept). It works
immediately, no restart. After that you can switch any session to any mode, `+danger` included. A dangerous session
falls back to approval mode after `danger_minutes` (30 by default).

Why an agent can't run that command for you:
- It refuses to run inside an agent (WhatsClaw marks every agent process) or without a real terminal, and needs a code you type.
- The unlock is **signed** with a secret in `~/.whatsclaw/guard.key`. Editing `settings.json` or `config.toml` by hand
  (what a hijacked agent would try) unlocks nothing; `whatsclaw doctor` warns when the two disagree.
- Agents are denied the command itself and any read or write of WhatsClaw's own folder, in every mode, both by
  WhatsClaw's approval policy and by deny rules passed to Claude.

This is a barrier, not a sandbox. Dangerous mode gives the agent your user's permissions, and the deny rules are
patterns that a determined agent could try to get around. Use it only on a computer or VM you could afford to lose.

## How the approval modes work
```toml
[[agent]]
name = "dev"
backend = "claude-cli"          # the modes need a backend that can ask for approval (claude-cli today)
token_file = "~/.whatsclaw/keys/dev.key"
# allow_stream = true           # true: on from the start. false: LOCKED, the chat can never turn it on.
#                               # unset (the default): off, but you can turn it on from the chat with +default
# allow_auto = false            # same idea for +auto (false locks it)
approval_timeout = 600          # seconds to wait for your answer; no answer counts as "no"
turn_timeout = 900              # seconds an auto or dangerous task may run before it is stopped
danger_minutes = 30             # how long a dangerous session lasts
allow = ["git status", "git diff", "ls"]   # run without asking (whole words from the start, no shell tricks)
deny = ["git push"]             # never allowed
add_dirs = ["~/projects"]       # extra folders the agent may work in (still asks before writing or running)
```
A `!stream disable` in the chat overrides `allow_stream = true` (until you send a mode again).

Answering requests:

| You send | What happens |
|---|---|
| `yes` / `y` / `ok` | Allow the open request. |
| `no` / `n` | Reject it. The agent stops and waits for your next instruction. |
| `always` | Allow, and allow that exact command again in this session. |
| `y3` / `n3` / `a3` | The same, naming the request number (a wrong number approves nothing). |
| `!pending` | Show the request that is waiting. |
| `!stop` | Cancel the running task. |

A request looks like this (the command is in a code block, so symbols like `*` are shown exactly as written):
````
🔐 #3 [@dev] wants to:
```npm test```

Reply yes / no / always
````

How it stays safe:
- **One question at a time.** A bare `yes` always means the request on screen. While one is open, any
  other text just gets a reminder, so a casual "ok" or a new instruction can't approve something.
- **Late answers do nothing.** A timed-out request is a "no"; a numbered answer for a closed request is ignored.
- **Some things are never allowed**, even if you reply yes: `sudo`, `rm -rf` on `/`, `~` or `$HOME`, `curl | sh`,
  anything touching `.ssh`, `.aws`, `.gnupg` or `.env` files, disk-wipe commands, and WhatsClaw's own folder and
  commands. Your `deny` list adds to this. In `+edits`, `+auto` and `+danger` Claude never asks us, so the same list
  is given to Claude as deny rules (best effort).
- **Your saved Claude settings are not loaded**, so a rule like "always allow Bash" in your own Claude Code setup
  can't approve things behind your back.
- **Everything is logged** to `~/.whatsclaw/agents/<name>/audit.log`: what was asked, what you answered, and every
  command that ran in `+edits`, `+auto` and `+danger`.
- **Approving runs the command as your user.** WhatsClaw controls what the agent may try; it cannot sandbox an
  approved command. Agent chats are not end-to-end encrypted, so commands and their output pass through WhatsApp:
  don't run anything that prints secrets.
- **Enabling from chat means anyone who can message your agent can turn on approval modes and `+auto`.** WhatsApp only
  lets you chat with your own agent, but if your unlocked phone is taken, that takes two messages. Set
  `allow_stream = false` (and `allow_auto = false`) to prevent it. Dangerous mode is never enabled from chat.
- Only one tool task runs per agent at a time.
- **Only the answer reaches the chat.** The actions the agent takes (`find ...`, `npm test`) are not sent as messages;
  you only get the questions that need your yes or no, and the final reply. Every action is still written to
  `audit.log`. To see them live as well, set `show_tool_calls = true` for an agent (or under `[defaults]`); they are then
  sent in batches, because WhatsApp allows 12 messages a minute.

Windows is untested.
