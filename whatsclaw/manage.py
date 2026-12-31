"""Commands that manage agents: add, list, remove, doctor."""
import getpass
import hashlib
import importlib.util
import os
import re
import secrets
import shutil
import sys
import tempfile

import requests

from . import claude_sessions as cs
from . import claude_tokens as T
from . import config as C
from . import guard
from . import models as M
from . import session_delete as sd
from .backends import available, make_backend
from .locks import AgentLock, is_running
from .sessions import SessionStore
from .settings import AgentSettings
from .supervisor import CODEX_WARNING
from .whatsapp import AgentClient, AuthError

TAGS = {"ok": "[ok]  ", "warn": "[warn]", "fail": "[FAIL]"}


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _is_interactive(args):
    value = getattr(args, "interactive", None)
    return sys.stdin.isatty() if value is None else value


def _clean_key(text):
    return (text or "").strip().strip("'\"").strip()


def _env_name(name):
    return "WHATSCLAW_" + re.sub(r"[^A-Z0-9]", "_", name.upper()) + "_TOKEN"


def _key_description(agent):
    if agent.token_env:
        return f"env {agent.token_env}"
    if agent.token_file:
        return f"file {agent.token_file}"
    return "keychain"


# ---------------------------------------------------------------------------
# add
# ---------------------------------------------------------------------------
def cmd_add(args, home, input_fn=input, secret_fn=getpass.getpass, out=print, client_factory=AgentClient,
            env=os.environ, stdin=None):
    interactive = _is_interactive(args)
    stdin = stdin or sys.stdin

    def ask(label, value=None, default=None, flag=None, valid=None):
        if value is not None:
            return value
        if not interactive:
            if default is not None:
                return default
            raise C.ConfigError(f"--{flag} is required when not running interactively")
        while True:
            shown = f" [{default}]" if default else ""
            answer = input_fn(f"{label}{shown}: ").strip()
            answer = answer or (default or "")
            problem = valid(answer) if valid else None
            if not problem:
                return answer
            out(f"  {problem}")

    def ask_key(label, flag):
        """The hidden prompt for the API key. It is kept apart from `ask` so that a key never travels the same way as the
        ordinary answers (name, backend, ...) that are printed back to the person."""
        if not interactive:
            raise C.ConfigError(f"--{flag} is required when not running interactively")
        return secret_fn(f"{label}: ").strip()

    raw = C.read_raw(home)
    started_fresh = not raw
    if started_fresh and env.get("WHATSAPP_AGENT_TOKEN"):
        raw = C.legacy_as_raw(env)
        out("Keeping your existing single-agent setup as agent 'default' (key from WHATSAPP_AGENT_TOKEN).")
    existing = [str(a.get("name", "")).lower() for a in raw.get("agent", [])]

    def check_name(n):
        n = n.lower()
        if not C.NAME_RE.match(n):
            return "Use 1-30 characters: lowercase letters, digits, '-' or '_'."
        if n in existing:
            return f"An agent called {n!r} already exists."
        return None

    name = ask("Agent name (as in WhatsApp > Settings > Agents)", args.name, flag="name", valid=check_name).lower()
    if check_name(name):
        raise C.ConfigError(check_name(name))
    known = available()

    def check_backend(b):
        return None if b in known else f"Choose one of: {', '.join(known)}"

    backend = ask("Backend (" + ", ".join(known) + ")", args.backend, default="claude-cli", flag="backend",
                  valid=check_backend)
    if check_backend(backend):
        raise C.ConfigError(check_backend(backend))
    account = ask("Account label, e.g. personal or work (optional)", args.account, default="", flag="account")
    tools = args.tools or "read"
    if tools not in C.TOOLS:
        raise C.ConfigError(f"--tools must be one of: {', '.join(C.TOOLS)}")
    source = ask("Where should the API key live? file / env / keychain", args.key_source, default="file",
                 flag="key-source", valid=lambda v: None if v in ("file", "env", "keychain") else "Choose file, env or keychain.")
    if source not in ("file", "env", "keychain"):
        raise C.ConfigError("--key-source must be file, env or keychain")

    fields = {"name": name, "account": account or None, "backend": backend, "model": args.model,
              "tools": tools if tools != "read" else None}
    key = None
    if source == "env":
        var = args.token_env or _env_name(name)
        fields["token_env"] = var
        key = env.get(var)
    else:
        if args.key_stdin:
            key = _clean_key(stdin.read())
        else:
            key = _clean_key(ask_key("Paste the agent's API key (hidden)", "key-stdin"))
        if not key or re.search(r"\s", key):
            raise C.ConfigError("That doesn't look like an API key (empty, or contains spaces).")

    if key:
        for other in raw.get("agent", []):
            try:
                other_key = C.resolve_token(_agent_from_raw(other), env)
            except C.ConfigError:
                continue
            if other_key == key:
                raise C.ConfigError(f"That key already belongs to agent {other.get('name')!r}. Every agent has "
                                    "its own key (WhatsApp > Settings > Agents > your agent > Chat info > API key).")
        if not args.no_check:
            try:
                state = client_factory(key).check()
                out("Key accepted by WhatsApp" + (" (in use right now by another process)." if state == "in_use" else "."))
            except AuthError:
                if not args.force:
                    raise C.ConfigError("WhatsApp rejected that key, so nothing was saved. Copy it again from "
                                        "Chat info > API key (or use --force to save it anyway).") from None
                out("WhatsApp rejected the key; saving anyway because of --force.")
            except requests.RequestException as e:
                out(f"Could not reach WhatsApp to check the key ({type(e).__name__}); saving it anyway.")
    elif source == "env":
        out(f"{fields['token_env']} is not set in this shell, so the key was not checked.")

    if source == "file":
        keys = os.path.join(home, "keys")
        os.makedirs(keys, mode=0o700, exist_ok=True)
        path = os.path.join(keys, f"{name}.key")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        fields["token_file"] = path
    elif source == "keychain":
        try:
            import keyring
        except ImportError:
            raise C.ConfigError("Keychain storage needs the keyring package: pip install keyring") from None
        keyring.set_password(C.KEYRING_SERVICE, name, key)
        fields["token_keyring"] = True

    notes = []
    if backend == "command":
        notes = ["# This backend runs any CLI. Add these before starting (see README):",
                 "# run = [\"mytool\", \"--message\", \"{prompt}\"]",
                 "# resume = [\"mytool\", \"--continue\", \"--message\", \"{prompt}\"]   # optional"]
    path = C.config_path(home)
    if started_fresh or not os.path.exists(path):
        raw.setdefault("agent", []).append({k: v for k, v in fields.items() if v is not None})
        C.write_text(path, C.HEADER + "\n" + C.dump_toml(raw) + ("\n".join(notes) + "\n" if notes else ""))
    else:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        block = C.agent_block(fields) + ("\n".join(notes) + "\n" if notes else "")
        C.write_text(path, text.rstrip("\n") + "\n\n" + block)
    cfg = C.load_config(home, env)  # re-read: proves the file is valid
    out(f"Added agent {name!r} ({backend}) to {path}")
    out({"file": f"Key saved to {fields.get('token_file')} (owner-only permissions).",
         "keychain": "Key saved in the system keychain.",
         "env": f"Before starting, run: export {fields.get('token_env')}='<the key>'  (Windows: setx / $env:)"}[source])
    for w in cfg.warnings:
        out("WARNING: " + w)
    if backend == "command":
        out(f"Edit {path} and set run = [...] for this agent, then check it with: whatsclaw doctor {name}")
    if backend == "codex-cli":
        out("WARNING: " + CODEX_WARNING)
    out("Start everything with: whatsclaw run")
    return 0


