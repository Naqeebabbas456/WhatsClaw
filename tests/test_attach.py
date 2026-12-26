import os
import queue
import shutil
import socket
import tempfile
import threading
import time
import unittest

from whatsclaw import attach as A
from whatsclaw import config as C
from whatsclaw import livesocket as L
from whatsclaw.hub import Hub

UNIX = hasattr(socket, "AF_UNIX")


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Tty:
    def isatty(self):
        return True


class Args:
    """`name` is what cmd_detach reads (an agent); `session` and `agent` are what cmd_attach reads."""

    def __init__(self, name=None, quiet=False, replay=20, session=None, agent=None):
        self.name, self.quiet, self.replay, self.session, self.agent = name, quiet, replay, session, agent


def event(kind, source, text, t=0):
    return {"seq": 1, "time": t, "kind": kind, "source": source, "session": "work", "text": text}


class FormatTests(unittest.TestCase):
    def test_each_kind_reads_clearly(self):
        self.assertIn("you (phone): hi", A.format_event(event("message", "phone", "hi"), stamp=False))
        self.assertIn("you (terminal): hi", A.format_event(event("message", "terminal", "hi"), stamp=False))
        self.assertIn("agent", A.format_event(event("reply", "agent", "ok"), stamp=False))
        self.assertIn("ls -la", A.format_event(event("tool", "agent", "Bash: ls -la"), stamp=False))
        self.assertIn("yes / no / always", A.format_event(event("approval", "agent", "\U0001F510 #1 wants to run it"), stamp=False))
        self.assertIn("\u2139", A.format_event(event("notice", "system", "x"), stamp=False))

    def test_a_multi_line_reply_is_indented_under_its_first_line(self):
        text = A.format_event(event("reply", "agent", "line one\nline two\nline three"), stamp=False)
        lines = text.split("\n")
        self.assertTrue(lines[0].endswith("line one"))
        self.assertTrue(all(ln.startswith("   ") for ln in lines[1:]))

    def test_the_time_is_shown_by_default(self):
        self.assertRegex(A.format_event(event("reply", "agent", "ok", t=time.time())), r"^\d\d:\d\d ")

    def test_missing_fields_do_not_break_it(self):
        self.assertIsInstance(A.format_event({}), str)


