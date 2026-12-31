"""``whatsclaw start NAME``: open a WhatsClaw session in Claude Code in your own terminal.

The session is the same one the chat uses (``@NAME``), so what you type here and what you send from WhatsApp
continue one conversation. Claude Code runs as an ordinary child program; nothing here talks to WhatsApp.
"""
import os
import re
import subprocess
import time
import uuid

from . import claude_sessions as cs
from . import claude_tokens as T
from . import config as C
from . import guard
from . import hub
from . import models as M
from . import tabs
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


def _open(args, home, create, out=print, env=os.environ, stdin=None, stdout=None, ancestors=None,
          run=None, claude_projects=None, ask=input):
    """Open session ``args.name`` of a claude-cli agent in Claude Code, here in the terminal. Needs a person.
    `create`: a name that does not exist yet starts a new session (start); without it that is an error (resume).
    With no name, the person picks from a numbered list (`ask` reads the answer)."""
    try:
        guard.require_human(env, stdin, stdout, ancestors)
    except guard.GuardError as e:
        out(str(e))
        return 2
    names = _names(args)
    if any(not SESSION_NAME_RE.match(n) for n in names):
        out("Give a session name of letters, digits, - and _ (up to 30), for example: whatsclaw start work")
        return 1
    name = names[0] if len(names) == 1 else ""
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
    if len(names) > 1:
        return _open_many(args, names, agent, store, data, create, home, env, out)
    if not name:
        name = _choose(cfg, home, env, agent, create, ask, out, claude_projects)
        if not name:
            return 1
    sess = store.get(name)
    adopt = (getattr(args, "id", None) or "").strip().lower()
    if not create and not sess and not adopt and not store.pending(name):
        out(_unknown(store, name))
        return 1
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
        if adopt:
            sess = _adopt(store, name, adopt, sess, work, root, out)
            if sess is None:
                return 1
        if not create and not sess:
            out(_unknown(store, name))
            return 1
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


def cmd_start(args, home, **kw):
    """whatsclaw start NAME: carry on with the session, or start it when the name is new."""
    return _open(args, home, True, **kw)


def cmd_resume(args, home, **kw):
    """whatsclaw resume NAME: carry on with a session that already exists (never creates one)."""
    return _open(args, home, False, **kw)


def _names(args):
    """The session names asked for, without @, in small letters, each once, in the order given. `args.names` is what
    the command line gives; `args.name` is the single name (other callers)."""
    raw = getattr(args, "names", None)
    if raw is None:
        raw = [getattr(args, "name", None)]
    names = []
    for n in raw:
        n = (n or "").strip().lstrip("@").lower()
        if n and n not in names:
            names.append(n)
    return names


def _open_many(args, names, agent, store, data, create, home, env, out):
    """Several names: look at all of them first, and open each in its own tab or window only if every one can be
    opened, so a typo never leaves half of them open. Each tab runs the ordinary single-name command."""
    if getattr(args, "id", None):
        out("--id links one conversation to one name, so give it a single name.")
        return 1
    if getattr(args, "model", None):
        _, problem = M.check_terminal(BACKEND, args.model)
        if problem:
            out(problem)
            return 1
    problems = []
    for n in names:
        sess = store.get(n)
        if sess and sess["backend"] != BACKEND:
            problems.append(f"@{n} was made with the {sess['backend']} backend, so Claude Code can't open it")
        elif not create and not sess and not store.pending(n):
            problems.append(f"there is no session called @{n}")
        else:
            state = hub.state_of(data, n)
            if state != hub.IDLE:
                problems.append(f"@{n} is {state} right now")
    if problems:
        out("Nothing was opened: " + "; ".join(problems) + ". See the sessions with: whatsclaw list")
        return 1
    options = [("--agent", agent.name), ("--token", getattr(args, "token", None)),
               ("--model", getattr(args, "model", None)), ("--mode", getattr(args, "mode", None))]
    return tabs.open_many(names, "start" if create else "resume", options, home if env.get("WHATSCLAW_HOME") else "", out,
                          env=env)


