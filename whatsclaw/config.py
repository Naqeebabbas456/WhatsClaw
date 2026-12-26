"""Agent configuration.

Settings live in ``<home>/config.toml`` (home defaults to ``~/.whatsclaw``)::

    [defaults]
    stt = true
    max_parallel = 3

    [[agent]]
    name = "malik"
    account = "personal"        # a label only: WhatsApp enforces its own 5-agents-per-account limit
    backend = "claude-cli"
    token_env = "MALIK_TOKEN"   # exactly one of token_env / token_file / token_keyring

API keys are never stored in the config file itself. With no config file, the older
single-agent setup (WHATSAPP_AGENT_TOKEN + WHATSCLAW_* variables) keeps working.
"""
import os
import re
import stat
from dataclasses import dataclass, field

from . import claude_tokens, models

try:  # Python 3.11+
    import tomllib
except ImportError:  # pragma: no cover - older Pythons use the tomli backport
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,29}$")
TOOLS = ("none", "read")
MAX_AGENTS = 10         # soft: two WhatsApp accounts x 5 agents
PER_ACCOUNT = 5         # WhatsApp's own limit; we only warn
LEGACY_NAME = "default"
KEYRING_SERVICE = "whatsclaw"

# Keys every agent understands. Anything else is passed on to its backend as an option.
AGENT_KEYS = ("name", "account", "backend", "token_env", "token_file", "token_keyring",
              "model", "system_prompt", "tools", "stt", "allow_stream", "approval_timeout", "allow", "deny",
              "allow_auto", "allow_dangerous", "allow_send_files", "allow_resume", "send_roots", "turn_timeout", "danger_minutes", "models", "keep_files_days",
              "show_tool_calls", "claude_tokens", "live_socket")
INHERITED = ("backend", "model", "system_prompt", "tools", "stt", "keep_files_days", "send_roots", "show_tool_calls",
             "live_socket")

DEFAULTS = {"stt": True, "stt_model": "base", "stt_language": None, "max_age_seconds": 900,
            "max_parallel": 3, "backend": "claude-cli", "tools": "read", "keep_files_days": 30}


class ConfigError(ValueError):
    """The configuration is unusable. Messages never contain API keys."""


@dataclass
class AgentConfig:
    name: str
    backend: str = "claude-cli"
    account: str = ""
    token_env: str = None
    token_file: str = None
    token_keyring: bool = False
    model: str = None
    system_prompt: str = None
    tools: str = "read"
    stt: bool = True
    allow_stream: object = None  # True: stream mode on. False: locked, chat can never turn it on. Unset: chat can enable it after a yes.
    allow_auto: object = None    # like allow_stream, for +auto
    allow_dangerous: object = None  # written by `whatsclaw allow-dangerous`; the real unlock is a signed record
    allow_send_files: object = None  # written by `whatsclaw allow-send`; the real unlock is a signed record
    allow_resume: object = None  # written by `whatsclaw allow-resume`; the real unlock is a signed record
    turn_timeout: int = 900      # seconds an auto or dangerous task may run before it is stopped
    danger_minutes: int = 30     # a dangerous session falls back to approval mode after this long
    keep_files_days: int = 30    # files you send (and files made for you) are deleted after this many days; 0 keeps them
    show_tool_calls: bool = False  # true: also send a line for each action a stream task takes (it is always in audit.log)
    live_socket: bool = True     # false: no terminal can attach to this agent (whatsclaw attach)
    send_roots: object = None  # folders !send may read from without `whatsclaw allow-send`; None: the default three; []: none
    models: list = field(default_factory=list)  # model names a chat may pick with +model (empty: the Claude aliases)
    claude_tokens: list = field(default_factory=list)  # "env:NAME" / "file:PATH" Claude tokens, tried in order (claude-cli only)
    approval_timeout: int = 600  # seconds to wait for yes/no before treating it as "no"
    allow: list = field(default_factory=list)  # Bash commands that run without asking (whole words from the start)
    deny: list = field(default_factory=list)   # text that blocks an action outright
    options: dict = field(default_factory=dict)  # backend-specific keys from the config file


