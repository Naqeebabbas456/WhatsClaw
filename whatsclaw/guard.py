"""Guard rails that keep a person at the keyboard for the most dangerous setting.

`whatsclaw allow-dangerous` unlocks dangerous mode for one agent. It must be run by a human:

* it refuses when it runs inside an agent (WhatsClaw marks every agent process with WHATSCLAW_AGENT),
* it refuses unless stdin and stdout are a real terminal,
* it needs a code typed back from the screen,
* the unlock is stored with a signature made from a secret in guard.key, so just editing settings.json or
  config.toml (what a hijacked agent would try) does not unlock anything,
* the policy and the Claude deny rules stop agents from touching these files and from running the command.

This is a barrier, not a sandbox: dangerous mode itself gives the agent your user's permissions.
"""
import hashlib
import hmac
import os
import secrets
import shlex
import subprocess
import sys

AGENT_ENV = "WHATSCLAW_AGENT"


class GuardError(Exception):
    """The action needs a person at a terminal."""


def secret_path(home):
    return os.path.join(home, "guard.key")


def _secret(home, create=False):
    path = secret_path(home)
    try:
        with open(path, encoding="ascii") as f:
            value = f.read().strip()
        if value:
            return value
    except OSError:
        pass
    if not create:
        return None
    os.makedirs(home, exist_ok=True)
    value = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(value + "\n")
    return value


def sign(home, agent, create=False, purpose="allow-dangerous"):
    """A signature only this computer's guard.key can make. `purpose` keeps one unlock from standing in for another."""
    secret = _secret(home, create)
    if not secret:
        return None
    return hmac.new(secret.encode("ascii"), f"{purpose}:{agent}".encode("utf-8"), hashlib.sha256).hexdigest()


def verify(home, agent, token, purpose="allow-dangerous"):
    """True only for a token made by the matching `whatsclaw allow-...` command on this computer, for this agent."""
    expected = sign(home, agent, purpose=purpose)
    return bool(expected and token and hmac.compare_digest(expected, str(token)))


def process_ancestors(pid=None, run=subprocess.run, limit=25):
    """Command lines of this process's parents, nearest first (macOS and Linux; an empty list where it can't tell)."""
    if sys.platform == "win32":
        return []
    pid, found = pid or os.getppid(), []
    for _ in range(limit):
        try:
            r = run(["ps", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            break
        parts = (r.stdout or "").strip().split(None, 1)
        if r.returncode != 0 or len(parts) < 2 or not parts[0].isdigit():
            break
        found.append(parts[1])
        if int(parts[0]) <= 1:
            break
        pid = int(parts[0])
    return found


def is_bridge(command):
    """True for the command line of a running `whatsclaw run` (also plain `whatsclaw`, or `python -m whatsclaw run`)."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for i, token in enumerate(tokens):
        rest = None
        if os.path.basename(token).lower() in ("whatsclaw", "whatsclaw.exe"):
            rest = tokens[i + 1:]
        elif token == "-m" and tokens[i + 1:i + 2] == ["whatsclaw"]:
            rest = tokens[i + 2:]
        if rest is not None and (not rest or rest[0] == "run"):
            return True
    return False


def require_human(env=os.environ, stdin=None, stdout=None, ancestors=None):
    """Refuse unless a person is running this at a terminal of their own.

    Three independent checks, so that defeating one is not enough: the environment marker every agent process
    carries, a real terminal, and (macOS and Linux) that this process is not a descendant of the running
    `whatsclaw run`, which is where every agent command comes from, even one that removed the marker or faked a
    terminal. `ancestors` is a function returning the parents' command lines (a test passes its own)."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if env.get(AGENT_ENV):
        raise GuardError("This command can't be run by an agent. Run it yourself, in a terminal on this computer.")
    if any(is_bridge(c) for c in (ancestors or process_ancestors)()):
        raise GuardError("This command can't be run from inside a running WhatsClaw agent. Open a separate terminal "
                         "window on this computer and run it there yourself.")
    if not (getattr(stdin, "isatty", lambda: False)() and getattr(stdout, "isatty", lambda: False)()):
        raise GuardError("This command needs a real terminal (it asks you to type a code). "
                         "Open a terminal on this computer and run it there yourself.")
