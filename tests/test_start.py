import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from whatsclaw import config as C
from whatsclaw import start as S
from whatsclaw.locks import AgentLock, session_lock_path
from whatsclaw.sessions import SessionStore


class Tty:
    def isatty(self):
        return True


class Args:
    def __init__(self, name="work", agent=None, mode=None, model=None, token=None, id=None):
        self.name, self.agent, self.mode, self.model, self.token, self.id = name, agent, mode, model, token, id


class Base(unittest.TestCase):
    CONFIG = '[[agent]]\nname = "work"\ntoken_env = "WC_TEST_KEY_A"\n'

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wcs")
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write(self.CONFIG)
        self.out, self.calls = [], []
        self.answers, self.asked = [], []
        self.projects = os.path.join(self.home, "claude-projects")
        self.which = mock.patch("whatsclaw.start.find_binary", lambda b: "/usr/bin/claude")
        self.which.start()
        self.cmd = mock.patch("whatsclaw.start.command", lambda b: ["claude"])
        self.cmd.start()

    def tearDown(self):
        self.which.stop()
        self.cmd.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def agent_dir(self, name="work"):
        return C.agent_dir(self.home, name)

    def store(self, name="work"):
        return SessionStore(os.path.join(self.agent_dir(name), "sessions.json"))

    def ask(self, prompt):
        """What the person types at the picker: the next of self.answers, or the end of input."""
        self.asked.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def start(self, args=None, env=None, code=0, writes=False, fn=None):
        """`writes`: Claude Code leaves a conversation file behind, as it does when something was said."""
        def fake_run(cmd, cwd, env):
            self.calls.append({"cmd": cmd, "cwd": cwd, "env": env})
            if writes:
                sid = cmd[cmd.index("--resume") + 1] if "--resume" in cmd else cmd[cmd.index("--session-id") + 1]
                folder = os.path.join(self.projects, "-some-folder")
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
                    f.write('{"type":"user"}\n')
            return code

        return (fn or S.cmd_start)(args or Args(), self.home, out=self.out.append, env={} if env is None else env,
                                   stdin=Tty(), stdout=Tty(), ancestors=lambda: [], run=fake_run,
                                   claude_projects=self.projects, ask=self.ask)

    def resume(self, args=None, **kw):
        return self.start(args, fn=S.cmd_resume, **kw)


