"""Setting up WhatsClaw on a Mac: Homebrew for the extras, Node.js and Codex, zsh's profile for PATH."""
import os
import shutil

from .. import plan
from . import _unix

NAME = "macos"
PATH_SEP = _unix.PATH_SEP
PYTHON_FIX = "brew install python@3.12   (Homebrew: https://brew.sh)"
CLAUDE_FIX = "curl -fsSL https://claude.ai/install.sh | bash"
CODEX_FIX = "brew install --cask codex"


def package_manager(which=shutil.which):
    """What installs the extras here, for the setup check: (label, found, detail, fix)."""
    brew = which("brew")
    return ("Homebrew", bool(brew), brew or "not installed (installs the extras)", "" if brew else "https://brew.sh")


def claude_step(pin=False, home=None):
    """Anthropic's own installer for Claude Code. `pin` asks for the version WhatsClaw was tested with."""
    return _unix.claude_step(pin, home)


def node_step(which=shutil.which, env=None):
    """Node.js through Homebrew. None when npm is already there."""
    if which("npm"):
        return None
    if not which("brew"):
        return plan.Step("node", "Node.js", notes=["Homebrew is missing, so Node.js can't be installed here. See https://brew.sh."])
    return plan.Step("node", "Node.js", [plan.Action("cmd", ["brew", "install", "node"])])


def codex_steps(which=shutil.which, env=None):
    """The Codex CLI as a Homebrew cask."""
    if which("brew"):
        return [plan.Step("codex", "Codex CLI", [plan.Action("cmd", ["brew", "install", "--cask", "codex"])],
                          ["Sign in afterwards with: codex login"])]
    return [plan.Step("codex", "Codex CLI", notes=["Homebrew is missing. Install it from https://brew.sh, then run setup again."])]


def profile_path(shell, home=None):
    return _unix.profile_path(True, shell, home)


def persist_path(directory, env, home=None, out=print, dry_run=False, winreg_module=None):
    return _unix.persist_path(profile_path, directory, env, home, out, dry_run)


make_launcher = _unix.make_launcher
exe_in_prefix = _unix.exe_in_prefix
start_command = _unix.start_command
