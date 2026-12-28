"""How `whatsclaw setup` installs what is missing: plans first, then a runner that can also just print them (--dry-run).

A plan is a list of Steps, each a list of Actions:
  cmd       run a program with arguments
  script    download an installer script from an allowed address, then run it (never piped straight into a shell)
  path      make a folder part of PATH (this window now, and every new window)
  launcher  make `whatsclaw` work in any window without activating the virtual environment

Nothing here runs unless the caller says so, and everything that touches the computer is passed in so tests install nothing.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import deps
from .backends.claude_cli import CLAUDE_TESTED

ALLOWED_HOSTS = ("claude.ai",)
CLAUDE_SCRIPT = {"unix": "https://claude.ai/install.sh", "windows": "https://claude.ai/install.ps1"}
POWERSHELL = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
MAX_SCRIPT_BYTES = 1_000_000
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


def _unix(platform):
    return platform != "windows"


# ---------------------------------------------------------------------------
# plans
# ---------------------------------------------------------------------------
def claude_step(platform, pin=False, home=None):
    """Anthropic's own installer for Claude Code. `pin` asks for the version WhatsClaw was tested with."""
    extra = [CLAUDE_TESTED] if pin else []
    if _unix(platform):
        action = Action("script", ["bash"], CLAUDE_SCRIPT["unix"], extra)
    else:
        action = Action("script", list(POWERSHELL), CLAUDE_SCRIPT["windows"], extra)
    return Step("claude", "Claude Code", [action, Action("path", path=local_bin(home))],
                ["Sign in afterwards by running 'claude' once (it opens your browser), or add a token from "
                 "'claude setup-token'."])


def node_step(platform, which=shutil.which, env=None):
    """Node.js, which the Codex install needs on Windows. None when npm is already there."""
    if which("npm"):
        return None
    if platform == "macos":
        if not which("brew"):
            return Step("node", "Node.js", notes=["Homebrew is missing, so Node.js can't be installed here. See https://brew.sh."])
        return Step("node", "Node.js", [Action("cmd", ["brew", "install", "node"])])
    if platform == "windows":
        if not which("winget"):
            return Step("node", "Node.js", notes=["winget is missing. Install Node.js (LTS) from https://nodejs.org, then run setup again."])
        env = os.environ if env is None else env
        folder = os.path.join(env.get("ProgramFiles", r"C:\Program Files"), "nodejs")
        return Step("node", "Node.js", [Action("cmd", ["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS",
                                                       "--accept-package-agreements", "--accept-source-agreements"]),
                                        Action("path", path=folder)])
    return Step("node", "Node.js", notes=["Install Node.js with your package manager, then run setup again."])


def codex_step(platform, which=shutil.which, env=None):
    """The Codex CLI: a Homebrew cask on macOS, npm elsewhere (installing Node.js first when it is missing)."""
    env = os.environ if env is None else env
    if platform == "macos":
        if which("brew"):
            return [Step("codex", "Codex CLI", [Action("cmd", ["brew", "install", "--cask", "codex"])],
                         ["Sign in afterwards with: codex login"])]
        return [Step("codex", "Codex CLI", notes=["Homebrew is missing. Install it from https://brew.sh, then run setup again."])]
    steps = []
    node = node_step(platform, which, env)
    if node is not None:
        steps.append(node)
        if not node.actions:
            return steps  # the note says what to do; nothing more can be planned
    npm_bin = os.path.join(env.get("APPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Roaming")), "npm") \
        if platform == "windows" else None
    actions = [Action("cmd", ["npm", "install", "-g", "@openai/codex"])]
    if npm_bin:
        actions.append(Action("path", path=npm_bin))
    steps.append(Step("codex", "Codex CLI", actions, ["Sign in afterwards with: codex login"]))
    return steps


def extras_step(platform, tools, languages=False, which=shutil.which, is_root=None):
    """LibreOffice, Tesseract and Poppler, through the same plans as `whatsclaw deps`."""
    plan = deps.make_plan(platform, list(tools), languages, which=which, is_root=is_root)
    return Step("extras", "Optional extras (" + ", ".join(deps.LABELS[t][0] for t in tools) + ")",
                [Action("cmd", list(c)) for c in plan.commands], list(plan.notes))


