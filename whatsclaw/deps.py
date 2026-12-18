"""Optional programs WhatsClaw can use, and the preferred way to install each of them on this operating system.

  LibreOffice  read old DOC/XLS/PPT, and make DOC/XLS/PPT/ODS/ODP files
  Tesseract    read scanned PDFs (OCR)
  Poppler      turns PDF pages into images for OCR (pdftoppm)

Everything here is optional: WhatsClaw works without them and says what is missing. `whatsclaw deps` shows what
is installed and the exact commands for this computer; `whatsclaw deps --install` runs them.
"""
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

TOOLS = ("libreoffice", "tesseract", "poppler")
LABELS = {
    "libreoffice": ("LibreOffice", "read old DOC/XLS/PPT; make DOC, XLS, PPT, ODS and ODP files"),
    "tesseract": ("Tesseract OCR", "read scanned PDFs"),
    "poppler": ("Poppler (pdftoppm)", "needed with Tesseract to read scanned PDFs"),
}
WINGET_IDS = {"libreoffice": "TheDocumentFoundation.LibreOffice", "tesseract": "UB-Mannheim.TesseractOCR",
              "poppler": "oschwartz10612.Poppler"}
CHOCO_IDS = {"libreoffice": "libreoffice-fresh", "tesseract": "tesseract", "poppler": "poppler"}
BREW = {"libreoffice": ["--cask", "libreoffice"], "tesseract": ["tesseract"], "poppler": ["poppler"]}
# Linux: package names per tool, and the extra language packs for Urdu and Arabic (Tesseract's "urd" and "ara").
LINUX = {
    "debian": {"cmd": ["apt-get", "install", "-y"], "refresh": ["apt-get", "update"],
               "libreoffice": ["libreoffice-writer", "libreoffice-calc", "libreoffice-impress"],
               "tesseract": ["tesseract-ocr"], "poppler": ["poppler-utils"],
               "langs": ["tesseract-ocr-urd", "tesseract-ocr-ara"]},
    "fedora": {"cmd": ["dnf", "install", "-y"], "refresh": None,
               "libreoffice": ["libreoffice-writer", "libreoffice-calc", "libreoffice-impress"],
               "tesseract": ["tesseract"], "poppler": ["poppler-utils"],
               "langs": ["tesseract-langpack-urd", "tesseract-langpack-ara"]},
    "arch": {"cmd": ["pacman", "-S", "--needed", "--noconfirm"], "refresh": None,
             "libreoffice": ["libreoffice-fresh"], "tesseract": ["tesseract", "tesseract-data-eng"],
             "poppler": ["poppler"], "langs": ["tesseract-data-urd", "tesseract-data-ara"]},
    "suse": {"cmd": ["zypper", "--non-interactive", "install"], "refresh": None,
             "libreoffice": ["libreoffice-writer", "libreoffice-calc", "libreoffice-impress"],
             "tesseract": ["tesseract-ocr"], "poppler": ["poppler-tools"], "langs": []},
}
FAMILIES = {"debian": "debian", "ubuntu": "debian", "linuxmint": "debian", "pop": "debian", "raspbian": "debian",
            "fedora": "fedora", "rhel": "fedora", "centos": "fedora", "rocky": "fedora", "almalinux": "fedora",
            "arch": "arch", "manjaro": "arch", "endeavouros": "arch",
            "suse": "suse", "opensuse": "suse", "opensuse-leap": "suse", "opensuse-tumbleweed": "suse", "sles": "suse"}


def detect_platform(system=None, os_release=None):
    """'macos', 'windows', one of the Linux families in LINUX, or 'linux' when the distribution isn't recognised."""
    system = system or sys.platform
    if system == "darwin":
        return "macos"
    if system == "win32":
        return "windows"
    if os_release is None:
        try:
            with open("/etc/os-release", encoding="utf-8") as f:
                os_release = f.read()
        except OSError:
            os_release = ""
    fields = {}
    for line in os_release.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            fields[k.strip()] = v.strip().strip('"').lower()
    for name in [fields.get("ID", "")] + fields.get("ID_LIKE", "").split():
        if name in FAMILIES:
            return FAMILIES[name]
    return "linux"


# ---------------------------------------------------------------------------
# what is installed
# ---------------------------------------------------------------------------
def status():
    """{tool: path or None}."""
    from . import office
    from .compat import find_tool

    return {"libreoffice": office.find_soffice(), "tesseract": find_tool("tesseract"),
            "poppler": find_tool("pdftoppm")}


def ocr_languages():
    """Language codes Tesseract has installed, or [] if it isn't installed or can't say."""
    from .compat import agent_env, find_tool

    exe = find_tool("tesseract")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, env=agent_env())
    except (OSError, subprocess.SubprocessError):
        return []
    lines = [x.strip() for x in (r.stdout or "").splitlines()[1:] if x.strip()]  # the first line is a heading
    return sorted(x for x in lines if x != "osd")


# ---------------------------------------------------------------------------
# what to run
# ---------------------------------------------------------------------------
@dataclass
class Plan:
    platform: str
    commands: list = field(default_factory=list)   # each is an argument list, run in order
    notes: list = field(default_factory=list)      # things to tell the user (missing package manager, manual steps)

    @property
    def runnable(self):
        return bool(self.commands)


