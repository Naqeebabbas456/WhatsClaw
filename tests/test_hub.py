import os
import shutil
import tempfile
import unittest

from whatsclaw import config as C
from whatsclaw import hub, manage
from whatsclaw.locks import AgentLock, session_lock_path
from whatsclaw.sessions import SessionStore

ID = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"


class Args:
    def __init__(self, **kw):
        self.agents, self.agent = False, None
        self.__dict__.update(kw)


class Base(unittest.TestCase):
    CONFIG = '[[agent]]\nname = "work"\ntoken_env = "WC_TEST_A"\n[[agent]]\nname = "sales"\ntoken_env = "WC_TEST_B"\n'

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wch")
        with open(os.path.join(self.home, "config.toml"), "w", encoding="utf-8") as f:
            f.write(self.CONFIG)
        self.projects = os.path.join(self.home, "claude", "projects")
        self.out = []

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def data(self, agent):
        return C.agent_dir(self.home, agent)

    def store(self, agent="work"):
        return SessionStore(os.path.join(self.data(agent), "sessions.json"))

    def conversation(self, sid):
        folder = os.path.join(self.projects, "-some-folder")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write('{"type":"user"}\n')

    def listing(self, **kw):
        self.out.clear()
        code = manage.cmd_list(Args(**kw), self.home, out=self.out.append, env={"CLAUDE_CONFIG_DIR": os.path.dirname(self.projects)}, now=10_000)
        return code, "\n".join(self.out)


class RowTests(Base):
    def test_sessions_of_every_agent_come_newest_first_with_mode_and_model(self):
        a = self.store("work")
        a.clock = lambda: 9000
        a.put("cv", "claude-cli", ID)
        a.set_model("cv", "opus")
        b = self.store("sales")
        b.clock = lambda: 9900
        b.put("leads", "claude-cli", ID2)
        code, text = self.listing()
        self.assertEqual(code, 0)
        lines = text.splitlines()
        rows = [l for l in lines if l.split() and l.split()[0] in ("cv", "leads")]
        self.assertEqual([r.split()[0] for r in rows], ["leads", "cv"])
        self.assertIn("opus", rows[1])
        self.assertIn("sonnet", rows[0])
        self.assertIn("work", rows[1])
        self.assertIn("sales", rows[0])
        self.assertIn("chat", rows[0])           # a session nobody switched is in plain chat mode
        self.assertIn("16 minutes ago", rows[1])  # 10_000 - 9000 = 1000 s
        self.assertIn("idle", rows[0])

    def test_one_agent_can_be_picked_and_an_unknown_one_is_refused(self):
        self.store("work").put("cv", "claude-cli", ID)
        self.store("sales").put("leads", "claude-cli", ID2)
        _, text = self.listing(agent="sales")
        self.assertIn("leads", text)
        self.assertNotIn("cv ", text)
        code, text = self.listing(agent="nobody")
        self.assertEqual(code, 1)
        self.assertIn("no agent called 'nobody'", text)

    def test_no_sessions_says_how_to_start_one(self):
        code, text = self.listing()
        self.assertEqual(code, 0)
        self.assertIn("No sessions yet", text)
        self.assertIn("whatsclaw start NAME", text)

    def test_the_agents_line_comes_first_and_points_to_the_agents_table(self):
        _, text = self.listing()
        self.assertTrue(text.startswith("Agents: work (stopped), sales (stopped)"))
        self.assertIn("whatsclaw list --agents", text.splitlines()[0])

    def test_the_agents_table_is_still_there(self):
        self.store("work").put("cv", "claude-cli", ID)
        code, text = self.listing(agents=True)
        self.assertEqual(code, 0)
        self.assertIn("ACCOUNT", text)
        self.assertIn("BACKEND", text)

    def test_listing_changes_nothing_and_creates_no_folders(self):
        self.store("work").put("cv", "claude-cli", ID)
        before = sorted(os.listdir(self.data("work")))
        self.listing()
        self.assertEqual(sorted(os.listdir(self.data("work"))), before)


class StateTests(Base):
    def hold(self, agent, name):
        lock = AgentLock(session_lock_path(hub.workspace(self.data(agent), name)))
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        return lock

    def test_a_session_held_by_another_program_is_open_in_a_terminal(self):
        self.store("work").put("cv", "claude-cli", ID)
        os.makedirs(hub.workspace(self.data("work"), "cv"))
        self.assertEqual(hub.state_of(self.data("work"), "cv"), hub.IDLE)
        lock = self.hold("work", "cv")
        # the lock is held by this very process, so this is a terminal: the bridge's lock file holds another pid
        with open(os.path.join(self.data("work"), "run.lock"), "wb") as f:
            f.write(b"\n999999")
        self.assertEqual(hub.state_of(self.data("work"), "cv"), hub.IN_TERMINAL)
        lock.release()
        self.assertEqual(hub.state_of(self.data("work"), "cv"), hub.IDLE)

    def test_a_session_held_by_the_bridge_is_answering_in_the_chat(self):
        self.store("work").put("cv", "claude-cli", ID)
        os.makedirs(hub.workspace(self.data("work"), "cv"))
        self.hold("work", "cv")
        bridge = AgentLock(os.path.join(self.data("work"), "run.lock"))
        self.assertTrue(bridge.acquire())  # same process id as the session lock, as in the real bridge
        self.addCleanup(bridge.release)
        self.assertEqual(hub.state_of(self.data("work"), "cv"), hub.IN_CHAT)


class UnsavedTests(Base):
    def test_a_crashed_window_with_a_conversation_shows_as_not_saved(self):
        self.store("work").set_pending("lost", ID)
        self.conversation(ID)
        code, text = self.listing()
        self.assertIn("lost", text)
        self.assertIn("not saved", text)
        self.assertIn("whatsclaw resume NAME", text)

    def test_a_pending_name_with_no_conversation_is_not_shown(self):
        self.store("work").set_pending("empty", ID)
        _, text = self.listing()
        self.assertNotIn("empty", text)


class TableTests(unittest.TestCase):
    def test_columns_line_up_and_a_missing_time_reads_a_while_ago(self):
        rows = [hub.Row("a", "work", "claude-cli", "chat", "sonnet", None, hub.IDLE),
                hub.Row("longer-name", "sales", "claude-cli", "plan", "opus", 100, hub.IN_TERMINAL)]
        lines = hub.table(rows, now=100)
        self.assertEqual(lines[0].split()[:3], ["NAME", "AGENT", "MODE"])
        self.assertIn("a while ago", lines[1])
        self.assertIn("just now", lines[2])
        self.assertEqual(lines[1].index("work"), lines[2].index("sales"))


if __name__ == "__main__":
    unittest.main()
