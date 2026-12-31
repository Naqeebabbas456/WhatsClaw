# Commands

[← Back to the README](../README.md#documentation)

Every command, in two places: the terminal on the computer that runs WhatsClaw, and the WhatsApp chat.

## In the terminal

| Command | What it does |
|---|---|
| `whatsclaw add` | Add an agent. Tests the key, refuses a rejected key, a duplicate name or a key another agent already uses. |
| `whatsclaw list` | Your sessions from every agent, newest first: mode, model, when last used, and whether each is idle, answering in the chat or open in a terminal. `--agent NAME` shows one agent's. |
| `whatsclaw list --agents` | The agents: account, backend, key source, whether each is running, and session counts. |
| `whatsclaw remove NAME` | Remove an agent. Its saved key and data are deleted only if you ask (`--delete-key`, `--delete-data`). |
| `whatsclaw doctor [NAME...] [--online]` | Checks keys, that each backend's CLI is installed and signed in, and voice support. `--online` also tests keys against WhatsApp. |
| `whatsclaw run [NAME...]` | Run every agent (the default), or only the named ones. |
| `whatsclaw setup [--check] [--dry-run] [--yes] [--minimal] [--skip-ai] [--pin-claude]` | Gets WhatsClaw working: shows what is installed, installs what is missing after asking (Claude Code, Codex, LibreOffice, Tesseract, Poppler, voice notes), adds your WhatsApp agent with its key tested, and runs the check. Safe to run again. `--check` only looks, `--dry-run` shows what it would do. You must run it yourself in a terminal. |
| `whatsclaw deps [TOOL...] [--install] [--languages]` | Shows LibreOffice, Tesseract and Poppler, and the preferred install commands for this OS (Homebrew, apt/dnf/pacman/zypper, winget or Chocolatey). `--install` runs them after you confirm, and only a human at a terminal can use it. |
| `whatsclaw claude-token add\|list\|remove` | Add, list or remove the Claude tokens (from `claude setup-token`) an agent uses one after another, moving on when one reaches its usage limit. Adding and removing need a person at a terminal. See [Claude tokens](installation.md#claude-tokens). |
| `whatsclaw start [NAME ...] [--agent A] [--token LABEL] [--model M] [--mode MODE]` | Open the session `@NAME` in Claude Code here in the terminal. It is the same session the chat uses, so the chat carries on from what you did here. A new name starts a new session, saved once something was said. Signs in with the agent's Claude token (the first one not at its limit; `--token` picks one) or, with no tokens, the Claude login on this computer. `--mode` is `default`, `plan`, `edits` or `auto` (Claude Code's own; none skips checks). While it is open, a WhatsApp message to that session gets "open in a terminal". The first time a session opens, Claude Code asks whether to trust its folder (`~/.whatsclaw/.../workspaces/NAME`); choose Yes. Works on macOS, Linux and Windows. |
| `whatsclaw allow-send [NAME]` | Turn on `!send PATH` for an agent: you can then pull any file off this computer into the chat. You must run it yourself in a terminal; it asks you to type a code. |
| `whatsclaw disallow-send [NAME]` | Turn `!send` off again. |
| `whatsclaw allow-resume [NAME]` | Let the chat list recent Claude sessions on this computer (`!resume all`) and carry one on (`!resume ID`). You must run it yourself in a terminal; it asks you to type a code. |
| `whatsclaw disallow-resume [NAME]` | Turn that off again. |
| `whatsclaw resume [NAME ...] [--id ID] [--agent A] [--token LABEL] [--model M] [--mode MODE]` | Open a session that already exists in Claude Code here in the terminal. It never creates one: an unknown name is an error that points to `whatsclaw list` and `whatsclaw start NAME`. With no name it shows a numbered list to pick from; with several names it opens each in its own tab or window (Windows Terminal, tmux or macOS Terminal; if none can be used it prints the commands). `--id ID` first links a Claude conversation that has no name (for example after a window crashed) to `NAME`; it must have begun in that session's own folder. You run it yourself in a terminal. |
| `whatsclaw purge NAME [--agent A] [--dry-run] [--yes] [--keep-whatsapp]` | Delete one session for good (the same command as `whatsclaw sessions delete`): its WhatsClaw history and files, Claude's saved conversation (only if it started in WhatsClaw's own folder) and the files on WhatsApp. `--dry-run` only lists what would go. It refuses while the session is open in a terminal or the chat is answering in it. You run it yourself in a terminal. |
| `whatsclaw sessions delete NAME [--agent A] [--dry-run] [--yes] [--keep-whatsapp]` | The same as `whatsclaw purge`. Delete one session for good: its WhatsClaw history and files, Claude's saved conversation (only if it started in WhatsClaw's own folder) and the files on WhatsApp. `--dry-run` only lists what would go. You run it yourself in a terminal. |
| `whatsclaw model [MODEL]` | Show or set the default model for every session (`--agent NAME` for one agent). Sonnet unless you change it. |
| `whatsclaw allow-dangerous [NAME]` | Unlock `+danger` for an agent. You must run it yourself in a terminal; it asks you to type a code. |
| `whatsclaw disallow-dangerous [NAME]` | Lock `+danger` again. |
| `whatsclaw --help` | Every terminal command, the agent types you can add, and every WhatsApp command. `whatsclaw COMMAND --help` shows one command's options. |
| `whatsclaw help [chat\|agents\|modes]` | The same, or just one part: the WhatsApp commands, the agent types or the permission modes. |
| `whatsclaw --version` | The installed version. |

