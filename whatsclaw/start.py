"""``whatsclaw start NAME``: open a WhatsClaw session in Claude Code in your own terminal.

The session is the same one the chat uses (``@NAME``), so what you type here and what you send from WhatsApp
continue one conversation. Claude Code runs as an ordinary child program; nothing here talks to WhatsApp.
"""
import os
import re
import subprocess
import uuid

from . import claude_sessions as cs
from . import claude_tokens as T
from . import config as C
from . import guard
from . import models as M
from .approvals import claude_deny_rules
from .backends.claude_cli import CLAUDE_SWITCH_MIN, parse_version
from .compat import agent_env, command, find_binary, safe_component, version_of
from .locks import AgentLock, session_lock_path
from .router import SESSION_NAME_RE
from .runtime import hide_secrets, make_token_pool
from .sessions import SessionStore

MODES = {  # the terminal modes: Claude Code's own permission mode, never a mode that skips the checks
    "default": (),
    "plan": ("--permission-mode", "plan"),
    "edits": ("--permission-mode", "acceptEdits"),
    "auto": ("--permission-mode", "auto"),
}
BACKEND = "claude-cli"


def _load(home, env):
    """The config, even in a window that lacks the one-agent variable (see attach._load): starting a session in the
    terminal never talks to WhatsApp, so it doesn't need the WhatsApp key."""
    try:
        return C.load_config(home, env)
    except C.ConfigError:
        if env.get("WHATSAPP_AGENT_TOKEN") or os.path.exists(C.config_path(home)):
            raise
        data = C.agent_dir(home, C.LEGACY_NAME)
        if not any(os.path.exists(os.path.join(data, f)) for f in ("sessions.json", "state.json")):
            raise
        return C.load_config(home, dict(env, WHATSAPP_AGENT_TOKEN="not-needed-to-start"))


def _pick(cfg, wanted, out):
    names = [a.name for a in cfg.agents]
    if wanted:
        if wanted.lower() not in names:
            out(f"There is no agent called {wanted!r}. Your agents: {', '.join(names)}")
            return None
        return cfg.agent(wanted.lower())
    if len(cfg.agents) == 1:
        return cfg.agents[0]
    out("Which agent? Run again with --agent NAME   (agents: " + ", ".join(names) + ")")
    return None


def _model_flags(agent, cfg, store, name, wanted, out):
    """--model for Claude Code: the one asked for, else the session's own, else the agent's default."""
    if wanted:
        model, problem = M.check_terminal(BACKEND, wanted)
        if problem:
            out(problem)
            return None
    else:
        model = store.model(name) or C.effective_model(agent, cfg.defaults)
    return ["--model", model] if model else []


