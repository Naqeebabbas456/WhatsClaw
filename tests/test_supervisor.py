import threading
import time
import unittest
import unittest.mock

from whatsclaw.bot import Bot
from whatsclaw.config import ConfigError, parse_config
from whatsclaw.supervisor import Supervisor
from whatsclaw.whatsapp import AuthError, PollConflict


def make_cfg(n=3, **defaults):
    agents = [{"name": f"a{i}", "token_env": f"T{i}"} for i in range(n)]
    return parse_config({"defaults": defaults, "agent": agents})


ENV = {"T0": "k0", "T1": "k1", "T2": "k2"}


class FakeBot:
    """run() blocks until stop is set, or does whatever `script` says."""

    def __init__(self, stop, script=None, log=None):
        self.stop, self.script, self.log = stop, script, log

    def run(self):
        if self.script:
            self.script(self)
        self.stop.wait(5)


def wait_for(cond, timeout=3):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def supervisor(cfg, build, **kw):
    lines = []
    kw.setdefault("locks", False)
    sup = Supervisor(cfg, "/nowhere", build=build, transcriber_factory=lambda d, log=None: None, env=ENV,
                     backoff=(0.01, 0.05), out=lines.append, **kw)
    return sup, lines


class SupervisorTests(unittest.TestCase):
    def test_runs_every_agent_in_its_own_thread_and_stops_cleanly(self):
        threads = {}

        def build(agent, defaults, home, **kw):
            threads[agent.name] = threading.current_thread().name
            return FakeBot(kw["stop"])

        sup, lines = supervisor(make_cfg(3), build)
        self.assertEqual(sup.start(), 3)
        self.assertTrue(wait_for(lambda: all(s.state == "running" for s in sup.snapshot().values())))
        self.assertEqual(len(set(threads.values())), 3)
        sup.shutdown()
        sup.wait()
        self.assertTrue(all(s.state == "stopped" for s in sup.snapshot().values()))

    def test_a_crashing_agent_restarts_and_others_are_unaffected(self):
        runs = {"a0": 0}

        def crash_twice(bot):
            runs["a0"] += 1
            if runs["a0"] <= 2:
                raise RuntimeError("boom")

        def build(agent, defaults, home, **kw):
            return FakeBot(kw["stop"], crash_twice if agent.name == "a0" else None)

        sup, lines = supervisor(make_cfg(2), build)
        sup.start()
        self.assertTrue(wait_for(lambda: sup.snapshot()["a0"].state == "running" and sup.snapshot()["a0"].restarts == 2))
        self.assertEqual(sup.snapshot()["a1"].restarts, 0)
        self.assertEqual(sup.snapshot()["a1"].state, "running")
        self.assertTrue(any("[a0] crashed" in l and "boom" in l for l in lines))
        sup.shutdown()
        sup.wait()

    def test_rejected_key_disables_only_that_agent(self):
        def reject(bot):
            raise AuthError("WhatsApp rejected the API key (HTTP 400).")

        def build(agent, defaults, home, **kw):
            return FakeBot(kw["stop"], reject if agent.name == "a1" else None)

        sup, lines = supervisor(make_cfg(3), build)
        sup.start()
        self.assertTrue(wait_for(lambda: sup.snapshot()["a1"].state == "disabled"))
        self.assertEqual(sup.snapshot()["a1"].restarts, 0)  # never retried
        self.assertTrue(wait_for(lambda: sup.snapshot()["a0"].state == "running" and sup.snapshot()["a2"].state == "running"))
        self.assertTrue(any("[a1] DISABLED" in l for l in lines))
        sup.shutdown()
        sup.wait()

    def test_setting_errors_disable_without_retry(self):
        calls = []

        def build(agent, defaults, home, **kw):
            calls.append(agent.name)
            if agent.name == "a0":
                raise ValueError("unknown backend 'nope'")
            return FakeBot(kw["stop"])

        sup, _ = supervisor(make_cfg(2), build)
        sup.start()
        self.assertTrue(wait_for(lambda: sup.snapshot()["a0"].state == "disabled"))
        time.sleep(0.1)
        self.assertEqual(calls.count("a0"), 1)
        sup.shutdown()
        sup.wait()

    def test_missing_key_disables_that_agent_but_not_others(self):
        sup, lines = supervisor(make_cfg(3), lambda a, d, h, **kw: FakeBot(kw["stop"]))
        sup.env = {"T0": "k0", "T2": "k2"}  # T1 missing
        self.assertEqual(sup.start(), 2)
        self.assertEqual(sup.snapshot()["a1"].state, "disabled")
        self.assertIn("T1", sup.snapshot()["a1"].detail)
        sup.shutdown()
        sup.wait()

    def test_two_agents_sharing_a_key_are_caught_before_they_fight(self):
        sup, lines = supervisor(make_cfg(2), lambda a, d, h, **kw: FakeBot(kw["stop"]))
        sup.env = {"T0": "dup-key-4f9a", "T1": "dup-key-4f9a"}
        self.assertEqual(sup.start(), 1)
        self.assertEqual(sup.snapshot()["a1"].state, "disabled")
        self.assertIn("a0", sup.snapshot()["a1"].detail)
        self.assertFalse(any("dup-key-4f9a" in l for l in lines))
        sup.shutdown()
        sup.wait()

    def test_no_runnable_agents_gives_exit_code_1(self):
        sup, _ = supervisor(make_cfg(1), lambda *a, **k: None)
        sup.env = {}
        self.assertEqual(sup.run(), 1)

    def test_exit_code_is_1_when_every_agent_ends_up_disabled(self):
        def reject(bot):
            raise AuthError("bad key")

        sup, _ = supervisor(make_cfg(2), lambda a, d, h, **kw: FakeBot(kw["stop"], reject))
        self.assertEqual(sup.run(), 1)

    def test_exit_code_is_0_when_some_agent_runs_until_stopped(self):
        sup, _ = supervisor(make_cfg(2), lambda a, d, h, **kw: FakeBot(kw["stop"]))
        threading.Timer(0.2, sup.shutdown).start()
        self.assertEqual(sup.run(), 0)

    def test_run_only_named_agents(self):
        sup, _ = supervisor(make_cfg(3), lambda a, d, h, **kw: FakeBot(kw["stop"]))
        sup2 = Supervisor(make_cfg(3), "/x", names=["a2"], locks=False, build=lambda a, d, h, **kw: FakeBot(kw["stop"]),
                          transcriber_factory=lambda d, log=None: None, env=ENV, out=lambda l: None)
        self.assertEqual([a.name for a in sup2.agents], ["a2"])
        with self.assertRaises(ConfigError):
            Supervisor(make_cfg(1), "/x", names=["ghost"])

    def test_log_lines_carry_agent_name_and_never_the_key(self):
        sup, lines = supervisor(make_cfg(1), lambda a, d, h, **kw: FakeBot(kw["stop"], lambda b: b.log("hello")),
                                )
        sup.build = lambda a, d, h, **kw: FakeBot(kw["stop"], lambda b: kw["log"]("hello"))
        sup.start()
        self.assertTrue(wait_for(lambda: any("[a0] hello" == l for l in lines)))
        self.assertFalse(any("k0" in l for l in lines))
        sup.shutdown()
        sup.wait()

    def test_codex_agents_get_a_safety_warning(self):
        cfg = parse_config({"agent": [{"name": "c", "backend": "codex-cli", "token_env": "T0"}]})
        sup, lines = supervisor(cfg, lambda a, d, h, **kw: FakeBot(kw["stop"]))
        sup.start()
        self.assertTrue(any("[c] WARNING: Codex cannot disable" in l for l in lines))
        sup.shutdown()
        sup.wait()

    def test_shared_limiter_caps_concurrent_ai_calls(self):
        sup, _ = supervisor(make_cfg(1, max_parallel=2), lambda *a, **k: None)
        self.assertEqual(sup.limiter._value, 2)
        current, peak, lock = [0], [0], threading.Lock()

        def work():
            with sup.limiter:
                with lock:
                    current[0] += 1
                    peak[0] = max(peak[0], current[0])
                time.sleep(0.03)
                with lock:
                    current[0] -= 1

        ts = [threading.Thread(target=work) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(peak[0], 2)


class LockAndDescribeTests(unittest.TestCase):
    def make(self, home, **kw):
        return Supervisor(make_cfg(2), home, build=lambda a, d, h, **k: FakeBot(k["stop"]),
                          transcriber_factory=lambda d, log=None: None, env=ENV, backoff=(0.01, 0.05),
                          out=kw.pop("out", lambda l: None), **kw)

    def test_a_second_process_cannot_run_the_same_agent(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            first = self.make(home)
            self.assertEqual(first.start(), 2)
            lines = []
            second = self.make(home, out=lines.append, lock_wait=0)
            self.assertEqual(second.start(), 0)  # both agents are locked by `first`
            self.assertEqual(second.snapshot()["a0"].state, "disabled")
            self.assertIn("already running", second.snapshot()["a0"].detail)
            self.assertIn("pid", second.snapshot()["a0"].detail)
            first.shutdown()
            first.wait()
            third = self.make(home)  # the first one released its locks, so now it works
            self.assertEqual(third.start(), 2)
            third.shutdown()
            third.wait()

    def test_describe_lists_agents_and_marks_this_chat(self):
        sup, _ = supervisor(make_cfg(2), lambda a, d, h, **kw: FakeBot(kw["stop"]))
        sup.start()
        self.assertTrue(wait_for(lambda: all(s.state == "running" for s in sup.snapshot().values())))
        text = sup.describe("a1")
        self.assertIn("- a0 (claude-cli): running\n", text + "\n")
        self.assertIn("- a1 (claude-cli): running  <- this chat", text)
        sup.shutdown()
        sup.wait()


class FakeClient:
    def __init__(self, polls):
        self.polls = list(polls)
        self.sent = []

    def poll(self, offset):
        item = self.polls.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def send_text(self, to, text):
        self.sent.append(text)

    def mark_read(self, mid):
        pass


class FakeState:
    offset = None
    owner = None

    def __init__(self):
        self.ids = []

    def seen(self, i):
        return i in self.ids

    def mark(self, i):
        self.ids.append(i)

    def set_owner(self, o):
        self.owner = o

    def set_offset(self, o):
        self.offset = o


class BotRunTests(unittest.TestCase):
    def test_auth_error_stops_the_bot_loop(self):
        bot = Bot(FakeClient([AuthError("bad key")]), None, FakeState(), "/tmp", log=lambda m: None)
        with self.assertRaises(AuthError):
            bot.run()

    def test_poll_conflict_is_logged_and_backed_off_not_fatal(self):
        stop = threading.Event()
        logs = []
        client = FakeClient([PollConflict("another process"), PollConflict("another process")])
        orig = client.poll

        def poll(offset):
            if not client.polls:
                stop.set()
                return None
            return orig(offset)

        client.poll = poll
        bot = Bot(client, None, FakeState(), "/tmp", log=logs.append, stop=stop, conflict_wait=0.01)
        bot.run()
        self.assertEqual(sum("WARNING: another process" in l for l in logs), 2)

    def test_limiter_is_used_around_the_ai_call(self):
        events = []

        class Limiter:
            def __enter__(self):
                events.append("enter")

            def __exit__(self, *a):
                events.append("exit")

        class Router:
            def handle(self, text, files):
                events.append("handle")
                from whatsclaw.router import Reply
                return Reply("ok")

        client = FakeClient([])
        bot = Bot(client, Router(), FakeState(), "/tmp", limiter=Limiter(), log=lambda m: None)
        bot.handle_message({"id": "1", "from": "user:1", "type": "text", "text": {"body": "hi"}}, [])
        self.assertEqual(events, ["enter", "handle", "exit"])
        self.assertEqual(client.sent, ["ok"])


if __name__ == "__main__":
    unittest.main()