@dataclass
class Config:
    agents: list
    defaults: dict
    warnings: list = field(default_factory=list)
    path: str = None  # the config file, or None for the legacy environment setup

    def agent(self, name):
        for a in self.agents:
            if a.name == name:
                return a
        raise ConfigError(f"no agent named {name!r} (configured: {', '.join(a.name for a in self.agents) or 'none'})")


def home_dir(env=os.environ):
    return os.path.expanduser(env.get("WHATSCLAW_HOME", "~/.whatsclaw"))


def config_path(home):
    return os.path.join(home, "config.toml")


def agent_dir(home, name):
    """Where one agent keeps its state, sessions and workspaces.

    The pre-multi-agent layout put these directly in ``home``. Claude Code ties a session to
    the folder it ran in, so moving that data would break resuming old sessions; the agent
    called ``default`` therefore keeps using ``home`` while that old data exists.
    """
    new = os.path.join(home, "agents", name)
    if name == LEGACY_NAME and not os.path.isdir(new):
        if any(os.path.exists(os.path.join(home, f)) for f in ("state.json", "sessions.json")):
            return home
    return new


def load_config(home, env=os.environ):
    path = config_path(home)
    if os.path.exists(path):
        return parse_config(_read_toml(path), path)
    return legacy_config(env)


def _read_toml(path):
    if tomllib is None:
        raise ConfigError("Reading config.toml needs the 'tomli' package on Python < 3.11: pip install tomli")
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from None


def parse_config(data, path=None):
    defaults = dict(DEFAULTS)
    raw_defaults = data.get("defaults", {})
    if not isinstance(raw_defaults, dict):
        raise ConfigError("[defaults] must be a table")
    defaults.update(raw_defaults)
    if defaults.get("claude_model") is not None:
        _, problem = models.check_terminal("claude-cli", defaults["claude_model"])
        if problem:
            raise ConfigError(f"[defaults] claude_model: {problem}")
    raw_agents = data.get("agent", [])
    if not isinstance(raw_agents, list):
        raise ConfigError("agents must be written as [[agent]] tables")
    agents, seen = [], set()
    for i, raw in enumerate(raw_agents, 1):
        a = _make_agent(raw, defaults, i)
        if a.name in seen:
            raise ConfigError(f"agent name {a.name!r} is used twice")
        seen.add(a.name)
        agents.append(a)
    if not agents:
        raise ConfigError(f"No agents in {path or 'the config'}. Add one with: whatsclaw add")
    return Config(agents, defaults, _warnings(agents), path)


