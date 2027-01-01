import contextlib
import io
import glob
import os
import shutil
import tempfile
import unittest
from unittest import mock

from tests.test_stream_bot import FakeBackend
from whatsclaw import cli
from whatsclaw.backends import available
from whatsclaw.commands import BACKENDS, CHAT, whatsapp_help
from whatsclaw.router import HELP, Router
from whatsclaw.sessions import SessionStore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_cli(argv, home):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch.dict(os.environ, {"WHATSCLAW_HOME": home}), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        os.environ.pop("WHATSAPP_AGENT_TOKEN", None)
        try:
            cli.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class HelpTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_help_lists_every_terminal_command(self):
        code, out, _ = run_cli(["--help"], self.home)
        self.assertEqual(code, 0)
        for command in ("run", "add", "list", "remove", "doctor", "help"):
            self.assertRegex(out, rf"(?m)^\s+{command}\s")
        self.assertIn("whatsclaw add", out)
        self.assertIn("--version", out)

    def test_help_lists_every_agent_type(self):
        _, out, _ = run_cli(["--help"], self.home)
        for name in available():
            self.assertIn(name, out)

    def test_help_lists_every_whatsapp_command(self):
        _, out, _ = run_cli(["--help"], self.home)
        for _, syntax, _ in CHAT:
            self.assertIn(syntax, out)
        for answer in ("yes / y / ok", "no / n", "always", "!stop", "+stream", "+chat", "+plan", "+auto", "+danger",
                       "allow-dangerous", "!mode"):
            self.assertIn(answer, out)

    def test_help_works_with_no_config_and_shows_where_settings_live(self):
        code, out, _ = run_cli(["--help"], self.home)
        self.assertEqual(code, 0)
        self.assertIn(os.path.join(self.home, "config.toml"), out)

    def test_topics(self):
        _, chat, _ = run_cli(["help", "chat"], self.home)
        self.assertIn("!sessions", chat)
        self.assertNotIn("Getting started", chat)
        _, agents, _ = run_cli(["help", "agents"], self.home)
        for name in BACKENDS:
            self.assertIn(name, agents)
        _, full, _ = run_cli(["help"], self.home)
        self.assertIn("Getting started", full)
        code, _, err = run_cli(["help", "nope"], self.home)
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)

    def test_add_help_explains_the_agent_types(self):
        code, out, _ = run_cli(["add", "--help"], self.home)
        self.assertEqual(code, 0)
        for name in BACKENDS:
            self.assertIn(name, out)
        self.assertIn("--backend", out)
        self.assertIn("whatsclaw add --name coder --backend codex-cli", out)

    def test_every_subcommand_has_its_own_help(self):
        for command in ("run", "add", "list", "remove", "doctor", "help"):
            code, out, _ = run_cli([command, "--help"], self.home)
            self.assertEqual(code, 0, command)
            self.assertIn("usage: whatsclaw " + command, out)

    def test_version(self):
        code, out, _ = run_cli(["--version"], self.home)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^whatsclaw \d+\.\d+\.\d+")


class NoArgumentsTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_fresh_download_shows_what_to_do_instead_of_an_error(self):
        with mock.patch.object(cli, "cmd_run") as run:
            code, out, err = run_cli([], self.home)
        self.assertEqual(code, 0)
        self.assertIn("whatsclaw add", out)
        self.assertIn("Getting started", out)
        run.assert_not_called()

    def test_with_a_config_it_runs(self):
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write("[[agent]]\nname = 'a'\ntoken_env = 'X'\n")
        with mock.patch.object(cli, "cmd_run", return_value=0) as run:
            run_cli([], self.home)
        run.assert_called_once()


class ChatHelpTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.backend = FakeBackend()
        self.router = Router(SessionStore(os.path.join(self.dir, "s.json")), self.backend, os.path.join(self.dir, "ws"),
                             stream_enabled=True, stream_locked=False)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_whatsapp_help_is_the_same_list(self):
        text = self.router.handle("!help").text
        self.assertEqual(text, HELP)
        self.assertEqual(text, whatsapp_help())
        for _, syntax, _ in CHAT:
            self.assertIn(syntax, text)
        self.assertLess(len(text), 4096)  # one WhatsApp message

    def test_every_documented_bang_command_is_really_handled(self):
        samples = {"!sessions": "!sessions", "!forget name": "!forget x", "!agents": "!agents", "!help": "!help",
                   "!mode": "!mode", "!mode name auto": "!mode x auto", "!stream disable": "!stream disable",
                   "!model": "!model", "!model name MODEL": "!model x opus", "!models": "!models",
                   "!send /path/to/file": "!send /nope/none", "!token": "!token", "!resume": "!resume",
                   "!resume 2 / !resume name": "!resume nope", "!resume all / !resume ID": "!resume all",
                   "!delete name": "!delete nope"}
        listed = {syntax for _, syntax, _ in CHAT if syntax.startswith("!")}
        handled_by_the_bot = {"!pending", "!stop"}  # answered before the router (see test_stream_bot)
        self.assertEqual(listed - handled_by_the_bot, set(samples))
        for syntax, text in samples.items():
            self.router.handle(text)
        self.assertEqual(self.backend.calls, [])  # none of them was sent to the AI as a question


class DocsMatchTests(unittest.TestCase):
    def test_readme_mentions_every_chat_command(self):
        readme = ""  # the README and every page in docs/ count as the documentation
        for path in [os.path.join(ROOT, "README.md")] + sorted(glob.glob(os.path.join(ROOT, "docs", "*.md"))):
            with open(path, encoding="utf-8") as f:
                readme += f.read() + "\n"
        for _, syntax, _ in CHAT:
            token = syntax.split(" / ")[0].split()[0] if syntax.startswith(("!", "+", "@")) else None
            if token:
                self.assertIn(token, readme, syntax)
        for command in ("whatsclaw add", "whatsclaw run", "whatsclaw doctor", "whatsclaw list", "whatsclaw remove",
                        "whatsclaw --help", "whatsclaw allow-send", "whatsclaw disallow-send", "whatsclaw deps",
                        "whatsclaw allow-resume", "whatsclaw disallow-resume", "whatsclaw sessions delete",
                        "whatsclaw start", "whatsclaw setup", "whatsclaw resume", "whatsclaw purge",
                        "whatsclaw list --agents"):
            self.assertIn(command, readme)


if __name__ == "__main__":
    unittest.main()
