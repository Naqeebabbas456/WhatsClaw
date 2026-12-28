"""`whatsclaw setup`: see what WhatsClaw needs on this computer, and get it all in place.

`--check` only looks and changes nothing. It reports Python, WhatsClaw itself, the AI programs (Claude Code, Codex),
the optional extras (LibreOffice, Tesseract, Poppler, voice notes) and whether an agent exists, and gives the exact
fix for anything missing. Everything that touches the computer is passed in, so tests run without installing anything.
"""
import argparse
import datetime
import getpass
import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass

from . import __version__, deps, guard, installers, manage
from . import config as C
from .backends.claude_cli import CLAUDE_TESTED
from .compat import find_binary, version_of

MIN_PYTHON = (3, 9)
PYTHON_FIX = {"macos": "brew install python@3.12   (Homebrew: https://brew.sh)",
              "windows": "winget install -e --id Python.Python.3.12",
              "linux": "install Python 3.9 or newer with your package manager"}
CLAUDE_FIX = {"macos": "curl -fsSL https://claude.ai/install.sh | bash",
              "windows": "irm https://claude.ai/install.ps1 | iex   (in PowerShell)",
              "linux": "curl -fsSL https://claude.ai/install.sh | bash"}
CODEX_FIX = {"macos": "brew install --cask codex",
             "windows": "npm install -g @openai/codex   (needs Node.js: winget install -e --id OpenJS.NodeJS.LTS)",
             "linux": "npm install -g @openai/codex"}
# Folders that are synced to the cloud or that the system protects: files get locked there, or access is refused.
RISKY_FOLDERS = ("downloads", "desktop", "onedrive", "icloud", "mobile documents")


@dataclass
class Item:
    key: str
    label: str
    state: str          # "ok", "miss" or "warn"
    detail: str = ""
    fix: str = ""
    need: str = "optional"   # "required", "ai" (one of Claude or Codex is enough) or "optional"


def _family(platform):
    return platform if platform in ("macos", "windows") else "linux"


def _py_text(py):
    return ".".join(str(n) for n in py[:3])


def risky_folder(path):
    """The name of the synced or protected folder `path` is in, or None."""
    parts = [p.lower() for p in os.path.normpath(path).replace("\\", "/").split("/") if p]
    for part in parts:
        for name in RISKY_FOLDERS:
            if part.startswith(name):
                return part
    return None


def gather(home=None, env=None, which=find_binary, version=version_of, status=deps.status, platform=None,
           py=None, root=None, find_spec=importlib.util.find_spec):
    """Every item the check reports. Nothing is changed and nothing is installed."""
    env = os.environ if env is None else env
    platform = platform or deps.detect_platform()
    family = _family(platform)
    py = py or tuple(sys.version_info)
    root = root if root is not None else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    items = []

    ok = tuple(py[:2]) >= MIN_PYTHON
    items.append(Item("python", "Python", "ok" if ok else "miss",
                      f"{_py_text(py)}" + ("" if ok else f" is too old, WhatsClaw needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer"),
                      "" if ok else PYTHON_FIX[family], "required"))
    items.append(Item("whatsclaw", "WhatsClaw", "ok", f"version {__version__}", need="required"))

    risky = risky_folder(root)
    if risky:
        items.append(Item("folder", "Install folder", "warn", f"{root} is inside '{risky}', which is synced or protected",
                          "move the folder somewhere plain, such as your home folder (~/WhatsClaw or C:\\Users\\you\\WhatsClaw)"))

    claude = which("claude")
    if claude:
        v = version([claude]) or "version unknown"
        items.append(Item("claude", "Claude Code", "ok", f"{claude}  ({v}; tested with {CLAUDE_TESTED})", need="ai"))
    else:
        items.append(Item("claude", "Claude Code", "miss", "not found on PATH", CLAUDE_FIX[family], "ai"))
    codex = which("codex")
    if codex:
        items.append(Item("codex", "Codex CLI", "ok", f"{codex}  ({version([codex]) or 'version unknown'})", need="ai"))
    else:
        items.append(Item("codex", "Codex CLI", "miss", "not found on PATH", CODEX_FIX[family], "ai"))

    found = status()
    for tool in deps.TOOLS:
        label, why = deps.LABELS[tool]
        items.append(Item(tool, label, "ok" if found.get(tool) else "miss",
                          found.get(tool) or f"not installed ({why})",
                          "" if found.get(tool) else "whatsclaw deps --install"))
    has_voice = find_spec("faster_whisper") is not None
    items.append(Item("voice", "Voice notes (faster-whisper)", "ok" if has_voice else "miss",
                      "installed" if has_voice else "not installed",
                      "" if has_voice else 'pip install -e ".[voice]"'))

    if family == "macos":
        brew = which("brew")
        items.append(Item("packages", "Homebrew", "ok" if brew else "miss", brew or "not installed (installs the extras)",
                          "" if brew else "https://brew.sh"))
    elif family == "windows":
        winget, choco = which("winget"), which("choco")
        items.append(Item("packages", "winget / Chocolatey", "ok" if (winget or choco) else "miss",
                          winget or choco or "neither found (they install the extras)",
                          "" if (winget or choco) else "update 'App Installer' in the Microsoft Store"))

    n = agent_count(home, env)
    items.append(Item("agent", "WhatsApp agent", "ok" if n else "miss",
                      f"{n} configured" if n else "none yet", "" if n else "whatsclaw setup, or whatsclaw add"))
    return items