class LaunchTests(Base):
    def test_an_existing_session_is_resumed_by_its_id_in_its_own_folder(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        self.assertEqual(self.start(), 0)
        cmd = self.calls[0]["cmd"]
        self.assertEqual(cmd[:3], ["claude", "--resume", "11111111-1111-4111-8111-111111111111"])
        self.assertEqual(self.calls[0]["cwd"], os.path.join(self.agent_dir(), "workspaces", "work"))
        self.assertTrue(os.path.isdir(self.calls[0]["cwd"]))

    def test_a_new_name_starts_a_new_named_session(self):
        self.assertEqual(self.start(Args(name="fresh")), 0)
        cmd = self.calls[0]["cmd"]
        self.assertEqual(cmd[1], "--session-id")
        self.assertRegex(cmd[2], r"^[0-9a-f-]{36}$")
        self.assertEqual(cmd[3:5], ["--name", "fresh"])

    def test_an_at_sign_and_capitals_are_forgiven(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        self.start(Args(name="@Work"))
        self.assertIn("--resume", self.calls[0]["cmd"])

    def test_the_chat_deny_rules_come_last_so_the_terminal_cannot_read_the_keys(self):
        self.start()
        cmd = self.calls[0]["cmd"]
        i = cmd.index("--disallowedTools")
        self.assertTrue(any("whatsclaw" in r for r in cmd[i + 1:]))
        self.assertTrue(all(not r.startswith("--") for r in cmd[i + 1:]))  # nothing but rules after it

    def test_the_session_model_or_the_default_is_used_and_a_model_can_be_chosen(self):
        self.start()
        self.assertEqual(self.calls[0]["cmd"][self.calls[0]["cmd"].index("--model") + 1], "sonnet")
        self.calls.clear()
        self.start(Args(model="opus"))
        self.assertEqual(self.calls[0]["cmd"][self.calls[0]["cmd"].index("--model") + 1], "opus")
        self.assertEqual(self.start(Args(model="gpt-9")), 1)
        self.assertIn("not a Claude model", self.out[-1])

    def test_modes_map_to_claude_permission_modes_and_never_skip_checks(self):
        for mode, flag in (("plan", "plan"), ("edits", "acceptEdits"), ("auto", "auto")):
            self.calls.clear()
            self.start(Args(mode=mode))
            cmd = self.calls[0]["cmd"]
            self.assertEqual(cmd[cmd.index("--permission-mode") + 1], flag)
        self.calls.clear()
        self.start()
        self.assertNotIn("--permission-mode", self.calls[0]["cmd"])
        self.assertEqual(self.start(Args(mode="danger")), 1)
        self.assertNotIn("--dangerously-skip-permissions", " ".join(c for call in self.calls for c in call["cmd"]))

    def test_the_exit_code_of_claude_is_passed_through(self):
        self.assertEqual(self.start(code=3), 3)

    def test_the_child_is_marked_as_an_agent_so_it_cannot_run_the_human_only_commands(self):
        self.start()
        self.assertEqual(self.calls[0]["env"].get("WHATSCLAW_AGENT"), "1")


class SaveAfterExitTests(Base):
    def test_a_new_session_is_saved_once_something_was_said(self):
        self.assertEqual(self.start(Args(name="fresh"), writes=True), 0)
        saved = self.store().get("fresh")
        self.assertEqual(saved["backend"], "claude-cli")
        self.assertEqual(saved["id"], self.calls[0]["cmd"][2])
        self.assertEqual(self.store().last, "fresh")
        self.assertIn("is saved", self.out[-1])

    def test_an_opened_and_closed_window_leaves_nothing_behind(self):
        self.start(Args(name="fresh"))
        self.assertIsNone(self.store().get("fresh"))
        self.assertIn("was not created", self.out[-1])

    def test_a_resumed_session_stays_and_becomes_the_one_the_chat_continues(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        self.store().put("other", "claude-cli", "22222222-2222-4222-8222-222222222222")
        self.start(writes=True)
        self.assertEqual(self.store().get("work")["id"], "11111111-1111-4111-8111-111111111111")
        self.assertEqual(self.store().last, "work")

    def test_a_resumed_session_whose_file_vanished_is_kept_with_a_note(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        self.start()
        self.assertEqual(self.store().get("work")["id"], "11111111-1111-4111-8111-111111111111")
        self.assertIn("left no saved conversation", self.out[-1])

    def test_the_session_is_saved_even_when_claude_exits_with_an_error_after_writing(self):
        self.assertEqual(self.start(Args(name="fresh"), code=1, writes=True), 1)
        self.assertIsNotNone(self.store().get("fresh"))

    def test_the_messages_are_unchanged_by_the_whatsapp_formatter(self):
        from whatsclaw.style import to_whatsapp
        self.start(Args(name="fresh"), writes=True)
        self.start(Args(name="empty"))
        for text in self.out:
            self.assertEqual(to_whatsapp(text), text)


class CrashRecoveryTests(Base):
    """A window that dies (power cut, terminal closed, crash) must not lose the session's name."""

    def crash(self, args=None, writes=True):
        def dying_run(cmd, cwd, env):
            self.calls.append({"cmd": cmd, "cwd": cwd, "env": env})
            if writes:
                sid = cmd[cmd.index("--session-id") + 1] if "--session-id" in cmd else cmd[cmd.index("--resume") + 1]
                folder = os.path.join(self.projects, "-some-folder")
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
                    f.write('{"type":"user"}\n')
            raise RuntimeError("the window was killed")

        with self.assertRaises(RuntimeError):
            S.cmd_start(args or Args(name="fresh"), self.home, out=self.out.append, env={}, stdin=Tty(), stdout=Tty(),
                        ancestors=lambda: [], run=dying_run, claude_projects=self.projects)

    def test_the_id_is_recorded_before_claude_starts_but_the_chat_cannot_see_it_yet(self):
        seen = {}

        def run(cmd, cwd, env):
            seen["pending"] = self.store().pending("fresh")
            seen["session"] = self.store().get("fresh")
            seen["names"] = self.store().names()
            return 0

        S.cmd_start(Args(name="fresh"), self.home, out=self.out.append, env={}, stdin=Tty(), stdout=Tty(),
                    ancestors=lambda: [], run=run, claude_projects=self.projects)
        self.assertRegex(seen["pending"]["id"], r"^[0-9a-f-]{36}$")
        self.assertIsNone(seen["session"])
        self.assertEqual(seen["names"], [])

    def test_a_clean_exit_with_a_conversation_saves_the_session_and_clears_the_leftover(self):
        self.start(Args(name="fresh"), writes=True)
        self.assertIsNotNone(self.store().get("fresh"))
        self.assertIsNone(self.store().pending("fresh"))

    def test_a_clean_exit_with_nothing_said_leaves_nothing_behind(self):
        self.start(Args(name="fresh"))
        self.assertIsNone(self.store().get("fresh"))
        self.assertIsNone(self.store().pending("fresh"))

    def test_after_a_crash_the_next_start_carries_on_from_the_same_conversation(self):
        self.crash()
        crashed_id = self.calls[0]["cmd"][self.calls[0]["cmd"].index("--session-id") + 1]
        self.assertIsNone(self.store().get("fresh"))
        self.assertEqual(self.store().pending("fresh")["id"], crashed_id)
        self.calls.clear()
        self.out.clear()
        self.assertEqual(self.start(Args(name="fresh")), 0)
        cmd = self.calls[0]["cmd"]
        self.assertEqual(cmd[:3], ["claude", "--resume", crashed_id])
        self.assertTrue(any("not saved" in line for line in self.out))
        self.assertEqual(self.store().get("fresh")["id"], crashed_id)
        self.assertIsNone(self.store().pending("fresh"))

    def test_after_a_crash_with_nothing_said_the_next_start_is_simply_a_new_session(self):
        self.crash(writes=False)
        first = self.store().pending("fresh")["id"]
        self.calls.clear()
        self.start(Args(name="fresh"))
        cmd = self.calls[0]["cmd"]
        self.assertEqual(cmd[1], "--session-id")
        self.assertNotEqual(cmd[2], first)

    def test_forgetting_a_session_also_drops_its_leftover(self):
        self.crash()
        store = self.store()
        store.forget("fresh")
        self.assertIsNone(store.pending("fresh"))


class ResumeTests(Base):
    ID = "11111111-1111-4111-8111-111111111111"

    def folder_of_work(self):
        """The Claude Code folder that belongs to the session `work`'s own working folder."""
        work = os.path.join(self.agent_dir(), "workspaces", "work")
        return os.path.join(self.projects, S._encode_folder(os.path.abspath(work)))

    def conversation(self, sid, folder=None, cwd=None):
        folder = folder or self.folder_of_work()
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", **({"cwd": cwd} if cwd else {})}) + "\n")

    def work(self):
        return os.path.join(self.agent_dir(), "workspaces", "work")

    def test_an_existing_session_is_opened_where_it_left_off(self):
        self.store().put("work", "claude-cli", self.ID)
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.ID])
        self.assertIn("Resuming it", self.out[0])

    def test_an_unknown_name_is_an_error_that_creates_nothing_and_points_the_way(self):
        self.store().put("other", "claude-cli", self.ID)
        self.assertEqual(self.resume(Args(name="nope")), 1)
        text = self.out[-1]
        self.assertIn("no session called @nope", text)
        self.assertIn("@other", text)
        self.assertIn("whatsclaw list", text)
        self.assertIn("whatsclaw start nope", text)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store().names(), ["other"])
        self.assertIsNone(self.store().pending("nope"))
        self.assertFalse(os.path.exists(os.path.join(self.agent_dir(), "workspaces", "nope")))

    def test_with_no_sessions_at_all_it_says_so(self):
        self.assertEqual(self.resume(Args(name="nope")), 1)
        self.assertIn("no sessions yet", self.out[-1])

    def test_start_still_creates_a_new_session_for_the_same_unknown_name(self):
        self.assertEqual(self.start(Args(name="nope")), 0)
        self.assertEqual(self.calls[0]["cmd"][1], "--session-id")

    def test_a_window_that_crashed_is_picked_up_by_resume(self):
        self.store().set_pending("work", self.ID)
        self.conversation(self.ID)
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.ID])
        self.assertTrue(any("not saved" in line for line in self.out))

    def test_a_crashed_window_where_nothing_was_said_is_not_a_session(self):
        self.store().set_pending("work", self.ID)
        self.assertEqual(self.resume(), 1)
        self.assertIn("no session called @work", self.out[-1])
        self.assertIsNone(self.store().pending("work"))
        self.assertEqual(self.calls, [])

    def test_the_same_options_as_start_apply(self):
        self.store().put("work", "claude-cli", self.ID)
        self.resume(Args(model="opus", mode="plan"))
        cmd = self.calls[0]["cmd"]
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "plan")
        self.assertEqual(cmd[-1 - len(cmd[cmd.index("--disallowedTools") + 1:])], "--disallowedTools")

    def test_an_agent_or_a_pipe_cannot_resume(self):
        self.store().put("work", "claude-cli", self.ID)
        self.assertEqual(self.resume(env={"WHATSCLAW_AGENT": "1"}), 2)
        self.assertEqual(self.calls, [])

    def test_a_session_of_another_backend_is_refused(self):
        self.store().put("work", "codex-cli", "abc")
        self.assertEqual(self.resume(), 1)
        self.assertIn("codex-cli", self.out[-1])

    # --id: link a conversation that has no name yet
    def test_id_links_a_conversation_from_this_sessions_own_folder_and_opens_it(self):
        self.conversation(self.ID)
        self.assertEqual(self.resume(Args(id=self.ID[:8])), 0)
        self.assertEqual(self.store().get("work")["id"], self.ID)
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.ID])
        self.assertTrue(any("Linked conversation 11111111" in line for line in self.out))

    def test_id_trusts_the_folder_the_conversation_file_records_over_where_it_is_filed(self):
        os.makedirs(self.work(), exist_ok=True)
        self.conversation(self.ID, folder=os.path.join(self.projects, "-filed-oddly"), cwd=self.work())
        self.assertEqual(self.resume(Args(id=self.ID[:8])), 0)
        self.assertEqual(self.store().get("work")["id"], self.ID)

    def test_id_refuses_a_conversation_whose_file_says_it_began_elsewhere(self):
        self.conversation(self.ID, cwd=os.path.join(self.home, "somewhere", "else"))
        self.assertEqual(self.resume(Args(id=self.ID[:8])), 1)
        self.assertIn("another folder", self.out[-1])
        self.assertIsNone(self.store().get("work"))

    def test_id_accepts_the_whole_id_in_capitals(self):
        self.conversation(self.ID)
        self.assertEqual(self.resume(Args(id=self.ID.upper())), 0)

    def test_id_refuses_a_conversation_from_another_folder_and_links_nothing(self):
        self.conversation(self.ID, folder=os.path.join(self.projects, "-some-other-project"))
        self.assertEqual(self.resume(Args(id=self.ID[:8])), 1)
        self.assertIn("another folder", self.out[-1])
        self.assertIn("allow-resume", self.out[-1])
        self.assertIsNone(self.store().get("work"))
        self.assertEqual(self.calls, [])

    def test_id_with_nothing_found_or_too_short_or_ambiguous_says_so(self):
        self.assertEqual(self.resume(Args(id="deadbeef")), 1)
        self.assertIn("found no Claude conversation", self.out[-1])
        self.assertEqual(self.resume(Args(id="abc")), 1)
        self.assertIn("needs a Claude session id", self.out[-1])
        self.conversation("11111111-1111-4111-8111-111111111111")
        self.conversation("11111111-2222-4222-8222-222222222222")
        self.assertEqual(self.resume(Args(id="11111111")), 1)
        self.assertIn("matches several", self.out[-1])
        self.assertIsNone(self.store().get("work"))
        self.assertEqual(self.calls, [])

    def test_id_is_refused_for_a_name_that_already_has_a_conversation(self):
        self.store().put("work", "claude-cli", self.ID)
        self.conversation("22222222-2222-4222-8222-222222222222")
        self.assertEqual(self.resume(Args(id="22222222")), 1)
        self.assertIn("already has a conversation", self.out[-1])
        self.assertEqual(self.store().get("work")["id"], self.ID)
        self.assertEqual(self.calls, [])

    def test_the_folder_name_follows_claudes_rule(self):
        self.assertEqual(S._encode_folder("/srv/a b/.whatsclaw/x"), "-srv-a-b--whatsclaw-x")
        self.assertEqual(S._encode_folder("C:\\Users\\ua97r\\.whatsclaw"), "C--Users-ua97r--whatsclaw")