def _agent_from_raw(raw_agent):
    return C.AgentConfig(name=str(raw_agent.get("name", "")), token_env=raw_agent.get("token_env"),
                         token_file=raw_agent.get("token_file"), token_keyring=bool(raw_agent.get("token_keyring")))


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------
def _agent_state(home, a):
    lock = os.path.join(C.agent_dir(home, a.name), "run.lock")
    return "running" if is_running(lock) else "stopped"


def cmd_list(args, home, out=print, env=os.environ, now=None):
    """The sessions of every agent (what is open where), or with --agents the agents themselves."""
    import time

    from . import hub
    from .start import _load
    if getattr(args, "agents", False):
        return cmd_list_agents(args, home, out, env)
    cfg = _load(home, env)
    wanted = (getattr(args, "agent", None) or "").lower() or None
    if wanted and wanted not in [a.name for a in cfg.agents]:
        out(f"There is no agent called {wanted!r}. Your agents: {', '.join(a.name for a in cfg.agents)}")
        return 1
    out("Agents: " + ", ".join(f"{a.name} ({_agent_state(home, a)})" for a in cfg.agents) + "   (details: whatsclaw list --agents)")
    rows = hub.session_rows(cfg, home, env, wanted)
    if not rows:
        out("\nNo sessions yet. Send '@name message' to your agent in WhatsApp, or run: whatsclaw start NAME")
        return 0
    out("")
    for line in hub.table(rows, time.time() if now is None else now):
        out(line)
    out("\nOpen one here: whatsclaw resume NAME     New one: whatsclaw start NAME     Delete one: whatsclaw purge NAME")
    if any(r.state == hub.UNSAVED for r in rows):
        out("A 'not saved' session was open in a window that closed unexpectedly. 'whatsclaw resume NAME' carries on from it.")
    return 0


