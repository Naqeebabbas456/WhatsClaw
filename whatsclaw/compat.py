"""Small helpers that keep WhatsClaw working the same on macOS, Linux and Windows."""
import os
import shutil
import subprocess

# Names Windows refuses as file or folder names (with or without an extension).
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_component(name, fallback="file"):
    """Make one path component valid on every OS (reserved names, trailing dots/spaces)."""
    name = (name or "").rstrip(" .") or fallback
    if name.split(".")[0].lower() in _RESERVED:
        name = "_" + name
    return name


def command(binary):
    """Resolve a CLI to a full path (finds claude.exe / codex.cmd on Windows). A list is used as-is."""
    if isinstance(binary, (list, tuple)):
        return list(binary)
    return [shutil.which(binary) or binary]


def agent_env():
    """The environment for every program an agent starts. WHATSCLAW_AGENT lets `whatsclaw allow-dangerous`
    see that it was started by an agent, and refuse."""
    return {**os.environ, "WHATSCLAW_AGENT": "1"}


def run(cmd, input_text, cwd, timeout):
    """subprocess.run with UTF-8 in and out (Windows defaults to a legacy code page)."""
    return subprocess.run(cmd, input=input_text, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, cwd=cwd, env=agent_env())


def find_binary(binary):
    """Full path of a CLI (a string, or the first item of an argument list), or None if it isn't installed."""
    name = binary[0] if isinstance(binary, (list, tuple)) else binary
    return shutil.which(name)


def version_of(cmd, timeout=20):
    """First line of `<cmd> --version`, or None if it can't be run."""
    try:
        r = run([*cmd, "--version"], None, None, timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (r.stdout or r.stderr or "").strip().splitlines()
    return out[0] if r.returncode == 0 and out else None