class PickerTests(Base):
    """whatsclaw start / resume with no name: pick from a numbered list."""
    A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"

    def setUp(self):
        super().setUp()
        store = self.store()
        store.clock = lambda: 1000
        store.put("older", "claude-cli", self.A)
        store.clock = lambda: 2000
        store.put("newer", "claude-cli", self.B)

    def text(self):
        return "\n".join(self.out)

    def test_the_list_is_numbered_newest_first_and_a_number_opens_that_session(self):
        self.answers = ["2"]
        self.assertEqual(self.start(Args(name=None)), 0)
        text = self.text()
        self.assertLess(text.index("1. newer"), text.index("2. older"))
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.A])

    def test_typing_a_name_works_like_a_number_and_an_at_sign_is_forgiven(self):
        self.answers = ["@Newer"]
        self.start(Args(name=None))
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.B])

    def test_start_offers_a_new_name_and_creates_it(self):
        self.answers = ["brand-new"]
        self.assertEqual(self.start(Args(name=None)), 0)
        self.assertIn("or a new name", self.asked[0])
        self.assertEqual(self.calls[0]["cmd"][1:2], ["--session-id"])
        self.assertEqual(self.calls[0]["cmd"][self.calls[0]["cmd"].index("--name") + 1], "brand-new")

    def test_resume_never_offers_or_creates_a_new_name(self):
        self.answers = ["ghost", "also-ghost", "nope"]
        self.assertEqual(self.resume(Args(name=None)), 1)
        self.assertNotIn("or a new name", self.asked[0])
        self.assertEqual(len(self.asked), 3)
        self.assertIn("no session called @ghost", self.text())
        self.assertIn("Nothing was opened", self.out[-1])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store().names(), ["newer", "older"])

    def test_a_wrong_number_asks_again(self):
        self.answers = ["9", "1"]
        self.assertEqual(self.start(Args(name=None)), 0)
        self.assertIn("choose 1 to 2", self.text())
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", self.B])

    def test_enter_or_the_end_of_input_cancels_without_opening_anything(self):
        for answers in ([""], []):
            self.answers = list(answers)
            self.out.clear()
            self.assertEqual(self.start(Args(name=None)), 1)
            self.assertIn("Nothing was opened", self.out[-1])
        self.assertEqual(self.calls, [])

    def test_a_bad_new_name_is_explained_and_asked_again(self):
        self.answers = ["has space", "ok-name"]
        self.start(Args(name=None))
        self.assertIn("letters, digits", self.text())
        self.assertEqual(self.calls[0]["cmd"][self.calls[0]["cmd"].index("--name") + 1], "ok-name")

    def test_with_no_sessions_start_asks_for_a_name_and_resume_says_so_without_asking(self):
        self.store().forget("newer")
        self.store().forget("older")
        self.assertEqual(self.resume(Args(name=None)), 1)
        self.assertIn("no sessions yet", self.text())
        self.assertEqual(self.asked, [])
        self.out.clear()
        self.answers = ["first"]
        self.assertEqual(self.start(Args(name=None)), 0)
        self.assertIn("no sessions yet", self.text())

    def test_what_each_session_is_doing_is_shown(self):
        work = os.path.join(self.agent_dir(), "workspaces", "older")
        lock = AgentLock(session_lock_path(work))
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.answers = []
        self.start(Args(name=None))
        self.assertRegex(self.text(), r"2\. older.*open in a terminal")
        self.assertRegex(self.text(), r"1\. newer.*idle")

    def test_a_window_that_crashed_is_in_the_list_and_can_be_picked(self):
        self.store().set_pending("lost", "33333333-3333-4333-8333-333333333333")
        folder = os.path.join(self.projects, "-f")
        os.makedirs(folder)
        with open(os.path.join(folder, "33333333-3333-4333-8333-333333333333.jsonl"), "w") as f:
            f.write('{"type":"user"}\n')
        self.answers = ["lost"]
        self.assertEqual(self.start(Args(name=None)), 0)
        self.assertIn("not saved", self.text())
        self.assertEqual(self.calls[0]["cmd"][:3], ["claude", "--resume", "33333333-3333-4333-8333-333333333333"])

    def test_only_this_agents_sessions_are_listed(self):
        with open(os.path.join(self.home, "config.toml"), "a", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "sales"\ntoken_env = "WC_TEST_KEY_B"\n')
        other = SessionStore(os.path.join(C.agent_dir(self.home, "sales"), "sessions.json"))
        other.put("leads", "claude-cli", "44444444-4444-4444-8444-444444444444")
        self.answers = []
        self.start(Args(name=None, agent="sales"))
        self.assertIn("leads", self.text())
        self.assertNotIn("newer", self.text())

    def test_it_still_needs_a_person(self):
        self.answers = ["1"]
        self.assertEqual(self.start(Args(name=None), env={"WHATSCLAW_AGENT": "1"}), 2)
        self.assertEqual(self.asked, [])


class SeveralNamesTests(Base):
    """whatsclaw start a b c: each in its own tab, every name checked first, nothing half-opened."""
    A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"

    def setUp(self):
        super().setUp()
        self.opened = []
        self.patch = mock.patch("whatsclaw.start.tabs.open_many", self.fake_open)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        super().tearDown()

    def fake_open(self, names, verb, options, home, out, env=None, **kw):
        self.opened.append({"names": list(names), "verb": verb, "options": options, "home": home})
        return 0

    def names(self, *names, **kw):
        a = Args(name=None, **kw)
        a.names = list(names)
        return a

    def test_start_hands_every_name_to_the_tabs_and_does_not_open_claude_itself(self):
        self.assertEqual(self.start(self.names("a", "b", "c")), 0)
        self.assertEqual(self.opened[0]["names"], ["a", "b", "c"])
        self.assertEqual(self.opened[0]["verb"], "start")
        self.assertEqual(self.calls, [])

    def test_the_options_and_the_agent_go_to_every_tab_and_nothing_secret_does(self):
        self.start(self.names("a", "b", model="opus", mode="plan", token="t.token"))
        self.assertEqual(self.opened[0]["options"], [("--agent", "work"), ("--token", "t.token"),
                                                     ("--model", "opus"), ("--mode", "plan")])

    def test_names_are_cleaned_and_each_one_counts_once(self):
        self.start(self.names("@A", "a", "B"))
        self.assertEqual(self.opened[0]["names"], ["a", "b"])

    def test_a_single_name_still_opens_directly(self):
        self.start(self.names("only"))
        self.assertEqual(self.opened, [])
        self.assertEqual(len(self.calls), 1)

    def test_resume_of_several_needs_every_one_to_exist_and_opens_none_otherwise(self):
        self.store().put("a", "claude-cli", self.A)
        self.assertEqual(self.start(self.names("a", "ghost", "ghost2"), fn=S.cmd_resume), 1)
        self.assertIn("no session called @ghost", self.out[-1])
        self.assertIn("@ghost2", self.out[-1])
        self.assertIn("Nothing was opened", self.out[-1])
        self.assertEqual(self.opened, [])

    def test_resume_of_several_existing_ones_works(self):
        self.store().put("a", "claude-cli", self.A)
        self.store().put("b", "claude-cli", self.B)
        self.assertEqual(self.start(self.names("a", "b"), fn=S.cmd_resume), 0)
        self.assertEqual((self.opened[0]["verb"], self.opened[0]["names"]), ("resume", ["a", "b"]))

    def test_a_busy_session_stops_the_whole_set(self):
        self.store().put("a", "claude-cli", self.A)
        lock = AgentLock(session_lock_path(os.path.join(self.agent_dir(), "workspaces", "a")))
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.start(self.names("a", "b")), 1)
        self.assertIn("@a is open in a terminal", self.out[-1])
        self.assertEqual(self.opened, [])

    def test_a_session_of_another_backend_stops_the_set(self):
        self.store().put("a", "codex-cli", "abc")
        self.assertEqual(self.start(self.names("a", "b")), 1)
        self.assertIn("codex-cli", self.out[-1])
        self.assertEqual(self.opened, [])

    def test_id_needs_a_single_name(self):
        self.assertEqual(self.start(self.names("a", "b", id="deadbeef"), fn=S.cmd_resume), 1)
        self.assertIn("single name", self.out[-1])
        self.assertEqual(self.opened, [])

    def test_a_model_that_is_not_claude_is_refused_before_anything_opens(self):
        self.assertEqual(self.start(self.names("a", "b", model="gpt-9")), 1)
        self.assertIn("not a Claude model", self.out[-1])
        self.assertEqual(self.opened, [])

    def test_the_parent_creates_nothing_for_names_the_tabs_will_start(self):
        self.start(self.names("a", "b"))
        self.assertEqual(self.store().names(), [])
        self.assertEqual(self.store().pending_names(), [])
        self.assertFalse(os.path.exists(os.path.join(self.agent_dir(), "workspaces", "a")))

    def test_a_bad_name_among_several_is_refused(self):
        self.assertEqual(self.start(self.names("a", "b c")), 1)
        self.assertEqual(self.opened, [])

    def test_the_home_is_passed_on_only_when_it_was_set_by_hand(self):
        self.start(self.names("a", "b"))
        self.assertEqual(self.opened[0]["home"], "")
        self.start(self.names("a", "b"), env={"WHATSCLAW_HOME": self.home})
        self.assertEqual(self.opened[1]["home"], self.home)

    def test_it_still_needs_a_person(self):
        self.assertEqual(self.start(self.names("a", "b"), env={"WHATSCLAW_AGENT": "1"}), 2)
        self.assertEqual(self.opened, [])