def voice_step(python=None):
    """Voice notes: the faster-whisper package, installed into the Python that runs WhatsClaw."""
    return Step("voice", "Voice notes (faster-whisper)",
                [Action("cmd", [python or sys.executable, "-m", "pip", "install", "faster-whisper>=1.0"])],
                ["The first voice note downloads a speech model once (about 150 MB for the default one)."])


def launcher_step(platform, home=None):
    """`whatsclaw` in any window. Only when this is a virtual environment; otherwise pip already put it on PATH."""
    if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
        return None
    folder = local_bin(home)
    return Step("launcher", "The 'whatsclaw' command", [Action("launcher", path=folder), Action("path", path=folder)])


# ---------------------------------------------------------------------------
# showing a plan
# ---------------------------------------------------------------------------
def describe(step):
    lines = [step.title]
    for a in step.actions:
        if a.kind == "cmd":
            lines.append("  $ " + deps.format_command(a.args))
        elif a.kind == "script":
            lines.append(f"  download {a.url}, then run it with {a.args[0]}" + (f" (version {a.extra[0]})" if a.extra else ""))
        elif a.kind == "path":
            lines.append(f"  add {a.path} to PATH")
        elif a.kind == "launcher":
            lines.append(f"  put a 'whatsclaw' launcher in {a.path}")
    for n in step.notes:
        lines.append(f"  note: {n}")
    return lines


# ---------------------------------------------------------------------------
# PATH and the launcher
# ---------------------------------------------------------------------------
def _norm(p):
    return os.path.normcase(os.path.normpath(os.path.expandvars(p)))


def profile_path(platform, shell, home=None):
    """The file in the home folder that the login shell reads, so a folder added to PATH stays there."""
    home = home or os.path.expanduser("~")
    name = os.path.basename(shell or "")
    if name == "zsh" or (platform == "macos" and name != "bash"):
        return os.path.join(home, ".zprofile")
    if name == "bash":
        return os.path.join(home, ".bash_profile" if platform == "macos" else ".bashrc")
    return os.path.join(home, ".profile")


def _add_to_unix_profile(directory, platform, env, home):
    path = profile_path(platform, env.get("SHELL"), home)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    if directory in text or ("$HOME/.local/bin" in text and directory == local_bin(home)):
        return None
    shown = directory.replace(home or os.path.expanduser("~"), "$HOME", 1)
    with open(path, "a", encoding="utf-8") as f:
        f.write(("" if text.endswith("\n") or not text else "\n") + f'{PATH_MARK}\nexport PATH="{shown}:$PATH"\n')
    return path


def _add_to_windows_user_path(directory, winreg_module=None):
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
        if any(_norm(p) == _norm(directory) for p in parts):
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


def ensure_on_path(directory, platform, env=None, home=None, out=print, dry_run=False, winreg_module=None):
    """Make `directory` part of PATH in this window now and in every new window. Returns True if anything changed."""
    env = os.environ if env is None else env
    will = "would add" if dry_run else "adding"
    sep = ";" if platform == "windows" else ":"   # the separator of the system being set up
    changed = False
    if not any(_norm(p) == _norm(directory) for p in env.get("PATH", "").split(sep) if p):
        out(f"  {will} {directory} to PATH for this window")
        if not dry_run:
            env["PATH"] = directory + sep + env.get("PATH", "")
        changed = True
    if platform == "windows":
        if dry_run:
            out(f"  would keep {directory} on your user PATH for new windows")
            return changed
        try:
            if _add_to_windows_user_path(directory, winreg_module):
                out(f"  kept {directory} on your user PATH for new windows")
                _announce_environment_change()
                changed = True
        except OSError as e:
            out(f"  could not change the user PATH ({e}); add {directory} in Settings > Environment variables")
    elif dry_run:
        out(f"  would add {directory} to PATH in {profile_path(platform, env.get('SHELL'), home)}")
    else:
        written = _add_to_unix_profile(directory, platform, env, home)
        if written:
            out(f"  added {directory} to PATH in {written}; new windows pick it up")
            changed = True
    return changed


