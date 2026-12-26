import json
import os
import shutil
import socket
import stat
import tempfile
import time
import unittest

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


def next_event(client, kinds=("event",), limit=20):
    for _ in range(limit):
        msg = client.read()
        if msg is None:
            return None
        if any(k in msg for k in kinds):
            return msg
    return None


class AvailabilityTests(unittest.TestCase):
    def test_a_path_too_long_for_a_unix_socket_is_explained(self):
        if not UNIX:
            self.skipTest("no Unix sockets")
        ok, why = L.available("/" + "a" * 120)
        self.assertFalse(ok)
        self.assertIn("too long", why)

    def test_without_unix_sockets_the_reason_says_so(self):
        real = getattr(socket, "AF_UNIX", None)
        if real is None:
            ok, why = L.available()
            self.assertFalse(ok)
            self.assertIn("macOS and Linux", why)
            return
        del socket.AF_UNIX
        try:
            ok, why = L.available()
        finally:
            socket.AF_UNIX = real
        self.assertFalse(ok)
        self.assertIn("macOS and Linux", why)


@unittest.skipUnless(UNIX, "needs Unix sockets (macOS and Linux)")
class ServerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wc")
        self.hub = Hub()
        self.said, self.stops, self.audit = [], [], []
        self.server = L.LiveServer(self.dir, self.hub, agent="work", on_say=lambda t, q: self.said.append((t, q)),
                                   on_stop=lambda: self.stops.append(1), audit=self.audit.append)
        ok, why = self.server.start()
        self.assertTrue(ok, why)
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.server.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def connect(self, **hello):
        c = L.LiveClient(self.dir, **hello)
        self.clients.append(c)
        return c

    # -- files and login -----------------------------------------------------
    def test_the_socket_and_token_are_owner_only(self):
        for path in (self.server.sock_path, self.server.token_path):
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode & 0o077, 0, f"{path} is {oct(mode)}")

    def test_the_token_changes_on_every_start(self):
        first = self.server.token
        self.server.stop()
        again = L.LiveServer(self.dir, self.hub, agent="work")
        self.assertTrue(again.start()[0])
        try:
            self.assertNotEqual(first, again.token)
        finally:
            again.stop()
        self.server = L.LiveServer(self.dir, self.hub)  # tearDown stops this one

    def test_stopping_removes_both_files(self):
        self.server.stop()
        self.assertFalse(os.path.exists(self.server.sock_path))
        self.assertFalse(os.path.exists(self.server.token_path))

    def test_a_wrong_token_is_refused(self):
        s = socket.socket(socket.AF_UNIX)
        s.connect(self.server.sock_path)
        s.sendall(b'{"hello": "wrong"}\n')
        self.assertIn(b"not allowed", s.recv(200))
        s.close()
        self.assertEqual(self.server.clients, 0)

    def test_garbage_instead_of_a_hello_is_refused(self):
        for junk in (b"hello\n", b"[1,2]\n", b'{"hello": 5}\n', b"\n"):
            s = socket.socket(socket.AF_UNIX)
            s.connect(self.server.sock_path)
            s.sendall(junk)
            self.assertIn(b"not allowed", s.recv(200))
            s.close()

    def test_a_connection_that_says_nothing_is_dropped(self):
        old = L.HELLO_SECONDS
        L.HELLO_SECONDS = 0.2
        try:
            s = socket.socket(socket.AF_UNIX)
            s.connect(self.server.sock_path)
            self.assertIn(b"not allowed", s.recv(200))
            s.close()
        finally:
            L.HELLO_SECONDS = old

    def test_no_token_file_means_it_is_not_running(self):
        os.remove(self.server.token_path)
        with self.assertRaises(L.LiveError) as cm:
            L.LiveClient(self.dir)
        self.assertIn("whatsclaw run", str(cm.exception))

    def test_a_dead_socket_means_it_is_not_running(self):
        self.server.stop()
        with open(self.server.token_path, "w") as f:
            f.write("x")
        with self.assertRaises(L.LiveError):
            L.LiveClient(self.dir)

    # -- the live view ---------------------------------------------------------
    def test_attach_replays_the_backlog_then_streams_live(self):
        for i in range(3):
            self.hub.publish("message", "phone", f"old {i}", "work")
        c = self.connect(replay=2)
        self.assertEqual(c.hello["agent"], "work")
        self.assertEqual([next_event(c)["event"]["text"] for _ in range(2)], ["old 1", "old 2"])
        self.hub.publish("reply", "agent", "fresh", "work")
        self.assertEqual(next_event(c)["event"]["text"], "fresh")

    def test_two_terminals_both_see_everything(self):
        a, b = self.connect(replay=0), self.connect(replay=0)
        self.assertTrue(wait_for(lambda: self.server.clients == 2))
        self.hub.publish("tool", "agent", "ls -la", "work")
        self.assertEqual(next_event(a)["event"]["text"], "ls -la")
        self.assertEqual(next_event(b)["event"]["text"], "ls -la")

    def test_say_reaches_the_callback_with_the_quiet_flag(self):
        c = self.connect(quiet=True)
        c.send({"say": "run the tests"})
        self.assertTrue(wait_for(lambda: self.said))
        self.assertEqual(self.said, [("run the tests", True)])
        d = self.connect()
        d.send({"say": "hello"})
        self.assertTrue(wait_for(lambda: len(self.said) == 2))
        self.assertEqual(self.said[1], ("hello", False))

    def test_blank_and_odd_messages_are_ignored(self):
        c = self.connect()
        for obj in ({"say": "   "}, {"say": 5}, {"unknown": 1}):
            c.send(obj)
        c.sock.sendall(b"not json\n[1]\n")
        c.send({"say": "real"})
        self.assertTrue(wait_for(lambda: self.said))
        self.assertEqual(self.said, [("real", False)])

    def test_stop_calls_the_stop_callback(self):
        c = self.connect()
        c.send({"stop": True})
        self.assertTrue(wait_for(lambda: self.stops))

    def test_a_too_long_line_is_refused_and_the_terminal_dropped(self):
        c = self.connect()
        c.sock.sendall(b"x" * (L.MAX_LINE + 10))
        self.assertTrue(wait_for(lambda: self.server.clients == 0))
        self.assertEqual(self.said, [])

    # -- leaving ------------------------------------------------------------------
    def test_detach_drops_only_that_terminal(self):
        a, b = self.connect(), self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 2))
        a.send({"detach": True})
        self.assertTrue(wait_for(lambda: self.server.clients == 1))
        self.hub.publish("reply", "agent", "still here", "work")
        self.assertEqual(next_event(b)["event"]["text"], "still here")

    def test_a_closed_terminal_is_dropped_quietly(self):
        c = self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 1))
        c.close()
        self.assertTrue(wait_for(lambda: self.server.clients == 0))

    def test_detach_all_from_the_server_says_why(self):
        a, b = self.connect(), self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 2))
        self.assertEqual(self.server.detach_all("detached from the phone"), 2)
        self.assertEqual(next_event(a, ("bye",))["bye"], "detached from the phone")
        self.assertEqual(next_event(b, ("bye",))["bye"], "detached from the phone")
        self.assertEqual(self.server.clients, 0)

    def test_detach_all_command_from_another_terminal(self):
        a = self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 1))
        other = L.LiveClient(self.dir, detach_all=True)
        self.clients.append(other)
        self.assertEqual(other.hello["detached"], 1)
        self.assertIn("detached", next_event(a, ("bye",))["bye"])

    def test_status_counts_terminals_without_attaching(self):
        self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 1))
        probe = L.LiveClient(self.dir, status=True)
        self.clients.append(probe)
        self.assertEqual(probe.hello["listeners"], 1)
        self.assertEqual(self.server.clients, 1)

    def test_stopping_the_server_tells_every_terminal(self):
        a = self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == 1))
        self.server.stop()
        got = []
        for _ in range(10):
            msg = a.read()
            if msg is None:
                break
            got.append(msg)
        self.assertTrue(any("WhatsClaw stopped" in json.dumps(m) for m in got), got)

    def test_attaching_never_changes_the_session_or_the_feed(self):
        before = self.hub.recent(50)
        c = self.connect()
        c.send({"detach": True})
        self.assertTrue(wait_for(lambda: self.server.clients == 0))
        self.assertEqual(self.hub.recent(50), before)

    # -- limits and records ---------------------------------------------------------
    def test_too_many_terminals_are_refused(self):
        for _ in range(L.MAX_CLIENTS):
            self.connect()
        self.assertTrue(wait_for(lambda: self.server.clients == L.MAX_CLIENTS))
        with self.assertRaises(L.LiveError) as cm:
            L.LiveClient(self.dir)
        self.assertIn("too many", str(cm.exception))

    def test_the_audit_notes_attach_and_detach_but_never_message_text(self):
        c = self.connect()
        c.send({"say": "my secret plan"})
        self.assertTrue(wait_for(lambda: self.said))
        c.send({"detach": True})
        self.assertTrue(wait_for(lambda: "terminal detached" in self.audit))
        self.assertIn("terminal attached", self.audit)
        self.assertNotIn("secret", " ".join(self.audit))

    def test_a_leftover_socket_file_from_a_crash_is_replaced(self):
        self.server.stop()
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(self.server.sock_path)
        stale.close()  # a file with nobody listening
        again = L.LiveServer(self.dir, self.hub)
        try:
            self.assertTrue(again.start()[0])
        finally:
            again.stop()
        self.server = L.LiveServer(self.dir, self.hub)

    def test_a_second_server_will_not_steal_a_live_socket(self):
        other = L.LiveServer(self.dir, self.hub)
        with self.assertRaises(RuntimeError):
            other.start()


if __name__ == "__main__":
    unittest.main()
