"""Entry point: whatsclaw [run [NAME...]]  (or python -m whatsclaw)"""
import argparse
import sys

from .config import ConfigError, home_dir, load_config
from . import manage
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

    add = sub.add_parser("add", help="add an agent (asks for what it needs)")
    add.add_argument("--name")
    add.add_argument("--backend", help="claude-cli, anthropic-api, codex-cli, command, or an installed plugin")
    add.add_argument("--account", help="a label such as personal or work (WhatsApp allows 5 agents per account)")
    add.add_argument("--model")
    add.add_argument("--tools", choices=("none", "read"))
    add.add_argument("--key-source", choices=("file", "env", "keychain"), help="where the API key is kept (default: file)")
    add.add_argument("--token-env", help="with --key-source env: the environment variable that holds the key")
    add.add_argument("--key-stdin", action="store_true", help="read the key from standard input instead of prompting")
    add.add_argument("--no-check", action="store_true", help="don't test the key against WhatsApp")
    add.add_argument("--force", action="store_true", help="save the agent even if WhatsApp rejects the key")
    add.set_defaults(func=lambda args, home: manage.cmd_add(args, home))

    ls = sub.add_parser("list", help="show agents, their backend, key and whether they are running")
    ls.set_defaults(func=lambda args, home: manage.cmd_list(args, home))

    rm = sub.add_parser("remove", help="remove an agent from the config")
    rm.add_argument("name")
    rm.add_argument("--yes", action="store_true", help="don't ask before removing")
    rm.add_argument("--delete-key", action="store_true", help="also delete its saved key")
    rm.add_argument("--delete-data", action="store_true", help="also delete its sessions and files")
    rm.set_defaults(func=lambda args, home: manage.cmd_remove(args, home))

    doc = sub.add_parser("doctor", help="check keys, backends and voice support")
    doc.add_argument("names", nargs="*", metavar="NAME")
    doc.add_argument("--online", action="store_true", help="also test each key against WhatsApp")
    doc.set_defaults(func=lambda args, home: manage.cmd_doctor(args, home))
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