class TokenTests(Base):
    CONFIG = '[[agent]]\nname = "work"\ntoken_env = "WC_TEST_KEY_A"\nclaude_tokens = ["env:WC_TOK_A", "env:WC_TOK_B"]\n'
    SECRETS = {"WC_TOK_A": "tok-aaaa-secret-1111", "WC_TOK_B": "tok-bbbb-secret-2222"}

    def setUp(self):
        super().setUp()
        self.environ = mock.patch.dict(os.environ, dict(self.SECRETS, ANTHROPIC_API_KEY="an-api-key-value"))
        self.environ.start()
        self.version = mock.patch("whatsclaw.start.version_of", lambda cmd: "2.1.358 (Claude Code)")
        self.version.start()

    def tearDown(self):
        self.version.stop()
        self.environ.stop()
        super().tearDown()

    def run_start(self, args=None):
        return self.start(args, env=dict(self.SECRETS))

    def pool(self):
        from whatsclaw.runtime import make_token_pool
        return make_token_pool(C.load_config(self.home, dict(self.SECRETS)).agent("work"), self.home, dict(self.SECRETS))

    def label(self, which):
        return [r["label"] for r in self.pool().snapshot()][which]

    def test_the_first_usable_token_signs_claude_in(self):
        self.assertEqual(self.run_start(), 0)
        self.assertEqual(self.calls[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], self.SECRETS["WC_TOK_A"])
        self.assertEqual(self.calls[0]["env"]["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"], "1")
        self.assertIn(self.label(0), self.out[0])

    def test_a_token_at_its_limit_is_skipped(self):
        self.pool().mark_limited(self.label(0), 4_000_000_000)
        self.run_start()
        self.assertEqual(self.calls[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], self.SECRETS["WC_TOK_B"])

    def test_token_picks_one_by_name(self):
        self.run_start(Args(token=self.label(1)))
        self.assertEqual(self.calls[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], self.SECRETS["WC_TOK_B"])

    def test_a_named_token_that_is_limited_or_unknown_is_refused_with_a_reason(self):
        self.pool().mark_limited(self.label(1), 4_000_000_000)
        self.assertEqual(self.run_start(Args(token=self.label(1))), 1)
        self.assertIn("usage limit", self.out[-1])
        self.assertEqual(self.run_start(Args(token="nope")), 1)
        self.assertIn("no token called", self.out[-1])
        self.assertEqual(self.calls, [])

    def test_when_every_token_is_used_up_it_says_when_the_first_is_back(self):
        for i in (0, 1):
            self.pool().mark_limited(self.label(i), 4_000_000_000)
        self.assertEqual(self.run_start(), 1)
        self.assertIn("unusable right now", self.out[-1])
        self.assertIn("claude-token list", self.out[-1])

    def test_the_token_is_never_on_the_command_line_or_in_what_is_printed(self):
        self.run_start()
        for secret in self.SECRETS.values():
            self.assertNotIn(secret, " ".join(self.calls[0]["cmd"]))
            self.assertNotIn(secret, "\n".join(self.out))

    def test_an_api_key_and_the_agents_own_token_variables_are_kept_out_of_the_program(self):
        self.run_start()
        env = self.calls[0]["env"]
        for name in ("ANTHROPIC_API_KEY", "WC_TOK_A", "WC_TOK_B"):
            self.assertNotIn(name, env)

    def test_a_resumed_session_may_continue_under_another_token(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        self.run_start()
        self.assertIn("--allow-account-switch", self.calls[0]["cmd"])

    def test_an_old_claude_without_the_switch_flag_is_not_given_it(self):
        self.store().put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
        with mock.patch("whatsclaw.start.version_of", lambda cmd: "2.1.300 (Claude Code)"):
            self.run_start()
        self.assertNotIn("--allow-account-switch", self.calls[0]["cmd"])


class LoginTests(Base):
    def test_without_tokens_the_claude_login_on_the_computer_is_used(self):
        self.start()
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", self.calls[0]["env"])
        self.assertIn("Claude login on this computer", self.out[0])
        self.assertNotIn("--allow-account-switch", self.calls[0]["cmd"])

    def test_naming_a_token_the_agent_does_not_have_is_refused(self):
        self.assertEqual(self.start(Args(token="x")), 1)
        self.assertIn("claude-token add work", self.out[-1])
        self.assertEqual(self.calls, [])

    def test_an_api_key_stays_when_no_token_is_used(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "an-api-key-value"}):
            self.start()
        self.assertIn("ANTHROPIC_API_KEY", self.calls[0]["env"])