def _make_agent(raw, defaults, index):
    if not isinstance(raw, dict):
        raise ConfigError(f"agent #{index} must be a table")
    name = str(raw.get("name", "")).strip().lower()
    if not NAME_RE.match(name):
        raise ConfigError(f"agent #{index}: name {raw.get('name')!r} must be 1-30 characters: "
                          "lowercase letters, digits, '-' or '_', starting with a letter or digit")
    merged = {k: defaults[k] for k in INHERITED if defaults.get(k) is not None}
    merged.update(raw)
    tools = merged.get("tools", "read")
    if tools not in TOOLS:
        raise ConfigError(f"agent {name}: tools must be one of {', '.join(TOOLS)} (got {tools!r})")
    sources = [k for k in ("token_env", "token_file") if merged.get(k)] + (["token_keyring"] if merged.get("token_keyring") else [])
    if len(sources) != 1:
        raise ConfigError(f"agent {name}: give exactly one key source: token_env, token_file or token_keyring = true "
                          "(keys are never stored in config.toml itself)")
    for key in ("allow_stream", "allow_auto", "allow_dangerous", "allow_send_files", "allow_resume", "show_tool_calls",
                "live_socket"):
        if merged.get(key) is not None and not isinstance(merged[key], bool):
            raise ConfigError(f"agent {name}: {key} must be true or false")
    limits = {}
    for key, default, low, high in (("turn_timeout", 900, 30, 86400), ("danger_minutes", 30, 1, 1440),
                                    ("keep_files_days", 30, 0, 3650)):
        value = merged.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ConfigError(f"agent {name}: {key} must be a whole number from {low} to {high}")
        limits[key] = value
    timeout = merged.get("approval_timeout", 600)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 10 <= timeout <= 86400:
        raise ConfigError(f"agent {name}: approval_timeout must be a whole number of seconds from 10 to 86400")
    rules = {}
    for key in ("allow", "deny"):
        value = merged.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ConfigError(f"agent {name}: {key} must be a list of strings")
        rules[key] = value
    roots = merged.get("send_roots")
    if roots is not None and (not isinstance(roots, list) or not all(isinstance(r, str) and r.strip() for r in roots)):
        raise ConfigError(f"agent {name}: send_roots must be a list of folders, for example "
                          "send_roots = [\"~/Desktop\", \"~/Documents\"] (an empty list turns manual !send off until you "
                          "run whatsclaw allow-send)")
    listed = merged.get("models", [])
    if not isinstance(listed, list) or not all(isinstance(m, str) and m.strip() and not any(c.isspace() for c in m)
                                                for m in listed):
        raise ConfigError(f"agent {name}: models must be a list of model names, for example models = [\"sonnet\", \"opus\"]")
    tokens = raw.get("claude_tokens", [])  # per agent only: tokens are never shared through [defaults]
    try:
        claude_tokens.check_specs(tokens)
    except ValueError as e:
        raise ConfigError(f"agent {name}: {e}") from None
    if tokens and str(merged.get("backend", "claude-cli")) != "claude-cli":
        raise ConfigError(f"agent {name}: claude_tokens only works with the claude-cli backend")
    options = {k: v for k, v in merged.items() if k not in AGENT_KEYS}
    return AgentConfig(
        name=name, backend=str(merged.get("backend", "claude-cli")), account=str(merged.get("account", "")),
        token_env=merged.get("token_env") or None, token_file=merged.get("token_file") or None,
        token_keyring=bool(merged.get("token_keyring")), model=merged.get("model") or None,
        system_prompt=merged.get("system_prompt") or None, tools=tools,
        stt=bool(merged.get("stt", True)), allow_stream=merged.get("allow_stream"), allow_auto=merged.get("allow_auto"),
        allow_dangerous=merged.get("allow_dangerous"),
        allow_send_files=merged.get("allow_send_files"), allow_resume=merged.get("allow_resume"),
        show_tool_calls=bool(merged.get("show_tool_calls")), live_socket=merged.get("live_socket") is not False,
        send_roots=list(roots) if roots is not None else None, turn_timeout=limits["turn_timeout"],
        danger_minutes=limits["danger_minutes"], keep_files_days=limits["keep_files_days"], models=list(listed),
        approval_timeout=timeout, allow=rules["allow"], deny=rules["deny"], options=options, claude_tokens=list(tokens))


def _warnings(agents):
    out = []
    if len(agents) > MAX_AGENTS:
        out.append(f"{len(agents)} agents configured; WhatsApp allows 5 per account, so more than "
                   f"{MAX_AGENTS} (two accounts) is unusual.")
    per = {}
    for a in agents:
        per.setdefault(a.account, []).append(a.name)
    for account, names in per.items():
        if account and len(names) > PER_ACCOUNT:
            out.append(f"{len(names)} agents are labelled account {account!r} but WhatsApp allows {PER_ACCOUNT} "
                       f"per account: {', '.join(names)}")
    return out


def legacy_config(env=os.environ):
    """The original setup: one agent from WHATSAPP_AGENT_TOKEN and WHATSCLAW_* variables."""
    if not env.get("WHATSAPP_AGENT_TOKEN"):
        raise ConfigError("No agents configured. Run 'whatsclaw add', or set WHATSAPP_AGENT_TOKEN "
                          "(WhatsApp > Settings > Agents > your agent > Chat info > API key).")
    defaults = dict(DEFAULTS)
    defaults.update({
        "stt": env.get("WHATSCLAW_STT", "on") != "off",
        "stt_model": env.get("WHATSCLAW_STT_MODEL", "base"),
        "stt_language": env.get("WHATSCLAW_STT_LANGUAGE") or None,
        "max_age_seconds": int(env.get("WHATSCLAW_MAX_AGE_SECONDS", "900")),
    })
    backend = env.get("WHATSCLAW_BACKEND") or ("anthropic-api" if env.get("ANTHROPIC_API_KEY") else "claude-cli")
    # The old setup never passed a model to the claude CLI, so keep ignoring a stale CLAUDE_MODEL there.
    model = None if backend == "claude-cli" else (env.get("WHATSCLAW_MODEL") or env.get("CLAUDE_MODEL") or None)
    agent = AgentConfig(name=LEGACY_NAME, backend=backend, token_env="WHATSAPP_AGENT_TOKEN", model=model,
                        stt=defaults["stt"])
    return Config([agent], defaults, [], None)