def cmd_list_agents(args, home, out=print, env=os.environ):
    cfg = C.load_config(home, env)
    rows = [("NAME", "ACCOUNT", "BACKEND", "KEY", "STATE", "SESSIONS")]
    for a in cfg.agents:
        data = C.agent_dir(home, a.name)
        lock = os.path.join(data, "run.lock")
        try:
            C.resolve_token(a, env)
            key = _key_description(a) + " (found)"
        except C.ConfigError:
            key = _key_description(a) + " (MISSING)"
        pid = AgentLock.holder(lock)
        state = f"running (pid {pid})" if is_running(lock) and pid else ("running" if is_running(lock) else "stopped")
        sessions = len(SessionStore(os.path.join(data, "sessions.json")).names())
        rows.append((a.name, a.account or "-", a.backend, key, state, str(sessions)))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        out("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip())
    out(f"\nConfig: {cfg.path or 'environment variables (no config.toml yet; whatsclaw add creates one)'}")
    for w in cfg.warnings:
        out("WARNING: " + w)
    return 0


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------
def cmd_remove(args, home, input_fn=input, out=print, env=os.environ):
    name = args.name.lower()
    if not os.path.exists(C.config_path(home)):
        raise C.ConfigError("There is no config.toml. The single-agent setup is controlled by environment "
                            "variables: unset WHATSAPP_AGENT_TOKEN to stop using it.")
    interactive = _is_interactive(args)

    def confirm(question, flag):
        if flag:
            return True
        return interactive and input_fn(question + " [y/N] ").strip().lower() in ("y", "yes")

    cfg = C.load_config(home, env)
    agent = cfg.agent(name)
    if not confirm(f"Remove agent {name!r} from the config?", args.yes):
        out("Nothing changed.")
        return 1
    data = C.agent_dir(home, name)
    lock = os.path.join(data, "run.lock")
    if is_running(lock):
        out(f"Note: {name!r} is running right now; it keeps running until you restart WhatsClaw.")
    C.remove_agent(home, name)
    out(f"Removed {name!r} from {C.config_path(home)} (comments in the file are not kept when rewriting).")
    keys_dir = os.path.realpath(os.path.join(home, "keys"))
    if agent.token_file and os.path.realpath(os.path.expanduser(agent.token_file)).startswith(keys_dir + os.sep):
        if confirm("Also delete its saved key file?", args.delete_key):
            os.remove(os.path.expanduser(agent.token_file))
            out("Deleted the key file.")
    elif agent.token_keyring and confirm("Also delete its key from the system keychain?", args.delete_key):
        try:
            import keyring
            keyring.delete_password(C.KEYRING_SERVICE, name)
            out("Deleted the keychain entry.")
        except Exception as e:  # noqa: BLE001
            out(f"Could not delete the keychain entry ({type(e).__name__}).")
    agents_root = os.path.realpath(os.path.join(home, "agents"))
    if os.path.isdir(data) and os.path.realpath(data).startswith(agents_root + os.sep):
        if confirm(f"Also delete its sessions and files ({data})?", args.delete_data):
            shutil.rmtree(data)
            out("Deleted its data.")
        else:
            out(f"Its sessions and files stay in {data}.")
    elif data == home:
        out("Its data lives in the main WhatsClaw folder and was left alone.")
    out("Also remove it in WhatsApp (Settings > Agents) if you no longer want the chat.")
    return 0


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------
def _files_status(show, out):
    """Which file readers and converters this computer has."""
    from . import ocr, office

    out("\nFiles")
    for module, label in (("openpyxl", "Excel (XLSX)"), ("pptx", "PowerPoint (PPTX)"), ("docx", "Word (DOCX)"),
                          ("pypdf", "PDF")):
        if importlib.util.find_spec(module):
            show("ok", f"{label}: supported")
        else:
            show("fail", f"{label}: the '{module}' package is missing; run pip install -e .")
    from . import pdfout

    if importlib.util.find_spec("fpdf") and all(os.path.isfile(os.path.join(pdfout.FONT_DIR, n))
                                                 for n in pdfout.FILES.values()):
        show("ok", "PDF replies: supported (built in)")
        if pdfout.shaping_available():
            show("ok", "Arabic and Urdu text in PDFs: shaped correctly")
        else:
            show("warn", "Arabic and Urdu letters won't join in PDFs: run pip install uharfbuzz")
    else:
        show("fail", "PDF replies: the 'fpdf2' package or a bundled font is missing; run pip install -e .")
    soffice = office.find_soffice()
    if soffice:
        show("ok", f"LibreOffice found ({soffice}): old DOC/XLS/PPT can be read and DOC/XLS/PPT/ODS/ODP can be made")
    else:
        show("warn", "LibreOffice not found: old DOC/XLS/PPT can't be read, and DOC/XLS/PPT/ODS/ODP replies become DOCX, XLSX or PPTX files. "
             "Install it with: whatsclaw deps libreoffice --install")
    if ocr.available():
        show("ok", "OCR available: scanned PDFs can be read")
    else:
        show("warn", "OCR not available: scanned PDFs can't be read. Install it with: whatsclaw deps tesseract poppler --install")


def cmd_doctor(args, home, out=print, env=os.environ, client_factory=AgentClient):
    failures = 0

    def show(level, message, indent="  "):
        nonlocal failures
        failures += level == "fail"
        out(f"{indent}{TAGS[level]} {message}")

    out("WhatsClaw doctor")
    show("ok", f"Python {sys.version.split()[0]} on {sys.platform}")
    cfg = C.load_config(home, env)
    show("ok", f"config: {cfg.path or 'environment variables (no config.toml)'}")
    for w in cfg.warnings:
        show("warn", w)
    names = [n.lower() for n in args.names] or [a.name for a in cfg.agents]
    agents = [cfg.agent(n) for n in names]
    seen = {}
    for a in agents:
        out(f"\nagent {a.name} ({a.backend}" + (f", account {a.account}" if a.account else "") + ")")
        token = None
        try:
            token = C.resolve_token(a, env, lambda m: show("warn", m.split(": ", 1)[-1]))
            show("ok", f"API key found ({_key_description(a)})")
            if _digest(token) in seen:
                show("fail", f"same API key as agent {seen[_digest(token)]!r}; each agent needs its own")
            seen.setdefault(_digest(token), a.name)
        except C.ConfigError as e:
            show("fail", str(e))
        scratch = tempfile.mkdtemp(prefix="whatsclaw-doctor-")
        try:
            from .runtime import make_token_pool
            options = dict(a.options)
            pool = make_token_pool(a, home, env)
            if pool is not None:
                options["claude_pool"] = pool
            backend = make_backend(a.backend, "doctor", scratch, model=a.model, tools=a.tools, options=options)
            for level, message in backend.diagnose():
                show(level, f"{a.backend}: {message}")
            if args.online and pool is not None:
                for level, message in backend.online_check():
                    show(level, message)
            if a.tools == "none" and not backend.can_restrict_tools:
                show("warn", f"tools = 'none' cannot be enforced by the {a.backend} backend")
            if a.backend == "codex-cli":
                show("warn", CODEX_WARNING)
        except Exception as e:  # noqa: BLE001  (bad settings, missing packages ...)
            show("fail", f"{a.backend}: {e}")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        show("ok", f"default model: {C.effective_model(a, cfg.defaults) or 'the CLI default'}")
        _dangerous_status(a, home, show)
        _send_status(a, home, show)
        _resume_status(a, home, show)
        if a.stt:
            if importlib.util.find_spec("faster_whisper"):
                show("ok", "voice notes: faster-whisper installed")
            else:
                show("warn", "voice notes are off: pip install -e '.[voice]'")
        if args.online and token:
            if is_running(os.path.join(C.agent_dir(home, a.name), "run.lock")):
                show("warn", "online check skipped: this agent is running (the check would interrupt it)")
                continue
            try:
                client_factory(token).check()
                show("ok", "WhatsApp accepted the key")
            except AuthError:
                show("fail", "WhatsApp rejected the key (revoked or rotated?). Copy a new one from Chat info > API key")
            except requests.RequestException as e:
                show("warn", f"could not reach WhatsApp ({type(e).__name__})")
    _files_status(show, out)
    out("\n" + ("Problems found: fix the [FAIL] lines above." if failures else "Everything looks fine.")
        + ("" if args.online else "  (Add --online to also test the keys against WhatsApp.)"))
    return 1 if failures else 0


def _settings(home, name):
    return AgentSettings(os.path.join(C.agent_dir(home, name), "settings.json"))


def _audit(home, name, action, outcome):
    """A line in the agent's audit.log for a change a person made at the terminal."""
    from .approvals import Audit

    Audit(os.path.join(C.agent_dir(home, name), "audit.log")).write(session="-", tool="guard", action=action,
                                                                    outcome=outcome)


def _authorized(home, name):
    s = _settings(home, name)
    return s.get("allow_dangerous") is True and guard.verify(home, name, s.get("dangerous_auth"))


def _dangerous_status(agent, home, show):
    if _authorized(home, agent.name):
        show("warn", f"dangerous mode is ALLOWED for this agent. Revoke it: whatsclaw disallow-dangerous {agent.name}")
    elif agent.allow_dangerous is True:
        show("warn", "config.toml says allow_dangerous = true but there is no valid unlock record, so dangerous mode is "
                     f"locked. If you want it, run: whatsclaw allow-dangerous {agent.name}")
    else:
        show("ok", "dangerous mode: locked")


def _send_status(agent, home, show):
    s = _settings(home, agent.name)
    valid = s.get("allow_send_files") is True and guard.verify(home, agent.name, s.get("send_auth"), purpose="allow-send")
    if valid:
        show("warn", f"sending computer files is ALLOWED: the agent sends files when asked, and !send works from any "
                     f"folder. Turn it off: whatsclaw disallow-send {agent.name}")
    elif s.get("allow_send_files") is True or agent.allow_send_files is True:
        show("fail", "a file says sending computer files is allowed, but there is no valid unlock record, so it is OFF. "
                     "Someone may have edited settings.json or config.toml by hand. To clear it, run: whatsclaw "
                     f"disallow-send {agent.name}   (then allow-send again if you want it)")
    else:
        show("ok", "sending computer files: !send works in the allowed folders only; the agent can't send them")


DANGER_WARNING = """\
DANGEROUS MODE: please read this.

In dangerous mode the agent runs ANY command and edits ANY file as your user ({user}), with no permission
checks and no questions asked. A mistake, or a message that tricks the agent, can delete files, leak
secrets or run harmful commands. WhatsClaw blocks a short list of things (sudo, ssh keys, its own settings)
but that is a best-effort filter, not a sandbox. WhatsApp chats are not end-to-end encrypted.

Only turn this on for a computer or a virtual machine you could afford to lose. It lasts
{minutes} minutes per session, and every command is written to the agent's audit log (and sent to the chat
when show_tool_calls is true)."""


def _resume_status(agent, home, show):
    s = _settings(home, agent.name)
    valid = s.get("allow_resume") is True and guard.verify(home, agent.name, s.get("resume_auth"), purpose="allow-resume")
    if valid:
        show("warn", f"resuming Claude sessions from this computer is ALLOWED: the chat can list recent ones (!resume all) "
                     f"and carry one on (!resume ID). Turn it off: whatsclaw disallow-resume {agent.name}")
    elif s.get("allow_resume") is True or agent.allow_resume is True:
        show("fail", "a file says resuming Claude sessions from this computer is allowed, but there is no valid unlock "
                     "record, so it is OFF. Someone may have edited settings.json or config.toml by hand. To clear it, run: "
                     f"whatsclaw disallow-resume {agent.name}   (then allow-resume again if you want it)")
    else:
        show("ok", "resuming Claude sessions from this computer: off (the chat can still resume its own sessions)")


RESUME_WARNING = """\
RESUME CLAUDE SESSIONS FROM THIS COMPUTER: please read this.

With this on, you can type !resume all in the WhatsApp chat to list the recent Claude Code sessions on this computer
({user}), and !resume ID to carry one on in the chat. Those sessions hold everything ever typed into Claude Code
here, private things and any key you pasted into it, and the recap shows the end of the conversation. Anyone who can
message this agent can do the same: someone holding your unlocked phone could read the end of your past conversations.
WhatsApp agent chats are not end-to-end encrypted, so the recap passes through WhatsApp too.

A copy of the session is made; the original is not changed. Keys and tokens are masked in a recap, but that is a
best-effort filter, not a complete one. Agents cannot use this: only a message you type does."""


SEND_WARNING = """\
SEND FILES FROM THIS COMPUTER: please read this.

With this on, you can type !send /path/to/file in the WhatsApp chat and WhatsClaw uploads that file from this
computer ({user}), wherever it is, with no copy and no approval step. Anyone who can message this agent can do the
same: someone holding your unlocked phone could pull documents off this computer. WhatsApp agent chats are not
end-to-end encrypted, so the file passes through WhatsApp too.

Never sent, whatever is typed: ssh, aws and gpg folders, .env files, private keys and WhatsClaw's own settings.
That list is a best-effort filter, not a complete one. Agents cannot use this: only a message you type does."""


def _pick_agent(cfg, name, out, command="allow-dangerous"):
    names = [a.name for a in cfg.agents]
    if name:
        if name.lower() not in names:
            out(f"There is no agent called {name!r}. Your agents: {', '.join(names)}")
            return None
        return cfg.agent(name.lower())
    if len(cfg.agents) == 1:
        return cfg.agents[0]
    out(f"Which agent? Run again with its name: whatsclaw {command} NAME   (agents: " + ", ".join(names) + ")")
    return None


def cmd_allow_dangerous(args, home, out=print, ask=input, env=os.environ, stdin=None, stdout=None, make_code=None):
    """Unlock dangerous mode for one agent. Only a person at a terminal can do this (see guard.py)."""
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 2
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out)
    if agent is None:
        return 1
    out(DANGER_WARNING.format(user=os.environ.get("USER") or os.environ.get("USERNAME") or "your account",
                              minutes=agent.danger_minutes))
    code = make_code() if make_code else f"{secrets.randbelow(10000):04d}"
    out(f"\nTo allow dangerous mode for agent {agent.name!r}, type this code: {code}")
    try:
        typed = ask("> ").strip()
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed != code:
        out("The code didn't match. Nothing was changed.")
        return 1
    settings = _settings(home, agent.name)
    settings.set("dangerous_auth", guard.sign(home, agent.name, create=True))
    settings.set("allow_dangerous", True)
    _audit(home, agent.name, "allow-dangerous", "turned ON by a person at a terminal")
    try:
        C.set_agent_key(home, agent.name, "allow_dangerous", True)
        where = f"settings and {C.config_path(home)}"
    except C.ConfigError as e:
        where = f"settings only (config.toml not changed: {e})"
    out(f"\nDangerous mode is now ALLOWED for agent {agent.name!r} ({where}).\n"
        "It works right away; no restart is needed. In WhatsApp send +danger (or '@name +danger').\n"
        f"Revoke it any time with: whatsclaw disallow-dangerous {agent.name}")
    return 0


