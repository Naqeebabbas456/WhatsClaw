"""Open several sessions at once, each in its own terminal tab or window.

`whatsclaw start a b c` does not try to hold three Claude screens in one window (that would need a terminal of its own,
which is a different thing on every system). It asks the terminal program the computer already has to open one tab or
window per session, and each one simply runs the ordinary single-name command, so the per-session lock, the picker
rules and every check stay exactly as they are.

  Windows Terminal (wt)      tabs in the current window, else one console window each (cmd.exe)
  tmux, when already inside  a new tmux window each
  macOS Terminal             a new window each (macOS asks once if Terminal may be controlled)
  Linux / tmux installed     a detached tmux session; the last line says how to attach to it
  anything else              the exact commands are printed, to paste into separate windows

Nothing goes through a shell except what we build ourselves from session names (letters, digits, - and _, checked
again here) and quoted paths. The Claude keys are never part of any command.
"""
import os
import re
import shlex
import subprocess
import sys

NAME_RE = re.compile(r"^[a-z0-9_-]{1,30}$")
TMUX_SESSION = "whatsclaw"
HOME_VAR = "WHATSCLAW_HOME"


def argv_for(python, verb, name, options):
    """The command one tab runs: whatsclaw start|resume NAME with the options the person gave."""
    cmd = [python, "-m", "whatsclaw", verb, name]
    for flag, value in options:
        if value:
            cmd += [flag, value]
    return cmd


def posix_script(argv, home):
    """One line for `sh -c`: run the command with the same WhatsClaw folder; if it fails, wait so the message stays."""
    prefix = f"env {HOME_VAR}={shlex.quote(home)} " if home else ""
    run = prefix + " ".join(shlex.quote(a) for a in argv)
    return run + " || { printf '\\nPress Enter to close this window. '; read _; }"


def applescript_string(text):
    """A string literal for AppleScript: only backslash and double quote need a backslash."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def windows_command(argv, home):
    """What a Windows console runs: the command, keeping the window open afterwards so a message can be read."""
    if not home:
        return ["cmd.exe", "/k", *argv]
    line = f'set "{HOME_VAR}={home}" && ' + subprocess.list2cmdline(argv)
    return ["cmd.exe", "/k", line]


def method_for(system, env, which):
    """Which way to open windows here, from what is installed: a name used below, or None."""
    if system.startswith("win"):
        return "wt" if which("wt") else "console"
    if env.get("TMUX") and which("tmux"):
        return "tmux-here"
    if system == "darwin":
        return "terminal-app" if which("osascript") else None
    if which("tmux"):
        return "tmux-new"
    return None


def open_many(names, verb, options, home, out, env=None, system=None, which=None, run=None, spawn=None, python=None):
    """Open each of `names` in its own tab or window. 0 when they were opened (or the commands were printed because
    nothing could be), 1 when a window could not be opened."""
    from .compat import find_binary  # the same finder the rest of WhatsClaw uses (finds wt.exe, tmux, osascript)
    env = os.environ if env is None else env
    system = sys.platform if system is None else system
    which = which or find_binary
    run = run or (lambda argv: subprocess.run(argv, check=False).returncode)
    spawn = spawn or _spawn
    python = python or sys.executable
    for n in names:
        if not NAME_RE.match(n):
            raise ValueError(f"not a session name: {n!r}")
    commands = {n: argv_for(python, verb, n, options) for n in names}
    method = method_for(system, env, which)
    try:
        ok = _OPEN.get(method, _print_only)(names, commands, home, out, run, spawn) if method else False
    except OSError as e:
        out(f"Could not open the windows ({type(e).__name__}).")
        ok = False
    if method is None or not ok:
        _print_commands(names, commands, out, failed=method is not None)
        return 0 if method is None else 1
    out("Opened: " + ", ".join(f"@{n}" for n in names) + ". Each one is its own session; close one with /exit.")
    return 0


def _spawn(argv):
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(argv, creationflags=flags)
    return 0


def _wt(names, commands, home, out, run, spawn):
    argv = ["wt", "-w", "0"]
    for i, n in enumerate(names):
        if i:
            argv.append(";")
        argv += ["new-tab", "--title", n, *windows_command(commands[n], home)]
    return run(argv) == 0


def _console(names, commands, home, out, run, spawn):
    return all(spawn(windows_command(commands[n], home)) == 0 for n in names)


def _tmux_here(names, commands, home, out, run, spawn):
    return all(run(["tmux", "new-window", "-n", n, "sh -c " + shlex.quote(posix_script(commands[n], home))]) == 0
               for n in names)


def _tmux_new(names, commands, home, out, run, spawn):
    exists = run(["tmux", "has-session", "-t", TMUX_SESSION]) == 0
    for i, n in enumerate(names):
        shell = "sh -c " + shlex.quote(posix_script(commands[n], home))
        if i == 0 and not exists:
            argv = ["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-n", n, shell]
        else:
            argv = ["tmux", "new-window", "-t", TMUX_SESSION, "-n", n, shell]
        if run(argv) != 0:
            return False
    out(f"They are in the tmux session '{TMUX_SESSION}'. Open it with: tmux attach -t {TMUX_SESSION}")
    return True


def _terminal_app(names, commands, home, out, run, spawn):
    for n in names:
        shell = "sh -c " + shlex.quote(posix_script(commands[n], home))
        if run(["osascript", "-e", f"tell application \"Terminal\" to do script {applescript_string(shell)}"]) != 0:
            return False
    run(["osascript", "-e", 'tell application "Terminal" to activate'])
    return True


def _print_only(names, commands, home, out, run, spawn):
    return False


_OPEN = {"wt": _wt, "console": _console, "tmux-here": _tmux_here, "tmux-new": _tmux_new, "terminal-app": _terminal_app}


def _print_commands(names, commands, out, failed):
    out(("Could not open the windows for you." if failed else "I can't open windows on this computer automatically.")
        + " Run each of these in its own terminal window:")
    for n in names:
        out("  " + " ".join(shlex.quote(a) if " " in a else a for a in commands[n]))
