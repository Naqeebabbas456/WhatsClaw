"""Guards on the repository's own safety settings, so a careless edit can't quietly weaken them."""
import glob
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def workflows():
    return sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml")))


class WorkflowTests(unittest.TestCase):
    def test_there_are_workflows(self):
        names = {os.path.basename(p) for p in workflows()}
        self.assertTrue({"ci.yml", "secrets.yml", "codeql.yml", "audit.yml"} <= names, names)

    def test_every_action_is_pinned_to_a_full_commit(self):
        for path in workflows():
            for line in read(".github", "workflows", os.path.basename(path)).splitlines():
                m = re.search(r"\buses:\s*(\S+)", line)
                if m and not m.group(1).startswith("./"):
                    self.assertRegex(m.group(1), r"@[0-9a-f]{40}$", f"{os.path.basename(path)}: {line.strip()}")

    def test_the_token_is_read_only_unless_a_job_says_otherwise(self):
        for path in workflows():
            text = read(".github", "workflows", os.path.basename(path))
            self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n", os.path.basename(path))
            for write in re.findall(r"(?m)^\s+([a-z-]+): write", text):
                self.assertEqual(write, "security-events", f"{os.path.basename(path)} grants {write}: write")

    def test_untrusted_pull_requests_never_get_secrets_or_write_access(self):
        for path in workflows():
            name = os.path.basename(path)
            text = read(".github", "workflows", name)
            self.assertNotIn("pull_request_target", text, name)
            self.assertNotRegex(text, r"\$\{\{\s*secrets\.", name)   # nothing here needs a secret
            # text from an issue, pull request or commit must never be pasted into a command
            self.assertNotRegex(text, r"\$\{\{\s*github\.event\.(issue|pull_request|comment|head_commit)", name)

    def test_checkout_does_not_leave_the_token_on_disk(self):
        for path in workflows():
            text = read(".github", "workflows", os.path.basename(path))
            self.assertEqual(text.count("actions/checkout@"), text.count("persist-credentials: false"),
                             os.path.basename(path))

    def test_every_job_has_a_time_limit(self):
        for path in workflows():
            name = os.path.basename(path)
            jobs = read(".github", "workflows", name).split("\njobs:\n", 1)[1]
            names = re.findall(r"(?m)^  ([A-Za-z0-9_-]+):\s*$", jobs)
            self.assertTrue(names, name)
            self.assertEqual(jobs.count("timeout-minutes:"), len(names), name)

    def test_every_ignored_advisory_is_explained_in_the_maintainers_page(self):
        ignored = set()
        for path in workflows():
            ignored |= set(re.findall(r"--ignore-vuln\s+(\S+)", read(".github", "workflows", os.path.basename(path))))
        self.assertTrue(ignored)
        page = read("docs", "maintainers.md")
        for advisory in ignored:
            self.assertIn(advisory, page, f"{advisory} is ignored in a workflow but not explained in docs/maintainers.md")

    def test_dependabot_watches_the_actions_and_the_python_packages(self):
        text = read(".github", "dependabot.yml")
        self.assertIn("package-ecosystem: github-actions", text)
        self.assertIn("package-ecosystem: pip", text)
        # grouped, so the two CodeQL steps are always bumped together in one pull request
        self.assertEqual(text.count("groups:"), 2)
        self.assertRegex(text, r'(?s)package-ecosystem: github-actions.*?groups:\n\s+actions:\n\s+patterns: \["\*"\]')


class MaintainerPageTests(unittest.TestCase):
    def test_the_page_exists_and_the_readme_and_security_page_point_to_it(self):
        self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", "maintainers.md")))
        self.assertIn("docs/maintainers.md", read("README.md"))
        self.assertIn("maintainers.md", read("docs", "security.md"))