def agent_count(home, env):
    if home:
        try:
            n = len(C.read_raw(home).get("agent", []))
        except (OSError, ValueError, C.ConfigError):
            n = 0
        if n:
            return n
    return 1 if env.get("WHATSAPP_AGENT_TOKEN") else 0


def by_key(items):
    return {i.key: i for i in items}


def missing_required(items):
    """Items without which WhatsClaw cannot work: Python, WhatsClaw, and at least one of Claude or Codex."""
    bad = [i for i in items if i.need == "required" and i.state != "ok"]
    ai = [i for i in items if i.need == "ai"]
    if ai and not any(i.state == "ok" for i in ai):
        bad.append(Item("ai", "An AI program", "miss", "neither Claude Code nor Codex was found",
                        " or ".join(i.fix for i in ai if i.fix), "required"))
    return bad


def format_report(items, platform):
    tag = {"ok": "ok  ", "miss": "miss", "warn": "warn"}
    lines = [f"WhatsClaw setup check ({platform})"]
    for i in items:
        lines.append(f"  {tag[i.state]} {i.label}: {i.detail}".rstrip())
        if i.fix and i.state != "ok":
            lines.append(f"       fix: {i.fix}")
    bad = missing_required(items)
    optional = [i.label for i in items if i.need == "optional" and i.state == "miss" and i.key != "agent"]
    lines.append("")
    if bad:
        lines.append("Needed before WhatsClaw can work: " + ", ".join(i.label for i in bad) + ".")
    else:
        lines.append("Everything WhatsClaw needs to run is here.")
    if optional:
        lines.append("Optional and missing: " + ", ".join(optional) + ".")
    return lines


def cmd_setup(args, home, out=print, env=None, **inject):
    """whatsclaw setup: look at this computer, install what is missing (asking first), add the agent, check it."""
    if getattr(args, "check", False):
        platform = inject.pop("platform", None) or deps.detect_platform()
        items = gather(home=home, env=env, platform=platform, **inject)
        for line in format_report(items, platform):
            out(line)
        return 1 if missing_required(items) else 0
    return Wizard(args, home, out=out, env=env, **inject).run()