def _sign_in(agent, home, env, wanted, out):
    """How Claude Code signs in for this run: ({variables to add}, label), or None when it should not start.

    An agent with a token list uses the first token that is not at its limit (or the one named with --token). The token
    goes into the environment of that one program: never onto a command line, never printed (only its label is)."""
    pool = make_token_pool(agent, home, env)
    if pool is None:
        if wanted:
            out(f"Agent {agent.name!r} has no Claude tokens. Add one with: whatsclaw claude-token add {agent.name}")
            return None
        return {}, None
    rows = {r["label"]: r for r in pool.snapshot()}
    usable = dict(pool.usable())
    if wanted:
        label = wanted
        if label not in rows:
            out(f"There is no token called {wanted!r}. Yours: {', '.join(rows) or 'none'}")
            return None
        if label not in usable:
            row = rows[label]
            why = {"limited": "at its usage limit" + (f", back at {T.when(row['until'])}" if row["until"] else ""),
                   "dead": "rejected by Claude (make a new one with 'claude setup-token')",
                   "missing": "not readable: " + row["detail"]}.get(row["state"], row["state"])
            out(f"Token {label!r} is {why}.")
            return None
    elif usable:
        label = next(iter(usable))
    else:
        soon = pool.earliest_reset()
        out("Every Claude token of this agent is unusable right now"
            + (f"; the first is back at {T.when(soon)}" if soon else "") + ". See: whatsclaw claude-token list")
        return None
    return {"CLAUDE_CODE_OAUTH_TOKEN": usable[label], "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}, label


def _can_switch_accounts():
    version = parse_version(version_of(command("claude")))
    return version is None or version >= CLAUDE_SWITCH_MIN  # unknown: try the flag


def cmd_start(args, home, out=print, env=os.environ, stdin=None, stdout=None, ancestors=None,
              run=None, claude_projects=None):
    """Open session ``args.name`` of a claude-cli agent in Claude Code, here in the terminal. Needs a person."""
    try:
        guard.require_human(env, stdin, stdout, ancestors)
    except guard.GuardError as e:
        out(str(e))
        return 2
    name = (getattr(args, "name", "") or "").strip().lstrip("@").lower()
    if not SESSION_NAME_RE.match(name):
        out("Give a session name of letters, digits, - and _ (up to 30), for example: whatsclaw start work")
        return 1
    mode = getattr(args, "mode", None) or "default"
    if mode not in MODES:
        out(f"I don't know the mode {mode!r}. Choose one of: {', '.join(MODES)}")
        return 1
    cfg = _load(home, env)
    agent = _pick(cfg, getattr(args, "agent", None), out)
    if agent is None:
        return 1
    if agent.backend != BACKEND:
        out(f"whatsclaw start opens Claude Code, and agent {agent.name!r} uses {agent.backend}.")
        return 1
    data = C.agent_dir(home, agent.name)
    store = SessionStore(os.path.join(data, "sessions.json"))
    sess = store.get(name)
    if sess and sess["backend"] != BACKEND:
        out(f"@{name} was made with the {sess['backend']} backend, so Claude Code can't open it. "
            f"Pick another name, or forget it first with !forget {name} in the chat.")
        return 1
    binary = find_binary("claude")
    if not binary:
        out("Claude Code ('claude') was not found on PATH. Install it, then try again (see docs/installation.md).")
        return 1
    model = _model_flags(agent, cfg, store, name, getattr(args, "model", None), out)
    if model is None:
        return 1
    hide_secrets(agent, env)  # keep this agent's own keys out of the program we start
    signin = _sign_in(agent, home, env, getattr(args, "token", None), out)
    if signin is None:
        return 1
    extra, label = signin
    work = os.path.join(data, "workspaces", safe_component(name))
    os.makedirs(work, exist_ok=True)
    lock = AgentLock(session_lock_path(work))
    if not lock.acquire():
        out(f"@{name} is busy: the bridge is answering a message in it, or another terminal has it open. "
            "Try again in a moment.")
        return 1
    try:
        root = claude_projects or cs.projects_root(env)
        sess = sess or _recover(store, name, root, out)
        session_id = sess["id"] if sess else str(uuid.uuid4())
        if not sess:
            store.set_pending(name, session_id)  # a crash before Claude closes leaves this, so the next start finds it
        cmd = [*command("claude")]
        cmd += ["--resume", session_id] if sess else ["--session-id", session_id, "--name", name]
        if sess and label and _can_switch_accounts():
            cmd += ["--allow-account-switch"]  # a session begun under another token or login still continues
        cmd += [*model, *MODES[mode]]
        # last: this flag takes a list, so nothing may follow it. The same rules the chat sessions run under.
        cmd += ["--disallowedTools", *claude_deny_rules(home)]
        out(f"Opening @{name} (agent {agent.name}) in Claude Code. " + ("Resuming it. " if sess else "A new session. ")
            + (f"Signed in with Claude token {label!r}." if label else "Using the Claude login on this computer."))
        code = (run or _run)(cmd, cwd=work, env=agent_env(extra=extra, drop=T.DROP_FOR_TOKEN if label else ()))
        _remember(store, name, session_id, bool(sess), root, out)
    finally:
        lock.release()
    return code or 0


def _recover(store, name, root, out):
    """A window that crashed (or was killed) never reached _remember, so its new session was never saved. Its id was
    kept as pending: if Claude Code wrote the conversation, it becomes the session now; if not, nothing was said and
    the leftover is dropped."""
    pending = store.pending(name)
    if not pending:
        return None
    if cs.find(pending["id"], root):
        store.put(name, BACKEND, pending["id"])
        store.clear_pending(name)
        out(f"@{name} was not saved when its window last closed, but the conversation is still on this computer. "
            "Carrying on from it.")
        return store.get(name)
    store.clear_pending(name)
    return None


def _remember(store, name, session_id, existed, root, out):
    """After Claude Code closes: make the chat able to continue what was said here. A new session is saved only if
    Claude Code actually wrote a conversation, so opening a window and closing it again leaves nothing half-made."""
    written = bool(cs.find(session_id, root))
    store.clear_pending(name)
    if written:
        store.put(name, BACKEND, session_id)  # also makes it the session the chat continues
        out(f"@{name} is saved. In WhatsApp, send @{name} and your message to carry on.")
    elif not existed:
        out(f"Nothing was said, so @{name} was not created.")
    else:
        out(f"Claude Code left no saved conversation for @{name}; the chat will start it again from its last messages.")


def _run(cmd, cwd, env):
    """Run Claude Code with the terminal attached and wait for it. Ctrl+C belongs to Claude Code while it runs."""
    try:
        return subprocess.call(cmd, cwd=cwd, env=env)
    except KeyboardInterrupt:
        return 130
