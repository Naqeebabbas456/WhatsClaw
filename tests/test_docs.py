import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = [os.path.join(ROOT, "README.md")] + sorted(glob.glob(os.path.join(ROOT, "docs", "*.md")))
LINK = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)\)")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def anchors(text):
    """The #anchors GitHub makes for the headings of a page (outside code blocks)."""
    out, fenced = set(), False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"#{1,6} (.+)", line)
        if m:
            out.add(re.sub(r"[^\w\- ]", "", m.group(1).lower().replace("`", "")).strip().replace(" ", "-"))
    return out


def links(text):
    """Links outside code blocks and inline code."""
    kept, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            kept.append(re.sub(r"`[^`]*`", "", line))
    return LINK.findall("\n".join(kept))


class DocsTests(unittest.TestCase):
    def test_there_are_pages(self):
        names = {os.path.basename(p) for p in PAGES}
        for needed in ("README.md", "installation.md", "troubleshooting.md", "commands.md", "modes.md", "files.md"):
            self.assertIn(needed, names)

    def test_every_relative_link_and_anchor_points_somewhere_real(self):
        for page in PAGES:
            for target in links(read(page)):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                path, _, anchor = target.partition("#")
                dest = os.path.normpath(os.path.join(os.path.dirname(page), path)) if path else page
                where = f"{os.path.relpath(page, ROOT)} -> {target}"
                self.assertTrue(os.path.exists(dest), where)
                if anchor and dest.endswith(".md"):
                    self.assertIn(anchor, anchors(read(dest)), where)

    def test_the_readme_is_a_front_page_not_the_manual(self):
        readme = read(os.path.join(ROOT, "README.md"))
        self.assertLess(len(readme.splitlines()), 200)
        for needed in ("## Quick start", "whatsclaw add", "whatsclaw run", "whatsclaw doctor", "## Documentation",
                       "docs/troubleshooting.md", "## License"):
            self.assertIn(needed, readme)

    def test_every_docs_page_links_back_to_the_readme(self):
        for page in PAGES[1:]:
            self.assertIn("../README.md", read(page), page)

    def test_the_commands_the_docs_tell_people_to_run_exist(self):
        import argparse
        from whatsclaw.cli import build_parser
        known = {"help"}
        for action in build_parser()._actions:
            if isinstance(action, argparse._SubParsersAction):
                known |= set(action.choices)
        for page in PAGES:
            for block in re.findall(r"(?m)^\s*(?:\$ )?whatsclaw ([a-z][a-z-]*)", read(page)):
                self.assertIn(block, known, f"{os.path.relpath(page, ROOT)}: whatsclaw {block}")


    def test_the_docs_name_the_claude_code_version_it_was_tested_with(self):
        from whatsclaw.backends.claude_cli import CLAUDE_TESTED
        self.assertIn(CLAUDE_TESTED, read(os.path.join(ROOT, "docs", "installation.md")))
        self.assertIn(CLAUDE_TESTED, read(os.path.join(ROOT, "README.md")))
        self.assertIn(CLAUDE_TESTED, read(os.path.join(ROOT, "CLAUDE.md")))

if __name__ == "__main__":
    unittest.main()
