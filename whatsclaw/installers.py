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

from . import deps, platforms
from .plan import (Action, Step, CLAUDE_SCRIPT, POWERSHELL, PATH_MARK, local_bin,  # noqa: F401  (re-exported for callers)
                   norm_path as _norm)

ALLOWED_HOSTS = ("claude.ai",)
MAX_SCRIPT_BYTES = 1_000_000


# ---------------------------------------------------------------------------
# plans: each one is built by the module for the operating system (whatsclaw/platforms)
# ---------------------------------------------------------------------------
def claude_step(platform, pin=False, home=None):
    """Anthropic's own installer for Claude Code. `pin` asks for the version WhatsClaw was tested with."""
    return platforms.for_platform(platform).claude_step(pin, home)


def node_step(platform, which=shutil.which, env=None):
    """Node.js, which the Codex install needs on Windows. None when npm is already there."""
    return platforms.for_platform(platform).node_step(which, env)


def codex_step(platform, which=shutil.which, env=None):
    """The Codex CLI: a Homebrew cask on macOS, npm elsewhere (installing Node.js first when it is missing)."""
    return platforms.for_platform(platform).codex_steps(which, env)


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
def profile_path(platform, shell, home=None):
    """The file in the home folder that the login shell reads, so a folder added to PATH stays there."""
    return platforms.for_platform(platform).profile_path(shell, home)


def ensure_on_path(directory, platform, env=None, home=None, out=print, dry_run=False, winreg_module=None):
    """Make `directory` part of PATH in this window now and in every new window. Returns True if anything changed."""
    env = os.environ if env is None else env
    target = platforms.for_platform(platform)
    will = "would add" if dry_run else "adding"
    sep = target.PATH_SEP   # the separator of the system being set up
    changed = False
    if not any(_norm(p) == _norm(directory) for p in env.get("PATH", "").split(sep) if p):
        out(f"  {will} {directory} to PATH for this window")
        if not dry_run:
            env["PATH"] = directory + sep + env.get("PATH", "")
        changed = True
    if target.persist_path(directory, env, home, out, dry_run, winreg_module):
        changed = True
    return changed


def make_launcher(folder, platform, exe, out=print, dry_run=False):
    """A `whatsclaw` file in `folder` that starts the one inside the virtual environment (`exe`)."""
    return platforms.for_platform(platform).make_launcher(folder, exe, out, dry_run)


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
                exe = platforms.for_platform(platform).exe_in_prefix(sys.prefix)
            make_launcher(a.path, platform, exe, out=out)
    for note in step.notes:
        out(f"  note: {note}")
    return True