def _as_root(cmd, which, is_root):
    if is_root:
        return cmd
    return ["sudo", *cmd] if which("sudo") else None


def make_plan(platform, tools, languages=False, which=shutil.which, is_root=None):
    """The commands that install `tools` on `platform`. Never runs anything."""
    if is_root is None:
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    plan = Plan(platform)
    tools = [t for t in TOOLS if t in tools]
    if not tools:
        return plan
    if platform == "macos":
        if not which("brew"):
            plan.notes.append("Homebrew isn't installed. Install it from https://brew.sh, then run this again.")
            return plan
        for t in tools:
            plan.commands.append(["brew", "install", *BREW[t]])
        if languages and "tesseract" in tools:
            plan.commands.append(["brew", "install", "tesseract-lang"])
    elif platform == "windows":
        if which("winget"):
            for t in tools:
                plan.commands.append(["winget", "install", "-e", "--id", WINGET_IDS[t],
                                      "--accept-package-agreements", "--accept-source-agreements"])
        elif which("choco"):
            for t in tools:
                plan.commands.append(["choco", "install", "-y", CHOCO_IDS[t]])
        else:
            plan.notes.append("Neither winget nor Chocolatey was found. winget comes with Windows 10 and 11 "
                              "(update 'App Installer' from the Microsoft Store), or install Chocolatey from "
                              "https://chocolatey.org/install.")
            return plan
        if languages and "tesseract" in tools:
            plan.notes.append("Extra OCR languages on Windows: download the .traineddata file you need "
                              "(for example urd or ara) from https://github.com/tesseract-ocr/tessdata into "
                              r"C:\Program Files\Tesseract-OCR\tessdata, or tick the languages in the installer.")
    elif platform in LINUX:
        spec = LINUX[platform]
        packages = []
        for t in tools:
            packages += spec[t]
        if languages and "tesseract" in tools:
            packages += spec["langs"]
        steps = []
        if spec["refresh"]:
            steps.append(spec["refresh"])
        steps.append(spec["cmd"] + packages)
        for step in steps:
            cmd = _as_root(step, which, is_root)
            if cmd is None:
                plan.commands = []
                plan.notes.append("This needs administrator rights and `sudo` wasn't found. Run these as root: "
                                  + " && ".join(" ".join(s) for s in steps))
                return plan
            plan.commands.append(cmd)
    else:
        plan.notes.append("I don't recognise this Linux distribution. Install LibreOffice (writer, calc, impress), "
                          "Tesseract OCR and Poppler utilities with your package manager.")
    return plan


def format_command(cmd):
    return " ".join(f'"{a}"' if " " in a else a for a in cmd)


# ---------------------------------------------------------------------------
# the `whatsclaw deps` command
# ---------------------------------------------------------------------------
def cmd_deps(args, env=None, stdin=None, stdout=None, out=print, run=subprocess.run, which=shutil.which,
             platform=None, is_root=None):
    from . import guard

    env = os.environ if env is None else env
    found = status()
    unknown = [t for t in (args.tools or []) if t not in TOOLS]
    if unknown:
        out(f"I don't know {', '.join(unknown)}. Choose from: {', '.join(TOOLS)}.")
        return 2
    wanted = list(args.tools or TOOLS)
    platform = platform or detect_platform()
    out(f"Optional programs ({platform})")
    for t in TOOLS:
        label, why = LABELS[t]
        where = found[t]
        out(f"  {'ok  ' if where else 'miss'} {label}: {where or 'not installed'}  ({why})")
    langs = ocr_languages() if found["tesseract"] else []
    if langs:
        out(f"       OCR languages installed: {', '.join(langs)}")
    missing = [t for t in wanted if not found[t]]
    install = list(missing)
    if args.languages and "tesseract" in wanted and "tesseract" not in install:
        install.append("tesseract")  # Tesseract is already here, so this only adds its language packs
    if not install:
        out("\nNothing to install: everything you asked about is already here.")
        return 0
    plan = make_plan(platform, install, args.languages, which=which, is_root=is_root)
    out("\nTo install the missing programs on this computer:")
    for note in plan.notes:
        out(f"  note: {note}")
    for cmd in plan.commands:
        out(f"  {format_command(cmd)}")
    if not plan.runnable:
        return 1
    if not args.install:
        out("\nRun them yourself, or let WhatsClaw run them:  whatsclaw deps --install")
        return 0
    try:
        guard.require_human(env, stdin, stdout)
    except guard.GuardError as e:
        out(str(e))
        return 1
    if not args.yes:
        reply = input("\nRun these commands now? Installers may ask for your password. [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            out("Nothing was installed.")
            return 1
    for cmd in plan.commands:
        out(f"\n$ {format_command(cmd)}")
        try:
            result = run(cmd)
        except OSError as e:
            out(f"Couldn't start it: {e}")
            return 1
        if result.returncode != 0:
            out(f"That command failed (exit code {result.returncode}). Nothing more was run.")
            return 1
    after = status()
    out("")
    for t in install:
        out(f"  {'ok  ' if after[t] else 'miss'} {LABELS[t][0]}: {after[t] or 'still not found'}")
    return 0 if all(after[t] for t in install) else 1
