#!/usr/bin/env bash
# WhatsClaw installer for macOS (and most Linux). Run it from the WhatsClaw folder:
#
#     bash install.sh                 set everything up, asking before each install
#     bash install.sh --dry-run       show what it would do and change nothing
#     bash install.sh --yes           take the default answer to every yes/no question
#     bash install.sh --help
#
# On Windows use install.cmd instead. If you run this in Git Bash or similar on Windows, it hands over to install.ps1.
#
# What it does, in plain words:
#   1. finds Python 3.9 or newer (offers to install it with Homebrew on a Mac)
#   2. makes a private environment in .venv inside this folder and installs WhatsClaw into it
#   3. runs `whatsclaw setup`, which installs Claude Code / Codex and the optional extras, adds your WhatsApp
#      agent and checks it works. Everything it installs is shown first and needs your yes.
# It never uses sudo itself, never writes your keys anywhere but ~/.whatsclaw/keys, and downloads only from
# claude.ai (Claude Code) and, if you agree, Homebrew's own installer.
# Any option it doesn't know is passed on to `whatsclaw setup` (see: whatsclaw setup --help).
#
# Written for the bash that ships with macOS (3.2), so it avoids newer shell features.

set -euo pipefail

MIN_MAJOR=3
MIN_MINOR=9
HOMEBREW_INSTALLER="https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"
ASSUME_YES=0
DRY_RUN=0

say() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# ask_yes_no "question" default(y|n): reads from the terminal; with --yes, or when there is no terminal, takes the default.
ask_yes_no() {
    local question="$1" default="${2:-y}" reply hint
    if [ "$default" = "y" ]; then hint="Y/n"; else hint="y/N"; fi
    if [ "$ASSUME_YES" = 1 ] || [ "$DRY_RUN" = 1 ] || [ ! -t 0 ]; then
        if [ "$default" = "y" ]; then return 0; else return 1; fi
    fi
    while true; do
        printf '%s [%s] ' "$question" "$hint"
        read -r reply || reply=""
        reply="$(printf '%s' "$reply" | tr '[:upper:]' '[:lower:]')"
        case "$reply" in
            "") if [ "$default" = "y" ]; then return 0; else return 1; fi ;;
            y | yes) return 0 ;;
            n | no) return 1 ;;
            *) say "  Please answer y or n." ;;
        esac
    done
}

# risky_folder PATH: succeeds if PATH is inside a folder that is synced to the cloud or protected by macOS.
risky_folder() {
    case "$1" in
        */Downloads | */Downloads/* | */Desktop | */Desktop/* | */OneDrive* | */iCloud* | *"/Mobile Documents"*) return 0 ;;
        *) return 1 ;;
    esac
}

# python_ok CMD: succeeds if CMD is a Python of at least the minimum version.
python_ok() {
    command -v "$1" > /dev/null 2>&1 || return 1
    "$1" -c "import sys; sys.exit(0 if sys.version_info >= ($MIN_MAJOR, $MIN_MINOR) else 1)" > /dev/null 2>&1
}

# find_python: prints the first usable Python. WHATSCLAW_PYTHON overrides the search.
find_python() {
    local candidate
    if [ -n "${WHATSCLAW_PYTHON:-}" ]; then
        if python_ok "$WHATSCLAW_PYTHON"; then
            printf '%s\n' "$WHATSCLAW_PYTHON"
            return 0
        fi
        return 1
    fi
    for candidate in python3.13 python3.12 python3.11 python3.10 python3.9 python3 python; do
        if python_ok "$candidate"; then
            command -v "$candidate"
            return 0
        fi
    done
    return 1
}

