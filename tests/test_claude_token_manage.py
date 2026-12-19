import os
import shutil
import stat
import tempfile
import time
import types
import unittest

from whatsclaw import claude_tokens as T
from whatsclaw import config as C
from whatsclaw import manage
from whatsclaw.backends.base import AllTokensLimited, Backend, BackendError, SessionLost
from whatsclaw.router import Router
from whatsclaw.runtime import hide_secrets, make_token_pool
from whatsclaw import compat
from whatsclaw.sessions import SessionStore

TOKEN_A = "sk-ant-oat01-" + "A" * 40
TOKEN_B = "sk-ant-oat01-" + "B" * 40

CONFIG = """# my notes
[defaults]
stt = false

[[agent]]
name = "work"   # the busy one
backend = "claude-cli"
token_env = "WORK_KEY"
"""


class FakeTTY:
    def isatty(self):
        return True


class ManageTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        with open(C.config_path(self.home), "w", encoding="utf-8") as f:
            f.write(CONFIG)
        self.out = []

    def run_cmd(self, action, target=None, agent=None, env=None, yes=False, answers=("yes",), secret=TOKEN_A):
        args = types.SimpleNamespace(action=action, target=target, agent=agent, env=env, yes=yes)
        replies = iter(answers)
        return manage.cmd_claude_token(args, self.home, out=self.out.append, ask=lambda q: next(replies),
                                       secret_fn=lambda q: secret, env={}, stdin=FakeTTY(), stdout=FakeTTY())

    def text(self):
        return "\n".join(self.out)

    def test_adding_a_token_saves_it_privately_and_lists_it_in_the_config(self):
        self.assertEqual(self.run_cmd("add", "work"), 0)
        path = os.path.join(self.home, "keys", "work-claude-1.token")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), TOKEN_A)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        agent = C.load_config(self.home, {}).agents[0]
        self.assertEqual(agent.claude_tokens, [f"file:{path}"])
        self.assertNotIn(TOKEN_A, self.text())
        with open(C.config_path(self.home), encoding="utf-8") as f:
            config = f.read()
        self.assertNotIn(TOKEN_A, config)
        self.assertIn("# my notes", config)       # comments survive
        self.assertIn("YOUR OWN token", self.text())   # the terms warning was shown

    def test_the_second_token_gets_the_next_file_and_four_is_refused(self):
        for _ in range(3):
            self.assertEqual(self.run_cmd("add", "work"), 0)
        self.assertTrue(all(os.path.exists(os.path.join(self.home, "keys", f"work-claude-{n}.token")) for n in (1, 2, 3)))
        self.out.clear()
        self.assertEqual(self.run_cmd("add", "work"), 1)
        self.assertIn("most", self.text())

    def test_an_environment_variable_can_be_used_instead_of_pasting(self):
        self.assertEqual(self.run_cmd("add", "work", env="CLAUDE_TOKEN_2"), 0)
        self.assertEqual(C.load_config(self.home, {}).agents[0].claude_tokens, ["env:CLAUDE_TOKEN_2"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys")))

    def test_nothing_changes_without_a_yes_or_with_something_that_is_not_a_token(self):
        self.assertEqual(self.run_cmd("add", "work", answers=("no",)), 1)
        self.assertEqual(self.run_cmd("add", "work", secret="hunter2"), 1)
        self.assertIn("doesn't look like a Claude token", self.text())
        self.assertEqual(C.load_config(self.home, {}).agents[0].claude_tokens, [])
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys", "work-claude-1.token")))

    def test_only_a_person_at_a_terminal_can_add_or_remove(self):
        args = types.SimpleNamespace(action="add", target="work", agent=None, env=None, yes=True)
        for env in ({"WHATSCLAW_AGENT": "1"},):
            code = manage.cmd_claude_token(args, self.home, out=self.out.append, ask=lambda q: "yes",
                                           secret_fn=lambda q: TOKEN_A, env=env, stdin=FakeTTY(), stdout=FakeTTY())
            self.assertEqual(code, 2)
        self.assertEqual(C.load_config(self.home, {}).agents[0].claude_tokens, [])

    def test_list_shows_labels_and_states_but_never_a_token(self):
        self.run_cmd("add", "work")
        self.out.clear()
        self.assertEqual(self.run_cmd("list"), 0)
        self.assertIn("work-claude-1.token", self.text())
        self.assertIn("ready", self.text())
        self.assertNotIn(TOKEN_A, self.text())

    def test_remove_deletes_our_own_file_after_asking(self):
        self.run_cmd("add", "work")
        path = os.path.join(self.home, "keys", "work-claude-1.token")
        self.assertEqual(self.run_cmd("remove", "work-claude-1.token", answers=("n",)), 1)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.run_cmd("remove", "work-claude-1.token", answers=("y",)), 0)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(C.load_config(self.home, {}).agents[0].claude_tokens, [])

    def test_remove_never_deletes_a_file_it_did_not_make(self):
        other = os.path.join(tempfile.mkdtemp(), "mine.token")
        with open(other, "w", encoding="utf-8") as f:
            f.write(TOKEN_A)
        self.addCleanup(shutil.rmtree, os.path.dirname(other), True)
        C.set_agent_key(self.home, "work", "claude_tokens", [f"file:{other}"])
        self.assertEqual(self.run_cmd("remove", "mine.token", yes=True), 0)
        self.assertTrue(os.path.exists(other))

    def test_remove_names_the_tokens_when_the_label_is_wrong(self):
        self.run_cmd("add", "work")
        self.out.clear()
        self.assertEqual(self.run_cmd("remove", "nope", yes=True), 1)
        self.assertIn("work-claude-1.token", self.text())

    def test_only_claude_agents_can_have_tokens(self):
        with open(C.config_path(self.home), "w", encoding="utf-8") as f:
            f.write(CONFIG.replace("claude-cli", "codex-cli"))
        self.assertEqual(self.run_cmd("add", "work"), 1)
        self.assertIn("claude-cli", self.text())


if __name__ == "__main__":
    unittest.main()
