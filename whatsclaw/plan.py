"""The pieces every operating system's setup plan is built from.

An Action is one thing to do (run a program, download and run an installer, change PATH, make the launcher). A Step is a
named list of Actions with notes. The macOS, Windows and Linux modules in whatsclaw/platforms build Steps from these.
"""
import os
from dataclasses import dataclass, field

CLAUDE_SCRIPT = {"unix": "https://claude.ai/install.sh", "windows": "https://claude.ai/install.ps1"}
POWERSHELL = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
PATH_MARK = "# added by WhatsClaw setup"


@dataclass
class Action:
    kind: str                                   # cmd, script, path or launcher
    args: list = field(default_factory=list)    # the program and its arguments (script: the interpreter)
    url: str = ""                               # script: where to download it from
    extra: list = field(default_factory=list)  # script: arguments after the downloaded file
    path: str = ""                              # path / launcher: the folder


@dataclass
class Step:
    key: str
    title: str
    actions: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def local_bin(home=None):
    """Where Claude Code's installer puts `claude`, and where WhatsClaw puts its launcher."""
    return os.path.join(home or os.path.expanduser("~"), ".local", "bin")


def norm_path(p):
    return os.path.normcase(os.path.normpath(os.path.expandvars(p)))


def claude_step_from(download, home=None):
    """The Claude Code step around one download action: Anthropic's own installer, then its folder on PATH."""
    return Step("claude", "Claude Code", [download, Action("path", path=local_bin(home))],
                ["Sign in afterwards by running 'claude' once (it opens your browser), or add a token from "
                 "'claude setup-token'."])


def npm_codex_steps(node, npm_bin=None):
    """Codex through npm, after the Node.js step `node` (None when npm is already there)."""
    steps = []
    if node is not None:
        steps.append(node)
        if not node.actions:
            return steps  # the note says what to do; nothing more can be planned
    actions = [Action("cmd", ["npm", "install", "-g", "@openai/codex"])]
    if npm_bin:
        actions.append(Action("path", path=npm_bin))
    steps.append(Step("codex", "Codex CLI", actions, ["Sign in afterwards with: codex login"]))
    return steps
