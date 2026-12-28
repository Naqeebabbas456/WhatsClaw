# Installation

[← Back to the README](../README.md#documentation)

This page covers everything the [Quick start](../README.md#quick-start) skips: the WhatsApp key, each operating
system, the optional extras, keeping WhatsClaw running, and updating.

## What you need

| Need | Notes |
|---|---|
| **Python 3.9 or newer** | `python3 --version` (macOS and Linux) or `py --version` (Windows). |
| **WhatsApp with the Agents feature** | Settings > Agents. WhatsApp says the feature is limited to some countries and may not be available to you yet. |
| **An AI to talk to** | One of: [Claude Code](https://code.claude.com) signed in (run `claude` once), the Codex CLI signed in (`codex login`), or an Anthropic API key. |

## 1. Create the WhatsApp agent and copy its key

1. In WhatsApp open **Settings > Agents** and create an agent. The name you give it is just a label.
2. Open the agent's chat, then **Chat info > API key**, and copy the key.
3. Treat the key like a password. Never paste it into a chat, a screenshot or a commit. If it leaks, open the same
   screen and generate a new one; the old one stops working.

WhatsApp allows 5 agents per account. WhatsClaw can run about 10 at once, for people with two accounts.

## 2. Install WhatsClaw

### The easy way: the installer

macOS (Terminal) and most Linux:

```
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
bash install.sh
```

Windows 10 and 11 (PowerShell, or cmd):

```
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
.\install.cmd
```

You can also just double-click `install.cmd`; the window stays open at the end so you can read the result. `install.cmd`
runs `install.ps1` for you with the execution-policy setting that one run needs. It applies to that one run only: nothing
about your PowerShell settings is changed, and the script never needs `Activate.ps1`. (If you would rather call it
yourself: `powershell -ExecutionPolicy Bypass -File .\install.ps1`.)

These two commands are the only ones that differ by system, and you run them once. Afterwards `whatsclaw setup` is the same
on every system.

The script finds Python 3.9 or newer (offering Homebrew's Python on a Mac, or winget's on Windows, if there is none),
makes a private environment in `.venv`, installs WhatsClaw into it, then runs `whatsclaw setup`. Setup:

1. Makes `whatsclaw` work in every window (a small launcher, and `~/.local/bin` on your PATH).
2. Looks for Claude Code and Codex. If you have neither it asks which one you want and installs it with the maker's own
   installer, then tells you how to sign in.
3. Offers LibreOffice, Tesseract, Poppler and voice notes, in one question.
4. Adds your WhatsApp agent. The key is typed hidden, saved in a file, and tested with WhatsApp (three tries).
5. Offers a Claude token, then runs `whatsclaw doctor --online` and prints what is ready and what is not.

Everything it installs is shown first and needs your yes. It is safe to run again, because it only does what is still
missing. You can also run just the check, or just the setup, any time:

| Command | What it does |
|---|---|
| `whatsclaw setup --check` | Shows what is installed and what is missing, with the fix for each. Changes nothing. |
| `whatsclaw setup --dry-run` | Shows every step it would take, and changes nothing. |
| `whatsclaw setup --yes` | Takes the default answer to every yes/no question (the key is still asked for). |
| `whatsclaw setup --minimal` | Skips the optional extras. |
| `whatsclaw setup --skip-ai` | Does not install Claude Code or Codex. |
| `whatsclaw setup --pin-claude` | Installs the Claude Code version WhatsClaw was tested with. |

`install.sh`, `install.cmd` and `install.ps1` pass these on. The spellings with two dashes work on every system, for
example `.\install.cmd --dry-run` (on Windows `-DryRun`, `-Yes`, `-Minimal` and `-SkipAi` work too). Set `WHATSCLAW_PYTHON`
to the Python you want them to use.

What it downloads: Claude Code's installer from `claude.ai` (downloaded, saved, then run; never piped into a shell),
and, only if you say yes, Homebrew's installer on a Mac or Python through winget on Windows. Everything else comes from
your package manager. It never uses `sudo` itself, never asks for administrator rights itself, and writes your keys only
to `~/.whatsclaw/keys/`. A record of each run, with no keys, goes to `~/.whatsclaw/setup.log`. Read the scripts first if
you like: they are `install.sh`, `install.cmd` and `install.ps1` in the repository.

Folders to avoid: Downloads, Desktop, iCloud and OneDrive. macOS blocks some access there ("Operation not permitted") and
cloud sync can lock files, so the installer warns and suggests your home folder (`~/WhatsClaw`, or `C:\Users\you\WhatsClaw`).

### By hand

```
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[voice]"
whatsclaw --help
```

| | macOS and Linux | Windows (PowerShell) |
|---|---|---|
| Create the environment | `python3 -m venv .venv` | `py -m venv .venv` |
| Activate it | `source .venv/bin/activate` | `.venv\Scripts\Activate.ps1` |
| Or skip activating and call it by path | `.venv/bin/whatsclaw` | `.venv\Scripts\whatsclaw` |

Extras you can add in the brackets (`pip install -e ".[voice,api]"`):

| Extra | Adds |
|---|---|
| `voice` | Voice notes, transcribed on your own computer with faster-whisper. The first start downloads a speech model (about 150 MB for the default `base`). |
| `api` | The Anthropic API backend (needs `ANTHROPIC_API_KEY`). |
| `keyring` | Keep WhatsApp keys in the system keychain instead of a file. |

## 3. Sign in to your AI

- **Claude:** run `claude` once and sign in. WhatsClaw then uses that login. See the [subscription note](security.md#claude-subscription-note).
  To use a token from `claude setup-token` instead (for example on a server where you can't sign in in a browser, or
  to carry on with a second token when one reaches its limit), see [Claude tokens](#claude-tokens).
- **Codex:** run `codex login`.
- **Anthropic API:** set `ANTHROPIC_API_KEY` and use the `anthropic-api` agent type.

## 4. Add your agent, check, run

```
whatsclaw add                  # asks for a name, the backend and the key, and tests the key
whatsclaw doctor --online      # checks keys, the AI program, voice support
whatsclaw run                  # starts every agent; leave this window open
```

`whatsclaw add` asks for the key with hidden input, so it does not appear on screen or in your shell history.
Add a second agent the same way, for example `whatsclaw add --name coder --backend codex-cli --account work`.

## Optional extras: old Office files, more PDF formats, scanned PDFs

WhatsClaw works without these. Install them only if you need the matching feature:

| Program | What it adds |
|---|---|
| **LibreOffice** | Reading old `.doc`, `.xls`, `.ppt`, and sending replies as DOC, XLS, PPT, ODS or ODP. (PDF, DOCX, XLSX, PPTX, RTF and ODT replies need nothing extra.) |
| **Tesseract + Poppler** | Reading **scanned** PDFs (text in a picture) with OCR. |

The easy way:

```
whatsclaw deps                 # shows what is installed and the exact commands for this computer
whatsclaw deps --install       # runs them after you confirm (may ask for your password)
```

Or by hand:

| | LibreOffice | OCR: Tesseract and Poppler |
|---|---|---|
| macOS (Homebrew) | `brew install --cask libreoffice` | `brew install tesseract poppler` |
| Ubuntu, Debian, Mint | `sudo apt-get install -y libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo apt-get install -y tesseract-ocr poppler-utils` |
| Fedora, RHEL family | `sudo dnf install -y libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo dnf install -y tesseract poppler-utils` |
| Arch, Manjaro | `sudo pacman -S --needed libreoffice-fresh` | `sudo pacman -S --needed tesseract tesseract-data-eng poppler` |
| openSUSE | `sudo zypper install libreoffice-writer libreoffice-calc libreoffice-impress` | `sudo zypper install tesseract-ocr poppler-tools` |
| Windows 10/11 (winget) | `winget install -e --id TheDocumentFoundation.LibreOffice` | `winget install -e --id UB-Mannheim.TesseractOCR` and `winget install -e --id oschwartz10612.Poppler` |
| Windows (Chocolatey) | `choco install -y libreoffice-fresh` | `choco install -y tesseract poppler` |

Notes:
- On Linux use your distribution's own packages, not the Snap or Flatpak builds. Their sandboxes can stop
  LibreOffice from reading WhatsClaw's temporary folders.
- For Urdu and Arabic OCR add `--languages` to `whatsclaw deps`, then set `WHATSCLAW_OCR_LANG=urd+eng`.
- On Windows the OCR installers don't always add themselves to `PATH`. WhatsClaw also looks in their usual folders.
- The Linux commands and some Windows package names are not tested on real machines. If one fails, `whatsclaw deps`
  names the program it could not find.

## Keeping WhatsClaw running

WhatsClaw answers **only while it is running**. When you close the window, shut the lid or the computer sleeps,
your agents go quiet, and messages sent meanwhile are answered when it starts again (if they are under 15 minutes old).

- **Simple:** leave the terminal window open.
- **In the background, survives closing the window (macOS and Linux):** use `tmux`.
  ```
  tmux new -s whatsclaw          # opens a session
  whatsclaw run                  # start it inside
  # press Ctrl+B, then D, to leave it running; later: tmux attach -t whatsclaw
  ```
- **Stop the Mac from sleeping on its own** while it runs: `caffeinate -i whatsclaw run`. A MacBook still sleeps when
  you close the lid. Keep the lid open, or use an always-on computer.
- **Best for 24/7:** a computer or small server that never sleeps. Be careful with [stream modes](modes.md) there,
  because approved commands run on that machine.
- Installing WhatsClaw as a background service is **not built in yet**. Use `launchd`, `systemd`, Task Scheduler or similar.

## Claude tokens

`claude setup-token` makes a long-lived token for your own Claude subscription, for places where you can't sign in
with a browser. WhatsClaw can use up to three of them per Claude agent, one after another: when Claude says one has
reached its usage limit, WhatsClaw remembers when it resets and carries on with the next, in the same session.
Everything in a session stays available whichever token started it.

1. On any computer where you are signed in to Claude Code, run `claude setup-token` and copy the token it prints.
   Treat it like a password, and never paste it into a WhatsApp chat (WhatsClaw refuses messages that contain one).
2. On the computer that runs WhatsClaw, add it. This asks you to read a short warning and type `yes`, then asks for
   the token with the typing hidden:
   ```
   whatsclaw claude-token add work
   ```
   It is saved in `~/.whatsclaw/keys/` for you alone and listed in `config.toml` as `claude_tokens`. Or, instead of
   pasting, point at an environment variable you set yourself: `whatsclaw claude-token add work --env CLAUDE_TOKEN_2`.
3. Check it: `whatsclaw doctor work --online` makes one tiny real request per token. `whatsclaw claude-token list`
   shows each token's name and state, and `!token` in WhatsApp shows the same.

A running WhatsClaw uses an added or removed token from the next message, with no restart. When every token is at its
limit, the agent says when the first one is back and which command adds another. Only a person at a terminal can add
or remove tokens; agents are blocked from running `whatsclaw`.

Please read [the notes on tokens and Anthropic's terms](security.md#claude-tokens) first.

## Pinning the Claude Code version

WhatsClaw was built and tested with **Claude Code 2.1.353**. Newer versions usually keep working, and `whatsclaw
doctor` tells you when yours differs. Token failover needs 2.1.341 or newer (it uses `--allow-account-switch`).
If replies break after Claude Code updates itself, go back to the tested version. With an npm install:

```
npm install -g @anthropic-ai/claude-code@2.1.353
claude --version
```

If you installed Claude Code another way, check its own documentation for installing a specific version. Claude Code
may update itself again later; see its settings for turning auto-update off.

## Updating

```
cd WhatsClaw
git pull
pip install -e ".[voice]"        # picks up any new dependencies
```
Restart `whatsclaw run` afterwards. Your settings and sessions in `~/.whatsclaw/` are kept.

## Uninstalling

```
whatsclaw remove NAME            # per agent; add --delete-key and --delete-data to also remove its key and files
```
Then delete the `WhatsClaw` folder. Your settings and sessions live in `~/.whatsclaw/` (delete it to remove everything),
and the agent itself can be removed in WhatsApp under Settings > Agents.
