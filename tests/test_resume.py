import os
import shutil
import tempfile
import unittest

from tests.test_bot import FakeClient  # noqa: F401  (keeps the test helpers importable together)
from whatsclaw import claude_sessions as cs
from whatsclaw.backends.base import Backend
from whatsclaw.locks import AgentLock, session_lock_path
from whatsclaw.replay import History
from whatsclaw.router import Router
from whatsclaw.sessions import SessionStore

ID_A = "aaaaaaaa-1111-4111-8111-000000000001"
ID_B = "bbbbbbbb-2222-4222-8222-000000000002"


class Echo(Backend):
    name = "claude-cli"
    keeps_history = True

    def __init__(self):
        self.calls = []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, **kw):
        self.calls.append((text, session_id))
        return "answer to: " + text, session_id or "new-id"


class Clock:
    def __init__(self):
        self.now = 10_000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.store = SessionStore(os.path.join(self.dir, "s.json"), clock=self.clock)
        self.backend = Echo()
        self.root = os.path.join(self.dir, "projects")
        os.makedirs(self.root)
        self.router = Router(self.store, self.backend, os.path.join(self.dir, "ws"), clock=self.clock,
                             claude_root=self.root)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def say(self, text):
        return self.router.handle(text).text

    def session(self, name, question, answer, sid=None, age=0):
        self.clock.now = 10_000.0 - age
        self.store.put(name, "claude-cli", sid or f"id-{name}")
        History(os.path.join(self.router.workspace(name), "history.json")).append(question, answer)
        self.clock.now = 10_000.0


class ListTests(Base):
    def test_no_sessions_says_how_to_start(self):
        self.assertIn("no sessions yet", self.say("!resume"))

    def test_lists_newest_first_with_numbers_modes_and_the_last_question(self):
        self.session("old", "what is a loan", "a debt", age=7200)
        self.session("work", "fix the failing test", "done", age=120)
        text = self.say("!resume")
        self.assertLess(text.index("@work"), text.index("@old"))
        self.assertIn("1. @work: chat, 2 minutes ago", text)
        self.assertIn("2. @old: chat, 2 hours ago", text)
        self.assertIn('"fix the failing test"', text)
        self.assertIn("!resume 2", text)

    def test_marks_the_current_session(self):
        self.session("a", "q", "a")
        self.assertIn("(current)", self.say("!resume"))

    def test_times_are_spoken_in_plain_words(self):
        self.session("s", "q", "a", age=5)
        self.assertIn("just now", self.say("!resume"))
        self.session("d", "q", "a", age=3 * 86400)
        self.assertIn("3 days ago", self.say("!resume"))
        self.session("h", "q", "a", age=3600)
        self.assertIn("1 hour ago", self.say("!resume"))

    def test_a_session_from_before_times_were_kept_says_a_while_ago(self):
        self.session("legacy", "q", "a")
        data = self.store._load()
        data["used"].pop("legacy")
        self.store._save(data)
        self.assertIn("a while ago", self.say("!resume"))

    def test_the_list_shows_at_most_ten(self):
        for i in range(14):
            self.session(f"s{i:02d}", "q", "a", age=i)
        text = self.say("!resume")
        self.assertEqual(text.count("@s"), 10)
        self.assertNotIn("@s13", text)

    def test_a_key_in_the_last_question_is_masked_in_the_list(self):
        self.session("k", "use sk-ant-oat01-" + "abcdefgh" * 4, "no")
        text = self.say("!resume")
        self.assertNotIn("abcdefgh", text)

    def test_nothing_is_sent_to_the_ai(self):
        self.session("a", "q", "a")
        self.say("!resume")
        self.say("!resume 1")
        self.say("!resume a")
        self.assertEqual(self.backend.calls, [])


class TerminalMarkTests(Base):
    """A session someone has open with `whatsclaw start` says so in the chat's lists."""

    def open_in_terminal(self, name, pid="999999"):
        """Hold the session's lock the way another program does: the lock file names that program's process id."""
        path = session_lock_path(self.router.workspace(name))
        lock = AgentLock(path)
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        with open(path, "r+b") as f:
            f.seek(1)
            f.write(pid.encode())
            f.truncate()
        return lock

    def test_the_resume_list_and_sessions_mark_only_the_open_one(self):
        self.session("work", "q", "a", age=60)
        self.session("old", "q", "a", age=7200)
        lock = self.open_in_terminal("work")
        listing = self.say("!resume")
        self.assertIn("1. @work: chat, 1 minute ago (open in a terminal)", listing)
        self.assertNotIn("@old: chat, 2 hours ago (open", listing)
        self.assertIn("old, work (open in a terminal)", self.say("!sessions"))
        lock.release()
        self.assertNotIn("open in a terminal", self.say("!resume"))
        self.assertNotIn("open in a terminal", self.say("!sessions"))

    def test_a_session_the_chat_itself_is_answering_in_is_not_called_a_terminal(self):
        import os as _os
        self.session("work", "q", "a")
        path = session_lock_path(self.router.workspace("work"))
        lock = AgentLock(path)
        self.assertTrue(lock.acquire())       # this process, like the bridge answering a message
        self.addCleanup(lock.release)
        self.assertEqual(AgentLock.holder(path), _os.getpid())
        self.assertNotIn("open in a terminal", self.say("!resume"))

    def test_asking_for_the_list_does_not_create_folders(self):
        self.session("work", "q", "a")
        before = sorted(os.listdir(self.router.workspace("work")))
        self.say("!resume")
        self.say("!sessions")
        self.assertEqual(sorted(os.listdir(self.router.workspace("work"))), before)


