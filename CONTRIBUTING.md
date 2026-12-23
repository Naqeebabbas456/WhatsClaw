# Contributing

Thank you for helping. A few rules keep a tool that can run commands for an AI agent safe.

## How changes get in

- Nobody pushes to `main`, including contributors. Fork the repository, make a branch, and open a pull request.
- The maintainer reviews and merges every pull request. The checks (tests, secret scan, CodeQL, dependency audit)
  must pass first.
- Small, focused pull requests are merged faster than big ones. One feature or fix per pull request.
- A pull request needs these checks to pass: the tests on Linux and Windows (Python 3.9 and 3.12), the secret scan,
  CodeQL, and the dependency audit. It is squash-merged, and its branch is deleted afterwards.

To send a change (the same steps work for the maintainer, because the rule on `main` has no exceptions):

```
git switch -c my-change          # a branch, never main
# edit, run the tests, commit
git push -u origin my-change     # contributors push to their fork instead
```

Then open a pull request on GitHub.

## Set up

```
git clone https://github.com/Naqeebabbas456/WhatsClaw.git
cd WhatsClaw
python3 -m venv .venv
.venv/bin/pip install -e ".[voice]"
.venv/bin/python -W ignore -m unittest -q
python3 scripts/check_secrets.py --install-hook   # checks every commit for keys and tokens
```

Python 3.9 and newer; the tests must pass on 3.9 and on a current Python. Prefer the standard library, and say why if a
new dependency is needed.

## Rules

- **Add tests** for every change. Fix the test or the code; do not delete a test to make a change pass.
- **Do not weaken a guard.** The approval flow, the blocked commands and the terminal-only switches
  (`allow-dangerous`, `allow-send`, `allow-resume`, `deps --install`) must stay impossible for an agent to use. A change
  near them needs a test that shows the guard still holds.
- **Never put a key, token or password** in code, tests, commits, issues or screenshots. Test values must be made up.
- **Update the docs** that describe the behaviour you changed (`README.md`, `docs/`). A test fails on a broken link or an
  undocumented chat command.
- **Write for WhatsApp readers** when a message is shown in the chat: plain words, the answer first, no Markdown.
- **Commit messages** say why, with a `feat:`, `fix:`, `docs:`, `test:` or `chore:` prefix. Write them yourself; please
  do not add AI co-author or "generated with" lines (the maintainer's rule for this repository).

## Reporting problems

- A bug or an idea: open an issue and fill in the form. Do not paste keys, tokens or private conversations.
- A security problem: do **not** open an issue. Follow [SECURITY.md](SECURITY.md).