def cmd_allow_send(args, home, out=print, ask=input, env=os.environ, stdin=None, stdout=None, make_code=None):
    """Turn on !send for one agent. Only a person at a terminal can do this (see guard.py)."""
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 2
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "allow-send")
    if agent is None:
        return 1
    out(SEND_WARNING.format(user=os.environ.get("USER") or os.environ.get("USERNAME") or "your account"))
    code = make_code() if make_code else f"{secrets.randbelow(10000):04d}"
    out(f"\nTo allow sending files from this computer for agent {agent.name!r}, type this code: {code}")
    try:
        typed = ask("> ").strip()
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed != code:
        out("The code didn't match. Nothing was changed.")
        return 1
    settings = _settings(home, agent.name)
    settings.set("send_auth", guard.sign(home, agent.name, create=True, purpose="allow-send"))
    settings.set("allow_send_files", True)
    _audit(home, agent.name, "allow-send", "turned ON by a person at a terminal")
    try:
        C.set_agent_key(home, agent.name, "allow_send_files", True)
        where = f"settings and {C.config_path(home)}"
    except C.ConfigError as e:
        where = f"settings only (config.toml not changed: {e})"
    out(f"\nSending files is now ALLOWED for agent {agent.name!r} ({where}).\n"
        "It works right away; no restart is needed. In WhatsApp send: !send /full/path/to/file\n"
        f"Turn it off any time with: whatsclaw disallow-send {agent.name}")
    return 0


