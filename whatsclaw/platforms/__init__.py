"""One module per operating system, all with the same functions. `whatsclaw setup` picks the module for the computer it
runs on (see deps.detect_platform) and never branches on the OS itself, so adding or fixing a system touches one file."""
from . import linux, macos, windows

NAMES = ("macos", "windows", "linux")


def for_platform(name):
    """The module for 'macos', 'windows' or 'linux'. Anything else is treated like Linux, as the rest of setup does."""
    return {"macos": macos, "windows": windows}.get(name, linux)
