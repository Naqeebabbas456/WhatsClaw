"""Build the working parts (backend, router, WhatsApp client, bot) for one configured agent."""
import importlib.util
import os
import sys
import threading

from . import claude_tokens, guard
from .approvals import Audit, Broker, Gatekeeper, Policy, claude_deny_rules
from .backends import make_backend
from .bot import Bot
from .compat import hide_env
from .config import agent_dir, config_path, effective_model, load_config, resolve_token
from .livesocket import LiveServer
from .prompt import build_system
from .retention import purge
from .router import Router
from .sessions import SessionStore
from .settings import AgentSettings
from .state import State
from .stt import Transcriber
from .whatsapp import AgentClient


def make_transcriber(defaults, log=None):
    """One shared speech-to-text model, loaded in the background so the first voice note isn't slow.

    Returns None when voice is switched off or faster-whisper isn't installed.
    """
    log = log or (lambda msg: print(msg, file=sys.stderr))
    if not defaults.get("stt", True):
        return None
    if not importlib.util.find_spec("faster_whisper"):
        log("Voice notes are disabled: pip install -e '.[voice]' to enable them.")
        return None
    transcriber = Transcriber(defaults.get("stt_model", "base"), language=defaults.get("stt_language"))

    def preload():
        try:
            transcriber.load()
            log("Voice model ready.")
        except Exception as e:  # noqa: BLE001
            log(f"Voice model failed to load: {e}")

    threading.Thread(target=preload, daemon=True).start()
    return transcriber


class ModelDefault:
    """The agent's default model. It is read again from config.toml whenever that file changes, so
    `whatsclaw model NAME` (or an edit by hand) applies to a running agent on its next message."""

    def __init__(self, home, agent, defaults, env=os.environ):
        self.home, self.name, self.env = home, agent.name, env
        self.value = effective_model(agent, defaults)
        self.stamp = self._stamp()

    def _stamp(self):
        try:
            return os.stat(config_path(self.home)).st_mtime_ns
        except OSError:
            return None

    def __call__(self):
        stamp = self._stamp()
        if stamp != self.stamp:
            self.stamp = stamp
            try:
                cfg = load_config(self.home, self.env)
                self.value = effective_model(cfg.agent(self.name), cfg.defaults)
            except Exception:  # noqa: BLE001  (a half-saved file: keep the last good value)
                pass
        return self.value


class TokenSpecs:
    """The agent's claude_tokens list, read again from config.toml whenever that file changes, so a token added with
    `whatsclaw claude-token add` is used from the next message without a restart."""

    def __init__(self, home, agent, env=os.environ):
        self.home, self.name, self.env = home, agent.name, env
        self.value = list(agent.claude_tokens)
        self.stamp = self._stamp()

    def _stamp(self):
        try:
            return os.stat(config_path(self.home)).st_mtime_ns
        except OSError:
            return None

    def __call__(self):
        stamp = self._stamp()
        if stamp != self.stamp:
            self.stamp = stamp
            try:
                self.value = list(load_config(self.home, self.env).agent(self.name).claude_tokens)
            except Exception:  # noqa: BLE001  (a half-saved file: keep the last good list)
                pass
        return self.value


def make_token_pool(agent, home, env=os.environ):
    """The agent's Claude token pool, or None when it has no claude_tokens (it then uses the signed-in login)."""
    if agent.backend != "claude-cli" or not agent.claude_tokens:
        return None
    return claude_tokens.TokenPool(TokenSpecs(home, agent, env), os.path.join(agent_dir(home, agent.name), "claude-tokens.json"),
                                   env=env, agent=agent.name)


def hide_secrets(agent, env=os.environ):
    """Keep this agent's own secrets out of every program an agent starts."""
    names = [agent.token_env]
    for spec in agent.claude_tokens:
        kind, rest = claude_tokens.parse_spec(spec)
        if kind == "env":
            names.append(rest)
    hide_env(*names)