def cmd_allow_resume(args, home, out=print, ask=input, env=os.environ, stdin=None, stdout=None, make_code=None):
    """Let the chat list and attach Claude sessions from this computer. Only a person at a terminal can do this."""
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 2
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "allow-resume")
    if agent is None:
        return 1
    out(RESUME_WARNING.format(user=os.environ.get("USER") or os.environ.get("USERNAME") or "your account"))
    code = make_code() if make_code else f"{secrets.randbelow(10000):04d}"
    out(f"\nTo allow resuming Claude sessions from this computer for agent {agent.name!r}, type this code: {code}")
    try:
        typed = ask("> ").strip()
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed != code:
        out("The code didn't match. Nothing was changed.")
        return 1
    settings = _settings(home, agent.name)
    settings.set("resume_auth", guard.sign(home, agent.name, create=True, purpose="allow-resume"))
    settings.set("allow_resume", True)
    _audit(home, agent.name, "allow-resume", "turned ON by a person at a terminal")
    try:
        C.set_agent_key(home, agent.name, "allow_resume", True)
        where = f"settings and {C.config_path(home)}"
    except C.ConfigError as e:
        where = f"settings only (config.toml not changed: {e})"
    out(f"\nResuming Claude sessions from this computer is now ALLOWED for agent {agent.name!r} ({where}).\n"
        "It works right away; no restart is needed. In WhatsApp send: !resume all   (then: !resume ID)\n"
        f"Turn it off any time with: whatsclaw disallow-resume {agent.name}")
    return 0


