import os
import subprocess
import sys
import tempfile
import time
import unittest

from whatsclaw.locks import AgentLock, is_running, session_lock_path

HOLD = """
import sys, time
from whatsclaw.locks import AgentLock
lock = AgentLock(sys.argv[1])
assert lock.acquire()
print("locked", flush=True)
time.sleep(60)
"""


class LockTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "a", "run.lock")

    def tearDown(self):
        self.dir.cleanup()

    def test_second_lock_on_the_same_file_is_refused_until_released(self):
        a, b = AgentLock(self.path), AgentLock(self.path)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()

    def test_holder_pid_is_recorded(self):
        a = AgentLock(self.path)
        a.acquire()
        self.assertEqual(AgentLock.holder(self.path), os.getpid())
        a.release()

    def test_acquire_can_wait_for_a_brief_holder(self):
        a, b = AgentLock(self.path), AgentLock(self.path)
        a.acquire()
        import threading
        threading.Timer(0.2, a.release).start()
        self.assertTrue(b.acquire(wait=2))
        b.release()

    def test_is_running_does_not_disturb_the_lock(self):
        self.assertFalse(is_running(self.path))  # no file yet
        a = AgentLock(self.path)
        a.acquire()
        self.assertTrue(is_running(self.path))
        a.release()
        self.assertFalse(is_running(self.path))

    def test_lock_in_another_process_and_released_when_that_process_dies(self):
        child = subprocess.Popen([sys.executable, "-c", HOLD, self.path], stdout=subprocess.PIPE,
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            self.assertEqual(child.stdout.readline().strip(), b"locked")
            self.assertTrue(is_running(self.path))
            self.assertFalse(AgentLock(self.path).acquire())
            self.assertEqual(AgentLock.holder(self.path), child.pid)
        finally:
            child.kill()  # a crash: no chance to clean up
            child.wait()
            child.stdout.close()
        deadline = time.time() + 5
        while is_running(self.path) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(is_running(self.path))  # no stale lock after a crash
        again = AgentLock(self.path)
        self.assertTrue(again.acquire())
        again.release()


if __name__ == "__main__":
    unittest.main()


class SessionLockTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.work = os.path.join(self.dir.name, "workspaces", "cv")

    def tearDown(self):
        self.dir.cleanup()

    def test_the_lock_lives_in_the_session_folder(self):
        self.assertEqual(os.path.dirname(session_lock_path(self.work)), self.work)

    def test_one_holder_at_a_time_and_it_frees_on_release(self):
        a, b = AgentLock(session_lock_path(self.work)), AgentLock(session_lock_path(self.work))
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()

    def test_a_held_lock_in_another_process_is_seen(self):
        proc = subprocess.Popen([sys.executable, "-c", HOLD, session_lock_path(self.work)], stdout=subprocess.PIPE,
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            self.assertEqual(proc.stdout.readline().strip(), b"locked")
            self.assertTrue(is_running(session_lock_path(self.work)))
        finally:
            proc.kill()
            proc.wait()
        self.assertFalse(is_running(session_lock_path(self.work)))
