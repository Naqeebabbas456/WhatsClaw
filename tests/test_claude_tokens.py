import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from whatsclaw import claude_tokens as T
from whatsclaw import compat
from whatsclaw.backends.base import AllTokensLimited, BackendError, SessionLost
from whatsclaw.backends.claude_cli import CLAUDE_TESTED, ClaudeCLIBackend, parse_version

TOKEN_A = "sk-ant-oat01-" + "A" * 40
TOKEN_B = "sk-ant-oat01-" + "B" * 40
TOKEN_C = "sk-ant-oat01-" + "C" * 40

# A stand-in for the `claude` program. It reads its behaviour from FAKE_CFG, records what it was given in FAKE_LOG,
# and keeps the sessions it has seen (and which "account" made them) in FAKE_SESS.
FAKE_CLAUDE = r'''
import json, os, sys
args = sys.argv[1:]
if "--version" in args:
    print(os.environ.get("FAKE_VERSION", "2.1.353") + " (Claude Code)")
    sys.exit(0)
cfg = json.load(open(os.environ["FAKE_CFG"]))
token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
who = cfg["tokens"].get(token) if token else cfg.get("login")
open(os.environ["FAKE_LOG"], "a").write(json.dumps({
    "who": who and who["name"], "args": args, "api_key": os.environ.get("ANTHROPIC_API_KEY"),
    "secret": os.environ.get("MY_WHATSAPP_KEY"), "scrub": os.environ.get("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"),
    "has_token": bool(token), "agent_flag": os.environ.get("WHATSCLAW_AGENT")}) + "\n")
stream = "--input-format" in args
sess_path = os.environ["FAKE_SESS"]
sessions = json.load(open(sess_path)) if os.path.exists(sess_path) else {}
text = sys.stdin.readline() if stream else sys.stdin.read()

def fail(message, tool=False):
    if stream:
        if tool:
            print(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}), flush=True)
        print(json.dumps({"type": "result", "is_error": True, "result": message}), flush=True)
        sys.exit(0)
    print(message)
    sys.exit(1)

if who is None:
    fail("Failed to authenticate. API Error: 401 OAuth token revoked")
mode = who["mode"]
if mode == "limit":
    fail("You've hit your session limit · resets 3:45pm")
if mode == "limit_after_tool":
    fail("You've hit your session limit · resets 3:45pm", tool=True)
if mode == "auth":
    fail("Failed to authenticate. API Error: 401 {\"error\": {\"message\": \"OAuth token revoked\"}}")
if mode == "throttle":
    fail("Server is temporarily limiting requests (not your usage limit)")
sid = None
for flag in ("--resume", "--session-id"):
    if flag in args:
        sid = args[args.index(flag) + 1]
        if flag == "--resume":
            if sid not in sessions:
                fail("No conversation found with session ID: " + sid)
            if sessions[sid] != who["name"] and "--allow-account-switch" not in args:
                fail("This session was started with a different account")
sessions[sid] = who["name"]
json.dump(sessions, open(sess_path, "w"))
reply = "reply from " + who["name"]
if stream:
    print(json.dumps({"type": "result", "is_error": False, "result": reply, "session_id": sid}), flush=True)
else:
    print(reply)
'''


