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


def require_human(env=os.environ, stdin=None, stdout=None):
    import sys
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if env.get(AGENT_ENV):
        raise GuardError("This command can't be run by an agent. Run it yourself, in a terminal on this computer.")
    if not (getattr(stdin, "isatty", lambda: False)() and getattr(stdout, "isatty", lambda: False)()):
        raise GuardError("This command needs a real terminal (it asks you to type a code). "
                         "Open a terminal on this computer and run it there yourself.")
