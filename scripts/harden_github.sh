#!/usr/bin/env bash
# Applies this repository's security settings on GitHub (see docs/maintainers.md for what each one does).
# Run it once, as the repository owner, after `gh auth login`. Without --apply it only prints what it would do.
#
#   scripts/harden_github.sh                      show the plan
#   scripts/harden_github.sh --apply              do it
#   scripts/harden_github.sh --apply OWNER/REPO   for another repository
#   scripts/harden_github.sh --apply --skip-rulesets   everything except the rulesets (add them once the checks pass)
set -u
APPLY=0
SKIP_RULESETS=0
REPO="Naqeebabbas456/WhatsClaw"
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --skip-rulesets) SKIP_RULESETS=1 ;;
    */*) REPO="$arg" ;;
    *) echo "unknown argument: $arg"; exit 2 ;;
  esac
done
HERE="$(cd "$(dirname "$0")/.." && pwd)"
FAILED=0
ERR="$(mktemp)"
trap 'rm -f "$ERR"' EXIT

step() {  # step "what it does" "JSON body, or empty" gh-api-arguments...
  local label="$1" body="$2"; shift 2
  if [ "$APPLY" -eq 0 ]; then echo "would: $label"; return; fi
  if [ -n "$body" ]; then
    printf '%s' "$body" | gh api "$@" --input - >/dev/null 2>"$ERR"
  else
    gh api "$@" >/dev/null 2>"$ERR"
  fi
  if [ $? -eq 0 ]; then echo "ok    $label"; else echo "FAIL  $label: $(head -c 300 "$ERR" | tr '\n' ' ')"; FAILED=$((FAILED + 1)); fi
}

if [ "$APPLY" -eq 1 ]; then
  command -v gh >/dev/null || { echo "Install the GitHub CLI first (brew install gh)."; exit 2; }
  gh auth status >/dev/null 2>&1 || { echo "Not signed in. Run: gh auth login"; exit 2; }
  echo "Applying settings to $REPO"
else
  echo "Plan for $REPO (nothing is changed without --apply)"
fi

step "turn off the wiki and projects, delete merged branches, squash or rebase only, secret scanning with push protection" \
  '{"has_wiki": false, "has_projects": false, "delete_branch_on_merge": true,
    "allow_merge_commit": false, "allow_squash_merge": true, "allow_rebase_merge": true,
    "security_and_analysis": {"secret_scanning": {"status": "enabled"},
                              "secret_scanning_push_protection": {"status": "enabled"}}}' \
  -X PATCH "repos/$REPO"
step "private vulnerability reporting (the Report a vulnerability button)" "" -X PUT "repos/$REPO/private-vulnerability-reporting"
step "Dependabot alerts" "" -X PUT "repos/$REPO/vulnerability-alerts"
step "Dependabot security updates" "" -X PUT "repos/$REPO/automated-security-fixes"
step "Actions: read-only token by default, Actions can't approve pull requests" \
  '{"default_workflow_permissions": "read", "can_approve_pull_request_reviews": false}' \
  -X PUT "repos/$REPO/actions/permissions/workflow"
step "Actions: a person must approve workflow runs from every outside contributor" \
  '{"approval_policy": "all_external_contributors"}' \
  -X PUT "repos/$REPO/actions/permissions/fork-pr-contributor-approval"

for file in main tags; do
  [ "$SKIP_RULESETS" -eq 1 ] && { echo "skip  rulesets (--skip-rulesets)"; break; }
  name="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['name'])" "$HERE/.github/rulesets/$file.json")"
  if [ "$APPLY" -eq 1 ] && gh api "repos/$REPO/rulesets" --jq '.[].name' 2>/dev/null | grep -qx "$name"; then
    echo "skip  ruleset $name already exists (edit it on GitHub, or delete it and run again)"
    continue
  fi
  step "ruleset $name (from .github/rulesets/$file.json)" "" -X POST "repos/$REPO/rulesets" --input "$HERE/.github/rulesets/$file.json"
done

echo
if [ "$APPLY" -eq 1 ]; then
  [ "$FAILED" -eq 0 ] && echo "All done." || echo "$FAILED step(s) failed: see the lines marked FAIL (some settings need the repository on a plan that has them)."
fi
cat <<'TXT'

Still to do by hand, on github.com (they can't be set from here):
  1. Your account: turn on two-factor sign-in with a passkey or security key, and remove SSH keys and tokens you don't use.
  2. Settings > Collaborators: leave it empty. Nobody but you can then push to main.
  3. Later, once your commits are signed: add {"type": "required_signatures"} to .github/rulesets/main.json.
TXT
exit "$FAILED"