def cmd_disallow_resume(args, home, out=print, env=os.environ):
    """Turn it off again. Safe to run from anywhere (it only removes permission)."""
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "disallow-resume")
    if agent is None:
        return 1
    settings = _settings(home, agent.name)
    settings.set("allow_resume", False)
    settings.set("resume_auth", None)
    _audit(home, agent.name, "disallow-resume", "turned OFF")
    try:
        C.set_agent_key(home, agent.name, "allow_resume", False)
    except C.ConfigError:
        pass
    out(f"Resuming Claude sessions from this computer is turned off again for agent {agent.name!r}.")
    return 0


def cmd_disallow_send(args, home, out=print, env=os.environ):
    """Turn !send off again. Safe to run from anywhere (it only removes permission)."""
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "disallow-send")
    if agent is None:
        return 1
    settings = _settings(home, agent.name)
    settings.set("allow_send_files", False)
    settings.set("send_auth", None)
    _audit(home, agent.name, "disallow-send", "turned OFF")
    try:
        C.set_agent_key(home, agent.name, "allow_send_files", False)
    except C.ConfigError:
        pass
    out(f"Sending files from this computer is turned off again for agent {agent.name!r}.")
    return 0


def cmd_disallow_dangerous(args, home, out=print, env=os.environ):
    """Take dangerous mode away again. Safe to run from anywhere (it only removes permission)."""
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out)
    if agent is None:
        return 1
    settings = _settings(home, agent.name)
    settings.set("allow_dangerous", False)
    settings.set("dangerous_auth", None)
    _audit(home, agent.name, "disallow-dangerous", "turned OFF")
    try:
        C.set_agent_key(home, agent.name, "allow_dangerous", False)
    except C.ConfigError:
        pass
    out(f"Dangerous mode is locked again for agent {agent.name!r}. Sessions in it fall back to approval mode "
        "on their next message.")
    return 0