find_brew() {
    local candidate
    for candidate in "$(command -v brew 2> /dev/null || true)" /opt/homebrew/bin/brew /usr/local/bin/brew; do
        if [ -n "$candidate" ] && [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# install_python_with_brew: on a Mac, installs Python 3.12 (and Homebrew first if it is missing), after asking.
install_python_with_brew() {
    local brew tmp
    if ! brew="$(find_brew)"; then
        say "Homebrew (the Mac package manager) is not installed. It is the usual way to get Python."
        if [ "$DRY_RUN" = 1 ]; then
            say "[dry run] would download $HOMEBREW_INSTALLER and run it (it asks for your password)"
            return 1
        fi
        ask_yes_no "Install Homebrew now? It asks for your password and can take several minutes." n \
            || die "Install Python 3.9 or newer from https://www.python.org/downloads/ and run this again."
        tmp="$(mktemp -t wc-brew-XXXXXX)"
        say "Downloading $HOMEBREW_INSTALLER ..."
        curl -fsSL "$HOMEBREW_INSTALLER" -o "$tmp" || die "Could not download the Homebrew installer."
        /bin/bash "$tmp" || { rm -f "$tmp"; die "The Homebrew installer failed."; }
        rm -f "$tmp"
        brew="$(find_brew)" || die "Homebrew was installed but I can't find it. Open a new Terminal window and run this again."
    fi
    eval "$("$brew" shellenv)"
    if [ "$DRY_RUN" = 1 ]; then
        say "[dry run] would run: brew install python@3.12"
        return 1
    fi
    ask_yes_no "Install Python 3.12 with Homebrew now?" y || die "Python 3.9 or newer is needed."
    "$brew" install python@3.12 || die "brew could not install Python."
}

check_folder() {
    local here="$1"
    if risky_folder "$here"; then
        warn "This folder ($here) is inside Downloads, Desktop, iCloud or OneDrive."
        warn "macOS can block access there ('Operation not permitted') and cloud sync can lock files."
        warn "Moving it to your home folder first is safer, for example: mv \"$here\" \"\$HOME/WhatsClaw\""
        ask_yes_no "Continue here anyway?" n || die "Move the folder, then run this again."
    fi
}

# retry N CMD...: runs CMD up to N times, waiting a little between tries (a network blip should not end the install).
retry() {
    local tries="$1" n=1
    shift
    until "$@"; do
        if [ "$n" -ge "$tries" ]; then
            return 1
        fi
        n=$((n + 1))
        say "  That did not work; trying again ($n of $tries) ..."
        sleep "${WHATSCLAW_RETRY_WAIT:-3}"
    done
}

make_venv() {
    local py="$1"
    if [ -x .venv/bin/python ] && .venv/bin/python -c "import sys" > /dev/null 2>&1 && python_ok .venv/bin/python; then
        say "Using the existing environment in .venv"
        return 0
    fi
    if [ -e .venv ]; then
        say "The environment in .venv is broken or too old, so I am making a new one."
        rm -rf .venv
    fi
    say "Creating a private environment in .venv ..."
    "$py" -m venv .venv || die "Could not create the environment. On Debian or Ubuntu run: sudo apt install python3-venv  (then run this again)."
}

# pip_to_log LOGFILE: install WhatsClaw into .venv, keeping pip's output in LOGFILE (shown only if it fails).
pip_to_log() {
    .venv/bin/python -m pip install -e . > "$1" 2>&1
}

install_package() {
    local log
    say "Installing WhatsClaw (this downloads a few small packages) ..."
    export PIP_DISABLE_PIP_VERSION_CHECK=1
    .venv/bin/python -m pip install --quiet --upgrade pip > /dev/null 2>&1 || true
    log="$(mktemp -t wc-pip-XXXXXX)"
    if ! retry 3 pip_to_log "$log"; then
        say ""
        say "pip could not install WhatsClaw. Its last lines:"
        tail -n 20 "$log" | sed 's/^/  /'
        rm -f "$log"
        say ""
        say "The usual reasons are no internet, a proxy, or a firewall. Check your connection and run this again."
        die "Installation stopped."
    fi
    rm -f "$log"
}

# Git Bash and friends on Windows: hand over to the Windows installer, so the same command works there too.
forward_to_windows() {
    local here="$1" ps="powershell.exe" script
    shift
    command -v powershell.exe > /dev/null 2>&1 || ps="${SYSTEMROOT:-C:\\Windows}/System32/WindowsPowerShell/v1.0/powershell.exe"
    script="$here/install.ps1"
    if command -v cygpath > /dev/null 2>&1; then script="$(cygpath -w "$script")"; fi
    say "This is Windows, so I'm handing over to the Windows installer (install.ps1)."
    "$ps" -NoProfile -ExecutionPolicy Bypass -File "$script" "$@"
}

main() {
    local passthrough=() arg here py
    for arg in "$@"; do
        case "$arg" in
            -h | --help) usage; return 0 ;;
            --yes | -y) ASSUME_YES=1; passthrough+=("--yes") ;;
            --dry-run) DRY_RUN=1; passthrough+=("--dry-run") ;;
            *) passthrough+=("$arg") ;;
        esac
    done

    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    cd "$here"
    case "$(uname -s)" in
        MINGW* | MSYS* | CYGWIN*) forward_to_windows "$here" ${passthrough[@]+"${passthrough[@]}"}; return $? ;;
    esac
    if [ ! -f pyproject.toml ] || [ ! -d whatsclaw ]; then
        die "Run this from the WhatsClaw folder (the one with pyproject.toml)."
    fi
    say "WhatsClaw installer ($(uname -s))"
    check_folder "$here"

    if ! py="$(find_python)"; then
        say "Python $MIN_MAJOR.$MIN_MINOR or newer was not found."
        if [ "$(uname -s)" = "Darwin" ]; then
            if ! install_python_with_brew; then
                if [ "$DRY_RUN" = 1 ]; then py="python3"; else die "Python $MIN_MAJOR.$MIN_MINOR or newer is needed."; fi
            fi
            [ "$DRY_RUN" = 1 ] || py="$(find_python)" || die "Python was installed but I can't find it. Open a new Terminal window and run this again."
        else
            die "Install Python $MIN_MAJOR.$MIN_MINOR or newer with your package manager (for example: sudo apt install python3 python3-venv), then run this again."
        fi
    fi
    say "Using Python: $py ($("$py" -c 'import sys; print(sys.version.split()[0])' 2> /dev/null || echo unknown))"

    if [ "$DRY_RUN" = 1 ]; then
        say "[dry run] would create .venv and run: .venv/bin/python -m pip install -e ."
        if [ -x .venv/bin/whatsclaw ]; then
            .venv/bin/whatsclaw setup ${passthrough[@]+"${passthrough[@]}"}
        else
            say "[dry run] then run: .venv/bin/whatsclaw setup --dry-run  (not possible before WhatsClaw is installed)"
        fi
        return 0
    fi

    make_venv "$py"
    install_package
    say ""
    exec .venv/bin/whatsclaw setup ${passthrough[@]+"${passthrough[@]}"}
}

# Run main only when this file is executed, not when a test or another script sources it to use the functions.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
