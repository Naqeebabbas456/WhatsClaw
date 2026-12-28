#!/usr/bin/env python3
"""Live check of `whatsclaw start`: run it in a pseudo-terminal against the real `claude`, say something, leave, start it
again, and confirm the conversation was saved and continued. Uses your normal Claude login (haiku, two tiny requests).
Everything it makes, including its entries under ~/.claude/projects and in Claude's prompt history, is deleted at the end.
macOS and Linux only (it needs a pseudo-terminal).

    python3 scripts/live_check_start.py
"""
import json
import os
import pty
import re
import select
import shutil
import signal
import sys
import tempfile
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from whatsclaw import claude_sessions as cs  # noqa: E402
from whatsclaw import config as C  # noqa: E402
from whatsclaw import session_delete as sd  # noqa: E402
from whatsclaw.locks import AgentLock, session_lock_path  # noqa: E402
from whatsclaw.sessions import SessionStore  # noqa: E402

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]")


class Terminal:
    """`whatsclaw start ...` running in a pseudo-terminal, with what it printed collected."""

    def __init__(self, argv, env, cwd):
        self.text, self.status = "", None
        self.pid, self.fd = pty.fork()
        if self.pid == 0:  # the child
            os.chdir(cwd)
            os.execvpe(argv[0], argv, env)
        self.text_at = 0

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end and self.status is None:
            ready, _, _ = select.select([self.fd], [], [], 0.2)
            if ready:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    self._reap(1)
                    break
                self.text += ANSI.sub("", data.decode("utf-8", "replace")).replace("\r", "")
            else:
                self._reap(0)

    def _reap(self, wait):
        if self.status is not None:
            return
        deadline = time.time() + wait
        while True:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.status = os.waitstatus_to_exitcode(status)
                return
            if time.time() >= deadline:
                return
            time.sleep(0.05)

    def wait_for(self, pattern, seconds, since=0):
        end = time.time() + seconds
        while time.time() < end and self.status is None:
            if re.search(pattern, self.text[since:], re.I):
                return True
            self.pump(0.5)
        return bool(re.search(pattern, self.text[since:], re.I))

    def send(self, text):
        try:
            os.write(self.fd, text.encode("utf-8"))
        except OSError:  # the program has already ended
            self._reap(1)

    def ready(self, seconds=60):
        """Wait until Claude Code has drawn its screen. A new folder first asks whether to trust it: say yes."""
        self.wait_for(r"Opening @", seconds)
        end = time.time() + seconds
        answered, settle = False, None
        while time.time() < end and self.status is None:
            self.pump(0.5)
            if not answered and re.search(r"Trust this (folder|repository)", self.text, re.I):
                answered = True
                if re.search(r"❯\s*No", self.text):  # the highlighted answer is "No, exit": move to Yes
                    self.send("\x1b[B")
                    time.sleep(0.3)
                self.send("\r")
                settle = time.time() + 8
            elif settle is None and time.time() > end - seconds + 10:
                settle = time.time()  # no question was asked
            if settle is not None and time.time() >= settle:
                time.sleep(6)  # Claude Code keeps animating while it loads, so wait a fixed moment
                self.pump(0.5)
                return self.status is None
        return False

    def say(self, line):
        """Type a line as a person would, then Enter."""
        for ch in line:
            self.send(ch)
            time.sleep(0.01)
        time.sleep(0.4)
        self.send("\r")

    def leave(self, seconds=30):
        self.say("/exit")
        end = time.time() + seconds
        while self.status is None and time.time() < end:
            self.pump(0.5)
        if self.status is None:
            os.kill(self.pid, signal.SIGKILL)
            self._reap(5)
        return self.status

    def kill(self):
        if self.status is None:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError:
                pass
            self._reap(5)


