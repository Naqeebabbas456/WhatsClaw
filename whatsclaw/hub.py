"""One view of every session of every agent: the chat's sessions and the ones opened in a terminal, together.

Only looks: it reads each agent's session file and asks the session lock whether anyone holds it. It never starts,
changes or deletes anything, and it never reads a conversation's text.
"""
import os
from collections import namedtuple

from . import claude_sessions as cs
from . import config as C
from .compat import safe_component
from .locks import AgentLock, is_running, session_lock_path

IDLE = "idle"
IN_CHAT = "answering in chat"
IN_TERMINAL = "open in a terminal"
UNSAVED = "not saved (can be recovered)"

Row = namedtuple("Row", "name agent backend mode model used state")


def since(seconds):
    seconds = max(0, seconds)
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "just now"


def workspace(data_dir, name):
    return os.path.join(data_dir, "workspaces", safe_component(name))


def state_of(data_dir, name):
    """idle, answering in the chat, or open in a terminal. The lock is held by the bridge while it answers a message
    and by `whatsclaw start` while its window is open; the bridge's own process id tells the two apart."""
    lock = session_lock_path(workspace(data_dir, name))
    if not is_running(lock):
        return IDLE
    holder = AgentLock.holder(lock)
    run_lock = os.path.join(data_dir, "run.lock")
    bridge = AgentLock.holder(run_lock) if is_running(run_lock) else None
    return IN_CHAT if holder and holder == bridge else IN_TERMINAL


def held_by_other(lock_path):
    """True when a program other than this one holds the session lock: a terminal opened with whatsclaw start. The
    bridge calls this for its own sessions, so its own answer in progress is not counted."""
    if not is_running(lock_path):
        return False
    return AgentLock.holder(lock_path) != os.getpid()


def session_rows(cfg, home, env=None, agent=None, claude_root=None):
    """Every session (newest first) as Rows. A window that crashed before its name was saved shows up too, as
    'not saved', when its conversation is still on this computer."""
    from .sessions import SessionStore
    root = claude_root or cs.projects_root(env)
    rows = []
    for a in cfg.agents:
        if agent and a.name != agent:
            continue
        data = C.agent_dir(home, a.name)
        store = SessionStore(os.path.join(data, "sessions.json"))
        default_model = C.effective_model(a, cfg.defaults) or "-"
        for name in store.names():
            sess = store.get(name)
            rows.append(Row(name, a.name, sess["backend"], store.mode(name), store.model(name) or default_model,
                            store.used_at(name), state_of(data, name)))
        for name in store.pending_names():
            pending = store.pending(name)
            if name not in store.names() and cs.find(pending["id"], root):
                rows.append(Row(name, a.name, a.backend, "-", default_model, pending["at"], UNSAVED))
    return sorted(rows, key=lambda r: (-(r.used or 0), r.agent, r.name))


def table(rows, now):
    head = ("NAME", "AGENT", "MODE", "MODEL", "LAST USED", "STATE")
    body = [(r.name, r.agent, r.mode, r.model, "a while ago" if r.used is None else since(now - r.used), r.state)
            for r in rows]
    widths = [max(len(line[i]) for line in [head] + body) for i in range(len(head))]
    return ["  ".join(c.ljust(w) for c, w in zip(line, widths)).rstrip() for line in [head] + body]
