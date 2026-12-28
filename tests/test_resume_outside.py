import json
import os
import sys
import shutil
import tempfile
import types
import unittest
from unittest import mock

from tests.test_guard import FakeTTY, Home
from whatsclaw import claude_sessions as cs
from whatsclaw import config as C
from whatsclaw import guard, manage
from whatsclaw.approvals import Policy, claude_deny_rules, describe
from whatsclaw.backends import claude_cli
from whatsclaw.backends.base import Backend, SessionLost
from whatsclaw.backends.claude_cli import ClaudeCLIBackend
from whatsclaw.replay import History
from whatsclaw.router import Router
from whatsclaw.runtime import build_bot
from whatsclaw.sessions import SessionStore

OLD = "aaaaaaaa-1111-4111-8111-000000000001"
OTHER = "aaaaaaaa-2222-4222-8222-000000000002"
BIG = "cccccccc-3333-4333-8333-000000000003"


class Outside(Backend):
    """Like the Claude backend: it can carry on a session made elsewhere, by forking it."""
    name = "claude-cli"
    keeps_history = True
    resume_by_id = True

    def __init__(self):
        self.calls = []
        self.lose_fork = False

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, fork_from=None, **kw):
        self.calls.append({"text": text, "session": session_id, "fork_from": fork_from})
        if fork_from and self.lose_fork:
            raise SessionLost("gone")
        return "reply: " + text, session_id or "fresh-id"