Running `whatsclaw` with no arguments starts your agents; if nothing is set up yet (a fresh download), it shows the
help and tells you to start with `whatsclaw add`.

## In the WhatsApp chat

Send these to your agent. `whatsclaw help chat` prints the same list in the terminal, and `!help` sends it to the chat.

**Sessions**

| Send | What it does |
|---|---|
| `@name message` | use (or create) the session called name |
| `message` | continue the session you used last |
| `@name` | switch to a session without sending a message |
| `!sessions` | list your sessions and the current one |
| `!resume` | list your sessions, newest first |
| `!resume 2` or `!resume name` | switch to one, with a short recap. `resume name` works too, but only when it is the whole message. |
| `!resume all`, `!resume ID` | list recent Claude sessions on the computer, or carry one on as a copy (`same` continues the original, `as NAME` names it). Needs `whatsclaw allow-resume`. |
| `!forget name` | stop resuming a session (its history stays on disk) |
| `!delete name` | delete a session for good: its history, Claude's copy and the files on WhatsApp. It lists everything first and waits for `yes`. Chat messages stay until you delete them in the WhatsApp app. |

**Files and voice**

| Send | What it does |
|---|---|
| `photo / file / voice note` | send it with a caption saying what to do (or send it first, then say) |
| `PDF, Word, Excel, PowerPoint...` | I read them; ask for changes and I send back an edited copy |
| `!send /path/to/file` | send me a file from the computer (a full path or just its name; Desktop, Documents and Downloads, any folder after whatsclaw allow-send) |

**Modes**

| Send | What it does |
|---|---|
| `+chat` | no tools, plain chat (every new session starts here) |
| `+default / +ask / +stream` | approval mode: every risky action asks you first |
| `+plan` | only explore and write a plan; reply yes to carry it out |
| `+edits` | file edits go through, commands still ask |
| `+auto` | Claude decides what is safe; nothing asks you (asks you to confirm once) |
| `+danger` | no permission checks; locked until you run whatsclaw allow-dangerous |
| `@name +mode message` | start or switch the session called name in that mode |
| `!mode` | show this session's mode |
| `!mode name auto` | set a session's mode (chat, default, plan, edits, auto, danger) |
| `!stream disable` | turn every tool mode off for the whole agent |

**Approvals**

| Send | What it does |
|---|---|
| `yes / y / ok` | allow the action the agent is asking about |
| `no / n` | reject it; the agent stops and waits for your next instruction |
| `always` | allow it, and that exact command again in this session |
| `y3 / n3 / a3` | the same three answers, naming request number 3 |
| `!pending` | show the request waiting for your answer |
| `!stop` | cancel the running task |

**Models**

| Send | What it does |
|---|---|
| `+model NAME` | use haiku, sonnet, opus or fable for this session (sonnet is the default) |
| `@name +model NAME message` | the same for the session called name, and send a message |
| `+model default` | go back to the default model |
| `+effort LEVEL` | how hard it thinks: low, medium, high, xhigh or max (claude-cli only) |
| `!model` | show this session's model and effort |
| `!model name MODEL` | set another session's model |
| `!models` | list the models you can pick and the default |

**Info**

| Send | What it does |
|---|---|
| `!agents` | list the agents running on this computer |
| `!token` | show which Claude token this agent is using and which are at their limit |
| `!help` | show this list |

More on [permission modes and approvals](modes.md), [files](files.md) and [models](models.md).