def _choose(cfg, home, env, agent, create, ask, out, claude_projects=None, now=None):
    """A numbered list of this agent's sessions to pick from, or (for start) a new name. The chosen name, or None
    after saying why nothing was opened. A name typed instead of a number works too."""
    rows = hub.session_rows(cfg, home, env, agent.name, claude_projects)
    existing = {r.name for r in rows}
    if rows:
        out(f"Sessions of agent {agent.name}:\n")
        lines = hub.table(rows, time.time() if now is None else now)
        out("     " + lines[0])
        for number, line in enumerate(lines[1:], 1):
            out(f"{number:>3}. {line}")
        out("")
    elif not create:
        out(f"Agent {agent.name} has no sessions yet. Start one with: whatsclaw start NAME")
        return None
    else:
        out(f"Agent {agent.name} has no sessions yet.")
    prompt = ("Number or name to open" + (", or a new name to start one" if create else "")
              + " (Enter to cancel): ")
    for _ in range(3):
        try:
            answer = ask(prompt).strip().lstrip("@").lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if not answer:
            out("Nothing was opened.")
            return None
        if answer.isdigit():
            if 1 <= int(answer) <= len(rows):
                return rows[int(answer) - 1].name
            out(f"There is no number {answer}: choose 1 to {len(rows)}.")
        elif answer in existing:
            return answer
        elif not SESSION_NAME_RE.match(answer):
            out("A session name is letters, digits, - and _ (up to 30).")
        elif create:
            return answer
        else:
            out(f"There is no session called @{answer}. Pick a number or a name from the list.")
    out("Nothing was opened.")
    return None


def _unknown(store, name):
    names = store.names()
    return (f"There is no session called @{name}. "
            + (f"Your sessions: {', '.join('@' + n for n in names)}. " if names else "You have no sessions yet. ")
            + f"See them with: whatsclaw list. To start a new one: whatsclaw start {name}")


def _encode_folder(path):
    """How Claude Code names the folder that holds a working folder's conversations: every character that is not a
    letter or digit becomes a dash."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _lives_in(info, work):
    """True when this conversation began in the folder `work`: the folder its own file records, or, when the file
    does not say, the folder Claude Code filed it under."""
    cwd = cs.cwd_of(info)
    if cwd:
        return os.path.normcase(os.path.realpath(cwd)) == os.path.normcase(os.path.realpath(work))
    return os.path.basename(os.path.dirname(info.path)).lower() == _encode_folder(os.path.abspath(work)).lower()


def _adopt(store, name, text, existing, work, root, out):
    """whatsclaw resume NAME --id ID: link a Claude conversation to a name that has none, for example after a crash.
    Only a conversation that lives in this session's own working folder can be resumed from there, so that is the only
    kind accepted. Returns the saved session, or None after saying why not."""
    if existing:
        out(f"@{name} already has a conversation, and --id only links one to a name that has none. "
            f"Open it with: whatsclaw resume {name}   (or delete it first with: whatsclaw purge {name})")
        return None
    if not cs.looks_like_id(text):
        out("--id needs a Claude session id (or its first 8 characters or more). The list is in: whatsclaw list")
        return None
    found = cs.find(text, root)
    ids = sorted({i.id for i in found})
    if not ids:
        out(f"I found no Claude conversation on this computer that starts with {text!r}.")
        return None
    if len(ids) > 1:
        out("That start matches several conversations; give more of the id: " + ", ".join(i[:13] for i in ids))
        return None
    if not any(_lives_in(i, work) for i in found):
        out("That conversation was started in another folder, and Claude Code can only resume a conversation from the "
            "folder it began in. To carry it on from WhatsApp instead, run 'whatsclaw allow-resume' once and send "
            f"!resume {ids[0][:8]} in the chat.")
        return None
    store.put(name, BACKEND, ids[0])
    out(f"Linked conversation {ids[0][:8]} to @{name}.")
    return store.get(name)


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