class Wizard:
    """The guided setup. Everything it touches is passed in, so a test can answer the questions and install nothing."""

    def __init__(self, args, home, out=print, env=None, ask=input, secret=getpass.getpass, run=subprocess.run,
                 fetcher=installers.fetch, which=find_binary, version=version_of, status=deps.status, platform=None,
                 py=None, root=None, find_spec=importlib.util.find_spec, stdin=None, stdout=None, ancestors=None,
                 winreg_module=None, is_root=None, client_factory=None):
        self.args, self.home = args, home
        self.client_factory = client_factory or manage.AgentClient
        self.env = os.environ if env is None else env
        self.dry = bool(getattr(args, "dry_run", False))
        self.yes = bool(getattr(args, "yes", False))
        self.platform = platform or deps.detect_platform()
        self.ask, self.secret, self.run_cmd, self.fetcher = ask, secret, run, fetcher
        self.which, self.version, self.status, self.find_spec = which, version, status, find_spec
        self.py, self.root, self.stdin, self.stdout, self.ancestors = py, root, stdin, stdout, ancestors
        self.winreg_module, self.is_root = winreg_module, is_root
        self.problems = []
        self._log_path = None if self.dry or not home else os.path.join(home, "setup.log")
        self._log = None     # switched on in run(), once it is certain that a person is at the keyboard
        self._out = out

    # -- talking to the person ------------------------------------------------------------------------------
    def say(self, text="", show=True):
        if show:
            self._out(text)
        if self._log:
            try:
                fd = os.open(self._log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
            except OSError:
                self._log = None

    def yes_no(self, question, default=True):
        """A yes or no question. With --yes (and in a dry run) the default is taken without asking."""
        if self.yes or self.dry:
            return default
        while True:
            answer = self.ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
            if answer == "":
                return default
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no"):
                return False
            self.say("  Please answer y or n.")

    def title(self, text):
        self.say(f"\n== {text} ==")

    def items(self):
        return by_key(gather(home=self.home, env=self.env, which=self.which, version=self.version, status=self.status,
                             platform=self.platform, py=self.py, root=self.root, find_spec=self.find_spec))

    # -- the steps --------------------------------------------------------------------------------------------
    def install(self, steps, question):
        """Show the steps, ask once, run them. True if they all worked (or in a dry run)."""
        steps = [s for s in steps if s is not None]
        if not steps:
            return True
        if self.dry:
            return all([installers.run_step(s, self.platform, out=self.say, dry_run=True) for s in steps])
        for step in steps:
            for line in installers.describe(step):
                self.say(line)
        if not self.yes_no(question):
            self.say("  Skipped.")
            return False
        ok = True
        for step in steps:
            ok = installers.run_step(step, self.platform, out=self.say, run=self.run_cmd, fetcher=self.fetcher,
                                     env=self.env, home=self.home, winreg_module=self.winreg_module) and ok
            if not ok:
                break
        return ok

    def run(self):
        if not self.dry:
            try:
                guard.require_human(self.env, self.stdin, self.stdout, self.ancestors)
            except guard.GuardError as e:
                self.say(str(e))
                return 2
        if self._log_path:
            os.makedirs(self.home, exist_ok=True)
            self._log = self._log_path
            self.say(f"--- setup {datetime.datetime.now().isoformat(timespec='seconds')} on {self.platform} ---", show=False)
        self.say(f"WhatsClaw setup ({self.platform})" + ("  [dry run: nothing will be changed]" if self.dry else ""))
        for line in format_report(list(self.items().values()), self.platform):
            self.say(line)
        self.launcher()
        if not getattr(self.args, "skip_ai", False):
            self.ai()
        if not getattr(self.args, "minimal", False):
            self.extras()
        if self.dry:
            self.say("\nThat is everything setup would do. Run it again without --dry-run to do it.")
            return 0
        self.agent()
        return self.finish()

    def launcher(self):
        step = installers.launcher_step(self.platform)
        if step is None or self.which("whatsclaw"):
            return
        self.title("The whatsclaw command")
        self.install([step], "Make 'whatsclaw' work in every window, without activating the environment?")

    def ai(self):
        self.title("Your AI program")
        have = self.items()
        claude, codex = have["claude"].state == "ok", have["codex"].state == "ok"
        wanted = []
        if not claude and not codex:
            self.say("WhatsClaw needs Claude Code or Codex to answer your messages.")
            if self.yes or self.dry:
                wanted = ["claude"]
            else:
                choice = self.ask("Which one do you want to use? 1 = Claude Code, 2 = Codex, 3 = both [1] ").strip() or "1"
                wanted = {"1": ["claude"], "2": ["codex"], "3": ["claude", "codex"]}.get(choice, ["claude"])
        elif not codex and self.yes_no("Claude Code is installed. Install Codex too?", default=False):
            wanted = ["codex"]
        elif not claude and self.yes_no("Codex is installed. Install Claude Code too?", default=False):
            wanted = ["claude"]
        else:
            self.say("Found: " + ", ".join(n for n, ok in (("Claude Code", claude), ("Codex", codex)) if ok) + ".")
        steps = []
        for name in wanted:
            if name == "claude":
                steps.append(installers.claude_step(self.platform, pin=getattr(self.args, "pin_claude", False)))
            else:
                steps += installers.codex_step(self.platform, which=self.which, env=self.env)
        if not steps:
            return
        if not self.install(steps, "Install " + " and ".join(s.title for s in steps) + " now?"):
            if not self.dry:
                self.problems.append("an AI program")
            return
        if self.dry:
            return
        after = self.items()
        for name, label, fix in (("claude", "Claude Code", "Open a new window and run 'claude --version'"),
                                 ("codex", "Codex CLI", "Open a new window and run 'codex --version'")):
            if name in wanted:
                if after[name].state == "ok":
                    self.say(f"  {label} is ready: {after[name].detail}")
                else:
                    self.say(f"  {label} was installed but this window can't find it yet. {fix}; if it prints a version, run setup again.")
                    self.problems.append(label)
        if "claude" in wanted and after["claude"].state == "ok":
            self.say("\nClaude Code must be signed in once. This opens it; sign in in your browser, then type /exit.")
            if self.yes_no("Open Claude Code to sign in now?", default=True):
                self.run_cmd([self.which("claude")])
        if "codex" in wanted and after["codex"].state == "ok":
            self.say("\nCodex must be signed in once. Run: codex login")

    def extras(self):
        have = self.items()
        missing = [t for t in deps.TOOLS if have[t].state != "ok"]
        voice = have["voice"].state != "ok"
        if not missing and not voice:
            return
        self.title("Optional extras")
        self.say("Not needed to start. They add: " + "; ".join(
            [deps.LABELS[t][0] + " (" + deps.LABELS[t][1] + ")" for t in missing]
            + (["voice notes"] if voice else [])) + ".")
        self.say("LibreOffice is a large download; the others are small.")
        steps = []
        if missing:
            steps.append(installers.extras_step(self.platform, missing, which=self.which, is_root=self.is_root))
        if voice:
            steps.append(installers.voice_step())
        steps = [s for s in steps if s.actions or s.notes]
        runnable = [s for s in steps if s.actions]
        for s in steps:
            if not s.actions:
                for n in s.notes:
                    self.say(f"  {n}")
        if runnable and not self.install(runnable, "Install them now?"):
            return

    def agent(self):
        if self.items()["agent"].state == "ok":
            return
        self.title("Your WhatsApp agent")
        self.say("In WhatsApp open Settings > Agents, create an agent, then its chat > Chat info > API key, and copy the key.")
        if not self.yes_no("Add the agent now?"):
            self.say("Later, run: whatsclaw add")
            return
        have = self.items()
        usable = [b for b, k in (("claude-cli", "claude"), ("codex-cli", "codex")) if have[k].state == "ok"]
        backend = usable[0] if usable else "claude-cli"
        if len(usable) > 1 and not self.yes:
            backend = "codex-cli" if self.ask("Which should it use? 1 = Claude Code, 2 = Codex [1] ").strip() == "2" else "claude-cli"
        existing = [str(a.get("name", "")).lower() for a in C.read_raw(self.home).get("agent", [])]
        name = "default"
        while not self.yes:
            name = (self.ask("Agent name (a label for you) [default] ").strip().lower() or "default")
            if C.NAME_RE.match(name) and name not in existing:
                break
            self.say("  Use 1-30 letters, digits, - or _ that no other agent uses.")
        ns = argparse.Namespace(name=name, backend=backend, account="", model=None, tools=None, key_source="file",
                                token_env=None, key_stdin=False, no_check=False, force=False, interactive=True)
        for attempt in range(3):
            try:
                code = manage.cmd_add(ns, self.home, input_fn=self.ask, secret_fn=self.secret, out=self.say, env=self.env,
                                      client_factory=self.client_factory)
            except C.ConfigError as e:
                self.say(f"  {e}")
                if "rejected" in str(e) and attempt < 2 and self.yes_no("Try the key again?"):
                    continue
                self.problems.append("the agent")
                return
            if code:
                self.problems.append("the agent")
            elif backend == "claude-cli":
                self.token(name)
            return

    def token(self, name):
        self.say("\nA Claude token (from 'claude setup-token') is only needed on a computer where you can't sign in with a "
                 "browser, or to carry on with a second Claude account when one reaches its limit.")
        if self.yes_no("Add a Claude token now?", default=False):
            ns = argparse.Namespace(action="add", target=name, agent=None, env=None, yes=False)
            manage.cmd_claude_token(ns, self.home, out=self.say, ask=self.ask, secret_fn=self.secret, env=self.env,
                                    stdin=self.stdin, stdout=self.stdout)

    def exe_path(self):
        """The whatsclaw program of this environment, by full path. It works in the window setup was started from, where
        the short command may not be on PATH yet (PATH changes only reach windows opened afterwards)."""
        win = self.platform == "windows"
        path = os.path.join(sys.prefix, "Scripts" if win else "bin", "whatsclaw.exe" if win else "whatsclaw")
        return path if os.path.exists(path) else None

    def finish(self):
        self.title("Checking everything")
        code = manage.cmd_doctor(argparse.Namespace(names=[], online=True), self.home, out=self.say, env=self.env,
                                 client_factory=self.client_factory)
        if code:
            self.problems.append("something the check above marked [FAIL]")
        self.title("Done")
        if self.problems:
            self.say("Still to fix: " + ", ".join(self.problems) + ". Fix those, then run: whatsclaw setup")
        else:
            self.say("WhatsClaw is ready.")
        exe = self.exe_path()
        if exe:
            shown = f'& "{exe}"' if self.platform == "windows" else f'"{exe}"'
            self.say(f"Start it now:    {shown} run   (leave that window open)\n"
                     "In a new window the short command works too: whatsclaw run")
        else:
            self.say("Start it:        whatsclaw run   (leave that window open)")
        self.say("Check any time:  whatsclaw doctor --online\n"
                 "See this again:  whatsclaw setup --check")
        if self._log:
            self.say(f"A record of this run (no keys) is in {self._log}", show=True)
        return 1 if self.problems else 0
