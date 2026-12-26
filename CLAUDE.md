# WhatsClaw

Connects WhatsApp's personal Agents feature to AI agents (Claude, Codex, any command-line agent). Python 3.9+, MIT.
Each agent has its own key, backend and sessions. See README.md for what it does and how to use it.

## Commands

- Run all tests: `.venv/bin/python -W ignore -m unittest -q` (about 940 tests, 25 seconds). Run them before every commit.
- Start the bridge: `.venv/bin/whatsclaw run`
- Check a setup: `.venv/bin/whatsclaw doctor --online`
- Look for leaked secrets: `python3 scripts/check_secrets.py` (add `--history` for old commits). `--install-hook` runs it before every
  commit. A test runs it on this repository, so a committed key fails the suite.
- Check `!resume ID` against the real `claude` (uses your login, a few tiny requests, cleans up after itself):
  `python3 scripts/live_check_resume.py`
- Check the live terminal (a real bot, socket and terminal client over a real `claude` session; a few tiny requests, cleans up):
  `python3 scripts/live_check_terminal.py`
- Check `!delete` the same way (two throwaway sessions, deletes one, removes everything it made): `python3 scripts/live_check_delete.py`

## Where things are

- `whatsclaw/bot.py` receives messages and sends replies. `router.py` decides what a message means (`@name`, `!command`, `+mode`).
- `whatsclaw/backends/` one file per AI backend. `style.py` is how replies are worded and shown on WhatsApp.
- `approvals.py`, `guard.py`, `modes.py` permission modes and the yes/no approval flow. `sendfiles.py` sending computer files.
- `hub.py` is the feed of everything said and done (the bot publishes to it); `livesocket.py` is the Unix socket a terminal joins
  (token + owner-only files); `attach.py` is `whatsclaw attach [SESSION]` / `detach` (a session terminal gets only that session's events; typed text is sent as `@session text`). The bot side (`terminal_say`, shared approvals, one
  chat turn at a time) is in `bot.py`. Agents must never be able to read `live.token`; keep that guard and its tests.
- `session_delete.py` deletes one session (plan first, then execute; `!delete`, `whatsclaw sessions delete`); `sessions.py` also keeps WhatsApp media ids per session for it.
- `sessions.py` named sessions and when they were used; `claude_sessions.py` reads Claude Code's own saved sessions (read-only, keys masked)
  for `!resume`. Anything that unlocks reading them (`allow-resume`) is human-only, like `allow-send`.
- `config.py` and `manage.py` are `config.toml` and the terminal commands. `commands.py` is the one list behind `--help` and `!help`.

## Documentation

`README.md` is a short front page (quick start, a cheat sheet, links). The detail lives in `docs/` (installation,
commands, modes, files, models, configuration, security, troubleshooting). When behaviour changes, update the page that
describes it. `tests/test_docs.py` fails on a broken link, and `tests/test_cli.py` fails if a chat command is undocumented.

## Claude Code version

Built and tested with **Claude Code 2.1.353** (`CLAUDE_TESTED` in `whatsclaw/backends/claude_cli.py`; `doctor` warns when the
installed version differs). When you re-test against a newer one, change that constant and `docs/installation.md` together
(a test checks the docs name it). `--allow-account-switch` needs 2.1.341+ (`CLAUDE_SWITCH_MIN`).

## Rules for changes

- Add tests for every change and keep the suite green. Prefer the standard library; a new dependency needs a reason.
- One commit per feature or fix, with a message that says why (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
  Do not add `Co-Authored-By` or "Generated with" lines to commits or pull requests. This is the maintainer's rule.
- Never write, print or log an API key, token or password. Keys live in `~/.whatsclaw/keys/`.
- Do not weaken the guards. `whatsclaw allow-dangerous`, `allow-send` and `deps --install` must stay possible only for a person at a terminal, never for an agent.
- `main` is protected on GitHub: a direct push is refused. Work on a branch (`git switch -c topic`), push it, open a pull
  request, wait for the required checks (Linux and Windows tests, secret scan, CodeQL, dependency audit), then
  squash-merge. The branch is deleted on merge. `docs/maintainers.md` explains the rules and how they are applied.
- Do not push or publish anything without the maintainer's say-so.

## Writing anything a WhatsApp user will read

Follow `skills/whatsapp-writing/SKILL.md`: WhatsApp styling (not Markdown), the answer first, short paragraphs,
plain English, a real-life story when explaining, and numbered choices when asking a question (there are no buttons).

- The wording rules given to every agent live in `whatsclaw/style.py` (`VOICE`, `FORMAT`). They are paid for on every message, so keep them short. A test caps their size.
- Any message the program writes itself must pass through `to_whatsapp()` unchanged. A test checks the help texts. Add new system messages to that test.
- Saved files are never run through `to_whatsapp()`. Only chat text is.
