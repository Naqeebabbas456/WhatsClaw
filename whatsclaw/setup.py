"""`whatsclaw setup`: see what WhatsClaw needs on this computer, and get it all in place.

`--check` only looks and changes nothing. It reports Python, WhatsClaw itself, the AI programs (Claude Code, Codex),
the optional extras (LibreOffice, Tesseract, Poppler, voice notes) and whether an agent exists, and gives the exact
fix for anything missing. Everything that touches the computer is passed in, so tests run without installing anything.
"""
import importlib.util
import os
import sys
from dataclasses import dataclass

from . import __version__, deps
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
    """whatsclaw setup [--check]: shows what is installed and what is missing."""
    platform = inject.pop("platform", None) or deps.detect_platform()
    items = gather(home=home, env=env, platform=platform, **inject)
    for line in format_report(items, platform):
        out(line)
    return 1 if missing_required(items) else 0
