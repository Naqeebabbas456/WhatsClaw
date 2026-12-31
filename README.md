# WhatsClaw

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)

**Talk to Claude, Codex and other AI agents from your own WhatsApp.**

WhatsClaw connects WhatsApp's built-in Agents feature (Settings > Agents) to AI agents running on your computer.
Send a message, a photo, a document or a voice note, and the answer arrives in the same chat. Ask for changes to a
file and you get the edited file back. One small Python program serves many agents at once, each with its own
WhatsApp key, its own AI and its own conversations.

> Unofficial community project. Not affiliated with or endorsed by Meta, Anthropic or OpenAI. WhatsApp is a trademark
> of Meta Platforms, Inc., Claude of Anthropic, PBC, and Codex of OpenAI. "WhatsClaw" is just a nickname for this bridge.

## What it looks like

An illustration of a chat:

```
You:    @cv rewrite my summary and add Python to my skills        (with cv.docx attached)

Agent:  [@cv]

        Done. I rewrote your summary in three lines and added Python to your skills.
        📎 cv-updated.docx

You:    what is an API key? I don't really get it

Agent:  [@cv]

        An API key is a password that lets an app prove who it is to another service.

        Think of a cinema's staff-only door. You show your staff card and the guard
        knows who you are. The key is that card, for software.

        Want a real example of using one?
```

## What you get

- **Chat with your AI from WhatsApp.** Claude, Codex, the Anthropic API, or any command-line agent you describe in a config file.
- **Named sessions.** `@work plan my week` opens or resumes the `work` conversation. A message with no name continues the last one.
- **Files in, files out.** Send PDF, Word, Excel, PowerPoint, images, text, code and more. Ask for changes and get back an
  edited DOCX, XLSX or PPTX with the layout kept, or a new PDF. A file already on your computer can be sent to the chat too.
- **Voice notes.** Transcribed on your own computer, with no API key. The audio is deleted afterwards.
- **Run commands, with you in control.** `@dev +default fix the failing test` asks you `yes` or `no` before every risky
  action. There are also plan, auto and dangerous modes. Nothing runs by default.
- **Easy to read replies.** Short, in plain words, in WhatsApp's own styling, with numbered choices instead of open questions.
- **Many agents.** WhatsApp allows 5 agents per account, and many people have two accounts, so WhatsClaw runs about 10 at once.

## Quick start

