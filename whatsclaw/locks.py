"""One WhatsClaw process per agent.

WhatsApp allows one poller per key: a second one replaces the first (HTTP 409), and the two then
knock each other off forever. Each running agent therefore holds an OS-level lock on a file in its
data folder. The lock disappears by itself if the process dies, so there is never a stale lock to
clean up. `whatsclaw list --agents` uses the same lock to show which agents are running.
"""
import os
import time

try:
    import fcntl  # macOS / Linux
except ImportError:  # pragma: no cover
    fcntl = None
try:
    import msvcrt  # Windows
except ImportError:
    msvcrt = None


class AgentLock:
    def __init__(self, path):
        self.path, self.fd = path, None

    def acquire(self, wait=0.0):
        """Take the lock. Retries for `wait` seconds (covers a moment where `whatsclaw list` peeks)."""
        deadline = time.monotonic() + wait
        while True:
            if self._try():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def _try(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:  # Windows locks a byte range, which must exist
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\n")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            os.close(fd)
            return False
        os.lseek(fd, 1, os.SEEK_SET)  # byte 0 is the Windows lock; the owner's pid is written after it
        os.ftruncate(fd, 1)
        os.write(fd, str(os.getpid()).encode())
        self.fd = fd
        return True

    def release(self):
        if self.fd is None:
            return
        try:
            if fcntl:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            else:
                os.lseek(self.fd, 0, os.SEEK_SET)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            os.close(self.fd)
            self.fd = None

    @staticmethod
    def holder(path):
        """The pid written by whoever holds (or last held) the lock, or None."""
        try:
            with open(path, "rb") as f:
                f.seek(1)
                return int(f.read().strip() or 0) or None
        except (OSError, ValueError):
            return None


SESSION_LOCK_NAME = ".terminal.lock"


def session_lock_path(workspace):
    """The lock file of one session, in its working folder. The bridge holds it while it answers a message in that
    session, and `whatsclaw start` holds it for as long as the terminal has the session open, so two programs never
    write to one Claude session at once (that corrupts it). Same mechanism as the agent lock, so it works on Windows."""
    return os.path.join(workspace, SESSION_LOCK_NAME)


def is_running(path):
    """True if another process currently holds the lock at `path`."""
    if not os.path.exists(path):
        return False
    lock = AgentLock(path)
    if lock.acquire():
        lock.release()
        return False
    return True