class FakeClaudeCase(unittest.TestCase):
    """Runs the real backend against the stand-in program above."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.script = os.path.join(self.dir, "fake_claude.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(FAKE_CLAUDE)
        self.cfg = os.path.join(self.dir, "cfg.json")
        self.log = os.path.join(self.dir, "log.jsonl")
        self.offset = [0]
        self.hidden_before = set(compat.HIDE_ENV)
        patcher = mock.patch.dict(os.environ, {"FAKE_CFG": self.cfg, "FAKE_LOG": self.log,
                                                "FAKE_SESS": os.path.join(self.dir, "sessions.json"),
                                                "CT_A": TOKEN_A, "CT_B": TOKEN_B, "CT_C": TOKEN_C})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: (compat.HIDE_ENV.clear(), compat.HIDE_ENV.update(self.hidden_before)))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.set_modes(a="ok", b="ok", c="ok")

    def set_modes(self, **modes):
        tokens = {TOKEN_A: {"name": "a", "mode": modes.get("a", "ok")},
                  TOKEN_B: {"name": "b", "mode": modes.get("b", "ok")},
                  TOKEN_C: {"name": "c", "mode": modes.get("c", "ok")}}
        with open(self.cfg, "w", encoding="utf-8") as f:
            json.dump({"tokens": tokens, "login": {"name": "login", "mode": modes.get("login", "ok")}}, f)

    def pool(self, specs=("env:CT_A", "env:CT_B")):
        return T.TokenPool(list(specs), os.path.join(self.dir, "claude-tokens.json"), clock=lambda: time.time() + self.offset[0],
                           agent="work")

    def backend(self, pool="default", **kw):
        pool = self.pool() if pool == "default" else pool
        return ClaudeCLIBackend("system", os.path.join(self.dir, "agent"), binary=[sys.executable, self.script],
                                claude_pool=pool, **kw)

    def calls(self):
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]


class SecretTextTests(unittest.TestCase):
    def test_a_key_or_token_is_recognised_and_removed(self):
        self.assertTrue(T.looks_like_secret(f"here {TOKEN_A} thanks"))
        self.assertTrue(T.looks_like_secret("sk-ant-api03-abcdefghijklmnopqrstuvwxyz"))
        self.assertFalse(T.looks_like_secret("my sk-ant is short"))
        self.assertNotIn(TOKEN_A, T.redact(f"error for {TOKEN_A}"))
        self.assertIn("[hidden key]", T.redact(f"error for {TOKEN_A}"))

    def test_specs(self):
        self.assertEqual(T.parse_spec("env:CLAUDE_TOKEN_1"), ("env", "CLAUDE_TOKEN_1"))
        self.assertEqual(T.parse_spec("file:~/x/t.token"), ("file", "~/x/t.token"))
        for bad in ("CLAUDE_TOKEN_1", "env:", "env:1BAD", "env:HAS SPACE", "url:x", 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                T.parse_spec(bad)
        self.assertEqual(T.label_of("file:/home/me/.whatsclaw/keys/work-claude-2.token"), "work-claude-2.token")
        self.assertEqual(T.label_of("env:CT_A"), "CT_A")

    def test_check_specs_limits(self):
        self.assertEqual(T.check_specs(["env:A", "env:B", "env:C"]), ["env:A", "env:B", "env:C"])
        with self.assertRaises(ValueError):
            T.check_specs(["env:A", "env:B", "env:C", "env:D"])
        with self.assertRaises(ValueError):
            T.check_specs(["file:/a/t.token", "file:/b/t.token"])  # both would be called t.token
        with self.assertRaises(ValueError):
            T.check_specs("env:A")

    def test_secret_is_read_without_ever_being_in_an_error(self):
        env = {"HAS": TOKEN_A, "EMPTY": " "}
        self.assertEqual(T.read_secret("env:HAS", env), TOKEN_A)
        for spec in ("env:EMPTY", "env:NOPE", "file:/no/such/file.token"):
            with self.assertRaises(LookupError) as ctx:
                T.read_secret(spec, env)
            self.assertNotIn("sk-ant", str(ctx.exception))


class ClassifyTests(unittest.TestCase):
    def test_usage_limits_with_their_reset_times(self):
        for text in ("You've hit your session limit · resets 3:45pm", "You've hit your weekly limit · resets Mon 12:00am",
                     "You’ve hit your Opus limit · resets 9am", "usage limit reached"):
            kind, until = T.classify(text)
            self.assertEqual(kind, "limit", text)
            self.assertGreater(until, time.time() - 5)

    def test_reset_time_is_the_next_one_in_local_time(self):
        now = time.mktime((2026, 12, 18, 14, 0, 0, 0, 0, -1))
        until = T.parse_reset("resets 3:45pm", now)
        self.assertEqual(time.localtime(until)[3:5], (15, 45))
        self.assertLess(until - now, 2 * 3600)
        later = T.parse_reset("resets 9am", now)  # 9am has passed today: tomorrow
        self.assertEqual(time.localtime(later)[2], 19)
        weekly = T.parse_reset("resets Mon 12:00am", now)  # 18 Dec 2026 is a Friday
        self.assertEqual(time.localtime(weekly)[:3], (2026, 12, 21))
        self.assertIsNone(T.parse_reset("no time here", now))
        self.assertIsNone(T.parse_reset("resets 13:99pm", now))

    def test_limit_without_a_time_rests_thirty_minutes(self):
        now = 1_000_000.0
        self.assertEqual(T.classify("usage limit reached", now), ("limit", now + T.FALLBACK_WAIT))

    def test_a_temporary_slowdown_is_not_a_limit(self):
        for text in ("Server is temporarily limiting requests (not your usage limit)",
                     "Request rejected (429) · temporary capacity issue", "API is overloaded"):
            self.assertEqual(T.classify(text), ("throttle", None), text)

    def test_bad_tokens_and_lost_sessions(self):
        for text in ("Failed to authenticate. API Error: 401 OAuth token revoked", "401 OAuth access token has expired",
                     "Invalid API key · Please run /login", "Not logged in"):
            self.assertEqual(T.classify(text)[0], "auth", text)
        for text in ("No conversation found with session ID: abc", "This session was started with another account"):
            self.assertEqual(T.classify(text)[0], "session", text)
        self.assertEqual(T.classify("Here is your answer about limits in general"), (None, None))
        self.assertEqual(T.classify(""), (None, None))

    def test_when_is_readable(self):
        now = time.mktime((2026, 12, 18, 14, 0, 0, 0, 0, -1))
        self.assertEqual(T.when(time.mktime((2026, 12, 18, 15, 45, 0, 0, 0, -1)), now), "3:45pm")
        self.assertEqual(T.when(time.mktime((2026, 12, 21, 0, 0, 0, 0, 0, -1)), now), "Mon 12:00am")


class PoolTests(FakeClaudeCase):
    def test_tokens_come_in_order_and_a_limited_one_rests_until_its_reset(self):
        pool = self.pool()
        self.assertEqual([label for label, _ in pool.usable()], ["CT_A", "CT_B"])
        pool.mark_limited("CT_A", time.time() + 600)
        self.assertEqual([label for label, _ in pool.usable()], ["CT_B"])
        self.assertEqual(pool.earliest_reset(), pool.snapshot()[0]["until"])
        self.offset[0] = 700  # its reset has passed: it is first in line again
        self.assertEqual([label for label, _ in pool.usable()], ["CT_A", "CT_B"])

    def test_a_rejected_token_is_not_used_again_until_it_is_replaced(self):
        env = {"CT_A": TOKEN_A, "CT_B": TOKEN_B}
        pool = T.TokenPool(["env:CT_A", "env:CT_B"], os.path.join(self.dir, "p.json"), env=env)
        pool.mark_dead("CT_A", "rejected")
        self.assertEqual([label for label, _ in pool.usable()], ["CT_B"])
        env["CT_A"] = TOKEN_C  # a new token under the same name
        self.assertEqual([label for label, _ in pool.usable()], ["CT_A", "CT_B"])

    def test_a_missing_token_is_skipped_and_said_so(self):
        pool = T.TokenPool(["env:CT_A", "env:CT_NOPE"], os.path.join(self.dir, "p.json"), env={"CT_A": TOKEN_A})
        self.assertEqual([label for label, _ in pool.usable()], ["CT_A"])
        self.assertEqual(pool.snapshot()[1]["state"], "missing")

    def test_the_state_file_and_the_description_never_hold_a_token(self):
        pool = self.pool(("env:CT_A", "env:CT_B", "env:CT_C"))
        pool.mark_limited("CT_A", time.time() + 600)
        pool.mark_dead("CT_B", f"rejected {TOKEN_B}")
        pool.mark_ok("CT_C")
        with open(pool.state_path, encoding="utf-8") as f:
            saved = f.read()
        shown = "\n".join(pool.describe())
        for secret in (TOKEN_A, TOKEN_B, TOKEN_C):
            self.assertNotIn(secret, saved)
            self.assertNotIn(secret, shown)
        self.assertIn("CT_C", shown)
        self.assertIn("(in use)", shown)

    def test_the_list_can_change_while_running(self):
        specs = ["env:CT_A"]
        pool = T.TokenPool(lambda: specs, os.path.join(self.dir, "p.json"), env={"CT_A": TOKEN_A, "CT_B": TOKEN_B})
        self.assertEqual(len(pool.usable()), 1)
        specs.append("env:CT_B")
        self.assertEqual(len(pool.usable()), 2)


class FailoverTests(FakeClaudeCase):
    def test_the_first_token_is_used_and_nothing_else_leaks_into_the_environment(self):
        compat.hide_env("MY_WHATSAPP_KEY")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-api-must-not-reach-claude", "MY_WHATSAPP_KEY": "wa-secret"}):
            text, sid = self.backend().ask("hi")
        self.assertEqual(text, "reply from a")
        call = self.calls()[0]
        self.assertEqual(call["who"], "a")
        self.assertIsNone(call["api_key"])      # an API key would outrank the token
        self.assertIsNone(call["secret"])       # WhatsClaw's own key is hidden from the program
        self.assertEqual(call["scrub"], "1")
        self.assertEqual(call["agent_flag"], "1")
        self.assertNotIn(TOKEN_A, " ".join(call["args"]))  # never on the command line

    def test_a_limit_moves_the_same_message_to_the_next_token(self):
        self.set_modes(a="limit")
        backend = self.backend()
        text, sid = backend.ask("hi")
        self.assertEqual(text, "reply from b")
        self.assertEqual([c["who"] for c in self.calls()], ["a", "b"])
        self.assertIn("'CT_A' reached its limit", backend.take_notice())
        self.assertEqual(backend.take_notice(), "")  # said once
        self.assertEqual(backend.pool.snapshot()[0]["state"], "limited")

    def test_the_next_turn_starts_straight_on_the_working_token(self):
        self.set_modes(a="limit")
        backend = self.backend()
        backend.ask("one")
        backend.ask("two")
        self.assertEqual([c["who"] for c in self.calls()], ["a", "b", "b"])

    def test_the_earlier_token_is_used_again_after_its_reset(self):
        self.set_modes(a="limit")
        backend = self.backend()
        backend.ask("one")
        self.set_modes(a="ok")
        self.offset[0] = 8 * 24 * 3600
        text, _ = backend.ask("two")
        self.assertEqual(text, "reply from a")
        self.assertIn("Now using Claude token 'CT_A'", backend.take_notice())

    def test_a_revoked_token_is_set_aside(self):
        self.set_modes(a="auth")
        backend = self.backend()
        self.assertEqual(backend.ask("hi")[0], "reply from b")
        self.assertEqual(backend.pool.snapshot()[0]["state"], "dead")
        self.assertIn("was rejected", backend.take_notice())
        backend.ask("again")
        self.assertEqual([c["who"] for c in self.calls()], ["a", "b", "b"])  # a is not tried again

    def test_a_temporary_slowdown_never_switches_tokens(self):
        self.set_modes(a="throttle")
        backend = self.backend()
        with self.assertRaises(BackendError) as ctx:
            backend.ask("hi")
        self.assertTrue(ctx.exception.friendly)
        self.assertIn("busy", str(ctx.exception))
        self.assertEqual([c["who"] for c in self.calls()], ["a"])
        self.assertEqual(backend.pool.snapshot()[0]["state"], "usable")

    def test_when_every_token_is_at_its_limit_it_says_when_and_how_to_add_one(self):
        self.set_modes(a="limit", b="limit")
        backend = self.backend()
        with self.assertRaises(AllTokensLimited) as ctx:
            backend.ask("hi")
        message = str(ctx.exception)
        self.assertIn("at its usage limit", message)
        self.assertIn("whatsclaw claude-token add work", message)
        self.assertIsNotNone(ctx.exception.until)
        for secret in (TOKEN_A, TOKEN_B):
            self.assertNotIn(secret, message)
        before = len(self.calls())
        with self.assertRaises(AllTokensLimited):  # nothing usable: claude isn't even started
            backend.ask("again")
        self.assertEqual(len(self.calls()), before)

    def test_when_no_token_can_be_read_it_says_what_is_wrong(self):
        backend = self.backend(pool=T.TokenPool(["env:CT_NOPE"], os.path.join(self.dir, "p.json"), agent="work"))
        with self.assertRaises(AllTokensLimited) as ctx:
            backend.ask("hi")
        self.assertIn("CT_NOPE (not found)", str(ctx.exception))
        self.assertIn("claude setup-token", str(ctx.exception))

    def test_a_bad_token_gives_a_message_even_though_stderr_is_empty(self):
        self.set_modes(a="auth")
        backend = self.backend(pool=self.pool(("env:CT_A",)))
        with self.assertRaises(AllTokensLimited):
            backend.ask("hi")
        backend = self.backend(pool=None)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN_A}):
            with self.assertRaises(BackendError) as ctx:
                backend.ask("hi")
        self.assertTrue(ctx.exception.friendly)
        self.assertIn("Claude rejected the login", str(ctx.exception))
        self.assertNotIn(TOKEN_A, str(ctx.exception))

    def test_a_key_in_claudes_own_error_text_is_never_repeated(self):
        error = backend_error = self.backend(pool=None)._failure(f"boom {TOKEN_A} boom", "x")
        self.assertNotIn(TOKEN_A, str(error))
        self.assertNotIn(TOKEN_A, str(backend_error))


class SessionTests(FakeClaudeCase):
    def test_a_session_started_on_one_token_continues_on_another(self):
        self.set_modes(a="ok")
        backend = self.backend()
        _, sid = backend.ask("start")                        # made under token a
        self.set_modes(a="limit")
        text, same = backend.ask("go on", session_id=sid)    # a is at its limit: b continues it
        self.assertEqual(text, "reply from b")
        resumed = [c for c in self.calls() if c["who"] == "b"][0]
        self.assertIn("--resume", resumed["args"])
        self.assertIn("--allow-account-switch", resumed["args"])

    def test_without_the_flag_another_account_would_be_refused(self):
        backend = self.backend(pool=None)  # login mode: no tokens, so no flag
        _, sid = backend.ask("start")
        self.assertNotIn("--allow-account-switch", self.calls()[0]["args"])
        self.set_modes(login="ok")
        text, _ = backend.ask("more", session_id=sid)
        self.assertEqual(text, "reply from login")
        self.assertNotIn("--allow-account-switch", self.calls()[1]["args"])

    def test_an_old_claude_without_the_flag_is_not_given_it(self):
        with mock.patch.dict(os.environ, {"FAKE_VERSION": "2.1.300"}):
            backend = self.backend()
            _, sid = backend.ask("start")
            backend.ask("more", session_id=sid)
        self.assertNotIn("--allow-account-switch", self.calls()[1]["args"])

    def test_a_lost_session_is_reported_as_lost(self):
        with self.assertRaises(SessionLost):
            self.backend().ask("hi", session_id="no-such-session")

    def test_the_login_is_used_when_there_are_no_tokens(self):
        backend = self.backend(pool=None)
        self.assertEqual(backend.ask("hi")[0], "reply from login")
        self.assertFalse(self.calls()[0]["has_token"])


class StreamTests(FakeClaudeCase):
    def stream(self, backend, **kw):
        started = []
        return backend.ask_stream("task", progress=lambda tool, tool_input: started.append(tool),
                                  decide=lambda tool, tool_input: (True, ""), **kw), started

    def test_a_limit_before_anything_ran_retries_on_the_next_token(self):
        self.set_modes(a="limit")
        backend = self.backend()
        (text, sid), _ = self.stream(backend)
        self.assertEqual(text, "reply from b")
        self.assertEqual([c["who"] for c in self.calls()], ["a", "b"])
        self.assertIn("stream-json", " ".join(self.calls()[1]["args"]))

    def test_a_limit_after_an_action_is_not_repeated_on_another_token(self):
        self.set_modes(a="limit_after_tool")
        backend = self.backend()
        with self.assertRaises(BackendError) as ctx:
            self.stream(backend)
        self.assertTrue(ctx.exception.friendly)
        self.assertIn("Some actions had already run", str(ctx.exception))
        self.assertIn("continue", str(ctx.exception))
        self.assertEqual([c["who"] for c in self.calls()], ["a"])      # b was not tried
        self.assertEqual(backend.pool.snapshot()[0]["state"], "limited")  # but a now rests
        (text, _), _ = self.stream(backend)                              # "continue" goes to b
        self.assertEqual(text, "reply from b")

    def test_stream_sessions_continue_across_tokens_too(self):
        backend = self.backend()
        (_, sid), _ = self.stream(backend)
        self.set_modes(a="limit")
        (text, _), _ = self.stream(backend, session_id=sid)
        self.assertEqual(text, "reply from b")
        self.assertIn("--allow-account-switch", self.calls()[-1]["args"])


class VersionPinTests(FakeClaudeCase):
    def test_the_tested_version_is_written_down_and_read_back(self):
        self.assertEqual(CLAUDE_TESTED, "2.1.353")
        self.assertEqual(parse_version("2.1.353 (Claude Code)"), (2, 1, 353))
        self.assertIsNone(parse_version("not a version"))

    def test_doctor_is_quiet_on_the_tested_version_and_warns_on_another(self):
        messages = [m for level, m in self.backend().diagnose()]
        self.assertFalse([m for m in messages if "built and tested" in m])
        with mock.patch.dict(os.environ, {"FAKE_VERSION": "2.2.0"}):
            messages = [m for level, m in self.backend().diagnose()]
        warning = [m for m in messages if "built and tested with Claude Code 2.1.353" in m]
        self.assertTrue(warning)
        self.assertIn("2.2.0", warning[0])

    def test_an_old_claude_fails_the_check_when_tokens_are_used(self):
        with mock.patch.dict(os.environ, {"FAKE_VERSION": "2.1.300"}):
            results = self.backend().diagnose()
        self.assertTrue([m for level, m in results if level == "fail" and "too old" in m])

    def test_diagnose_lists_each_token_by_label_only(self):
        self.pool().mark_limited("CT_A", time.time() + 600)
        text = "\n".join(m for _, m in self.backend().diagnose())
        self.assertIn("CT_A", text)
        self.assertIn("at its limit", text)
        self.assertNotIn(TOKEN_A, text)

    def test_online_check_reports_each_token(self):
        self.set_modes(a="ok", b="limit")
        results = self.backend().online_check()
        self.assertEqual([level for level, _ in results], ["ok", "warn"])
        self.assertIn("CT_A", results[0][1])
        self.assertIn("usage limit", results[1][1])


class HidingTests(unittest.TestCase):
    def tearDown(self):
        compat.HIDE_ENV.clear()

    def test_registered_names_are_hidden_from_agent_programs(self):
        compat.hide_env("my_secret_var", None)
        with mock.patch.dict(os.environ, {"MY_SECRET_VAR": "x", "KEEP": "y"}):
            env = compat.agent_env()
        self.assertNotIn("MY_SECRET_VAR", env)
        self.assertEqual(env["KEEP"], "y")
        self.assertEqual(env["WHATSCLAW_AGENT"], "1")

    def test_extra_and_drop(self):
        with mock.patch.dict(os.environ, {"DROP_ME": "x"}):
            env = compat.agent_env(extra={"NEW": "1"}, drop=("drop_me",))
        self.assertNotIn("DROP_ME", env)
        self.assertEqual(env["NEW"], "1")


if __name__ == "__main__":
    unittest.main()
