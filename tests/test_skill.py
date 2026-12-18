import os
import re
import unittest

from whatsclaw.style import FORMAT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.join(ROOT, "skills", "whatsapp-writing")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.text = read(SKILL_DIR, "SKILL.md")
        head = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(head, "SKILL.md must start with a --- frontmatter block")
        self.meta = dict(line.split(": ", 1) for line in head.group(1).split("\n") if ": " in line)
        self.body = self.text[head.end():]

    def test_frontmatter_names_the_skill_and_says_when_to_use_it(self):
        self.assertEqual(self.meta["name"], "whatsapp-writing")
        self.assertEqual(self.meta["name"], os.path.basename(SKILL_DIR))
        description = self.meta["description"]
        self.assertLessEqual(len(description), 1024)
        self.assertIn("Use this whenever", description)
        self.assertIn("Do not use it for", description)
        self.assertNotIn("<", description)

    def test_it_stays_small_enough_to_load_cheaply(self):
        self.assertLess(len(self.text.splitlines()), 500)

    def test_every_file_it_points_to_exists(self):
        refs = set(re.findall(r"`(references/[\w.\-]+)`", self.body))
        self.assertTrue(refs)
        for ref in refs:
            self.assertTrue(os.path.isfile(os.path.join(SKILL_DIR, ref)), ref)

    def test_it_covers_what_was_asked_for(self):
        for needle in ("real-life story", "Plain English", "Reply 1, 2 or 3", "voice note", "Never use",
                       "first line", "reference"):
            self.assertIn(needle.lower(), self.body.lower(), needle)

    def test_the_skill_and_the_built_in_prompt_agree_on_what_not_to_write(self):
        for banned in ("# headings", "double asterisks", "tables", "HTML"):
            self.assertIn(banned.lower(), FORMAT.lower().replace("**double asterisks**", "double asterisks"), banned)
            self.assertIn(banned.lower(), self.body.lower().replace("`# headings`", "# headings")
                          .replace("`**double asterisks**`", "double asterisks"), banned)

    def test_the_reference_states_the_limits_the_code_uses(self):
        from whatsclaw.whatsapp import MAX_TEXT
        ref = read(SKILL_DIR, "references", "whatsapp-syntax.md")
        self.assertIn("4096", ref)
        self.assertLessEqual(MAX_TEXT, 4096)
        self.assertIn("No buttons", ref.replace("**", ""))


if __name__ == "__main__":
    unittest.main()