def cmd_sessions_delete(args, home, out=print, ask=input, env=os.environ, stdin=None, stdout=None,
                        client_factory=AgentClient):
    """Delete one session for good from the terminal: its WhatsClaw data, Claude's saved conversation and the files
    WhatsClaw put on WhatsApp. `--dry-run` only shows what it would remove."""
    from .compat import safe_component
    from .router import SESSION_NAME_RE

    name = (args.name or "").lstrip("@").lower()
    if not SESSION_NAME_RE.match(name):
        out("A session name is 1 to 30 letters, digits, - or _. See the names with: whatsclaw list")
        return 1
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.agent, out, f"sessions delete {name} --agent")
    if agent is None:
        return 1
    data = C.agent_dir(home, agent.name)
    store = SessionStore(os.path.join(data, "sessions.json"))
    workspaces = os.path.join(data, "workspaces")
    sess = store.get(name)
    pending = None if sess else store.pending(name)  # a window that closed unexpectedly: its conversation can go too
    plan = sd.plan(name, sess or ({"backend": "claude-cli", "id": pending["id"]} if pending else None),
                   os.path.join(workspaces, safe_component(name)), workspaces, cs.projects_root(env),
                   [] if args.keep_whatsapp else store.media_of(name))
    if sess is None and pending is None and plan.nothing:
        out(f"Agent {agent.name!r} has no session called {name!r}.")
        return 1
    out(sd.describe(plan))
    if args.dry_run:
        out("\nDry run: nothing was deleted.")
        return 0
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 2
    from . import hub
    busy = hub.state_of(data, name)
    if busy != hub.IDLE:
        out(f"@{name} is {busy} right now, so it can't be deleted. Close it (or wait for the answer), then try again.")
        return 1
    if not args.yes:
        try:
            typed = ask(f"\nType the session name ({name}) to delete it for good: ").strip().lower().lstrip("@")
        except (EOFError, KeyboardInterrupt):
            typed = ""
        if typed != name:
            out("That didn't match. Nothing was deleted.")
            return 1
    deleter = None
    if plan.media_ids:
        try:
            deleter = client_factory(C.resolve_token(agent, env)).delete_media
        except Exception as e:  # noqa: BLE001
            plan.notes.append(f"the agent's WhatsApp key could not be read ({type(e).__name__}), so its WhatsApp files stay")
    result = sd.execute(plan, delete_media=deleter)
    store.forget(name)
    _audit(home, agent.name, f"sessions delete {name}",
           "failed: " + ", ".join(result.failed) if result.failed else "done")
    out("\n" + (sd.summary(plan, result) or "Nothing was left to delete."))
    out("The chat messages stay until you delete them in the WhatsApp app.")
    return 1 if result.failed else 0


def _model_source(agent, defaults):
    if agent.model:
        return "this agent's model setting"
    if M.is_claude(agent.backend):
        return "[defaults] claude_model" if defaults.get("claude_model") else "built-in default"
    return "the CLI's own default"


def cmd_model(args, home, out=print, env=os.environ):
    """Show or set the default model: for every Claude agent, or for one agent with --agent."""
    cfg = C.load_config(home, env)
    agent = None
    if args.agent:
        if args.agent.lower() not in [a.name for a in cfg.agents]:
            out(f"There is no agent called {args.agent!r}. Your agents: {', '.join(a.name for a in cfg.agents)}")
            return 1
        agent = cfg.agent(args.agent.lower())
    if not args.model:
        out("Default model (a session that picked its own with +model keeps it):\n")
        out(f"  {'agent':<14}{'backend':<16}{'default':<20}from")
        for a in cfg.agents:
            store = SessionStore(os.path.join(C.agent_dir(home, a.name), "sessions.json"))
            chosen = len(store.chosen_models())
            out(f"  {a.name:<14}{a.backend:<16}{(C.effective_model(a, cfg.defaults) or '-'):<20}{_model_source(a, cfg.defaults)}"
                + (f"  ({chosen} session(s) picked their own)" if chosen else ""))
        out("\nChange it:  whatsclaw model sonnet            every Claude agent\n"
            "            whatsclaw model opus --agent work   just that agent\n"
            "Models: " + ", ".join(M.ALIASES) + " or a full name like claude-sonnet-5-5.")
        return 0
    backend = agent.backend if agent else "claude-cli"
    name, problem = M.check_terminal(backend, args.model)
    if problem:
        out(problem)
        return 1
    try:
        if agent:
            C.set_agent_key(home, agent.name, "model", name)
        else:
            C.set_defaults_key(home, "claude_model", name)
    except C.ConfigError as e:
        out(str(e))
        return 1
    targets = [agent] if agent else [a for a in cfg.agents if M.is_claude(a.backend)]
    cleared = 0
    if args.all_sessions:
        for a in targets:
            cleared += SessionStore(os.path.join(C.agent_dir(home, a.name), "sessions.json")).clear_models()
    scope = f"agent {agent.name!r}" if agent else "every Claude agent that has no model of its own"
    out(f"Default model is now {name} for {scope}. A running WhatsClaw uses it from the next message, "
        "no restart needed." + (f"\nCleared the own-model choice of {cleared} session(s)." if args.all_sessions else
                               "\nSessions that picked their own model with +model keep it (add --all-sessions to reset them)."))
    return 0


# ---------------------------------------------------------------------------
# claude-token
# ---------------------------------------------------------------------------
TOKEN_WARNING = """\
Before you add a Claude token:
  - It must be YOUR OWN token, made with 'claude setup-token' on your own Claude subscription. Never use anyone else's.
  - WhatsClaw uses tokens one at a time, in order, and moves to the next only after Claude says one has reached
    its usage limit. It does not spread load or run them in parallel.
  - Anthropic's terms say plan limits assume ordinary, individual use. Read them, and use an API key instead if
    this agent serves other people or a business.
  - The token is saved on this computer only (owner-only file), never in config.toml, logs or chat."""


