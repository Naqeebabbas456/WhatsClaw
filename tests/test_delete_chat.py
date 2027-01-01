import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from tests.test_bot import FakeClient, msg, upd
from tests.test_guard import FakeTTY, Home
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw import config as C
from whatsclaw import guard, manage
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy, describe
from whatsclaw.backends.base import Backend
from whatsclaw.bot import Bot
from whatsclaw.locks import AgentLock, session_lock_path
from whatsclaw.media import Attachment
from whatsclaw.replay import History
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State

SID = "11111111-2222-3333-4444-555555555555"


class Echo(Backend):
    name = "claude-cli"
    keeps_history = True

    def __init__(self):
        self.calls = []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, **kw):
        self.calls.append(text)
        return "answer to: " + text, session_id or "new-id"


class Clock:
    now = 10_000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.clock = Clock()
        self.clock.now = 10_000.0
        self.store = SessionStore(os.path.join(self.dir, "s.json"), clock=self.clock)
        self.backend = Echo()
        self.config = os.path.join(self.dir, "claude")
        self.root = os.path.join(self.config, "projects")
        self.deleted = []
        self.outcomes = {}
        self.audit = []
        self.router = Router(self.store, self.backend, os.path.join(self.dir, "ws"), clock=self.clock,
                             claude_root=self.root,
                             media_deleter=lambda i: (self.deleted.append(i), self.outcomes.get(i, "deleted"))[1],
                             delete_audit=lambda *a: self.audit.append(a))

    def say(self, text):
        return self.router.handle(text).text

    def make(self, name="cv", sid=SID, cwd=None, media=("m1", "m2")):
        self.store.put(name, "claude-cli", sid)
        work = self.router.workspace(name)
        History(os.path.join(work, "history.json")).append("my secret question", "an answer")
        with open(os.path.join(work, "note.txt"), "w") as f:
            f.write("x" * 3000)
        folder = os.path.join(self.root, "-proj")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, sid + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": cwd or work, "message": {"content": "my secret question"}}) + "\n")
        self.store.add_media(name, list(media))
        return work, path


