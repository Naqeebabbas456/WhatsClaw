import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from whatsclaw import backends
from whatsclaw.backends.base import Backend, BackendError
from whatsclaw.backends.claude_cli import ClaudeCLIBackend
from whatsclaw.media import Attachment
from whatsclaw.replay import MAX_CHARS, History
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore


class Plain(Backend):
    """Declares nothing special: should get the defaults."""
    name = "plain"

    def __init__(self, system, cwd, model=None, tools="read", **options):
        self.args = (system, cwd, model, tools, options)


class RegistryTests(unittest.TestCase):
    def test_builtins_are_listed(self):
        self.assertEqual(backends.available()[:3], ["claude-cli", "anthropic-api", "codex-cli"])

    def test_unknown_backend_names_the_choices(self):
        with self.assertRaises(ValueError) as cm:
            backends.make_backend("nope", "sys", "/tmp")
        self.assertIn("claude-cli", str(cm.exception))

    def test_builtin_gets_model_tools_and_options(self):
        with tempfile.TemporaryDirectory() as d:
            b = backends.make_backend("claude-cli", "sys", d, model="opus", tools="none", options={"timeout": 5})
            self.assertEqual((b.model, b.tools, b.timeout), ("opus", "none", 5))

    def test_misspelled_option_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError) as cm:
                backends.make_backend("claude-cli", "sys", d, options={"timeoutt": 5})
            self.assertIn("claude-cli", str(cm.exception))

    def test_plugin_backends_are_discovered_via_entry_points(self):
        ep = types.SimpleNamespace(name="plain", load=lambda: Plain)
        with mock.patch.object(backends, "_plugins", return_value={"plain": ep}):
            self.assertIn("plain", backends.available())
            b = backends.make_backend("plain", "S", "/w", model="m", tools="none", options={"x": 1})
            self.assertEqual(b.args, ("S", "/w", "m", "none", {"x": 1}))

    def test_builtin_names_cannot_be_shadowed_by_plugins(self):
        ep = types.SimpleNamespace(name="claude-cli", load=lambda: Plain)
        with mock.patch.object(backends, "_plugins", return_value={"claude-cli": ep}):
            self.assertEqual(backends.available().count("claude-cli"), 1)
            self.assertIsInstance(backends.make_backend("claude-cli", "s", tempfile.gettempdir()), ClaudeCLIBackend)

    def test_real_entry_point_lookup_does_not_crash(self):
        self.assertIsInstance(backends.available(), list)


class CapabilityTests(unittest.TestCase):
    def test_defaults(self):
        b = Backend()
        self.assertTrue(b.resumable)
        self.assertTrue(b.can_restrict_tools)
        self.assertFalse(b.supports_images())

    def test_codex_cannot_restrict_tools_claude_can(self):
        from whatsclaw.backends.codex_cli import CodexCLIBackend
        self.assertFalse(CodexCLIBackend("s", "/tmp").can_restrict_tools)
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(ClaudeCLIBackend("s", d).can_restrict_tools)

    def test_claude_images_need_the_read_tool(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(ClaudeCLIBackend("s", d, tools="read").supports_images())
            self.assertFalse(ClaudeCLIBackend("s", d, tools="none").supports_images())

    def test_claude_command_line_follows_tools_and_model(self):
        seen = []

        def fake_run(cmd, text, cwd, timeout):
            seen.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as d, mock.patch("whatsclaw.backends.claude_cli.run", fake_run):
            ClaudeCLIBackend("s", d, binary=[sys.executable], tools="none", model="sonnet").ask("hi")
            ClaudeCLIBackend("s", d, binary=[sys.executable], tools="read").ask("hi")
        none_cmd, read_cmd = seen
        self.assertEqual(none_cmd[none_cmd.index("--tools") + 1], "")
        self.assertEqual(none_cmd[none_cmd.index("--model") + 1], "sonnet")
        self.assertEqual(read_cmd[read_cmd.index("--tools") + 1], "Read")
        self.assertNotIn("--model", read_cmd)


class NoResumeBackend(Backend):
    name = "noresume"
    resumable = False

    def __init__(self):
        self.prompts, self.sids = [], []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None):
        self.prompts.append(text)
        self.sids.append(session_id)
        return f"answer{len(self.prompts)}", None


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = SessionStore(os.path.join(self.dir.name, "s.json"))
        self.backend = NoResumeBackend()
        self.router = Router(self.store, self.backend, os.path.join(self.dir.name, "ws"))

    def tearDown(self):
        self.dir.cleanup()

    def test_history_is_replayed_into_the_next_prompt(self):
        self.router.handle("@work my word is pineapple")
        self.router.handle("@work what is my word?")
        self.assertEqual(self.backend.prompts[0], "my word is pineapple")
        second = self.backend.prompts[1]
        self.assertIn("User: my word is pineapple", second)
        self.assertIn("Assistant: answer1", second)
        self.assertTrue(second.endswith("User: what is my word?"))
        self.assertEqual(self.backend.sids, [None, None])  # backend never sees an id

    def test_sessions_keep_separate_histories(self):
        self.router.handle("@a secret-a")
        self.router.handle("@b hello")
        self.assertNotIn("secret-a", self.backend.prompts[1])

    def test_a_stable_session_id_is_saved(self):
        self.router.handle("@work one")
        first = self.store.get("work")["id"]
        self.router.handle("@work two")
        self.assertEqual(self.store.get("work")["id"], first)

    def test_history_survives_restart(self):
        self.router.handle("@work remember BLUE-7")
        again = Router(SessionStore(self.store.path), NoResumeBackend(), os.path.join(self.dir.name, "ws"))
        again.handle("@work code?")
        self.assertIn("BLUE-7", again.backend.prompts[0])

    def test_forget_wipes_the_replay_history(self):
        self.router.handle("@work remember BLUE-7")
        self.router.handle("!forget work")
        self.router.handle("@work fresh start")
        self.assertEqual(self.backend.prompts[-1], "fresh start")

    def test_failed_call_does_not_pollute_history(self):
        class Boom(NoResumeBackend):
            def ask(self, *a, **k):
                raise BackendError("down")
        r = Router(self.store, Boom(), os.path.join(self.dir.name, "ws"))
        with self.assertRaises(BackendError):
            r.handle("@work lost message")
        self.router.handle("@work hello")
        self.assertEqual(self.backend.prompts[-1], "hello")