def build_bot(agent, defaults, home, transcriber=None, env=os.environ, warn=None, about=None, **bot_options):
    """`bot_options` (log, limiter, stop) are passed straight to Bot."""
    data = agent_dir(home, agent.name)
    os.makedirs(data, exist_ok=True)
    token = resolve_token(agent, env, warn)
    hide_secrets(agent, env)
    options = dict(agent.options)
    pool = make_token_pool(agent, home, env)
    if pool is not None:
        options["claude_pool"] = pool
    backend = make_backend(agent.backend, build_system(agent.system_prompt), data, model=effective_model(agent, defaults),
                           tools=agent.tools, options=options)
    if agent.tools == "none" and not backend.can_restrict_tools and warn:
        warn(f"tools = 'none' cannot be enforced by the {backend.name} backend.")
    workspaces = os.path.join(data, "workspaces")
    # Approval modes (+default, +plan, +edits): allow_stream = false in config.toml locks them off; true turns them on;
    # unset lets the owner turn them on from the chat (after a yes). Auto mode works the same with allow_auto.
    # What the chat decides is kept in settings.json and wins over true. Dangerous mode is different: it needs the
    # signed record that only `whatsclaw allow-dangerous` (a person, in a terminal) can write.
    settings = AgentSettings(os.path.join(data, "settings.json"))
    locked = agent.allow_stream is False
    saved = settings.get("allow_stream")
    enabled = not locked and (saved if isinstance(saved, bool) else agent.allow_stream is True)
    auto_locked = locked or agent.allow_auto is False
    saved_auto = settings.get("allow_auto")
    auto_enabled = enabled and not auto_locked and (saved_auto if isinstance(saved_auto, bool) else agent.allow_auto is True)
    gate = None
    if not locked:
        if enabled and not getattr(backend, "streaming", False) and warn:
            warn(f"stream mode is on but the {backend.name} backend can't ask for approvals; +stream will be refused.")
        gate = Gatekeeper(Policy(agent.allow, agent.deny, protected=[home]), Broker(timeout=agent.approval_timeout),
                          Audit(os.path.join(data, "audit.log")))

    tampered = set()

    def unlocked(flag, token, purpose, what):
        """True only for a valid signed unlock. A flag set without one means the file was edited by hand: refuse,
        and say so once in the audit log (and on screen), because an agent trying to unlock itself looks like that."""
        claimed = settings.get(flag) is True
        ok = claimed and guard.verify(home, agent.name, settings.get(token), purpose=purpose)
        if claimed and not ok and flag not in tampered:
            tampered.add(flag)
            Audit(os.path.join(data, "audit.log")).write(
                session="-", tool="guard", action=f"settings.json says {what} is allowed, but it has no valid signature",
                outcome="ignored: edited by hand? only 'whatsclaw " + purpose + "' at a terminal can turn this on")
            if warn:
                warn(f"agent {agent.name}: settings say {what} is allowed but the signature is invalid, so it stays off. "
                     f"Someone edited settings.json by hand. Run 'whatsclaw {purpose}' yourself if you want it on.")
        return ok

    def dangerous_allowed():
        return unlocked("allow_dangerous", "dangerous_auth", "allow-dangerous", "dangerous mode")

    def send_allowed():
        return unlocked("allow_send_files", "send_auth", "allow-send", "sending computer files")

    def resume_allowed():
        return unlocked("allow_resume", "resume_auth", "allow-resume", "resuming Claude sessions from this computer")

    client = AgentClient(token)
    router = Router(SessionStore(os.path.join(data, "sessions.json")), backend, workspaces, about=about,
                    stream_enabled=enabled, stream_locked=locked,
                    on_stream_change=lambda on: settings.set("allow_stream", on),
                    agent_name=agent.name, auto_enabled=auto_enabled, auto_locked=auto_locked,
                    on_auto_change=lambda on: settings.set("allow_auto", on), dangerous_allowed=dangerous_allowed,
                    danger_minutes=agent.danger_minutes, turn_timeout=agent.turn_timeout,
                    deny_rules=claude_deny_rules(home, agent.deny), models=agent.models,
                    default_model=ModelDefault(home, agent, defaults, env), send_allowed=send_allowed,
                    send_audit=lambda session, action, outcome: Audit(os.path.join(data, "audit.log")).write(
                        session=session, tool="send", action=action[:2000], outcome=outcome),
                    protected=[home], send_roots=agent.send_roots, resume_allowed=resume_allowed,
                    resume_audit=lambda session, action, outcome: Audit(os.path.join(data, "audit.log")).write(
                        session=session, tool="resume", action=action[:2000], outcome=outcome),
                    media_deleter=client.delete_media,
                    delete_audit=lambda session, action, outcome: Audit(os.path.join(data, "audit.log")).write(
                        session=session, tool="delete", action=action[:2000], outcome=outcome))
    bot = Bot(client, router, State(os.path.join(data, "state.json")),
              os.path.join(workspaces, "_incoming"), max_age=int(defaults.get("max_age_seconds", 900)),
              transcriber=transcriber if agent.stt else None, gate=gate, file_gap=bot_options.pop("file_gap", 2),
              housekeeping=lambda: purge(workspaces, agent.keep_files_days), show_tools=agent.show_tool_calls,
              **bot_options)
    if agent.live_socket:  # started by bot.run(); a terminal joins it with `whatsclaw attach`
        bot.live = LiveServer(data, bot.hub, agent.name, on_say=bot.terminal_say, on_stop=bot.terminal_stop,
                              audit=lambda action: Audit(os.path.join(data, "audit.log")).write(
                                  session="-", tool="terminal", action=action, outcome="ok"))
    return bot
