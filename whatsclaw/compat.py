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


# Names of variables that hold WhatsClaw's own secrets (a WhatsApp key given through the environment, a Claude
# token). WhatsClaw registers them as it starts; no program an agent starts can see them.
HIDE_ENV = set()


def hide_env(*names):
    HIDE_ENV.update(n.upper() for n in names if n)


def agent_env(extra=None, drop=()):
    """The environment for every program an agent starts, without WhatsClaw's own secrets. WHATSCLAW_AGENT lets
    `whatsclaw allow-dangerous` see that it was started by an agent, and refuse. ``extra`` adds variables and
    ``drop`` removes more."""
    hidden = HIDE_ENV | {n.upper() for n in drop}
    env = {k: v for k, v in os.environ.items() if k.upper() not in hidden}
    env["WHATSCLAW_AGENT"] = "1"
    env.update(extra or {})
    return env


def run(cmd, input_text, cwd, timeout, env=None):
    """subprocess.run with UTF-8 in and out (Windows defaults to a legacy code page)."""
    return subprocess.run(cmd, input=input_text, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, cwd=cwd, env=env if env is not None else agent_env())


def find_binary(binary):
    """Full path of a CLI (a string, or the first item of an argument list), or None if it isn't installed."""
    name = binary[0] if isinstance(binary, (list, tuple)) else binary
    return shutil.which(name)


def _extra_dirs(name):
    """Places an optional tool lives when its installer doesn't add it to PATH (common on Windows, and for
    Homebrew when WhatsClaw is started from a service)."""
    import glob
    import sys

    if sys.platform == "win32":
        pf = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
        local = os.environ.get("LOCALAPPDATA", "")
        home = os.path.expanduser("~")
        found = []
        if name == "tesseract":
            found += [os.path.join(p, "Tesseract-OCR") for p in pf] + [os.path.join(local, "Programs", "Tesseract-OCR")]
        if name == "pdftoppm":
            found += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "oschwartz10612.Poppler*",
                                            "*", "Library", "bin"))
            found += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "oschwartz10612.Poppler*",
                                            "Library", "bin"))
            found += [os.path.join(home, "scoop", "shims"), os.path.join(r"C:\ProgramData", "chocolatey", "bin")]
        return found
    return ["/opt/homebrew/bin", "/usr/local/bin"] if sys.platform == "darwin" else []


def find_tool(name):
    """Full path of an optional helper program (tesseract, pdftoppm), looking beyond PATH, or None."""
    found = shutil.which(name)
    if found:
        return found
    for folder in _extra_dirs(name):
        found = shutil.which(name, path=folder)
        if found:
            return found
    return None


def version_of(cmd, timeout=20):
    """First line of `<cmd> --version`, or None if it can't be run."""
    try:
        r = run([*cmd, "--version"], None, None, timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (r.stdout or r.stderr or "").strip().splitlines()
    return out[0] if r.returncode == 0 and out else None