class HistoryTests(unittest.TestCase):
    def test_trims_oldest_first_and_caps_entries(self):
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.json"))
            for i in range(30):
                h.append(f"q{i}", f"a{i}")
            turns = h.load()
            self.assertEqual(len(turns), 20)
            self.assertEqual(turns[0]["user"], "q10")
            big = History(os.path.join(d, "big.json"))
            for i in range(5):
                big.append("x" * 4000, "y" * 4000)
            rendered = big.render("new")
            self.assertLess(len(rendered), MAX_CHARS + 500)
            self.assertTrue(rendered.endswith("User: new"))

    def test_corrupt_file_is_treated_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "h.json")
            open(p, "w").write("{not json")
            self.assertEqual(History(p).render("hi"), "hi")

    def test_unicode_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.json"))
            h.append("اردو \U0001F600", "شکریہ")
            self.assertIn("شکریہ", h.render("x"))


class ImageNoteTests(unittest.TestCase):
    def test_backend_that_cannot_see_images_tells_the_model(self):
        with tempfile.TemporaryDirectory() as d:
            backend = NoResumeBackend()
            router = Router(SessionStore(os.path.join(d, "s.json")), backend, os.path.join(d, "ws"))
            img = os.path.join(d, "pic.png")
            open(img, "wb").write(b"x")
            router.handle("@a what is this?", [Attachment(img, "pic.png", "image/png", "image")])
            self.assertIn("cannot view: pic.png", backend.prompts[0])


class FakeAnthropic:
    """Stands in for the anthropic package."""
    calls = []

    class Anthropic:
        def __init__(self):
            self.messages = types.SimpleNamespace(create=self.create)

        def create(self, **kw):
            FakeAnthropic.calls.append(json.loads(json.dumps(kw["messages"], default=str)))
            if FakeAnthropic.fail:
                raise RuntimeError("api down")
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=f"r{len(FakeAnthropic.calls)}")])

    fail = False


class AnthropicHistoryTests(unittest.TestCase):
    def setUp(self):
        FakeAnthropic.calls, FakeAnthropic.fail = [], False
        self.patch = mock.patch.dict(sys.modules, {"anthropic": FakeAnthropic})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_conversation_survives_a_restart(self):
        from whatsclaw.backends.anthropic_api import AnthropicAPIBackend
        with tempfile.TemporaryDirectory() as d:
            _, sid = AnthropicAPIBackend("s", cwd=d).ask("my word is pineapple", workdir=d)
            AnthropicAPIBackend("s", cwd=d).ask("what is it?", sid, workdir=d)  # a brand new instance
            second_call = FakeAnthropic.calls[1]
            self.assertEqual([m["role"] for m in second_call], ["user", "assistant", "user"])
            self.assertIn("pineapple", second_call[0]["content"])

    def test_failed_call_leaves_history_untouched(self):
        from whatsclaw.backends.anthropic_api import AnthropicAPIBackend
        with tempfile.TemporaryDirectory() as d:
            b = AnthropicAPIBackend("s", cwd=d)
            _, sid = b.ask("one", workdir=d)
            FakeAnthropic.fail = True
            with self.assertRaises(BackendError):
                b.ask("two", sid, workdir=d)
            FakeAnthropic.fail = False
            b.ask("three", sid, workdir=d)
            roles = [m["role"] for m in FakeAnthropic.calls[-1]]
            self.assertEqual(roles, ["user", "assistant", "user"])

    def test_images_sent_once_then_a_placeholder(self):
        from whatsclaw.backends.anthropic_api import AnthropicAPIBackend
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "p.png")
            open(img, "wb").write(b"\x89PNG")
            b = AnthropicAPIBackend("s", cwd=d)
            _, sid = b.ask("look", attachments=[Attachment(img, "p.png", "image/png", "image")], workdir=d)
            b.ask("again", sid, workdir=d)
            self.assertEqual(FakeAnthropic.calls[0][0]["content"][0]["type"], "image")
            self.assertIn("[image: p.png]", FakeAnthropic.calls[1][0]["content"])


class ToolsWarningTests(unittest.TestCase):
    def test_codex_with_tools_none_warns(self):
        from whatsclaw.config import parse_config
        from whatsclaw.runtime import build_bot
        cfg = parse_config({"agent": [{"name": "c", "backend": "codex-cli", "tools": "none", "token_env": "T"}]})
        warnings = []
        with tempfile.TemporaryDirectory() as home:
            build_bot(cfg.agents[0], cfg.defaults, home, env={"T": "k"}, warn=warnings.append)
        self.assertTrue(any("cannot be enforced" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