def forget_trust(base):
    """Remove the 'trusted folder' entries Claude Code added to ~/.claude.json for the throwaway folder. Only when the file
    can be written back exactly as Claude Code writes it; otherwise say which entry to delete by hand."""
    path = os.path.join(os.path.expanduser("~"), ".claude.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        data = json.loads(raw)
    except (OSError, ValueError):
        return
    projects = data.get("projects")
    mine = [k for k in (projects or {}) if os.path.realpath(k).startswith(base) or k.startswith(base)]
    if not mine:
        return
    for key in mine:
        del projects[key]
    indent = 2 if raw.startswith("{\n  ") else None
    if json.dumps(json.loads(raw), indent=indent, ensure_ascii=False).strip() != raw.strip():
        print("note: Claude Code added a trusted-folder entry to ~/.claude.json for", mine[0],
              "- delete that entry under \"projects\" if you like.")
        return
    tmp = path + ".live-check.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=indent, ensure_ascii=False) + ("\n" if raw.endswith("\n") else ""))
    os.replace(tmp, path)


def main():
    if not hasattr(pty, "fork") or sys.platform == "win32":
        print("This check needs a pseudo-terminal (macOS or Linux).")
        return 2
    # A throwaway folder outside any repository. Claude Code asks once whether to trust it, and the check says yes,
    # then removes the entry that adds to ~/.claude.json (see forget_trust).
    base = os.path.realpath(tempfile.mkdtemp(prefix="wc-start-check-"))
    home = os.path.join(base, "home")
    os.makedirs(home)
    with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as f:
        f.write('[[agent]]\nname = "check"\ntoken_env = "WC_LIVE_CHECK_KEY"\n')
    name = "livecheck-" + uuid.uuid4().hex[:6]
    env = dict(os.environ, WHATSCLAW_HOME=home, WC_LIVE_CHECK_KEY="not-a-real-key", TERM="xterm-256color")
    env.pop("WHATSCLAW_AGENT", None)
    argv = [sys.executable, "-W", "ignore", "-m", "whatsclaw", "start", name, "--model", "haiku"]
    failures, terminals = [], []

    def check(label, ok, detail=""):
        print(("ok   " if ok else "FAIL ") + label + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(label)

    data = C.agent_dir(home, "check")
    work = os.path.join(data, "workspaces", name)
    store = SessionStore(os.path.join(data, "sessions.json"))
    try:
        # First run: a new session.
        t = Terminal(argv, env, ROOT)
        terminals.append(t)
        check("it opens the new session", t.wait_for(r"Opening @" + name + r".*A new session", 60), t.text[-400:])
        check("Claude Code is ready for input", t.ready(), t.text[-400:])
        probe = AgentLock(session_lock_path(work))
        held = not probe.acquire()
        probe.release()
        check("the session is locked while the terminal has it", held)
        mark = len(t.text)
        t.say("Remember the secret word MANGO-42. Reply only: ok")
        check("Claude answers in the terminal", t.wait_for(r"\bok\b", 90, since=mark), t.text[-500:])
        code = t.leave()
        check("it exits cleanly", code == 0, f"exit code {code}")
        saved = store.get(name)
        check("the session is saved for the chat", bool(saved) and saved["backend"] == "claude-cli", str(saved))
        sid = saved["id"] if saved else ""
        check("Claude wrote the conversation", bool(sid) and bool(cs.find(sid, cs.projects_root())))
        probe = AgentLock(session_lock_path(work))
        free = probe.acquire()
        probe.release()
        check("the lock is let go afterwards", free)

        # Second run: the same session continues.
        t2 = Terminal(argv, env, ROOT)
        terminals.append(t2)
        check("it resumes the saved session", t2.wait_for(r"Opening @" + name + r".*Resuming", 60), t2.text[-400:])
        check("Claude Code is ready again", t2.ready(), t2.text[-400:])
        mark = len(t2.text)
        t2.say("What is the secret word? Answer with the word and the number joined by an underscore, nothing else.")
        check("the conversation continued: it remembers the word", t2.wait_for(r"MANGO_42", 90, since=mark), t2.text[-500:])
        t2.leave()
        check("the same session id is kept", (store.get(name) or {}).get("id") == sid)
    finally:
        for t in terminals:
            t.kill()
        saved = store.get(name) if os.path.exists(os.path.join(data, "sessions.json")) else None
        if saved:
            plan = sd.plan(name, saved, work, os.path.join(data, "workspaces"), cs.projects_root())
            sd.execute(plan)
        shutil.rmtree(base, ignore_errors=True)
        forget_trust(base)
        root = cs.projects_root()
        encoded = re.sub(r"[^A-Za-z0-9]", "-", base)
        for entry in (os.listdir(root) if os.path.isdir(root) else []):
            if entry.startswith(encoded):  # Claude Code's own folder for the throwaway workspace; removed only if empty
                for folder in (os.path.join(root, entry, "memory"), os.path.join(root, entry)):
                    try:
                        os.rmdir(folder)
                    except OSError:
                        pass
        left = cs.find(saved["id"], cs.projects_root()) if saved else []
        check("everything it made is deleted", not os.path.exists(base) and not left)
    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) failed: {', '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