def make_launcher(folder, platform, exe, out=print, dry_run=False):
    """A `whatsclaw` file in `folder` that starts the one inside the virtual environment (`exe`)."""
    if platform == "windows":
        path = os.path.join(folder, "whatsclaw.cmd")
        content = f'@"{exe}" %*\r\n'
    else:
        path = os.path.join(folder, "whatsclaw")
        content = None
    out(f"  launcher {path} -> {exe}")
    if dry_run:
        return path
    os.makedirs(folder, exist_ok=True)
    if content is not None:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
    else:
        if os.path.islink(path) or os.path.exists(path):
            os.remove(path)
        os.symlink(exe, path)
    return path


# ---------------------------------------------------------------------------
# running a plan
# ---------------------------------------------------------------------------
class DownloadError(Exception):
    pass


def fetch(url, timeout=60):
    """The bytes at an https address on an allowed host, no larger than a script should be."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise DownloadError(f"I only download installers over https from {', '.join(ALLOWED_HOSTS)}, not {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "whatsclaw-setup"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if urllib.parse.urlparse(r.geturl()).hostname not in ALLOWED_HOSTS:
                raise DownloadError("The download was redirected to an address I don't trust, so I stopped.")
            data = r.read(MAX_SCRIPT_BYTES + 1)
    except OSError as e:
        raise DownloadError(f"Could not download {url}: {e}") from None
    if len(data) > MAX_SCRIPT_BYTES or not data.strip():
        raise DownloadError("The downloaded installer looked wrong (empty or too large), so I did not run it.")
    return data


def run_step(step, platform, out=print, run=subprocess.run, fetcher=fetch, env=None, home=None, dry_run=False,
             exe=None, winreg_module=None):
    """Run one step. True if it worked. With dry_run nothing is downloaded, run or changed, only shown.
    A step with notes but nothing to run means 'this can't be installed here': the notes say why, and it is False."""
    if dry_run:
        out("[dry run] " + step.title)
        for line in describe(step)[1:]:
            out(line)
        return bool(step.actions)
    out(step.title)
    if not step.actions:
        for note in step.notes:
            out(f"  {note}")
        return False
    for a in step.actions:
        if a.kind == "cmd":
            out("  $ " + deps.format_command(a.args))
            try:
                result = run(a.args)
            except OSError as e:
                out(f"  Couldn't start it: {e}")
                return False
            if result.returncode != 0:
                out(f"  That command failed (exit code {result.returncode}). Nothing more was run for this step.")
                return False
        elif a.kind == "script":
            out(f"  downloading {a.url}")
            try:
                data = fetcher(a.url)
            except DownloadError as e:
                out(f"  {e}")
                return False
            with tempfile.TemporaryDirectory(prefix="wc-setup-") as folder:
                path = os.path.join(folder, "install" + (".ps1" if a.args[0] == "powershell" else ".sh"))
                with open(path, "wb") as f:
                    f.write(data)
                out("  $ " + deps.format_command([*a.args, "<the downloaded installer>", *a.extra]))
                try:
                    result = run([*a.args, path, *a.extra])
                except OSError as e:
                    out(f"  Couldn't start it: {e}")
                    return False
            if result.returncode != 0:
                out(f"  The installer failed (exit code {result.returncode}).")
                return False
        elif a.kind == "path":
            ensure_on_path(a.path, platform, env=env, home=home, out=out, winreg_module=winreg_module)
        elif a.kind == "launcher":
            if exe is None:
                exe = os.path.join(sys.prefix, "Scripts" if platform == "windows" else "bin",
                                   "whatsclaw.exe" if platform == "windows" else "whatsclaw")
            make_launcher(a.path, platform, exe, out=out)
    for note in step.notes:
        out(f"  note: {note}")
    return True