def resolve_token(agent, env=os.environ, warn=None):
    """Return the agent's WhatsApp API key from its configured source."""
    if agent.token_env:
        value = env.get(agent.token_env)
        if not value:
            raise ConfigError(f"agent {agent.name}: environment variable {agent.token_env} is not set")
        return value.strip()
    if agent.token_file:
        path = os.path.expanduser(agent.token_file)
        try:
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
            mode = os.stat(path).st_mode
        except OSError as e:
            raise ConfigError(f"agent {agent.name}: cannot read key file {path} ({e.strerror})") from None
        if warn and os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
            warn(f"agent {agent.name}: key file {path} is readable by other users; run: chmod 600 {path}")
        if not value:
            raise ConfigError(f"agent {agent.name}: key file {path} is empty")
        return value
    try:
        import keyring
    except ImportError:
        raise ConfigError(f"agent {agent.name}: token_keyring needs the keyring package: pip install keyring") from None
    value = keyring.get_password(KEYRING_SERVICE, agent.name)
    if not value:
        raise ConfigError(f"agent {agent.name}: no key in the system keychain (run: whatsclaw add)")
    return value


# ---------------------------------------------------------------------------
# Writing config.toml (used by `whatsclaw add` / `remove`)
# ---------------------------------------------------------------------------
_BARE = re.compile(r"^[A-Za-z0-9_-]+$")
HEADER = ("# WhatsClaw configuration. Docs: README.md\n"
          "# API keys never go in this file: each agent names where its key lives\n"
          "# (token_env, token_file or token_keyring).\n")


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        import json
        return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{toml_key(k)} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise ConfigError(f"cannot write a {type(v).__name__} to config.toml")


def toml_key(k):
    return k if _BARE.match(k) else toml_value(k)


