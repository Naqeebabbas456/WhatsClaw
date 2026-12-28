"""What macOS and Linux have in common: a profile file for PATH, a symlink launcher and the bash installer for Claude."""
import os

from .. import plan
from ..backends.claude_cli import CLAUDE_TESTED

PATH_SEP = ":"


def claude_step(pin=False, home=None):
    extra = [CLAUDE_TESTED] if pin else []
    return plan.claude_step_from(plan.Action("script", ["bash"], plan.CLAUDE_SCRIPT["unix"], extra), home)


def profile_path(mac, shell, home=None):
    """The file in the home folder that the login shell reads, so a folder added to PATH stays there."""
    home = home or os.path.expanduser("~")
    name = os.path.basename(shell or "")
    if name == "zsh" or (mac and name != "bash"):
        return os.path.join(home, ".zprofile")
    if name == "bash":
        return os.path.join(home, ".bash_profile" if mac else ".bashrc")
    return os.path.join(home, ".profile")


def _add_to_profile(path, directory, home):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    shown = directory.replace(home or os.path.expanduser("~"), "$HOME", 1)
    line = f'export PATH="{shown}:$PATH"'
    already = directory in text or line in text or ("$HOME/.local/bin" in text and directory == plan.local_bin(home))
    if already:
        return None
    with open(path, "a", encoding="utf-8") as f:
        f.write(("" if text.endswith("\n") or not text else "\n") + f"{plan.PATH_MARK}\n{line}\n")
    return path


def persist_path(profile_fn, directory, env, home, out, dry_run):
    """Keep `directory` on PATH in new windows by adding a line to the shell's profile. True if it was added."""
    path = profile_fn(env.get("SHELL"), home)
    if dry_run:
        out(f"  would add {directory} to PATH in {path}")
        return False
    written = _add_to_profile(path, directory, home)
    if written:
        out(f"  added {directory} to PATH in {written}; new windows pick it up")
        return True
    return False


def make_launcher(folder, exe, out=print, dry_run=False):
    """A `whatsclaw` symlink in `folder` to the program inside the virtual environment (`exe`)."""
    path = os.path.join(folder, "whatsclaw")
    out(f"  launcher {path} -> {exe}")
    if dry_run:
        return path
    os.makedirs(folder, exist_ok=True)
    if os.path.islink(path) or os.path.exists(path):
        os.remove(path)
    os.symlink(exe, path)
    return path


def exe_in_prefix(prefix):
    return os.path.join(prefix, "bin", "whatsclaw")


def start_command(exe):
    return f'"{exe}"'