class Home:
    """A temporary WhatsClaw home with one or two agents, and a way to make a live server for one."""

    def __init__(self, extra=""):
        self.path = tempfile.mkdtemp(prefix="wc")
        with open(os.path.join(self.path, "config.toml"), "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "work"\ntoken_env = "WC_TEST_KEY_A"\n' + extra)
        self.env = {"HOME": self.path}

    def second_agent(self):
        with open(os.path.join(self.path, "config.toml"), "a", encoding="utf-8") as f:
            f.write('\n[[agent]]\nname = "home"\ntoken_env = "WC_TEST_KEY_B"\n')

    def agent_dir(self, name="work"):
        return C.agent_dir(self.path, name)

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


class GuardAndChoiceTests(unittest.TestCase):
    def setUp(self):
        self.home = Home()
        self.out = []

    def tearDown(self):
        self.home.cleanup()

    def attach(self, args=None, env=None, stdin=None, stdout=None, **kw):
        return A.cmd_attach(args or Args(), self.home.path, out=self.out.append, env=env if env is not None else {},
                            stdin=stdin or Tty(), stdout=stdout or Tty(), ancestors=lambda: [], **kw)

    def test_an_agent_is_refused(self):
        self.assertEqual(self.attach(env={"WHATSCLAW_AGENT": "1"}), 2)
        self.assertIn("can't be run by an agent", self.out[0])

    def test_without_a_real_terminal_it_is_refused(self):
        class NoTty:
            def isatty(self):
                return False

        self.assertEqual(self.attach(stdin=NoTty()), 2)
        self.assertIn("real terminal", self.out[0])

    def test_inside_a_running_whatsclaw_it_is_refused(self):
        code = A.cmd_attach(Args(), self.home.path, out=self.out.append, env={}, stdin=Tty(), stdout=Tty(),
                            ancestors=lambda: ["/usr/bin/python3 -m whatsclaw run"])
        self.assertEqual(code, 2)
        self.assertIn("inside a running WhatsClaw", self.out[0])

    def test_an_unknown_agent_name_lists_the_real_ones(self):
        self.assertEqual(self.attach(Args(agent="nobody")), 1)
        self.assertIn("work", self.out[0])

    def test_two_agents_need_a_name(self):
        self.home.second_agent()
        self.assertEqual(self.attach(Args()), 1)
        self.assertIn("whatsclaw attach NAME", self.out[0])

    def test_a_turned_off_agent_says_so(self):
        self.home.cleanup()
        self.home = Home("live_socket = false\n")
        self.assertEqual(self.attach(), 1)
        self.assertIn("turned off", self.out[0])

    def test_when_whatsclaw_is_not_running_it_says_how_to_start_it(self):
        def not_running(*a, **k):
            raise L.LiveError("WhatsClaw isn't running for this agent. Start it first with: whatsclaw run")

        self.assertEqual(self.attach(client_factory=not_running), 1)
        self.assertIn("whatsclaw run", self.out[0])

    def test_detach_when_nothing_is_running_is_not_an_error(self):
        def not_running(*a, **k):
            raise L.LiveError("WhatsClaw isn't running for this agent. Start it first with: whatsclaw run")

        out = []
        code = A.cmd_detach(Args(), self.home.path, out=out.append, env={}, client_factory=not_running)
        self.assertEqual(code, 0)
        self.assertIn("Nothing is attached", out[0])


class Script:
    """Typed input for cmd_attach: lines, or the exceptions Ctrl+D and Ctrl+C raise."""

    def __init__(self):
        self.q = queue.Queue()

    def put(self, item):
        self.q.put(item)

    def __call__(self):
        item = self.q.get(timeout=10)
        if isinstance(item, BaseException) or (isinstance(item, type) and issubclass(item, BaseException)):
            raise item
        return item


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class LiveSessionTests(unittest.TestCase):
    def setUp(self):
        self.home = Home()
        self.hub = Hub()
        self.said, self.stops, self.audit = [], [], []
        self.server = L.LiveServer(self.home.agent_dir(), self.hub, agent="work",
                                   on_say=lambda t, q: self.said.append((t, q)), on_stop=lambda: self.stops.append(1),
                                   audit=self.audit.append)
        ok, why = self.server.start()
        self.assertTrue(ok, why)
        self.out, self.screen = [], []
        self.script = Script()
        self.result = {}

    def tearDown(self):
        self.script.put(EOFError)  # let a still-waiting attach finish
        if getattr(self, "thread", None):
            self.thread.join(5)
        self.server.stop()
        self.home.cleanup()

    def start(self, args=None):
        def run():
            self.result["code"] = A.cmd_attach(args or Args(), self.home.path, out=self.out.append, env={}, stdin=Tty(),
                                               stdout=Tty(), ancestors=lambda: [], read_line=self.script,
                                               write=self.screen.append)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.assertTrue(wait_for(lambda: self.server.clients == 1))

    def shown(self):
        return "".join(self.screen)

    def test_attach_shows_the_backlog_and_live_events(self):
        self.hub.publish("message", "phone", "earlier from the phone", "work")
        self.start()
        self.assertTrue(wait_for(lambda: "earlier from the phone" in self.shown()))
        self.hub.publish("reply", "agent", "a live answer", "work")
        self.assertTrue(wait_for(lambda: "a live answer" in self.shown()))

    def test_typing_sends_to_the_session(self):
        self.start()
        self.script.put("hello agent")
        self.assertTrue(wait_for(lambda: self.said == [("hello agent", False)]))

    def test_quiet_is_passed_on(self):
        self.start(Args(quiet=True))
        self.script.put("secret thing")
        self.assertTrue(wait_for(lambda: self.said == [("secret thing", True)]))
        self.assertIn("quiet", self.out[0])

    def test_blank_lines_are_ignored_and_help_works(self):
        self.start()
        self.script.put("   ")
        self.script.put("/help")
        self.assertTrue(wait_for(lambda: "/detach" in self.shown()))
        self.assertEqual(self.said, [])

    def test_ctrl_c_stops_the_task_but_stays_attached(self):
        self.start()
        self.script.put(KeyboardInterrupt)
        self.assertTrue(wait_for(lambda: self.stops))
        self.assertEqual(self.server.clients, 1)
        self.assertTrue(self.thread.is_alive())

    def test_stop_command_does_the_same(self):
        self.start()
        self.script.put("/stop")
        self.assertTrue(wait_for(lambda: self.stops))
        self.assertEqual(self.server.clients, 1)

    def test_ctrl_d_detaches_and_leaves_the_session_alone(self):
        self.start()
        self.script.put(EOFError)
        self.thread.join(5)
        self.assertEqual(self.result["code"], 0)
        self.assertTrue(wait_for(lambda: self.server.clients == 0))
        self.assertIn("The session keeps running", self.out[-1])
        self.assertEqual((self.said, self.stops), ([], []))  # leaving sent nothing to the agent

    def test_slash_detach_leaves_too(self):
        self.start()
        self.script.put("/detach")
        self.thread.join(5)
        self.assertEqual(self.result["code"], 0)
        self.assertTrue(wait_for(lambda: self.server.clients == 0))
        self.assertEqual(self.said, [])

    def test_detach_from_the_phone_closes_the_window_with_a_reason(self):
        self.start()
        self.server.detach_all("detached from the phone")
        self.assertTrue(wait_for(lambda: "detached from the phone" in self.shown()))
        self.script.put("")  # the user presses Enter, as the message says
        self.thread.join(5)
        self.assertEqual(self.result["code"], 0)

    def test_whatsclaw_stopping_is_announced_in_the_window(self):
        self.start()
        self.server.stop()
        self.assertTrue(wait_for(lambda: "WhatsClaw stopped" in self.shown()))

    def test_the_detach_command_disconnects_every_terminal(self):
        self.start()
        out = []
        code = A.cmd_detach(Args(), self.home.path, out=out.append, env={})
        self.assertEqual(code, 0)
        self.assertEqual(out, ["Detached 1 terminal. The session keeps running."])
        self.assertTrue(wait_for(lambda: self.server.clients == 0))

    def test_the_detach_command_with_nothing_attached(self):
        out = []
        A.cmd_detach(Args(), self.home.path, out=out.append, env={})
        self.assertEqual(out, ["No terminal was attached."])


if __name__ == "__main__":
    unittest.main()
