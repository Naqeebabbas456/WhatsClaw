"""Entry point: whatsclaw [run [NAME...]]  (or python -m whatsclaw)"""
import argparse
import sys

from .config import ConfigError, home_dir, load_config
from .supervisor import Supervisor


def cmd_run(args, home):
    cfg = load_config(home)
    for w in cfg.warnings:
        print("WARNING:", w, file=sys.stderr)
    sup = Supervisor(cfg, home, names=args.names or None)
    names = ", ".join(f"{a.name} ({a.backend})" for a in sup.agents)
    print(f"WhatsClaw agents: {names}\nData in {home}. Ctrl+C to stop.", flush=True)
    # First ever run: no saved offset = only NEW messages. After that each agent resumes where it
    # stopped, so messages that arrived while the program was down still get answered
    # (messages older than max_age_seconds are skipped).
    code = sup.run()
    if code:
        print("No agent is running. See the DISABLED lines above.", file=sys.stderr)
    return code


def build_parser():
    parser = argparse.ArgumentParser(prog="whatsclaw", description="Chat with AI agents from WhatsApp personal agents.")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run all configured agents (the default), or only the named ones")
    run.add_argument("names", nargs="*", metavar="NAME")
    run.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv.insert(0, "run")
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        code = args.func(args, home_dir())
    except ConfigError as e:
        sys.exit(str(e))
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
