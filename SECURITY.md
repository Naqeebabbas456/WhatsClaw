# Security policy

WhatsClaw lets an AI agent act on your computer when you allow it, so a security report is welcome and taken
seriously. This is a one-person project: the times below are what I aim for, not a promise.

## Report a problem privately

On this repository open the **Security** tab and choose **Report a vulnerability** (GitHub's private reporting).
Please do not open a public issue or pull request for a security problem until it is fixed.

Include:
- what you did and what happened, and what you expected instead;
- the commit you tested (`git rev-parse --short HEAD`), your OS, Python and Claude Code versions (`whatsclaw doctor`
  prints most of this);
- the smallest steps that show it.

**Never include a real key or token.** If you found one in this repository, report it the same way and I will rotate it.

## What counts

- A way for an agent, a chat message or a file to get around a protection that is meant to hold: the approval flow,
  the always-blocked commands, or the switches only a person at a terminal can turn on (`allow-dangerous`,
  `allow-send`, `allow-resume`).
- Reading or sending files outside the folders `!send` allows, or anything under `~/.whatsclaw` or Claude's session folder.
- A key, token or conversation leaking into a log, an error message, a chat reply or a commit.
- Deleting more than the session you asked `!delete` to remove, or following a link out of the right folder.
- A crafted file (PDF, Office, ZIP, voice note) that makes WhatsClaw run code, write outside its folder or crash it.

## What does not

- Anything that needs `+danger` mode to be on already. It gives the agent your user's permissions and is documented
  as having no sandbox.
- Problems in Claude Code, Codex, WhatsApp or another program WhatsClaw calls. Please report those to their makers.
- Tricking the person who runs it into approving something harmful. The approval text shows the exact command.
- Sending many messages to hit WhatsApp's own rate limits.

## What to expect

- I aim to reply within 7 days and to have a fix or a clear plan within 30 days for a confirmed problem.
- I will tell you when it is fixed, and credit you in the commit message unless you would rather not be named.
- There are no releases yet, so only the latest `main` is supported.

How WhatsClaw protects you, and where the limits are, is in [docs/security.md](docs/security.md).