class ChatDeleteTests(Base):
    def test_it_needs_a_valid_name(self):
        for text in ("!delete", "!delete   ", "!delete ../x", "!delete a b", "!delete " + "x" * 40):
            self.assertIn("Say which session", self.say(text), text)

    def test_an_unknown_session(self):
        self.assertIn("no session called @ghost", self.say("!delete ghost"))
        self.assertEqual(self.deleted, [])

    def test_the_question_deletes_nothing(self):
        work, jsonl = self.make()
        text = self.say("!delete cv")
        self.assertIn("Delete @cv for good?", text)
        self.assertIn("WhatsApp: 2 files", text)
        self.assertIn("Reply yes to delete it, or no to keep it.", text)
        self.assertNotIn("secret question", text)
        self.assertTrue(os.path.isdir(work) and os.path.exists(jsonl))
        self.assertEqual(self.store.names(), ["cv"])
        self.assertEqual(self.deleted, [])

    def test_a_leading_at_sign_is_fine(self):
        self.make()
        self.assertIn("Delete @cv for good?", self.say("!delete @CV"))

    def test_yes_deletes_everything_it_listed(self):
        work, jsonl = self.make()
        self.say("!delete cv")
        text = self.say("yes")
        self.assertIn("@cv is gone.", text)
        self.assertIn("WhatsApp files: 2 of 2 removed", text)
        self.assertIn("stay until you delete them in the WhatsApp app", text)
        self.assertFalse(os.path.exists(work))
        self.assertFalse(os.path.exists(jsonl))
        self.assertEqual(self.store.names(), [])
        self.assertEqual(self.store.media_of("cv"), [])
        self.assertEqual(self.deleted, ["m1", "m2"])

    def test_the_other_sessions_are_not_touched(self):
        self.make()
        other_work, other_jsonl = self.make("blog", sid="99999999-8888-7777-6666-555555555555", media=("b1",))
        self.say("!delete cv")
        self.say("yes")
        self.assertTrue(os.path.isdir(other_work) and os.path.exists(other_jsonl))
        self.assertEqual(self.store.names(), ["blog"])
        self.assertEqual(self.store.media_of("blog"), ["b1"])
        self.assertNotIn("b1", self.deleted)

    def test_no_keeps_it(self):
        work, jsonl = self.make()
        self.say("!delete cv")
        self.assertEqual(self.say("no"), "OK, @cv is kept.")
        self.assertTrue(os.path.isdir(work) and os.path.exists(jsonl))
        self.assertEqual(self.deleted, [])

    def test_anything_else_cancels_and_a_later_yes_is_just_chat(self):
        work, _ = self.make()
        self.say("!delete cv")
        self.say("hello there")
        self.assertTrue(os.path.isdir(work))
        calls = len(self.backend.calls)
        self.assertIn("answer to: yes", self.say("yes"))
        self.assertEqual(len(self.backend.calls), calls + 1)
        self.assertTrue(os.path.isdir(work))

    def test_a_numbered_answer_is_not_a_yes(self):
        work, _ = self.make()
        self.say("!delete cv")
        self.say("y3")
        self.assertTrue(os.path.isdir(work))

    def test_the_question_expires(self):
        work, _ = self.make()
        self.say("!delete cv")
        self.clock.now += 301
        text = self.say("yes")
        self.assertIn("expired", text)
        self.assertIn("!delete cv", text)
        self.assertTrue(os.path.isdir(work))
        self.assertEqual(self.deleted, [])

    def test_a_terminal_session_file_is_left_alone_and_said_so(self):
        work, jsonl = self.make(cwd=os.path.join(self.dir, "somewhere", "else"))
        text = self.say("!delete cv")
        self.assertIn("Left alone", text)
        text = self.say("yes")
        self.assertTrue(os.path.exists(jsonl))
        self.assertFalse(os.path.exists(work))
        self.assertIn("Left alone", text)

    def test_a_media_failure_is_reported_not_hidden(self):
        self.make()
        self.outcomes = {"m1": "failed", "m2": "gone"}
        self.say("!delete cv")
        text = self.say("yes")
        self.assertIn("1 of 2 removed; 1 could not be", text)
        self.assertIn("30 days", text)

    def test_the_current_session_falls_back_to_main(self):
        self.make()
        self.store.set_last("cv")
        self.say("!delete cv")
        self.say("yes")
        self.assertEqual(self.store.last, "main")

    def test_the_audit_line_has_counts_and_no_conversation(self):
        self.make()
        self.say("!delete cv")
        self.say("yes")
        session, action, outcome = self.audit[0]
        self.assertEqual(session, "cv")
        self.assertIn("delete session", action)
        self.assertIn("2 of 2 WhatsApp", action)
        self.assertEqual(outcome, "done")
        self.assertNotIn("secret", action + outcome)

    def test_a_failed_step_shows_in_the_audit_and_the_reply(self):
        work, jsonl = self.make()
        self.say("!delete cv")
        with mock.patch("whatsclaw.session_delete._remove", side_effect=OSError("busy")):
            text = self.say("yes")
        self.assertIn("Could not delete", text)
        self.assertTrue(self.audit[0][2].startswith("failed"))

    def test_no_deleter_means_whatsapp_files_are_left(self):
        self.router.media_deleter = None
        self.make()
        self.say("!delete cv")
        text = self.say("yes")
        self.assertEqual(self.deleted, [])
        self.assertIn("0 of 2 removed", text)

    def test_help_and_other_commands_still_work_around_it(self):
        self.make()
        self.say("!delete cv")
        self.assertIn("Sessions", self.say("!help"))
        self.assertTrue(os.path.isdir(self.router.workspace("cv")))   # the help message cancelled the question


