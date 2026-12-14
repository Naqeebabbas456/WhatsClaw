import json
import os
import sys
import tempfile
import unittest
from unittest import mock
import types

from whatsclaw import backends
from whatsclaw.backends.base import BackendError
from whatsclaw.backends.command import CommandBackend, dig, json_reply
from whatsclaw.config import parse_config
from whatsclaw.media import Attachment
from whatsclaw.router import Router
from whatsclaw.runtime import build_bot
from whatsclaw.sessions import SessionStore

FAKE = r'''
import json, os, sys
argv, stdin = sys.argv[1:], ""
if "--stdin" in argv:
    stdin = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd()}) + "\n")
if "--fail" in argv:
    sys.stderr.write("tool exploded"); sys.exit(3)
if "--json" in argv:
    print("noise line"); print(json.dumps({"items": [{"text": "from json"}], "result": "top"})); sys.exit(0)
if "--sid" in argv:
    print("SESSION: abc123"); print("hello with id"); sys.exit(0)
if "--empty" in argv:
    sys.exit(0)
print("echo:" + (stdin if "--stdin" in argv else argv[-1]))
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.fake = os.path.join(self.dir.name, "fake.py")
        with open(self.fake, "w") as f:
            f.write(FAKE)
        self.log = os.path.join(self.dir.name, "log.jsonl")
        os.environ["FAKE_LOG"] = self.log
        self.work = os.path.join(self.dir.name, "work")
        os.makedirs(self.work)

    def tearDown(self):
        self.dir.cleanup()

    def make(self, run, **kw):
        return CommandBackend("PERSONA", self.dir.name, run=[sys.executable, self.fake, *run], **kw)

    def calls(self):
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]


class RunTests(Base):
    def test_prompt_in_argument_system_prepended_and_runs_in_workdir(self):
        b = self.make(["{prompt}"])
        reply, sid = b.ask("hello", workdir=self.work)
        self.assertEqual(reply, "echo:PERSONA\n\nhello")
        self.assertIsNone(sid)  # no resume template: not resumable
        self.assertEqual(os.path.realpath(self.calls()[0]["cwd"]), os.path.realpath(self.work))

    def test_stdin_when_template_has_no_prompt_placeholder(self):
        b = self.make(["--stdin"])
        reply, _ = b.ask("x" * 200000, workdir=self.work)  # far beyond any argv limit
        self.assertTrue(reply.startswith("echo:PERSONA"))
        self.assertEqual(len(self.calls()[0]["stdin"]), len("PERSONA\n\n") + 200000)

    def test_unicode_and_quotes_survive_untouched(self):
        text = 'اردو "quoted" \'single\' $HOME `tick` ; rm -rf / \U0001F600'
        b = self.make(["{prompt}"])
        reply, _ = b.ask(text, workdir=self.work)
        self.assertEqual(self.calls()[0]["argv"][-1], f"PERSONA\n\n{text}")  # no shell: nothing is interpreted

    def test_leading_dash_is_not_read_as_a_flag(self):
        b = self.make(["{prompt}"], resume=[sys.executable, self.fake, "{prompt}"])
        b.ask("--dangerous", "sid-1", workdir=self.work)  # resume: no persona prefix, text starts with '-'
        self.assertEqual(self.calls()[0]["argv"][-1], " --dangerous")

    def test_message_text_is_not_expanded_into_placeholders(self):
        b = self.make(["--sid-{session_id}", "{prompt}"], resume=[sys.executable, self.fake, "{prompt}"])
        b.ask("mention {session_id} and {workdir} and {model}", "s", workdir=self.work)
        self.assertEqual(self.calls()[0]["argv"][-1], "mention {session_id} and {workdir} and {model}")

    def test_failure_reports_stderr(self):
        with self.assertRaises(BackendError) as cm:
            self.make(["--fail"]).ask("x", workdir=self.work)
        self.assertIn("tool exploded", str(cm.exception))

    def test_empty_reply_is_an_error_not_a_blank_message(self):
        with self.assertRaises(BackendError):
            self.make(["--empty"]).ask("x", workdir=self.work)

    def test_too_long_for_argv_is_a_clear_error(self):
        b = self.make(["{prompt}"], max_arg_bytes=1000)
        with self.assertRaises(BackendError) as cm:
            b.ask("x" * 5000, workdir=self.work)
        self.assertIn("stdin", str(cm.exception))


class SessionTests(Base):
    def test_resume_template_and_generated_session_id(self):
        b = self.make(["--id", "{session_id}", "{prompt}"],
                      resume=[sys.executable, self.fake, "--resume", "{session_id}", "{prompt}"])
        self.assertTrue(b.resumable)
        _, sid = b.ask("one", workdir=self.work)
        self.assertRegex(sid, r"^[0-9a-f-]{36}$")
        b.ask("two", sid, workdir=self.work)
        first, second = self.calls()
        self.assertEqual(first["argv"][:2], ["--id", sid])
        self.assertEqual(second["argv"][:2], ["--resume", sid])
        self.assertEqual(second["argv"][-1], "two")  # persona only on the first message

    def test_session_id_regex_learns_the_tool_chosen_id_and_strips_it(self):
        b = self.make(["--sid"], resume=[sys.executable, self.fake, "--resume", "{session_id}", "{prompt}"],
                      session_id_regex=r"SESSION: (\w+)")
        reply, sid = b.ask("hi", workdir=self.work)
        self.assertEqual((reply, sid), ("hello with id", "abc123"))

    def test_regex_without_a_match_is_an_error(self):
        b = self.make(["{prompt}"], resume=[sys.executable, self.fake, "{prompt}"], session_id_regex=r"NOPE (\w+)")
        with self.assertRaises(BackendError):
            b.ask("hi", workdir=self.work)

    def test_non_resumable_backend_gets_history_replayed_by_the_router(self):
        b = self.make(["{prompt}"])
        router = Router(SessionStore(os.path.join(self.dir.name, "s.json")), b, os.path.join(self.dir.name, "ws"))
        router.handle("@a my word is pineapple")
        reply = router.handle("@a what is my word?").text
        self.assertIn("my word is pineapple", reply)  # the fake echoes the whole prompt it received
        self.assertIn("Assistant: ", reply)


class OutputTests(Base):
    def test_json_output_with_dotted_path(self):
        self.assertEqual(self.make(["--json"], output="json", reply_field="items.0.text").ask("x", workdir=self.work)[0],
                         "from json")
        self.assertEqual(self.make(["--json"], output="json", reply_field="result").ask("x", workdir=self.work)[0], "top")

    def test_json_missing_field_is_an_error(self):
        with self.assertRaises(BackendError):
            self.make(["--json"], output="json", reply_field="nope.here").ask("x", workdir=self.work)

    def test_dig_and_json_reply_helpers(self):
        self.assertEqual(dig({"a": [{"b": "c"}]}, "a.0.b"), "c")
        self.assertIsNone(dig({"a": []}, "a.3"))
        self.assertEqual(json_reply('{"x":"one"}\n{"x":"two"}', "x"), "two")
        self.assertEqual(json_reply('{"x":"one"}', "x"), "one")
        self.assertIsNone(json_reply("not json", "x"))


class ImageAndModelTests(Base):
    def img(self, name):
        p = os.path.join(self.work, name)
        open(p, "wb").write(b"x")
        return Attachment(p, name, "image/png", "image")

    def test_image_paths_expand_with_flag(self):
        b = self.make(["{image_paths}", "{prompt}"], image_flag="-i")
        self.assertTrue(b.supports_images())
        b.ask("look", attachments=[self.img("a.png"), self.img("b.png")], workdir=self.work)
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[:4], ["-i", os.path.abspath(os.path.join(self.work, "a.png")), "-i",
                                    os.path.abspath(os.path.join(self.work, "b.png"))])

    def test_no_images_removes_the_placeholder(self):
        self.make(["{image_paths}", "{prompt}"], image_flag="-i").ask("look", workdir=self.work)
        self.assertEqual(len(self.calls()[0]["argv"]), 1)

    def test_backend_without_image_paths_cannot_see_images(self):
        self.assertFalse(self.make(["{prompt}"]).supports_images())

    def test_model_flag_only_when_configured(self):
        self.make(["--model", "{model}", "{prompt}"]).ask("a", workdir=self.work)
        self.make(["--model", "{model}", "{prompt}"], model="big").ask("b", workdir=self.work)
        self.make(["--model={model}", "{prompt}"]).ask("c", workdir=self.work)
        no_model, with_model, inline = [c["argv"] for c in self.calls()]
        self.assertEqual(len(no_model), 1)
        self.assertEqual(with_model[:2], ["--model", "big"])
        self.assertEqual(len(inline), 1)

    def test_system_prompt_file_placeholder_writes_the_file_instead_of_prepending(self):
        b = self.make(["--sys", "{system_prompt_file}", "{prompt}"])
        b.ask("hello", workdir=self.work)
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[-1], "hello")
        with open(argv[1], encoding="utf-8") as f:
            self.assertEqual(f.read(), "PERSONA")


class ValidationTests(unittest.TestCase):
    def bad(self, **kw):
        kw.setdefault("run", ["tool", "{prompt}"])
        with self.assertRaises(ValueError) as cm:
            CommandBackend("s", tempfile.gettempdir(), **kw)
        return str(cm.exception)

    def test_run_is_required(self):
        self.assertIn("run", self.bad(run=None))
        self.assertIn("run", self.bad(run="tool {prompt}"))
        self.assertIn("run", self.bad(run=[]))

    def test_typo_in_placeholder_is_caught(self):
        self.assertIn("{promt}", self.bad(run=["tool", "{promt}"]))

    def test_image_paths_must_stand_alone(self):
        self.assertIn("image_paths", self.bad(run=["tool", "--img={image_paths}"]))

    def test_json_needs_reply_field(self):
        self.assertIn("reply_field", self.bad(output="json"))
        self.assertIn("output", self.bad(output="xml"))

    def test_regex_checks(self):
        self.assertIn("capture group", self.bad(session_id_regex="abc"))
        self.assertIn("bad session_id_regex", self.bad(session_id_regex="("))

    def test_resume_template_is_validated_too(self):
        self.assertIn("resume", self.bad(resume=["tool", "{nope}"]))


class OpenCodeRecipeTests(Base):
    """The README's OpenCode recipe: prompt on stdin, --continue to resume, --model only when configured."""

    def calls_for(self, model):
        seen = []

        def fake_run(cmd, text, cwd, timeout):
            seen.append((cmd, text))
            return types.SimpleNamespace(returncode=0, stdout="answer", stderr="")

        b = CommandBackend("PERSONA", self.dir.name, model=model,
                           run=["opencode", "run", "--model", "{model}"],
                           resume=["opencode", "run", "--continue", "--model", "{model}"])
        with mock.patch("whatsclaw.backends.command.run", fake_run):
            _, sid = b.ask("hello", workdir=self.work)
            b.ask("again", sid, workdir=self.work)
        return seen

    def test_with_a_model(self):
        (first, first_in), (second, second_in) = self.calls_for("anthropic/claude-x")
        self.assertEqual(first[1:], ["run", "--model", "anthropic/claude-x"])
        self.assertEqual(second[1:], ["run", "--continue", "--model", "anthropic/claude-x"])
        self.assertEqual(first_in, "PERSONA\n\nhello")  # prompt goes on stdin, persona on the first message only
        self.assertEqual(second_in, "again")

    def test_without_a_model_the_flag_is_left_out(self):
        (first, _), (second, _) = self.calls_for(None)
        self.assertEqual(first[1:], ["run"])
        self.assertEqual(second[1:], ["run", "--continue"])


class ConfigEndToEndTests(Base):
    def test_command_agent_from_config_runs_through_the_router(self):
        cfg = parse_config({"agent": [{
            "name": "aider", "backend": "command", "token_env": "T",
            "system_prompt": "You are Aider.",
            "run": [sys.executable, self.fake, "--id", "{session_id}", "{prompt}"],
            "resume": [sys.executable, self.fake, "--resume", "{session_id}", "{prompt}"]}]})
        a = cfg.agents[0]
        self.assertEqual(a.backend, "command")
        self.assertEqual(set(a.options), {"run", "resume"})
        bot = build_bot(a, cfg.defaults, self.dir.name, env={"T": "k"})
        r1 = bot.router.handle("@work hello")
        r2 = bot.router.handle("again")
        self.assertIn("You are Aider.", r1.text)
        self.assertTrue(r2.text.startswith("[@work] echo:"))
        first, second = self.calls()
        self.assertEqual(first["argv"][0], "--id")
        self.assertEqual(second["argv"][:2], ["--resume", first["argv"][1]])

    def test_bad_command_settings_fail_with_a_clear_message(self):
        with self.assertRaises(ValueError) as cm:
            backends.make_backend("command", "s", self.dir.name, options={"run": ["x", "{oops}"]})
        self.assertIn("oops", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
