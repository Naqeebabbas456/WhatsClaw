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


class ConfigTests(unittest.TestCase):
    def agent(self, extra="", defaults=""):
        text = f"[defaults]\n{defaults}\n[[agent]]\nname = \"work\"\ntoken_env = \"K\"\n{extra}\n"
        return C.parse_config(__import__("tomli").loads(text)).agents[0]

    def test_tokens_are_read_from_the_agent(self):
        self.assertEqual(self.agent('claude_tokens = ["env:A", "file:~/t.token"]').claude_tokens, ["env:A", "file:~/t.token"])
        self.assertEqual(self.agent().claude_tokens, [])

    def test_they_are_never_inherited_from_defaults(self):
        self.assertEqual(self.agent(defaults='claude_tokens = ["env:A"]').claude_tokens, [])

    def test_bad_lists_are_refused_with_a_clear_message(self):
        for extra, words in (('claude_tokens = ["nonsense"]', "env:NAME"), ('claude_tokens = "env:A"', "must be a list"),
                             ('claude_tokens = ["env:A", "env:B", "env:C", "env:D"]', "at most 3")):
            with self.assertRaises(C.ConfigError) as ctx:
                self.agent(extra)
            self.assertIn("agent work", str(ctx.exception))
            self.assertIn(words, str(ctx.exception))

    def test_only_claude_cli_may_have_them(self):
        with self.assertRaises(C.ConfigError) as ctx:
            self.agent('backend = "codex-cli"\nclaude_tokens = ["env:A"]')
        self.assertIn("claude-cli", str(ctx.exception))

    def test_not_passed_on_to_the_backend_as_an_option(self):
        self.assertNotIn("claude_tokens", self.agent('claude_tokens = ["env:A"]').options)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(compat.HIDE_ENV.clear)

    def test_no_pool_without_tokens_or_for_other_backends(self):
        agent = C.parse_config({"agent": [{"name": "w", "token_env": "K"}]}).agents[0]
        self.assertIsNone(make_token_pool(agent, self.home))

    def test_a_pool_reads_the_list_from_config_when_it_changes(self):
        with open(C.config_path(self.home), "w", encoding="utf-8") as f:
            f.write(CONFIG)
        agent = C.load_config(self.home, {}).agents[0]
        agent.claude_tokens = ["env:CT_A"]
        env = {"CT_A": TOKEN_A, "CT_B": TOKEN_B}
        pool = make_token_pool(agent, self.home, env)
        self.assertEqual([lbl for lbl, _ in pool.usable()], ["CT_A"])
        C.set_agent_key(self.home, "work", "claude_tokens", ["env:CT_A", "env:CT_B"])
        os.utime(C.config_path(self.home), (time.time() + 5, time.time() + 5))
        self.assertEqual([lbl for lbl, _ in pool.usable()], ["CT_A", "CT_B"])  # no restart needed

    def test_the_agents_own_secrets_are_hidden_from_its_programs(self):
        agent = C.parse_config({"agent": [{"name": "w", "token_env": "MY_WA_KEY",
                                           "claude_tokens": ["env:CT_A", "file:/x/y.token"]}]}).agents[0]
        hide_secrets(agent, {})
        for name in ("MY_WA_KEY", "CT_A"):
            self.assertIn(name, compat.HIDE_ENV)
        self.assertNotIn("Y.TOKEN", compat.HIDE_ENV)


if __name__ == "__main__":
    unittest.main()
