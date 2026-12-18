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
- **Send almost any file, get edited files back.** PDF, Word, Excel, PowerPoint, OpenDocument, RTF, HTML, EPUB, ZIP,
  text and code are read; ask for changes and DOCX, XLSX and PPTX files come back edited with their layout kept
  (a CV with "rewrite my summary" returns `cv-updated.docx`). See [Files](#files-what-you-can-send-and-what-you-get-back).
- **Voice notes**, transcribed on your own machine with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (no API key; the audio is deleted afterwards).
- **Permission modes: run commands from WhatsApp, your way.** `@dev +default fix the failing test` asks you before
  every risky action (`yes` / `no` / `always`); `+plan` writes a plan first; `+auto` lets Claude decide; `+danger`
  skips every check and can only be unlocked by you, in a terminal. See [Permission modes](#permission-modes-tools-with-you-in-control).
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

4. *(Optional)* Install the extra programs for old Office files, PDF/DOC/XLS/PPT output and scanned PDFs. WhatsClaw
   works without them, and `whatsclaw deps` shows what is missing and the exact commands for your computer:
   ```
   whatsclaw deps                      # what is installed, and the commands for this computer
   whatsclaw deps --install            # run them (asks first; may ask for your password)
   ```
   | | LibreOffice | OCR: Tesseract and Poppler |
   |---|---|---|
   | macOS (Homebrew) | `brew install --cask libreoffice` | `brew install tesseract poppler` |
   | Ubuntu, Debian, Mint | `sudo apt-get install -y libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo apt-get install -y tesseract-ocr poppler-utils` |
   | Fedora, RHEL family | `sudo dnf install -y libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo dnf install -y tesseract poppler-utils` |
   | Arch, Manjaro | `sudo pacman -S --needed libreoffice-fresh` | `sudo pacman -S --needed tesseract tesseract-data-eng poppler` |
   | openSUSE | `sudo zypper install libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo zypper install tesseract-ocr poppler-tools` |
   | Windows 10/11 (winget) | `winget install -e --id TheDocumentFoundation.LibreOffice` | `winget install -e --id UB-Mannheim.TesseractOCR` and `winget install -e --id oschwartz10612.Poppler` |
   | Windows (Chocolatey) | `choco install -y libreoffice-fresh` | `choco install -y tesseract poppler` |

   Use your distribution's own packages on Linux, not the Snap or Flatpak builds: their sandboxes can stop
   LibreOffice from reading WhatsClaw's temporary folders. Add `--languages` for Urdu and Arabic OCR packs, then set
   `WHATSCLAW_OCR_LANG=urd+eng`. On Windows the OCR installers don't always add themselves to `PATH`, so WhatsClaw
   also looks in their usual folders.

5. Add each agent (it asks for what it needs and tests the key before saving):
   ```
   whatsclaw add
   whatsclaw add --name coder --backend codex-cli --account work
   ```
6. Check everything, then run:
   ```
   whatsclaw doctor --online
   whatsclaw run
   ```
7. Message the agent in WhatsApp: `@work remember the code is BLUE-7`, then `what's the code?`.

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
| `whatsclaw deps [TOOL...] [--install] [--languages]` | Shows LibreOffice, Tesseract and Poppler, and the preferred install commands for this OS (Homebrew, apt/dnf/pacman/zypper, winget or Chocolatey). `--install` runs them after you confirm, and only a human at a terminal can use it. |
| `whatsclaw allow-send [NAME]` | Turn on `!send PATH` for an agent: you can then pull any file off this computer into the chat. You must run it yourself in a terminal; it asks you to type a code. |
| `whatsclaw disallow-send [NAME]` | Turn `!send` off again. |
| `whatsclaw model [MODEL]` | Show or set the default model for every session (`--agent NAME` for one agent). Sonnet unless you change it. |
| `whatsclaw allow-dangerous [NAME]` | Unlock `+danger` for an agent. You must run it yourself in a terminal; it asks you to type a code. |
| `whatsclaw disallow-dangerous [NAME]` | Lock `+danger` again. |
| `whatsclaw --help` | Every terminal command, the agent types you can add, and every WhatsApp command. `whatsclaw COMMAND --help` shows one command's options. |
| `whatsclaw help [chat\|agents\|modes]` | The same, or just one part: the WhatsApp commands, the agent types or the permission modes. |
| `whatsclaw --version` | The installed version. |

Running `whatsclaw` with no arguments starts your agents; if nothing is set up yet (a fresh download), it shows the
help and tells you to start with `whatsclaw add`.

In the WhatsApp chat: `@name message` (use or create a session), `!sessions`, `!forget name`,
`!agents` (every agent on this host and its state), `!help`. For the modes: `+chat`, `+default`, `+plan`, `+edits`,
`+auto`, `+danger`, `!mode`, `!stream disable`; for models `+model NAME`, `+effort LEVEL`, `!model`, `!models`; and to answer the agent: `yes`, `no`, `always`, `!stop`, `!pending` (see below).
The full list is also printed by `whatsclaw help chat`, and by sending `!help` to your agent.

## Permission modes: tools, with you in control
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

### Dangerous mode: you unlock it yourself, at the keyboard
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

### How the approval modes work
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

## Files: what you can send and what you get back

Send a file in WhatsApp with a caption saying what to do (`@cv rewrite my summary`), or send it first and say it
next. WhatsClaw works out what the file **really is from its content**, so a renamed file or one with no extension
still works. `whatsclaw help files` prints this table in the terminal.

| You send | What happens |
|---|---|
| PDF | Text is read. A **scanned** PDF is read with OCR if `tesseract` and `pdftoppm` are installed (`WHATSCLAW_OCR_LANG`, default `eng`, picks the language); otherwise you are told it looks like a scan. Password-protected PDFs are refused with a clear message. |
| Word (DOCX), OpenDocument text (ODT) | Read. DOCX can be edited and returned with its layout kept. |
| Excel (XLSX), OpenDocument sheet (ODS), CSV, TSV | Read as rows `r1, r2...` with columns `A, B, C...`; hidden sheets are marked; a formula that was never calculated is shown as the formula. XLSX can be edited and returned. |
| PowerPoint (PPTX), OpenDocument slides (ODP) | Read slide by slide, with speaker notes. PPTX can be edited and returned. |
| RTF, HTML, EPUB, e-mail (EML), text, code, JSON, XML | Read as text (scripts and styles in HTML are dropped). |
| ZIP | The file list is shown and the text files inside are read. **Nothing is unpacked to disk or run**; zip bombs, too many entries, unsafe names and password-protected archives are refused. |
| Old DOC, XLS, PPT | Read if [LibreOffice](https://www.libreoffice.org/) is installed (WhatsClaw finds `soffice` on the PATH, in the macOS app, or in Program Files). Otherwise you are asked to send DOCX, XLSX, PPTX or PDF. |
| Images (JPG, PNG, WebP) | Looked at by agents that can see images. |
| Anything else | Saved, and the agent is told the name and where it is, so it never silently disappears. |

A document longer than 60,000 characters is cut in the prompt, but its **full text is saved next to the file** and
the agent is told where, so an agent that can read files still gets all of it.

**Editing and creating.** The agent edits a file you sent by cell, paragraph or slide number and WhatsClaw returns
`name-updated.docx`, `.xlsx` or `.pptx`:
- DOCX: `replace`, `insert_after`, `delete` on `[n]` paragraphs, formatting of the first run is kept.
- XLSX: `set`, `formula`, `append_row`, `add_sheet`, `delete_row`. Saving with openpyxl drops **charts, images, pivot
  tables and macros**; the reply says so when the original had them. `delete_row` does not rewrite formulas that
  pointed at the moved rows.
- PPTX: `replace`, `add_slide`, `delete_slide`; the first run's formatting of each paragraph is kept.
- **You get back the format you sent.** New files are built from Markdown (tables or CSV for sheets, `## Slide title`
  and `- bullets` for slides) in any of these formats:

  | Format | How it is made |
  |---|---|
  | DOCX, XLSX, PPTX, RTF, ODT, **PDF**, MD, TXT, CSV, JSON, XML, HTML | Directly on your computer, no extra software |
  | DOC, XLS, PPT, ODS, ODP | A DOCX, XLSX or PPTX is built first and converted with LibreOffice. Without LibreOffice you get that DOCX, XLSX or PPTX and a note saying why |

  **PDFs are written by WhatsClaw itself** (fpdf2 with bundled Noto fonts, SIL Open Font License), so a PDF reply
  works on any computer. Latin, Greek and Cyrillic text uses Noto Sans, and Arabic, Urdu and Persian use Noto
  Naskh with right-to-left shaping (`uharfbuzz`, installed with WhatsClaw). Not covered by the bundled fonts:
  Chinese, Japanese, Korean, Hebrew, Devanagari and emoji. They appear as empty boxes, so ask for DOCX in that case.
  If the built-in writer ever fails, LibreOffice is tried next, and then you get a DOCX and a note.

  A PDF you send cannot be edited in place. WhatsClaw reads its text, applies your changes and **rebuilds** it as a
  new PDF: the wording is right, but the original layout, fonts and images are not kept. Other files come back in the
  same format. Not supported as output: EPUB, ZIP and other formats (the agent can still send them if it saved them in
  `outbox/`, see below).
- **A file already on your computer.** Two states, per agent:

  | | You type `!send PATH` or `!send NAME` | You ask in plain words ("send me my CV") |
  |---|---|---|
  | **Default** (no switch) | works for files in `send_roots` (default `~/Desktop`, `~/Documents`, `~/Downloads`) | the agent can't send computer files; its reply says how |
  | **`whatsclaw allow-send` on** | works from any folder | **the agent sends the file itself**, so you never type `!send` |

  `PATH` is a full path (a path from your home folder like `Desktop/bd cv/CV.pdf` also works; quotes and `\ ` for
  spaces are fine). `NAME` is just a file name, such as `!send CV.pdf`: it is looked up, any letter case, in the allowed
  folders (and in your home folder when the switch is on), four levels deep and for about three seconds at most.
  One match is sent. Several matches give a numbered list, and `!send 2` picks one (the list lasts 10 minutes). The
  agent can use a name the same way. WhatsClaw uploads the file itself: nothing is copied, and no approval is involved,
  so it works the same in every mode. Change the default folders with `send_roots = [...]` in `config.toml` (an empty
  list turns the default `!send` off until you run `whatsclaw allow-send`). Every send or refusal is written to that
  agent's `audit.log`. Never sent, in any state, whatever is typed: `.ssh`, `.aws`, `.gnupg` and `.kube` folders, `.env`
  files, private keys, `.netrc`, `.git-credentials`, and WhatsClaw's own folder (a best-effort list, not a complete
  one). Up to 16 MB per file. Turn the switch off with `whatsclaw disallow-send`; a bare `!send` tells you the state.

  **Trade-offs.** Anyone who can message the agent (for example someone holding your unlocked phone) can pull files
  from the allowed folders even in the default state, and from anywhere once you run `allow-send`. Agent chats aren't
  end-to-end encrypted. With the switch on, an agent tricked by a document or web page could also send a file, so keep
  it off when you don't need it. Set `send_roots = []` if you don't want any `!send` without the switch.

  **How an agent is kept from switching this on for itself** (the same layers protect dangerous mode):
  1. `whatsclaw allow-send` refuses unless it runs at a real terminal, without the marker every agent process
     carries, and (macOS and Linux) *not as a descendant of the running `whatsclaw run`*, which is where every agent
     command comes from, even one that removed the marker or faked a terminal. Run it in a separate terminal window.
  2. It needs a code typed back, and the unlock is stored with a signature made from `guard.key`, so editing
     `settings.json` or `config.toml` by hand unlocks nothing. A hand-edited flag is ignored, written to the
     agent's `audit.log` once, shown as a warning, and flagged by `whatsclaw doctor`.
  3. Agents can't run the `whatsclaw` program at all, in any spelling, or read or edit `guard.key`, `settings.json`,
     `config.toml` or the audit log (approval mode checks every command; auto and dangerous mode pass Claude deny
     rules). Turning sending on or off is written to the audit log.
  This is a barrier, not a sandbox: an agent in dangerous mode runs as your user, and a determined one with shell
  access could still find a way around pattern checks. If that matters, run the agents under a separate operating
  system user or in a VM, so they can't read `guard.key` at all.
- **Any file the agent saved** in its `outbox/` folder (it needs a mode that can write files) is sent with
  `<send file="outbox/NAME"/>`: up to 16 MB, the file must really be inside `outbox/` (symlinks and `../` are refused).
- Up to 5 files per reply, sent a couple of seconds apart (WhatsApp allows 12 sends a minute).

**Safety.** Files are only read, never run: macros, scripts and links are text. Text that starts with `=`, `+`, `-`
or `@` is stored as text in generated XLSX and CSV files, so a cell cannot become a live formula when somebody opens
it (a formula needs an explicit `formula` edit). A document can still contain text that tries to instruct the agent,
so do not send files from people you do not trust to a `+auto` or `+danger` session.

**Clean-up.** Files you send and files made for you are deleted after `keep_files_days` (default 30; `0` keeps them
forever), checked every few hours. Set it for everyone under `[defaults]` or per agent:
```toml
[defaults]
keep_files_days = 14
```
`whatsclaw doctor` shows which readers and converters this computer has.

## Models: sonnet by default, switchable per session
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
model), and the answer follows on the next line. The model is kept with the
session across restarts and works in every mode. Switching mid-conversation keeps the conversation (tested with
haiku, sonnet and opus in one session). Bigger models use your Claude plan faster, and `xhigh` / `max` effort costs more.

The order is: the session's own `+model` > the agent's `model` > `[defaults] claude_model` > sonnet.
To limit what a chat can pick, list the names in the agent's section: `models = ["haiku", "sonnet"]`. A model that
is removed from the list falls back to the default, with a note. `codex-cli` and `command` agents have their own
model names, so they can only switch among names you list in `models` (Codex switching is untested).
Agents are not allowed to run `whatsclaw model` themselves.

## Replies that read well on WhatsApp

WhatsApp draws only its own styling (`*bold*`, `_italic_`, `~strike~`, `` `code` ``, `- ` lists, `> ` quotes), not Markdown,
and an agent cannot send buttons, lists or polls. WhatsClaw works around both:

- **Every agent is told how to write for WhatsApp:** the answer in the first line, short paragraphs, plain words in the
  user's own language, a small real-life story when asked to explain something, and, when it needs an answer, one
  question at the end with numbered choices ("Reply 1, 2 or 3") and a recommendation. People can answer with a voice note too.
  A custom `system_prompt` replaces only the voice; the formatting rules always stay.
- **A safety net fixes Markdown that slips through:** headings become bold lines, `**bold**` becomes `*bold*`, tables become
  lists, links become `text (url)`, and code is never touched. Saved files are never changed, only chat text.
- **Long replies are cut between paragraphs,** not in the middle of a word, and a code block that has to be cut is closed and reopened.
- **Approval requests show the command in a code block,** so `ls *.py` is shown exactly as written.

The same rules are written up as a portable skill in [`skills/whatsapp-writing`](skills/whatsapp-writing/SKILL.md)
(`SKILL.md` plus a reference with the exact syntax and API limits). To use it in Claude Code, copy the folder:

```
mkdir -p ~/.claude/skills && cp -r skills/whatsapp-writing ~/.claude/skills/        # macOS and Linux
xcopy /E /I skills\whatsapp-writing "%USERPROFILE%\.claude\skills\whatsapp-writing"   # Windows (cmd)
```

Chat sessions run with tools off, so they cannot load a skill. That is why the same rules are built into the prompt in `whatsclaw/style.py`.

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
DOCX comments/tracked changes; hyperlinks inside edited paragraphs become plain text; editing a PDF in place.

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
  files from people you don't trust. Files are stored in `~/.whatsclaw/agents/<agent>/workspaces/` until
  `keep_files_days` removes them.

## Claude subscription note
`claude-cli` runs the unmodified `claude` CLI signed in as you, for personal use.
Anthropic's terms do not allow routing other people's requests through subscription
credentials or extracting subscription OAuth tokens for your own apps. For anything
shared or commercial, use an API key. Check the current terms:
https://code.claude.com/docs/en/legal-and-compliance

## License
MIT
