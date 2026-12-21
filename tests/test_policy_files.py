"""The files a public project needs so people know how to report a problem and how to help safely."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class PolicyFileTests(unittest.TestCase):
    def test_the_community_files_exist(self):
        for path in ("SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "LICENSE", ".github/CODEOWNERS",
                     ".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/bug_report.yml",
                     ".github/ISSUE_TEMPLATE/feature_request.yml"):
            self.assertTrue(os.path.exists(os.path.join(ROOT, path)), path)

    def test_security_policy_tells_people_where_to_report(self):
        text = read("SECURITY.md")
        self.assertIn("Report a vulnerability", text)
        self.assertIn("Never include a real key or token", text)
        self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.[\w.]+")   # no personal e-mail address in a public file

    def test_issues_cannot_be_blank_and_security_goes_to_the_private_form(self):
        text = read(".github", "ISSUE_TEMPLATE", "config.yml")
        self.assertIn("blank_issues_enabled: false", text)
        self.assertIn("/security/advisories/new", text)
        self.assertIn("Never paste an API key", read(".github", "ISSUE_TEMPLATE", "bug_report.yml"))

    def test_the_files_that_guard_everything_have_an_owner(self):
        owners = read(".github", "CODEOWNERS")
        for path in ("/.github/", "/whatsclaw/approvals.py", "/whatsclaw/guard.py", "/whatsclaw/sendfiles.py",
                     "/scripts/check_secrets.py", "/SECURITY.md"):
            self.assertRegex(owners, r"(?m)^" + re.escape(path) + r"\s+@\S+", path)

    def test_the_readme_points_to_the_policy_and_the_contributing_guide(self):
        readme = read("README.md")
        for target in ("SECURITY.md", "CONTRIBUTING.md"):
            self.assertIn(target, readme)


if __name__ == "__main__":
    unittest.main()