def _token_agent(cfg, name, out, command):
    agent = _pick_agent(cfg, name, out, command)
    if agent is not None and agent.backend != "claude-cli":
        out(f"Agent {agent.name!r} uses the {agent.backend} backend; Claude tokens only work with claude-cli agents.")
        return None
    return agent


def _next_token_file(home, agent):
    keys = os.path.join(home, "keys")
    os.makedirs(keys, mode=0o700, exist_ok=True)
    for n in range(1, T.MAX_TOKENS + 1):
        path = os.path.join(keys, f"{agent}-claude-{n}.token")
        if not os.path.exists(path):
            return path
    return None


def cmd_claude_token(args, home, out=print, ask=input, secret_fn=getpass.getpass, env=os.environ, stdin=None, stdout=None):
    """whatsclaw claude-token add|list|remove: the Claude tokens an agent uses one after another."""
    cfg = C.load_config(home, env)
    action = args.action
    if action == "list":
        any_shown = False
        for a in cfg.agents:
            if a.backend != "claude-cli" or (args.target and args.target.lower() != a.name):
                continue
            any_shown = True
            from .runtime import make_token_pool
            pool = make_token_pool(a, home, env)
            out(f"agent {a.name}:")
            lines = pool.describe() if pool is not None else []
            for line in lines or ["no tokens set up: it uses the Claude login on this computer"]:
                out(f"  {line}")
        if not any_shown:
            out("No matching Claude agent.")
        return 0
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 2
    if action == "remove":
        agent = _token_agent(cfg, args.agent, out, "claude-token remove LABEL --agent")
        if agent is None:
            return 1
        label = args.target or ""
        spec = next((s for s in agent.claude_tokens if T.label_of(s) == label), None)
        if spec is None:
            out(f"Agent {agent.name!r} has no token called {label!r}. Its tokens: "
                + (", ".join(T.label_of(s) for s in agent.claude_tokens) or "none"))
            return 1
        kind, rest = T.parse_spec(spec)
        keys = os.path.realpath(os.path.join(home, "keys"))
        path = os.path.realpath(os.path.expanduser(rest)) if kind == "file" else None
        ours = bool(path) and os.path.dirname(path) == keys
        if not args.yes:
            question = f"Remove token {label!r} from agent {agent.name!r}" + (" and delete its file" if ours else "") + "? [y/N] "
            if ask(question).strip().lower() not in ("y", "yes"):
                out("Nothing was changed.")
                return 1
        try:
            C.set_agent_key(home, agent.name, "claude_tokens", [s for s in agent.claude_tokens if s != spec])
        except C.ConfigError as e:
            out(str(e))
            return 1
        if ours:
            try:
                os.remove(path)
            except OSError:
                pass
        out(f"Removed {label!r}. A running WhatsClaw stops using it from the next message.")
        return 0
    # add
    agent = _token_agent(cfg, args.target, out, "claude-token add")
    if agent is None:
        return 1
    if len(agent.claude_tokens) >= T.MAX_TOKENS:
        out(f"Agent {agent.name!r} already has {T.MAX_TOKENS} tokens, which is the most. Remove one first.")
        return 1
    out(TOKEN_WARNING)
    if ask("\nType yes to add a token for agent " + repr(agent.name) + ": ").strip().lower() != "yes":
        out("Nothing was changed.")
        return 1
    if args.env:
        try:
            spec = f"env:{args.env}"
            T.parse_spec(spec)
        except ValueError as e:
            out(str(e))
            return 1
        shown = f"the environment variable {args.env} (set it where WhatsClaw runs)"
    else:
        value = _clean_key(secret_fn("Paste the token from 'claude setup-token' (hidden): "))
        if not value.startswith("sk-ant-") or len(value) < 40 or any(c.isspace() for c in value):
            out("That doesn't look like a Claude token (they start with sk-ant- and are long). Nothing was saved.")
            return 1
        path = _next_token_file(home, agent.name)
        if path is None:
            out("There is no free token file name left. Remove one first.")
            return 1
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value + "\n")
        spec = f"file:{path}"
        shown = f"the file {os.path.basename(path)} in {os.path.dirname(path)}"
    if T.label_of(spec) in [T.label_of(s) for s in agent.claude_tokens]:
        out(f"Agent {agent.name!r} already has a token called {T.label_of(spec)!r}. Nothing was changed.")
        return 1
    try:
        C.set_agent_key(home, agent.name, "claude_tokens", [*agent.claude_tokens, spec])
    except C.ConfigError as e:
        out(f"Could not update config.toml: {e}")
        return 1
    out(f"Added token {T.label_of(spec)!r} for agent {agent.name!r}, kept in {shown}.\n"
        "A running WhatsClaw uses it from the next message; no restart is needed. Check it with:\n"
        f"  whatsclaw doctor {agent.name} --online")
    return 0