You need WhatsApp with the Agents feature. The installer does the rest: it finds or installs Python, installs
WhatsClaw, installs Claude Code or Codex if you have neither, adds your agent and checks it works. It shows everything
first and asks before it installs anything. WhatsClaw was built and tested with Claude Code 2.1.353 (see
[pinning the version](docs/installation.md#pinning-the-claude-code-version)). Full details: [Installation](docs/installation.md).

**1. Create an agent in WhatsApp** (Settings > Agents). Open its chat, then **Chat info > API key**, and copy the key.
Treat it like a password.

**2. Install and set up.** Pick the block for your computer and run it from start to finish. It puts WhatsClaw in your
home folder, which is safer than Downloads, Desktop or OneDrive. On a **Mac**, in Terminal:

```
cd ~
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
bash install.sh
```

On **Windows**, in PowerShell (not Command Prompt):

```
cd $HOME
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
.\install.cmd
```

(On Windows you can also double-click `install.cmd` in the WhatsClaw folder.) The installer gets Python and WhatsClaw
ready, then runs `whatsclaw setup` for you. When it asks, paste the agent's key: it is typed hidden, and WhatsClaw tests it
with WhatsApp before saving. If it asks you to sign in to Claude or Codex, do that in the browser it opens. No git?
Download the ZIP from GitHub, unzip it, and run the same file inside the folder. Prefer to do it by hand (install with pip,
then run `whatsclaw add` to add the agent)? See [Installation](docs/installation.md#by-hand).

From now on one command does the same on every system: `whatsclaw setup`. It asks before it installs anything and is safe
to run again, because it only does what is still missing. Add `--check` to only look, or `--dry-run` to see the steps first.

**3. Start it**, on both systems:

```
whatsclaw run                  # leave this window open
```

If it says `whatsclaw` is not recognized, you are still in the window the installer ran in: PATH changes only reach new
windows. Open a new window and try again, or use the full path the installer printed at the end.

**4. Say hello in WhatsApp**, in your agent's chat:

```
@work remember the code is BLUE-7
what's the code?
```

WhatsClaw answers **only while it is running**. See [keeping it running](docs/installation.md#keeping-whatsclaw-running).
Stuck? Run `whatsclaw doctor --online`, or read [Troubleshooting](docs/troubleshooting.md).

## Using it from WhatsApp

| Send | What happens |
|---|---|
| `@work plan my week` | Opens (or continues) the session called `work`. |
| `what's next?` | Continues the session you used last. |
| A photo, file or voice note, with a caption | The agent reads it. Ask for changes and you get the edited file back. |
| `!send CV.pdf` | Sends you a file from your computer (Desktop, Documents and Downloads by default). |
| `+model opus` | Switches this session's AI model (sonnet is the default). |
| `+default`, `+plan`, `+auto`, `+chat` | Lets the agent run commands (asking you first), plan, work on its own, or just talk. |
| `yes` / `no` / `always` | Answers the agent when it asks permission. |
| `!resume`, `!resume 2`, `!resume ID` | List your sessions, switch to one, or carry on a Claude session from your terminal (`whatsclaw allow-resume` first). |
| `whatsclaw setup` | (At your terminal.) Checks what is installed, installs what is missing after asking, adds your agent and tests it. `--check` only looks. |
| `whatsclaw list` | (At your terminal.) Every session, newest first, and whether it is idle, answering in the chat or open in a terminal. |
| `whatsclaw start work` | (At your terminal, any OS.) Opens the session `@work` in Claude Code on your computer; the chat carries on from it. A new name starts a new session. |
| `whatsclaw resume work` | Opens a session that already exists (never creates one). With no name, `start` and `resume` show a list to pick from; with several names (`start a b c`) each opens in its own tab or window. |
| `whatsclaw purge work` | Deletes a session for good (asks you to type its name; refuses while it is open). |
| `!sessions`, `!forget work`, `!delete work` | List your sessions, stop resuming one, or delete one for good (asks first). |
| `!stop` | Cancels the running task. |
| `!help` | Shows every command. |

Every reply starts with a small tag such as `[@work · auto]`, then a blank line, then the answer.
The full list is in [Commands](docs/commands.md), and `whatsclaw --help` shows every terminal command.

## Documentation

| Guide | What is in it |
|---|---|
| [Installation](docs/installation.md) | Every OS, the WhatsApp key, optional extras, keeping it running, updating |
| [Commands](docs/commands.md) | All terminal and WhatsApp commands |
| [Permission modes](docs/modes.md) | Letting the agent run commands: approvals, plan, auto and dangerous mode |
| [Files](docs/files.md) | What you can send, what you get back, sending files from your computer |
| [Models](docs/models.md) | Choosing Claude models per session or for everyone |
| [Configuration](docs/configuration.md) | `config.toml`, agent types, the `command` backend, plugins |
| [Writing for WhatsApp](docs/writing-for-whatsapp.md) | How replies are kept short, clear and well formatted, and the included skill |
| [Security and privacy](docs/security.md) | What is safe, what is not, and the Claude subscription note |
| [For maintainers](docs/maintainers.md) | How `main` is protected and how the GitHub settings are applied |
| [Troubleshooting](docs/troubleshooting.md) | Fixes for the problems people hit first |

## Safety in brief

- **Nothing runs by default.** A new session can only talk (and read the files you send). Commands need a mode you turn on,
  and in approval mode every risky action asks you first. [Details](docs/modes.md)
- **Dangerous mode is locked** until you unlock it yourself in a terminal. A chat message, or an agent, cannot do it.
  Sending files from your computer works only from Desktop, Documents and Downloads, unless you widen it the same way
  (`whatsclaw allow-send`). Carrying on a Claude session from your terminal (`!resume ID`) is locked the same way
  (`whatsclaw allow-resume`).
- **Agent chats are not end-to-end encrypted.** WhatsApp says so. Do not send passwords, keys or other secrets.
- **Your WhatsApp key is a password.** Keys are never stored in `config.toml`, and never printed.
- **It is a barrier, not a sandbox.** An approved command runs with your user's permissions. Use dangerous mode only on a
  computer you could afford to lose. [Read more](docs/security.md)

## Platforms and status

| | Status |
|---|---|
| **macOS** | Works. This is where it is built and used; the whole test suite is run on a Mac before every commit. GitHub's free macOS runners were unavailable, so CI does not run macOS. |
| **Linux** | The tests pass in CI on Python 3.9 and 3.12. Not used against WhatsApp by the author yet. |
| **Windows** | The tests pass in CI on Python 3.9 and 3.12, but it has never been used against WhatsApp, and a few safety checks (such as how Claude writes a rule for a Windows path) are untested there. Expect rough edges. |

This is an early release (version 0.3). The test suite uses fake programs and the real `claude` CLI, and does not talk to a
live WhatsApp account, so try it with a spare agent first. The Codex backend has not been run against a signed-in
Codex. Not supported yet: video and sticker input, DOCX comments and tracked changes, and editing a PDF in place.

## Contributing

Bug reports and pull requests are welcome; read [CONTRIBUTING.md](CONTRIBUTING.md) first. Nobody pushes to `main`:
you fork, open a pull request, and the maintainer merges it once the checks pass. Run the tests with:

```
python -m unittest
```

Please add a test with every change. Never include an API key in an issue or a commit. To report a security problem,
do not open an issue: follow [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