class WordingTests(Base):
    def test_the_messages_it_writes_are_not_changed_by_the_whatsapp_formatter(self):
        from whatsclaw.style import to_whatsapp
        self.make(cwd=os.path.join(self.dir, "elsewhere"))
        self.outcomes = {"m1": "failed"}
        asked = self.say("!delete cv")
        done = self.say("yes")
        for text in (asked, done, self.say("!delete"), self.say("!delete ghost"),
                     "OK, @cv is kept.", "That question expired, so nothing was deleted. Send !delete cv again."):
            self.assertEqual(to_whatsapp(text), text)


class MediaRecordingTests(Base):
    def test_received_files_are_remembered_for_that_session(self):
        path = os.path.join(self.dir, "in.pdf")
        open(path, "wb").write(b"%PDF")
        att = Attachment(path=path, name="in.pdf", mime="application/pdf", kind="document", media_id="in-1")
        self.router.handle("@cv take a look", [att])
        self.assertEqual(self.store.media_of("cv"), ["in-1"])

    def test_files_sent_are_remembered_for_the_session_used_last(self):
        self.store.set_last("cv")
        self.router.note_media(["out-1", None])
        self.assertEqual(self.store.media_of("cv"), ["out-1"])


class BusyTests(unittest.TestCase):
    def setUp(self):
        d = self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.client = FakeClient()
        self.backend = FakeBackend()
        router = Router(SessionStore(os.path.join(d, "s.json")), self.backend, os.path.join(d, "ws"),
                        stream_enabled=True)
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(d, "audit.log")))
        self.bot = Bot(self.client, router, State(os.path.join(d, "state.json")), os.path.join(d, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=0)
        self.n = 0

        def cleanup():
            self.backend.release.set()
            gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        self.addCleanup(cleanup)

    def say(self, text):
        self.n += 1
        self.bot.process(upd(msg(f"m{self.n}", text)))

    def has(self, needle):
        return any(needle in t for _, t in self.client.sent)

    def test_delete_waits_for_a_running_task(self):
        self.backend.block = True
        self.say("@w +stream go")
        self.assertTrue(wait_for(lambda: self.bot.active is not None))
        self.say("!delete w")
        self.assertTrue(wait_for(lambda: self.has("still running")))
        self.assertFalse(self.has("Delete @w"))

    def test_delete_works_when_nothing_is_running(self):
        self.say("@w hello")
        self.say("!delete w")
        self.assertTrue(wait_for(lambda: self.has("Delete @w for good?")))


class TerminalTests(Home, unittest.TestCase):
    def setUp(self):
        Home.setUp(self)
        self.claude = os.path.join(self.home, "claude-config")
        self.env = {"CLAUDE_CONFIG_DIR": self.claude, "T_DEV": "key-dev", "T_DOCS": "key-docs"}
        data = C.agent_dir(self.home, "dev")
        self.store = SessionStore(os.path.join(data, "sessions.json"))
        self.work = os.path.join(data, "workspaces", "cv")
        os.makedirs(self.work)
        open(os.path.join(self.work, "a.txt"), "w").write("data")
        self.store.put("cv", "claude-cli", SID)
        self.store.add_media("cv", ["m1", "m2"])
        folder = os.path.join(self.claude, "projects", "-p")
        os.makedirs(folder)
        self.jsonl = os.path.join(folder, SID + ".jsonl")
        with open(self.jsonl, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": self.work, "message": {"content": "hi"}}) + "\n")
        self.built = []
        self.removed = []

    def client(self, token):
        self.built.append(token)
        return types.SimpleNamespace(delete_media=lambda i: (self.removed.append(i), "deleted")[1])

    def run_cmd(self, name="cv", agent="dev", dry=False, yes=False, keep=False, typed="cv", tty=True, ancestors=(),
                env=None):
        out = []
        args = types.SimpleNamespace(name=name, agent=agent, dry_run=dry, yes=yes, keep_whatsapp=keep)
        with mock.patch.object(guard, "process_ancestors", return_value=list(ancestors)):
            code = manage.cmd_sessions_delete(args, self.home, out=out.append, ask=lambda p: typed,
                                              env=self.env if env is None else env, stdin=FakeTTY(tty),
                                              stdout=FakeTTY(tty), client_factory=self.client)
        return code, "\n".join(out)

    def audit(self):
        path = os.path.join(C.agent_dir(self.home, "dev"), "audit.log")
        return open(path).read() if os.path.exists(path) else ""

    def test_a_dry_run_lists_everything_and_changes_nothing(self):
        code, out = self.run_cmd(dry=True, tty=False)
        self.assertEqual(code, 0)
        self.assertIn("Delete @cv for good?", out)
        self.assertIn("Dry run: nothing was deleted", out)
        self.assertTrue(os.path.isdir(self.work) and os.path.exists(self.jsonl))
        self.assertEqual(self.store.names(), ["cv"])
        self.assertEqual(self.built, [])

    def test_the_right_name_deletes_everything(self):
        code, out = self.run_cmd()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.work))
        self.assertFalse(os.path.exists(self.jsonl))
        self.assertEqual(self.store.names(), [])
        self.assertEqual(self.built, ["key-dev"])
        self.assertEqual(self.removed, ["m1", "m2"])
        self.assertIn("WhatsApp files: 2 of 2 removed", out)
        self.assertIn("WhatsApp app", out)
        self.assertIn("sessions delete cv", self.audit())

    def test_the_wrong_name_deletes_nothing(self):
        code, out = self.run_cmd(typed="nope")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was deleted", out)
        self.assertTrue(os.path.isdir(self.work))

    def test_yes_skips_the_question(self):
        code, _ = self.run_cmd(yes=True, typed="")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.work))

    def test_it_needs_a_person_at_a_terminal(self):
        code, out = self.run_cmd(yes=True, tty=False)
        self.assertEqual(code, 2)
        self.assertTrue(os.path.isdir(self.work))
        code, _ = self.run_cmd(yes=True, env=dict(self.env, **{guard.AGENT_ENV: "1"}))
        self.assertEqual(code, 2)
        bridge = "/usr/bin/python3 -m whatsclaw run"
        code, _ = self.run_cmd(yes=True, ancestors=["/bin/zsh", bridge])
        self.assertEqual(code, 2)
        self.assertTrue(os.path.isdir(self.work))

    def test_keep_whatsapp_leaves_those_files(self):
        code, out = self.run_cmd(yes=True, keep=True)
        self.assertEqual(code, 0)
        self.assertEqual(self.built, [])
        self.assertEqual(self.removed, [])
        self.assertFalse(os.path.exists(self.work))

    def test_a_missing_key_still_deletes_the_rest(self):
        env = {"CLAUDE_CONFIG_DIR": self.claude}
        code, out = self.run_cmd(yes=True, env=env)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.work))
        self.assertIn("could not be read", out)

    def test_several_agents_need_a_name(self):
        code, out = self.run_cmd(agent=None)
        self.assertEqual(code, 1)
        self.assertIn("--agent", out)
        self.assertTrue(os.path.isdir(self.work))

    def test_unknown_session_and_bad_names(self):
        code, out = self.run_cmd(name="ghost", dry=True)
        self.assertEqual(code, 1)
        self.assertIn("no session called 'ghost'", out)
        self.assertEqual(self.run_cmd(name="../x", dry=True)[0], 1)
        self.assertEqual(self.run_cmd(agent="nobody", dry=True)[0], 1)

    def test_a_terminal_session_file_is_left_alone(self):
        with open(self.jsonl, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": "/somewhere/else", "message": {"content": "hi"}}) + "\n")
        code, out = self.run_cmd(yes=True)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(self.jsonl))
        self.assertIn("Left alone", out)

    # purge is the short name of the same command; it must not pull a session out from under a running program
    def hold(self, name="cv", agent="dev"):
        lock = AgentLock(session_lock_path(os.path.join(C.agent_dir(self.home, agent), "workspaces", name)))
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        return lock

    def test_a_session_open_in_a_terminal_is_not_deleted(self):
        lock = self.hold()
        code, out = self.run_cmd(yes=True)
        self.assertEqual(code, 1)
        self.assertIn("open in a terminal", out)
        self.assertIn("can't be deleted", out)
        self.assertTrue(os.path.isdir(self.work) and os.path.exists(self.jsonl))
        self.assertEqual(self.store.names(), ["cv"])
        self.assertEqual(self.built, [])
        lock.release()
        self.assertEqual(self.run_cmd(yes=True)[0], 0)
        self.assertEqual(self.store.names(), [])

    def test_a_session_the_chat_is_answering_in_is_not_deleted(self):
        self.hold()
        bridge = AgentLock(os.path.join(C.agent_dir(self.home, "dev"), "run.lock"))
        self.assertTrue(bridge.acquire())
        self.addCleanup(bridge.release)
        code, out = self.run_cmd(yes=True)
        self.assertEqual(code, 1)
        self.assertIn("answering in chat", out)
        self.assertTrue(os.path.isdir(self.work))

    def test_a_dry_run_is_still_allowed_while_it_is_open(self):
        self.hold()
        code, out = self.run_cmd(dry=True, tty=False)
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)

    def test_a_window_that_closed_unexpectedly_can_be_purged_too(self):
        lost = "99999999-8888-4777-8666-555555555555"
        work = os.path.join(C.agent_dir(self.home, "dev"), "workspaces", "lost")
        os.makedirs(work)
        folder = os.path.join(self.claude, "projects", "-lost")
        os.makedirs(folder)
        convo = os.path.join(folder, lost + ".jsonl")
        with open(convo, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": work, "message": {"content": "hi"}}) + "\n")
        self.store.set_pending("lost", lost)
        self.assertEqual(self.store.names(), ["cv"])  # not a session yet
        code, out = self.run_cmd(name="lost", yes=True)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(work) or os.path.exists(convo))
        self.assertIsNone(self.store.pending("lost"))
        self.assertEqual(self.store.names(), ["cv"])  # the other session is untouched