class NoOutside(Outside):
    resume_by_id = False


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    backend_class = Outside

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.store = SessionStore(os.path.join(self.dir, "s.json"), clock=self.clock)
        self.backend = self.backend_class()
        self.root = os.path.join(self.dir, "projects")
        self.allowed = [True]
        self.audit = []
        self.router = Router(self.store, self.backend, os.path.join(self.dir, "ws"), clock=self.clock,
                             claude_root=self.root, agent_name="dev", resume_allowed=lambda: self.allowed[0],
                             resume_audit=lambda *a: self.audit.append(a))
        self.make(OLD, "-Users-me-shop", "fix the cart total", "Done: the total adds tax.", title="Cart total fix")
        self.make(OTHER, "-Users-me-blog", "write the intro", "Here is an intro.")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, sid, folder, question, answer, title=None, age=3600, pad=0):
        d = os.path.join(self.root, folder)
        os.makedirs(d, exist_ok=True)
        cwd = "/Users/me/" + folder.split("-")[-1]
        lines = [json.dumps({"type": "user", "message": {"content": question}, "cwd": cwd}),
                 json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}})]
        if title:
            lines.append(json.dumps({"type": "ai-title", "aiTitle": title}))
        if pad:
            lines.insert(0, json.dumps({"type": "api-request-blob", "x": "y" * pad}))
        path = os.path.join(d, sid + ".jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.utime(path, (self.clock.now - age, self.clock.now - age))

    def say(self, text):
        return self.router.handle(text).text


class ListTests(Base):
    def test_all_lists_the_newest_with_short_id_title_folder_and_age(self):
        text = self.say("!resume all")
        self.assertIn("aaaaaaaa: Cart total fix in shop, 1 hour ago", text)
        self.assertIn("aaaaaaaa: write the intro in blog", text)
        self.assertIn("!resume ID", text)
        self.assertEqual(self.audit[-1][1], "listed Claude sessions on this computer")

    def test_all_is_refused_until_the_owner_allows_it_and_names_the_command(self):
        self.allowed[0] = False
        text = self.say("!resume all")
        self.assertIn("whatsclaw allow-resume dev", text)
        self.assertNotIn("Cart total fix", text)
        self.assertEqual(self.audit, [])

    def test_an_empty_computer_is_said_plainly(self):
        shutil.rmtree(self.root)
        self.assertIn("no Claude sessions", self.say("!resume all"))

    def test_a_session_named_all_is_a_name_first(self):
        self.store.put("all", "claude-cli", "x-id")
        self.assertIn("Switched to @all", self.say("!resume all"))


class AttachTests(Base):
    def test_attach_makes_a_copy_in_chat_mode_with_a_recap(self):
        text = self.say("!resume aaaaaaaa-1111")
        self.assertIn("as @resumed-aaaaaa (a copy: the original is not changed)", text)
        self.assertIn("chat mode (no tools)", text)
        self.assertIn("Title: Cart total fix", text)
        self.assertIn("Last question: fix the cart total", text)
        self.assertIn("Last answer: Done: the total adds tax.", text)
        self.assertIn("'shop'", text)
        entry = self.store.get("resumed-aaaaaa")
        self.assertEqual(entry["fork_of"], OLD)
        self.assertNotEqual(entry["id"], OLD)
        self.assertEqual(self.store.mode("resumed-aaaaaa"), "chat")
        self.assertEqual(self.store.last, "resumed-aaaaaa")
        self.assertEqual(self.backend.calls, [])  # attaching asks the AI nothing
        self.assertIn("attached Claude session aaaaaaaa-1111"[:26], self.audit[-1][1])
        self.assertEqual(self.audit[-1][0], "resumed-aaaaaa")

    def test_the_first_message_forks_and_later_ones_carry_on_the_copy(self):
        self.say("!resume aaaaaaaa-1111")
        entry = self.store.get("resumed-aaaaaa")
        self.say("and now add a footer")
        self.assertEqual(self.backend.calls[0]["session"], entry["id"])
        self.assertEqual(self.backend.calls[0]["fork_from"], OLD)
        self.assertEqual(self.store.get("resumed-aaaaaa"), {"backend": "claude-cli", "id": entry["id"]})
        self.say("one more thing")
        self.assertEqual(self.backend.calls[1]["session"], entry["id"])
        self.assertIsNone(self.backend.calls[1]["fork_from"])

    def test_a_failed_first_turn_keeps_the_fork_for_the_next_try(self):
        self.say("!resume aaaaaaaa-1111")
        with mock.patch.object(self.backend, "ask", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.say("hello")
        self.assertEqual(self.store.get("resumed-aaaaaa")["fork_of"], OLD)

    def test_same_continues_the_original_without_a_fork(self):
        text = self.say("!resume aaaaaaaa-1111 same as shop")
        self.assertIn("the same session: new messages are added to it", text)
        self.assertEqual(self.store.get("shop"), {"backend": "claude-cli", "id": OLD})
        self.say("hello")
        self.assertEqual(self.backend.calls[0]["session"], OLD)
        self.assertIsNone(self.backend.calls[0]["fork_from"])

    def test_as_name_picks_the_name(self):
        self.say(f"!resume {OLD} as @Shop-Fix")
        self.assertIsNotNone(self.store.get("shop-fix"))

    def test_bad_or_taken_names_are_refused_and_nothing_is_attached(self):
        self.store.put("work", "claude-cli", "w-id")
        for name in ("work", "all", "7", "bad name!", "x" * 31):
            before = self.store.names()
            self.say(f"!resume {OLD} as {name}")
            self.assertEqual(self.store.names(), before, name)

    def test_attaching_twice_makes_a_second_automatic_name(self):
        self.say("!resume aaaaaaaa-1111")
        self.say("!resume aaaaaaaa-1111")
        self.assertEqual(sorted(self.store.names()), ["resumed-aaaaaa", "resumed-aaaaaa-2"])

    def test_unknown_short_and_ambiguous_ids(self):
        self.assertIn("can't find a Claude session", self.say("!resume ffffffff"))
        self.assertIn("at least 8 characters", self.say("!resume aaaa"))
        self.assertNotIn("at least 8", self.say("!resume zebra"))
        text = self.say("!resume aaaaaaaa")
        self.assertIn("matches several", text)
        self.assertIn("aaaaaaaa-111:", text)
        self.assertIn("aaaaaaaa-222:", text)
        self.assertEqual(self.store.names(), [])

    def test_a_session_id_of_our_own_switches_without_needing_the_switch(self):
        self.store.put("work", "claude-cli", "bbbbbbbb-9999-4999-8999-000000000009")
        self.allowed[0] = False
        self.assertIn("Switched to @work", self.say("!resume bbbbbbbb-9999"))
        self.assertIn("Send !resume work", self.say("!resume bbbbbbbb-9999 as other"))

    def test_the_switch_must_be_on_to_attach(self):
        self.allowed[0] = False
        self.assertIn("whatsclaw allow-resume dev", self.say("!resume aaaaaaaa-1111"))
        self.assertEqual(self.store.names(), [])

    def test_a_session_named_like_hex_digits_is_a_name_first(self):
        self.store.put("deadbeef", "claude-cli", "x")
        self.assertIn("Switched to @deadbeef", self.say("!resume deadbeef"))

    def test_odd_extra_words_get_the_usage_line(self):
        self.assertIn("Usage", self.say("!resume aaaaaaaa-1111 please"))
        self.assertIn("Usage", self.say("!resume aaaaaaaa-1111 as"))
        self.assertEqual(self.store.names(), [])

    def test_a_long_session_gets_a_warning_and_a_key_in_it_is_masked(self):
        self.make(BIG, "-Users-me-big", "the key is sk-ant-oat01-" + "qwertyui" * 4, "no", pad=cs.LONG_BYTES)
        text = self.say("!resume cccccccc")
        self.assertIn("long conversation", text)
        self.assertNotIn("qwertyui", text)

    def test_plain_words_work_for_a_whole_id(self):
        self.say(f"resume {OLD}")
        self.assertIsNotNone(self.store.get("resumed-aaaaaa"))

    def test_a_lost_original_starts_fresh_with_a_note_and_clears_the_fork(self):
        self.say("!resume aaaaaaaa-1111")
        self.backend.lose_fork = True
        text = self.say("hello")
        self.assertIn("started a new one", text)
        self.assertNotIn("fork_of", self.store.get("resumed-aaaaaa"))


class OtherBackendTests(Base):
    backend_class = NoOutside

    def test_a_backend_that_cannot_carry_on_an_id_says_so_and_names_still_work(self):
        self.assertIn("can't carry on a session from its id", self.say("!resume aaaaaaaa-1111"))
        self.assertIn("can't carry on a session from its id", self.say("!resume all"))
        self.store.put("work", "claude-cli", "w")
        History(os.path.join(self.router.workspace("work"), "history.json")).append("q", "a")
        self.assertIn("Last question: q", self.say("!resume work"))
        self.assertEqual(self.store.names(), ["work"])


class BackendFlagTests(unittest.TestCase):
    def run_ask(self, **kw):
        seen = []

        def fake(cmd, text, cwd, timeout, env=None):
            seen.append(list(cmd))
            return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as d, mock.patch.object(claude_cli, "run", fake):
            backend = ClaudeCLIBackend("s", d, binary=["claude"], tools="none")
            backend.ask("hi", "NEW-ID", **kw)
        return seen[0]

    def test_a_fork_resumes_the_old_session_and_names_the_new_one(self):
        cmd = self.run_ask(fork_from="OLD-ID")
        i = cmd.index("--resume")
        self.assertEqual(cmd[i + 1], "OLD-ID")
        self.assertIn("--fork-session", cmd)
        self.assertEqual(cmd[cmd.index("--session-id") + 1], "NEW-ID")

    def test_an_ordinary_resume_has_no_fork_flags(self):
        cmd = self.run_ask()
        self.assertEqual(cmd[cmd.index("--resume") + 1], "NEW-ID")
        self.assertNotIn("--fork-session", cmd)
        self.assertNotIn("--session-id", cmd)

    def test_the_streaming_path_forks_the_same_way(self):
        seen = []

        def fake_stream(self, cmd, *a, **k):
            seen.append(list(cmd))
            return "ok", "NEW-ID"

        with tempfile.TemporaryDirectory() as d, mock.patch.object(ClaudeCLIBackend, "_stream_once", fake_stream):
            ClaudeCLIBackend("s", d, binary=["claude"], tools="read").ask_stream(
                "hi", "NEW-ID", workdir=d, decide=None, progress=None, handle=None, mode="default", fork_from="OLD-ID")
        cmd = seen[0]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "OLD-ID")
        self.assertIn("--fork-session", cmd)
        self.assertEqual(cmd[cmd.index("--session-id") + 1], "NEW-ID")

    def test_only_the_claude_backend_can_carry_on_an_id(self):
        self.assertTrue(ClaudeCLIBackend.resume_by_id)
        self.assertFalse(Backend.resume_by_id)


class UnlockCommandTests(Home, unittest.TestCase):
    def run_allow(self, ancestors=(), env=None, tty=True, typed="4321"):
        out = []
        with mock.patch.object(guard, "process_ancestors", return_value=list(ancestors)):
            code = manage.cmd_allow_resume(types.SimpleNamespace(name="dev"), self.home, out=out.append,
                                           ask=lambda p: typed, env=env or {}, stdin=FakeTTY(tty),
                                           stdout=FakeTTY(tty), make_code=lambda: "4321")
        return code, "\n".join(out)

    def allowed(self):
        cfg = C.load_config(self.home, {})
        a = cfg.agent("dev")
        return build_bot(a, cfg.defaults, self.home, env={a.token_env: "k"}).router.resume_allowed()

    def test_locked_by_default_and_a_person_can_unlock_then_lock_it(self):
        self.assertFalse(self.allowed())
        code, out = self.run_allow(ancestors=["-zsh", "Terminal.app"])
        self.assertEqual(code, 0)
        self.assertIn("ALLOWED", out)
        self.assertTrue(self.allowed())
        self.assertIn("allow_resume = true", self.text())
        manage.cmd_disallow_resume(types.SimpleNamespace(name="dev"), self.home, out=lambda s: None, env={})
        self.assertFalse(self.allowed())

    def test_an_agent_or_a_missing_terminal_or_a_wrong_code_cannot(self):
        bridge = "/usr/bin/python3 /Users/x/WhatsClaw/.venv/bin/whatsclaw run"
        self.assertEqual(self.run_allow(ancestors=["/bin/zsh -c x", bridge])[0], 2)
        self.assertEqual(self.run_allow(env={guard.AGENT_ENV: "1"})[0], 2)
        self.assertEqual(self.run_allow(tty=False)[0], 2)
        self.assertEqual(self.run_allow(typed="0000")[0], 1)
        self.assertFalse(self.allowed())

    def test_editing_the_files_by_hand_unlocks_nothing(self):
        self.settings("dev").set("allow_resume", True)
        self.assertFalse(self.allowed())
        with open(self.config, "a", encoding="utf-8") as f:
            f.write("\n")
        C.set_agent_key(self.home, "dev", "allow_resume", True)
        self.assertFalse(self.allowed())

    def test_another_unlock_cannot_stand_in_for_it(self):
        self.settings("dev").set("allow_resume", True)
        self.settings("dev").set("resume_auth", guard.sign(self.home, "dev", create=True, purpose="allow-send"))
        self.assertFalse(self.allowed())

    def test_doctor_style_status_line(self):
        lines = []
        agent = C.load_config(self.home, {}).agent("dev")
        manage._resume_status(agent, self.home, lambda level, text: lines.append((level, text)))
        self.assertEqual(lines[0][0], "ok")
        self.run_allow(ancestors=["-zsh", "Terminal.app"])
        lines.clear()
        manage._resume_status(agent, self.home, lambda level, text: lines.append((level, text)))
        self.assertEqual(lines[0][0], "warn")


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(protected=[os.path.expanduser("~/.whatsclaw")])

    def verdict(self, tool, **inp):
        return self.policy.check("s", tool, inp, describe(tool, inp))

    def test_commands_that_unlock_it_or_dig_through_old_sessions_are_denied(self):
        for cmd in ("whatsclaw allow-resume dev", ".venv/bin/whatsclaw disallow-resume", "python3 -m whatsclaw allow-resume",
                    "cat ~/.claude/projects/-Users-me-app/abc.jsonl", "ls /Users/me/.claude/projects",
                    "grep -r password /Users/me/.claude/projects/", "echo '' # allow_resume", "cat settings.json | grep resume_auth"):
            self.assertEqual(self.verdict("Bash", command=cmd), "deny", cmd)

    def test_the_start_command_cannot_be_run_by_an_agent(self):
        for cmd in ("whatsclaw start work", ".venv/bin/whatsclaw start work --mode plan", "python3 -m whatsclaw start work"):
            self.assertEqual(self.verdict("Bash", command=cmd), "deny", cmd)

    def test_file_tools_are_denied_for_claudes_session_folder(self):
        for tool in ("Read", "Edit", "Write"):
            self.assertEqual(self.verdict(tool, file_path=os.path.expanduser("~/.claude/projects/-x/y.jsonl")), "deny", tool)

    @unittest.skipIf(sys.platform == "win32", "the test uses a Unix absolute path (/srv/cfg)")
    def test_a_custom_config_folder_is_covered_too(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "/srv/cfg"}):
            policy = Policy()
            self.assertEqual(policy.check("s", "Read", {}, describe("Read", {"file_path": "/srv/cfg/projects/-x/y.jsonl"})), "deny")
            rules = claude_deny_rules(os.path.expanduser("~/.whatsclaw"))
        self.assertIn("Read(//srv/cfg/projects/**)", rules)

    def test_claudes_own_deny_rules_cover_it(self):
        rules = claude_deny_rules(os.path.expanduser("~/.whatsclaw"))
        for want in ("Bash(*allow-resume*)", "Bash(*allow_resume*)", "Bash(*resume_auth*)", "Bash(*.claude/projects*)",
                     "Read(~/.claude/projects/**)", "Edit(~/.claude/projects/**)", "Write(~/.claude/projects/**)"):
            self.assertIn(want, rules)

    def test_ordinary_project_work_is_still_allowed_to_ask(self):
        for cmd in ("ls ~/projects/app", "git status", "cat README.md"):
            self.assertEqual(self.verdict("Bash", command=cmd), "ask", cmd)


if __name__ == "__main__":
    unittest.main()