class RefusalTests(Base):
    def test_an_agent_or_a_pipe_cannot_start_it(self):
        self.assertEqual(self.start(env={"WHATSCLAW_AGENT": "1"}), 2)
        self.assertEqual(self.calls, [])

    def test_bad_names_are_refused(self):
        for bad in ("has space", "a" * 31, "../x"):
            self.assertEqual(self.start(Args(name=bad)), 1)
        self.assertEqual(self.calls, [])

    def test_a_session_of_another_backend_is_refused(self):
        self.store().put("work", "codex-cli", "abc")
        self.assertEqual(self.start(), 1)
        self.assertIn("codex-cli", self.out[-1])
        self.assertEqual(self.calls, [])

    def test_an_agent_that_is_not_claude_is_refused(self):
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "work"\nbackend = "codex-cli"\ntoken_env = "WC_TEST_KEY_A"\n')
        self.assertEqual(self.start(), 1)
        self.assertIn("uses codex-cli", self.out[-1])

    def test_a_missing_claude_program_says_so(self):
        self.which.stop()
        with mock.patch("whatsclaw.start.find_binary", lambda b: None):
            self.assertEqual(self.start(), 1)
        self.which.start()
        self.assertIn("not found on PATH", self.out[-1])

    def test_with_two_agents_it_asks_which(self):
        with open(os.path.join(self.home, "config.toml"), "a", encoding="utf-8") as f:
            f.write('\n[[agent]]\nname = "home"\ntoken_env = "WC_TEST_KEY_B"\n')
        self.assertEqual(self.start(), 1)
        self.assertIn("--agent", self.out[-1])
        self.assertEqual(self.start(Args(agent="nobody")), 1)
        self.assertEqual(self.start(Args(agent="home")), 0)

    def test_a_busy_session_is_refused_and_the_lock_is_let_go_afterwards(self):
        held = AgentLock(session_lock_path(os.path.join(self.agent_dir(), "workspaces", "work")))
        self.assertTrue(held.acquire())
        self.assertEqual(self.start(), 1)
        self.assertIn("busy", self.out[-1])
        self.assertEqual(self.calls, [])
        held.release()
        self.assertEqual(self.start(), 0)
        probe = AgentLock(session_lock_path(os.path.join(self.agent_dir(), "workspaces", "work")))
        self.assertTrue(probe.acquire())
        probe.release()

    def test_the_lock_is_held_while_claude_runs(self):
        seen = []

        def fake_run(cmd, cwd, env):
            probe = AgentLock(session_lock_path(cwd))
            seen.append(probe.acquire())
            return 0

        S.cmd_start(Args(), self.home, out=self.out.append, env={}, stdin=Tty(), stdout=Tty(),
                    ancestors=lambda: [], run=fake_run)
        self.assertEqual(seen, [False])