class PurgeCommandLineTests(unittest.TestCase):
    def parse(self, *argv):
        from whatsclaw.cli import build_parser
        return build_parser().parse_args(list(argv))

    def test_purge_and_sessions_delete_are_the_same_command(self):
        a = self.parse("purge", "cv", "--agent", "dev", "--dry-run", "--yes", "--keep-whatsapp")
        b = self.parse("sessions", "delete", "cv", "--agent", "dev", "--dry-run", "--yes", "--keep-whatsapp")
        for args in (a, b):
            self.assertEqual((args.name, args.agent, args.dry_run, args.yes, args.keep_whatsapp), ("cv", "dev", True, True, True))
            self.assertIn("cmd_sessions_delete", args.func.__code__.co_names)

    def test_the_name_is_required(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.parse("purge")


class AgentGuardTests(unittest.TestCase):
    def test_an_agent_cannot_open_resume_or_purge_a_session(self):
        policy = Policy(protected=[os.path.expanduser("~/.whatsclaw")])
        for cmd in ("whatsclaw purge cv --yes", ".venv/bin/whatsclaw purge cv", "python3 -m whatsclaw purge cv --yes",
                    "whatsclaw resume cv", "python3 -m whatsclaw resume cv --id 3f2a91c4", "whatsclaw list"):
            self.assertEqual(policy.check("s", "Bash", {"command": cmd}, describe("Bash", {"command": cmd})), "deny", cmd)

    def test_an_agent_cannot_run_the_delete_command(self):
        policy = Policy(protected=[os.path.expanduser("~/.whatsclaw")])
        for cmd in ("whatsclaw sessions delete cv --yes", ".venv/bin/whatsclaw sessions delete cv",
                    "python3 -m whatsclaw sessions delete cv --yes"):
            self.assertEqual(policy.check("s", "Bash", {"command": cmd}, describe("Bash", {"command": cmd})), "deny", cmd)


if __name__ == "__main__":
    unittest.main()