class RulesetTests(unittest.TestCase):
    def load(self, name):
        import json
        return json.loads(read(".github", "rulesets", name))

    def checks_that_exist(self):
        """The check names the workflows really produce: job names, and `test (os, python)` for the matrix."""
        names = set()
        for path in workflows():
            text = read(".github", "workflows", os.path.basename(path))
            jobs = text.split("\njobs:\n", 1)[1]
            for job in re.findall(r"(?m)^  ([A-Za-z0-9_-]+):\s*$", jobs):
                if job != "test":
                    names.add(job)
        text = read(".github", "workflows", "ci.yml")
        oses = re.search(r"os: \[(.*?)\]", text).group(1).replace(" ", "").split(",")
        pythons = [p.strip('"') for p in re.search(r"python: \[(.*?)\]", text).group(1).replace(" ", "").split(",")]
        names |= {f"test ({o}, {p})" for o in oses for p in pythons}
        return names

    def test_main_is_protected_for_everyone(self):
        main = self.load("main.json")
        self.assertEqual(main["enforcement"], "active")
        self.assertEqual(main["bypass_actors"], [])   # not even the owner can push straight to main
        self.assertEqual(main["conditions"]["ref_name"]["include"], ["~DEFAULT_BRANCH"])
        rules = {r["type"]: r.get("parameters") for r in main["rules"]}
        for needed in ("deletion", "non_fast_forward", "required_linear_history", "pull_request", "required_status_checks"):
            self.assertIn(needed, rules)
        self.assertTrue(rules["pull_request"]["required_review_thread_resolution"])
        self.assertTrue(rules["required_status_checks"]["strict_required_status_checks_policy"])

    def test_every_required_check_is_one_a_workflow_produces(self):
        required = {c["context"] for r in self.load("main.json")["rules"] if r["type"] == "required_status_checks"
                    for c in r["parameters"]["required_status_checks"]}
        self.assertTrue(required)
        self.assertEqual(required - self.checks_that_exist(), set())   # a misspelt name would block every merge forever

    def test_the_security_checks_are_required(self):
        required = {c["context"] for r in self.load("main.json")["rules"] if r["type"] == "required_status_checks"
                    for c in r["parameters"]["required_status_checks"]}
        self.assertTrue({"scan", "analyze", "pip-audit"} <= required)

    def test_release_tags_cannot_be_moved_or_deleted(self):
        tags = self.load("tags.json")
        self.assertEqual(tags["target"], "tag")
        self.assertEqual(tags["bypass_actors"], [])
        self.assertTrue({"deletion", "non_fast_forward", "update"} <= {r["type"] for r in tags["rules"]})

    @unittest.skipIf(sys.platform == "win32", "a bash script for the maintainer's Mac or Linux")
    def test_the_apply_script_only_prints_unless_told(self):
        import subprocess
        script = os.path.join(ROOT, "scripts", "harden_github.sh")
        self.assertIn("--apply", read("scripts", "harden_github.sh"))
        done = subprocess.run(["bash", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("nothing is changed without --apply", done.stdout)
        self.assertNotIn("ok    ", done.stdout)
        self.assertEqual(subprocess.run(["bash", "-n", script]).returncode, 0)


@unittest.skipUnless(shutil.which("bash") and sys.platform != "win32", "a bash script for the maintainer's Mac or Linux")
class ApplyScriptTests(unittest.TestCase):
    """--apply is run against a pretend `gh` that only writes down what it was asked, so GitHub is never touched."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log = os.path.join(self.dir, "calls.log")
        self.gh = os.path.join(self.dir, "gh")

    def fake_gh(self, fail_on="", existing=""):
        with open(self.gh, "w") as f:
            f.write(f"""#!/bin/bash
if [ "$1" = "auth" ]; then exit 0; fi
body=""
case " $* " in *" --input - "*) body="$(cat)";; esac
case " $* " in *" --jq "*) printf '%s\\n' "{existing}"; exit 0;; esac
printf 'CALL %s\\n' "$*" >> "{self.log}"
[ -n "$body" ] && printf 'BODY %s\\n' "$(printf '%s' "$body" | tr '\\n' ' ')" >> "{self.log}"
case "$*" in *"{fail_on or 'NEVER-MATCHES'}"*) echo "HTTP 403: forbidden" >&2; exit 1;; esac
exit 0
""")
        os.chmod(self.gh, 0o755)

    def run_script(self, *args):
        import subprocess
        env = dict(os.environ, PATH=self.dir + os.pathsep + os.environ["PATH"])
        return subprocess.run(["bash", os.path.join(ROOT, "scripts", "harden_github.sh"), *args], env=env,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_apply_makes_every_call_with_valid_bodies(self):
        import json
        self.fake_gh()
        done = self.run_script("--apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = self.calls()
        text = "\n".join(lines)
        for endpoint in ("repos/Naqeebabbas456/WhatsClaw -X PATCH", "private-vulnerability-reporting", "vulnerability-alerts",
                         "automated-security-fixes", "actions/permissions/workflow", "fork-pr-contributor-approval",
                         "/rulesets"):
            self.assertIn(endpoint.split(" ")[0], text, endpoint)
        self.assertEqual(sum(1 for l in lines if l.startswith("CALL") and "/rulesets" in l), 2)
        for line in lines:
            if line.startswith("BODY "):
                json.loads(line[5:])   # every inline body is valid JSON
        body = next(json.loads(l[5:]) for l in lines if l.startswith("BODY") and "security_and_analysis" in l)
        self.assertEqual(body["security_and_analysis"]["secret_scanning_push_protection"], {"status": "enabled"})
        self.assertFalse(body["has_wiki"])
        self.assertIn("All done.", done.stdout)

    def test_a_refused_setting_is_reported_and_the_rest_still_run(self):
        self.fake_gh(fail_on="private-vulnerability-reporting")
        done = self.run_script("--apply")
        self.assertEqual(done.returncode, 1)
        self.assertIn("FAIL  private vulnerability reporting", done.stdout)
        self.assertIn("HTTP 403", done.stdout)
        self.assertIn("ok    ruleset protect-main", done.stdout)

    def test_an_existing_ruleset_is_not_created_twice(self):
        self.fake_gh(existing="protect-main")
        done = self.run_script("--apply")
        self.assertIn("skip  ruleset protect-main already exists", done.stdout)
        self.assertIn("ok    ruleset protect-release-tags", done.stdout)

    def test_rulesets_can_be_left_for_later(self):
        self.fake_gh()
        done = self.run_script("--apply", "--skip-rulesets")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("skip  rulesets", done.stdout)
        self.assertFalse([l for l in self.calls() if l.startswith("CALL") and "/rulesets" in l])
        self.assertTrue([l for l in self.calls() if "private-vulnerability-reporting" in l])

    def test_unknown_arguments_are_refused(self):
        self.fake_gh()
        self.assertEqual(self.run_script("--wipe-everything").returncode, 2)


if __name__ == "__main__":
    unittest.main()