class CommandLineTests(unittest.TestCase):
    """The words typed after `whatsclaw start` reach the launcher unchanged."""

    def parse(self, *argv):
        from whatsclaw.cli import build_parser
        return build_parser().parse_args(["start", *argv])

    def test_every_option_is_read(self):
        args = self.parse("work", "--agent", "sales", "--token", "t.token", "--model", "opus", "--mode", "plan")
        self.assertEqual((args.names, args.agent, args.token, args.model, args.mode),
                         (["work"], "sales", "t.token", "opus", "plan"))

    def test_only_the_name_is_needed(self):
        args = self.parse("work")
        self.assertEqual((args.agent, args.token, args.model, args.mode), (None, None, None, None))

    def test_a_danger_mode_does_not_exist_here(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.parse("work", "--mode", "danger")
        self.assertNotIn("danger", S.MODES)
        self.assertNotIn("bypassPermissions", S.MODES.values())

    def test_the_name_is_optional_and_means_pick_from_a_list(self):
        self.assertEqual(self.parse().names, [])

    def test_several_names_are_read_in_order(self):
        self.assertEqual(self.parse("a", "b", "c", "--mode", "plan").names, ["a", "b", "c"])


class ResumeCommandLineTests(unittest.TestCase):
    def parse(self, *argv):
        from whatsclaw.cli import build_parser
        return build_parser().parse_args(["resume", *argv])

    def test_every_option_is_read_and_it_runs_the_resume_command(self):
        args = self.parse("work", "--id", "3f2a91c4", "--agent", "sales", "--token", "t", "--model", "opus", "--mode", "edits")
        self.assertEqual((args.names, args.id, args.agent, args.token, args.model, args.mode),
                         (["work"], "3f2a91c4", "sales", "t", "opus", "edits"))
        self.assertIn("cmd_resume", args.func.__code__.co_names)

    def test_a_danger_mode_does_not_exist_here_either(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.parse("work", "--mode", "danger")

    def test_the_name_is_optional_and_means_pick_from_a_list(self):
        self.assertEqual(self.parse().names, [])

    def test_several_names_are_read_in_order(self):
        self.assertEqual(self.parse("a", "b").names, ["a", "b"])


class CtrlCTests(unittest.TestCase):
    def test_ctrl_c_while_claude_runs_ends_quietly_with_the_usual_code(self):
        with mock.patch("whatsclaw.start.subprocess.call", side_effect=KeyboardInterrupt):
            self.assertEqual(S._run(["claude"], ".", {}), 130)

    def test_the_exit_code_of_the_program_is_returned(self):
        with mock.patch("whatsclaw.start.subprocess.call", return_value=3) as call:
            self.assertEqual(S._run(["claude", "-x"], "/tmp/x", {"A": "1"}), 3)
        call.assert_called_once_with(["claude", "-x"], cwd="/tmp/x", env={"A": "1"})


class OneAgentSetupTests(unittest.TestCase):
    def test_the_old_setup_without_its_key_variable_still_starts(self):
        home = tempfile.mkdtemp(prefix="wcs")
        try:
            SessionStore(os.path.join(home, "sessions.json")).put("work", "claude-cli", "11111111-1111-4111-8111-111111111111")
            calls, cwds, out = [], [], []
            with mock.patch("whatsclaw.start.find_binary", lambda b: "/x/claude"), \
                    mock.patch("whatsclaw.start.command", lambda b: ["claude"]):
                code = S.cmd_start(Args(), home, out=out.append, env={}, stdin=Tty(), stdout=Tty(),
                                   ancestors=lambda: [], run=lambda cmd, cwd, env: (calls.append(cmd), cwds.append(cwd), 0)[-1],
                                   claude_projects=os.path.join(home, "no-projects"))
            self.assertEqual(code, 0)
            self.assertIn("--resume", calls[0])
            self.assertEqual(cwds[0], os.path.join(home, "workspaces", "work"))  # the old layout keeps its folders in home
        finally:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
