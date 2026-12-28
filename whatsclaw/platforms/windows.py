"""Setting up WhatsClaw on Windows: winget for Node.js, the user PATH in the registry, a whatsclaw.cmd launcher."""
import os
import shutil

from .. import plan
from ..backends.claude_cli import CLAUDE_TESTED

NAME = "windows"
PATH_SEP = ";"
PYTHON_FIX = "winget install -e --id Python.Python.3.12"
CLAUDE_FIX = "irm https://claude.ai/install.ps1 | iex   (in PowerShell)"
CODEX_FIX = "npm install -g @openai/codex   (needs Node.js: winget install -e --id OpenJS.NodeJS.LTS)"


def package_manager(which=shutil.which):
    """What installs the extras here, for the setup check: (label, found, detail, fix)."""
    winget, choco = which("winget"), which("choco")
    return ("winget / Chocolatey", bool(winget or choco), winget or choco or "neither found (they install the extras)",
            "" if (winget or choco) else "update 'App Installer' in the Microsoft Store")


def claude_step(pin=False, home=None):
    """Anthropic's own installer for Claude Code. `pin` asks for the version WhatsClaw was tested with."""
    extra = [CLAUDE_TESTED] if pin else []
    return plan.claude_step_from(plan.Action("script", list(plan.POWERSHELL), plan.CLAUDE_SCRIPT["windows"], extra), home)


def node_step(which=shutil.which, env=None):
    """Node.js through winget, which the Codex install needs. None when npm is already there."""
    if which("npm"):
        return None
    if not which("winget"):
        return plan.Step("node", "Node.js", notes=["winget is missing. Install Node.js (LTS) from https://nodejs.org, then run setup again."])
    env = os.environ if env is None else env
    folder = os.path.join(env.get("ProgramFiles", r"C:\Program Files"), "nodejs")
    return plan.Step("node", "Node.js", [plan.Action("cmd", ["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS",
                                                              "--accept-package-agreements", "--accept-source-agreements"]),
                                         plan.Action("path", path=folder)])


def codex_steps(which=shutil.which, env=None):
    """The Codex CLI through npm, installing Node.js first when it is missing."""
    env = os.environ if env is None else env
    npm_bin = os.path.join(env.get("APPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Roaming")), "npm")
    return plan.npm_codex_steps(node_step(which, env), npm_bin)


def profile_path(shell, home=None):
    """Windows keeps PATH in the registry, not in a profile file; this is only for a bash shell such as Git Bash."""
    home = home or os.path.expanduser("~")
    name = os.path.basename(shell or "")
    if name == "zsh":
        return os.path.join(home, ".zprofile")
    return os.path.join(home, ".bashrc" if name == "bash" else ".profile")


def _add_to_user_path(directory, winreg_module=None):
    """Add `directory` to the user's PATH in the registry (kept for every new window). True if it was added."""
    if winreg_module is None:
        import winreg as winreg_module
    w = winreg_module
    with w.OpenKey(w.HKEY_CURRENT_USER, "Environment", 0, w.KEY_READ | w.KEY_WRITE) as key:
        try:
            value, kind = w.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", w.REG_EXPAND_SZ
        parts = [p for p in value.split(";") if p]
        if any(plan.norm_path(p) == plan.norm_path(directory) for p in parts):
            return False
        w.SetValueEx(key, "Path", 0, kind or w.REG_EXPAND_SZ, ";".join(parts + [directory]))
    return True


def _announce_environment_change():
    """Tell Windows the environment changed, so new windows see the new PATH without logging out."""
    try:
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
    except Exception:  # not Windows, or the call is refused: the next sign-in picks the change up anyway
        pass


def persist_path(directory, env, home=None, out=print, dry_run=False, winreg_module=None):
    """Keep `directory` on the user PATH for new windows. True if it was added."""
    if dry_run:
        out(f"  would keep {directory} on your user PATH for new windows")
        return False
    try:
        if _add_to_user_path(directory, winreg_module):
            out(f"  kept {directory} on your user PATH for new windows")
            _announce_environment_change()
            return True
    except OSError as e:
        out(f"  could not change the user PATH ({e}); add {directory} in Settings > Environment variables")
    return False


def make_launcher(folder, exe, out=print, dry_run=False):
    """A `whatsclaw.cmd` file in `folder` that starts the program inside the virtual environment (`exe`)."""
    path = os.path.join(folder, "whatsclaw.cmd")
    out(f"  launcher {path} -> {exe}")
    if dry_run:
        return path
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(f'@"{exe}" %*\r\n')
    return path


def exe_in_prefix(prefix):
    return os.path.join(prefix, "Scripts", "whatsclaw.exe")


def start_command(exe):
    return f'& "{exe}"'