def agent_block(fields):
    """One [[agent]] table as text."""
    lines = ["[[agent]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in fields.items() if v is not None]
    return "\n".join(lines) + "\n"


def dump_toml(data):
    out = [f"{toml_key(k)} = {toml_value(v)}" for k, v in data.items() if k not in ("defaults", "agent")]
    text = "\n".join(out) + ("\n\n" if out else "")
    if data.get("defaults"):
        text += "[defaults]\n" + "".join(f"{toml_key(k)} = {toml_value(v)}\n" for k, v in data["defaults"].items()
                                          if v is not None) + "\n"
    text += "\n".join(agent_block(a) for a in data.get("agent", []))
    return text


def read_raw(home):
    """The config file as plain dicts, or {} if there is none."""
    path = config_path(home)
    return _read_toml(path) if os.path.exists(path) else {}


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def legacy_as_raw(env=os.environ):
    """The environment-variable setup written out as config.toml data (so `add` doesn't drop it)."""
    cfg = legacy_config(env)
    a = cfg.agents[0]
    fields = {"name": a.name, "backend": a.backend, "model": a.model, "token_env": a.token_env}
    changed = {k: v for k, v in cfg.defaults.items() if DEFAULTS.get(k) != v and k in
              ("stt", "stt_model", "stt_language", "max_age_seconds") and v is not None}
    return {"defaults": changed, "agent": [fields]}


def remove_agent(home, name):
    """Rewrite config.toml without agent `name`. Returns the removed agent's raw table, or None.
    (Rewriting drops any comments in the file.)"""
    path = config_path(home)
    data = read_raw(home)
    agents = data.get("agent", [])
    keep = [a for a in agents if str(a.get("name", "")).strip().lower() != name]
    if len(keep) == len(agents):
        return None
    removed = [a for a in agents if a not in keep][0]
    data["agent"] = keep
    write_text(path, HEADER + "\n" + dump_toml(data))
    return removed


_AGENT_HEADER = re.compile(r"^\s*\[\[\s*agent\s*\]\]\s*(#.*)?$")
_TABLE_HEADER = re.compile(r"^\s*\[")
_NAME_LINE = re.compile(r"""^\s*name\s*=\s*(['"])(.*?)\1""")


def effective_model(agent, defaults):
    """The model an agent uses when a session has not chosen one (sonnet unless configured)."""
    return models.default_for(agent.backend, agent.model, defaults.get("claude_model"))


def _agent_blocks(lines):
    """(first line, line after the last) of every [[agent]] table."""
    blocks, start = [], None
    for i, line in enumerate(lines):
        if _AGENT_HEADER.match(line) or _TABLE_HEADER.match(line):
            if start is not None:
                blocks.append((start, i))
            start = i if _AGENT_HEADER.match(line) else None
    if start is not None:
        blocks.append((start, len(lines)))
    return blocks


def set_agent_key(home, name, key, value):
    """Set `key = value` inside agent `name`'s [[agent]] table, touching nothing else (comments stay).

    Keeps config.toml.bak, and puts the old file back if the result would not load. Raises ConfigError when
    there is no config file or no such agent in it.
    """
    path = config_path(home)
    if not os.path.exists(path):
        raise ConfigError(f"There is no {path}. Run 'whatsclaw add' first.")
    with open(path, encoding="utf-8", newline="") as f:
        original = f.read()
    lines = original.splitlines(keepends=True)
    for start, end in _agent_blocks(lines):
        found = [i for i in range(start + 1, end) if (m := _NAME_LINE.match(lines[i])) and m.group(2).strip().lower() == name]
        if not found:
            continue
        existing = [i for i in range(start + 1, end) if re.match(r"^\s*" + re.escape(key) + r"\s*=", lines[i])]
        new_line = f"{key} = {toml_value(value)}\n"
        if existing:
            lines[existing[0]] = new_line
        else:
            if not lines[found[0]].endswith("\n"):
                lines[found[0]] += "\n"
            lines.insert(found[0] + 1, new_line)
        break
    else:
        raise ConfigError(f"Agent {name!r} is not in {path}.")
    _write_checked(path, original, "".join(lines))


def _write_checked(path, original, text):
    """Replace config.toml, keeping a .bak, and put the old file back if the new one would not load."""
    write_text(path + ".bak", original)
    write_text(path, text)
    try:
        parse_config(_read_toml(path), path)
    except ConfigError:
        write_text(path, original)
        raise


def set_defaults_key(home, key, value):
    """Set `key = value` in the [defaults] table (made if missing), touching nothing else."""
    path = config_path(home)
    if not os.path.exists(path):
        raise ConfigError(f"There is no {path}. Run 'whatsclaw add' first.")
    with open(path, encoding="utf-8", newline="") as f:
        original = f.read()
    lines = original.splitlines(keepends=True)
    new_line = f"{key} = {toml_value(value)}\n"
    start = next((i for i, line in enumerate(lines) if re.match(r"^\s*\[\s*defaults\s*\]\s*(#.*)?$", line)), None)
    if start is not None:
        end = next((i for i in range(start + 1, len(lines)) if _TABLE_HEADER.match(lines[i])), len(lines))
        existing = [i for i in range(start + 1, end) if re.match(r"^\s*" + re.escape(key) + r"\s*=", lines[i])]
        if existing:
            lines[existing[0]] = new_line
        else:
            if not lines[start].endswith("\n"):
                lines[start] += "\n"
            lines.insert(start + 1, new_line)
    else:
        first = next((i for i, line in enumerate(lines) if _TABLE_HEADER.match(line)), len(lines))
        if first == len(lines) and lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines[first:first] = ["[defaults]\n", new_line, "\n"]
    _write_checked(path, original, "".join(lines))
