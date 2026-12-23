# For maintainers: keeping the repository safe

[← Back to the README](../README.md#documentation)

WhatsClaw is public and can run commands for an AI agent, so the repository itself has to be hard to tamper with.
The rules live in files you can review, and one script applies them on GitHub.

## What protects `main`

| Protection | What it stops |
|---|---|
| **Nobody else can write to the repository** | Only the owner has write access. A stranger can fork and open a pull request, but cannot push or merge. Leave *Settings → Collaborators* empty. |
| **A ruleset on `main`** (`.github/rulesets/main.json`) | No direct pushes (everything goes through a pull request), no force-push, no deleting the branch, a straight history, every conversation resolved, and the checks below must pass on an up-to-date branch. It has no bypass list, so it applies to the owner too. |
| **A ruleset on `v*` tags** (`.github/rulesets/tags.json`) | A published release tag can't be moved or deleted. |
| **Required checks** | Tests on Linux and Windows (Python 3.9 and 3.12), the secret scan, CodeQL, and the dependency audit. There is no macOS job: GitHub's free macOS runners never started ours (they waited in the queue until cancelled), so the maintainer runs the whole suite on his Mac before each commit instead. |
| **Read-only workflows** | Every workflow's token can only read the code. Actions are pinned to a full commit, so a moved tag can't change what runs. Pull requests from forks never get secrets. |
| **Outside contributors need approval** | A workflow from a first-time or outside contributor does not run until you approve it. |
| **Secret scanning with push protection** | GitHub refuses a push that contains a known kind of key. `scripts/check_secrets.py` runs as well, in CI and as an optional commit hook. |
| **Dependabot** | Pull requests when an action or a Python package has a newer release or a known problem. |
| **Private vulnerability reports** | People can tell you about a flaw without making it public (see [SECURITY.md](../SECURITY.md)). |

`tests/test_repo_hygiene.py` fails if a workflow stops being pinned, gains write access, uses `pull_request_target`, or
if the ruleset asks for a check that no workflow produces.

## Apply the settings (once)

1. Push this repository's commits to `main` **first**. Once the ruleset is on, a direct push is refused.
2. Sign in: `gh auth login`.
3. See the plan, then apply it:
   ```
   scripts/harden_github.sh
   scripts/harden_github.sh --apply
   ```
   A line marked `FAIL` names the setting that was refused; fix it on github.com under *Settings*.
4. Check the *Security* tab (private reporting, Dependabot, secret scanning) and *Settings → Rules* (two rulesets).

After that, change `main` like anyone else would: make a branch, push it, open a pull request, wait for the checks, and
squash-merge it.

## Accepted advisories

The dependency audit (`pip-audit`) must pass before a merge. A known flaw is ignored only when it can't be reached from
WhatsClaw, and only here, with the reason, so it can't be forgotten. Every ignored id in `audit.yml` must be listed:

| Advisory | Package | Why it is accepted | Remove when |
|---|---|---|---|
| CVE-2026-137940 | Pillow 13.0.0 | `ImageMath` can crash on a crafted image. Pillow comes in through `fpdf2` and `python-pptx`; WhatsClaw and those two never call `ImageMath`. No fixed version existed on 2026-12-22. | a fixed Pillow is released (Dependabot will propose it) |

## By hand

- **Your account.** Turn on two-factor sign-in with a passkey or a security key. A stolen login defeats every rule above.
  Remove SSH keys and tokens you no longer use (*Settings → SSH and GPG keys*, *Developer settings*).
- **Signed commits.** Set up commit signing (an SSH key works), then add `{ "type": "required_signatures" }` to
  `.github/rulesets/main.json` and update the ruleset. Do not add it before your own commits are signed.
- **A second maintainer.** GitHub does not let you approve your own pull request, so the ruleset asks for no approvals.
  If you add someone you trust, raise `required_approving_review_count` to 1 and turn on `require_code_owner_review`
  (`.github/CODEOWNERS` already lists the files that matter most).
- **macOS.** If GitHub's macOS runners become dependable, add `macos-15` to the matrix in `ci.yml`, then add
  `test (macos-15, 3.9)` and `test (macos-15, 3.12)` to the ruleset's required checks.

## If a key leaks

1. Make a new key at once (WhatsApp: the agent's page; Claude: `claude setup-token`). Cleaning the history is second.
2. Remove it from the files, and from the history if it was committed (`python3 scripts/check_secrets.py --history`
   finds it). Rewriting a public history needs a force-push, so turn the ruleset off for that moment and on again.
3. Assume the old key was copied. Anything it could do before you replaced it may already have happened.