class SwitchTests(Base):
    def test_switch_by_name_shows_a_recap_and_sets_the_current_session(self):
        self.session("work", "fix the failing test", "Done: it passes now.")
        self.session("other", "hello", "hi")
        self.assertEqual(self.store.last, "other")
        text = self.say("!resume work")
        self.assertEqual(self.store.last, "work")
        self.assertIn("Switched to @work (chat mode (no tools))", text)
        self.assertIn("Last question: fix the failing test", text)
        self.assertIn("Last answer: Done: it passes now.", text)

    def test_the_at_sign_and_capitals_do_not_matter(self):
        self.session("work", "q", "a")
        self.session("other", "q", "a")
        self.say("!RESUME @Work")
        self.assertEqual(self.store.last, "work")

    def test_switch_by_number_uses_the_list_that_was_shown(self):
        self.session("one", "q1", "a1", age=300)
        self.session("two", "q2", "a2", age=100)
        self.say("!resume")                # shows two, one
        self.session("three", "q3", "a3")  # a newer session appears after the list was shown
        self.say("!resume 2")
        self.assertEqual(self.store.last, "one")

    def test_a_number_needs_a_list_first_and_must_be_in_range(self):
        self.session("one", "q", "a")
        self.assertIn("Send !resume first", self.say("!resume 1"))
        self.say("!resume")
        self.assertIn("no number 5", self.say("!resume 5"))
        self.assertIn("no number 0", self.say("!resume 0"))

    def test_a_session_named_with_digits_wins_over_the_number(self):
        self.session("2", "q", "a")
        self.session("x", "q", "a")
        self.say("!resume")
        self.say("!resume 2")
        self.assertEqual(self.store.last, "2")

    def test_unknown_name_lists_the_real_ones(self):
        self.session("work", "q", "a")
        text = self.say("!resume nope")
        self.assertIn("don't know a session called 'nope'", text)
        self.assertIn("@work", text)

    def test_extra_words_get_a_usage_line_and_change_nothing(self):
        self.session("work", "q", "a")
        self.session("other", "q", "a")
        self.assertIn("Usage", self.say("!resume work and more"))
        self.assertEqual(self.store.last, "other")

    def test_a_name_with_only_a_mode_or_model_has_no_conversation_yet(self):
        self.store.set_model("fresh", "opus")
        text = self.say("!resume fresh")
        self.assertIn("no conversation yet", text)
        self.assertEqual(self.store.last, "fresh")

    def test_no_saved_chat_falls_back_to_claudes_own_file_for_its_own_session(self):
        sid = ID_A
        folder = os.path.join(self.root, "-Users-me-app")
        os.makedirs(folder)
        with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write('{"type":"user","message":{"content":"older question"},"cwd":"/Users/me/app"}\n'
                    '{"type":"assistant","message":{"content":[{"type":"text","text":"older answer"}]}}\n')
        self.store.put("old", "claude-cli", sid)  # no history.json for it
        text = self.say("!resume old")
        self.assertIn("Last question: older question", text)
        self.assertIn("Last answer: older answer", text)

    def test_no_preview_at_all_is_said_plainly(self):
        self.store.put("blank", "claude-cli", ID_B)
        self.assertIn("no saved preview", self.say("!resume blank"))

    def test_the_recap_masks_keys(self):
        self.session("k", "q", "your key is sk-ant-oat01-" + "zyxwvuts" * 4)
        self.assertNotIn("zyxwvuts", self.say("!resume k"))

    def test_a_whole_id_of_one_of_our_own_sessions_switches_to_it(self):
        self.session("work", "q", "a", sid=ID_A)
        self.session("other", "q", "a", sid=ID_B)
        self.say(f"!resume {ID_A}")
        self.assertEqual(self.store.last, "work")
        self.say(f"!resume {ID_B[:8]}")
        self.assertEqual(self.store.last, "other")

    def test_the_mode_is_kept_and_shown(self):
        self.session("work", "q", "a")
        self.store.set_mode("work", "default")  # stored, but this router has stream mode off
        self.assertIn("chat mode", self.say("!resume work"))


class PlainWordsTests(Base):
    def test_resume_plus_a_session_name_is_the_same_as_the_command(self):
        self.session("work", "q", "a")
        self.session("other", "q", "a")
        self.assertIn("Switched to @work", self.say("resume work"))
        self.assertEqual(self.backend.calls, [])

    def test_a_sentence_that_starts_with_resume_is_an_ordinary_message(self):
        self.session("work", "q", "a")
        self.say("resume writing my CV")
        self.say("resume")
        self.say("resume work please")
        self.say("resume nothing")
        self.assertEqual(len(self.backend.calls), 4)

    def test_resume_plus_a_whole_session_id_counts_as_the_command(self):
        self.session("work", "q", "a", sid=ID_A)
        self.session("other", "q", "a", sid=ID_B)
        self.say(f"resume {ID_A}")
        self.assertEqual(self.store.last, "work")

    def test_the_command_does_not_catch_words_that_only_start_the_same(self):
        self.say("!resumefoo")
        self.assertEqual(len(self.backend.calls), 1)


if __name__ == "__main__":
    unittest.main()
