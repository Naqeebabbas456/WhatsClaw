"""Guards on the repository's own safety settings, so a careless edit can't quietly weaken them."""
import glob
import os
import re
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

    def test_dependabot_watches_the_actions_and_the_python_packages(self):
        text = read(".github", "dependabot.yml")
        self.assertIn("package-ecosystem: github-actions", text)
        self.assertIn("package-ecosystem: pip", text)


if __name__ == "__main__":
    unittest.main()
