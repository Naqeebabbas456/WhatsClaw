"""Setting up WhatsClaw on Linux. Claude Code's installer works here; Node.js and the extras are left to your package manager."""
import shutil

from .. import plan
from . import _unix

NAME = "linux"
PATH_SEP = _unix.PATH_SEP
PYTHON_FIX = "install Python 3.9 or newer with your package manager"
CLAUDE_FIX = "curl -fsSL https://claude.ai/install.sh | bash"
CODEX_FIX = "npm install -g @openai/codex"


def package_manager(which=shutil.which):
    """Linux has no one package manager, so the setup check doesn't report one."""
    return None


def claude_step(pin=False, home=None):
    """Anthropic's own installer for Claude Code. `pin` asks for the version WhatsClaw was tested with."""
    return _unix.claude_step(pin, home)


def node_step(which=shutil.which, env=None):
    """Node.js is not installed for you on Linux. None when npm is already there."""
    if which("npm"):
        return None
    return plan.Step("node", "Node.js", notes=["Install Node.js with your package manager, then run setup again."])


def codex_steps(which=shutil.which, env=None):
    """The Codex CLI through npm."""
    return plan.npm_codex_steps(node_step(which, env))


def profile_path(shell, home=None):
    return _unix.profile_path(False, shell, home)


def persist_path(directory, env, home=None, out=print, dry_run=False, winreg_module=None):
    return _unix.persist_path(profile_path, directory, env, home, out, dry_run)


make_launcher = _unix.make_launcher
exe_in_prefix = _unix.exe_in_prefix
start_command = _unix.start_command
