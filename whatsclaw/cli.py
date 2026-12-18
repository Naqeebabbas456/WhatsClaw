"""Entry point: whatsclaw [run [NAME...]]  (or python -m whatsclaw)"""
import argparse
import os
import sys

from . import __version__, manage
from .backends import available
from .commands import backends_help, chat_help
from .config import ConfigError, config_path, home_dir, load_config
from .supervisor import Supervisor

TOPICS = ("chat", "agents")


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


def _config_hint(home):
    return (f"Settings: {config_path(home)}  (set WHATSCLAW_HOME to use another folder)\n"
            "Docs:     README.md in the project folder")


def chat_section():
    return ("In the WhatsApp chat (message your agent; every agent understands these):\n\n" + chat_help())


def agents_section():
    return ("Agent types (whatsclaw add --backend NAME):\n" + backends_help(available()) +
            "\n\nExamples:\n  whatsclaw add\n  whatsclaw add --name coder --backend codex-cli --account work")


def epilog(home):
    return "\n\n".join([
        "Getting started:\n  1. whatsclaw add      add an agent (you need its WhatsApp API key)\n"
        "  2. whatsclaw doctor   check that everything is ready\n"
        "  3. whatsclaw run      start it, then message your agent in WhatsApp",
        agents_section(),
        chat_section(),
        _config_hint(home),
    ])


def cmd_help(args, home):
    if args.topic == "chat":
        print(chat_section())
    elif args.topic == "agents":
        print(agents_section())
    else:
        build_parser(home).print_help()
    return 0


def build_parser(home=None):
    home = home or home_dir()
    raw = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(
        prog="whatsclaw", formatter_class=raw, epilog=epilog(home),
        description="Chat with AI agents (Claude, Codex and more) from your personal WhatsApp.\n"
                    "Run 'whatsclaw COMMAND --help' for a command's options.")
    parser.add_argument("--version", action="version", version=f"whatsclaw {__version__}")
    sub = parser.add_subparsers(dest="command", title="commands", metavar="COMMAND")
    run = sub.add_parser("run", formatter_class=raw, help="start answering WhatsApp messages; keep it running (the default)",
                         description="Start every configured agent, or only the ones you name. It answers messages\n"
                                     "only while it is running; press Ctrl+C to stop.",
                         epilog="Examples:\n  whatsclaw run\n  whatsclaw run work coder")
    run.add_argument("names", nargs="*", metavar="NAME", help="agent names to start (default: all)")
    run.set_defaults(func=cmd_run)

    add = sub.add_parser("add", formatter_class=raw, help="add an agent: asks for its WhatsApp key and tests it first",
                         description="Add an agent. It asks for anything you don't pass as an option, hides the key\n"
                                     "while you type it, and tests the key with WhatsApp before saving.",
                         epilog=agents_section() + "\n\nWhatsApp allows 5 agents per account; use --account to label which one.")
    add.add_argument("--name", help="a short name for the agent, e.g. work (letters, digits, - and _)")
    add.add_argument("--backend", help="the agent type: " + ", ".join(available()) + " (see the list below)")
    add.add_argument("--account", help="a label such as personal or work (WhatsApp allows 5 agents per account)")
    add.add_argument("--model", help="the model to use (default: the CLI's own default)")
    add.add_argument("--tools", choices=("none", "read"),
                     help="none: chat only. read: can also look at images and PDFs you send (default)")
    add.add_argument("--key-source", choices=("file", "env", "keychain"), help="where the API key is kept (default: file)")
    add.add_argument("--token-env", help="with --key-source env: the environment variable that holds the key")
    add.add_argument("--key-stdin", action="store_true", help="read the key from standard input instead of prompting")
    add.add_argument("--no-check", action="store_true", help="don't test the key against WhatsApp")
    add.add_argument("--force", action="store_true", help="save the agent even if WhatsApp rejects the key")
    add.set_defaults(func=lambda args, home: manage.cmd_add(args, home))

    ls = sub.add_parser("list", help="show your agents and whether each is running")
    ls.set_defaults(func=lambda args, home: manage.cmd_list(args, home))

    rm = sub.add_parser("remove", help="remove an agent (its key and data are kept unless you ask)")
    rm.add_argument("name", help="the agent to remove (see 'whatsclaw list')")
    rm.add_argument("--yes", action="store_true", help="don't ask before removing")
    rm.add_argument("--delete-key", action="store_true", help="also delete its saved key")
    rm.add_argument("--delete-data", action="store_true", help="also delete its sessions and files")
    rm.set_defaults(func=lambda args, home: manage.cmd_remove(args, home))

    doc = sub.add_parser("doctor", help="check keys, backends and voice; --online also tests the keys")
    doc.add_argument("names", nargs="*", metavar="NAME", help="agents to check (default: all)")
    doc.add_argument("--online", action="store_true", help="also test each key against WhatsApp")
    doc.set_defaults(func=lambda args, home: manage.cmd_doctor(args, home))

    hlp = sub.add_parser("help", help="show this help, or just the WhatsApp commands (chat) or agent types (agents)")
    hlp.add_argument("topic", nargs="?", choices=TOPICS, help="chat: WhatsApp commands. agents: agent types")
    hlp.set_defaults(func=cmd_help)
    return parser


def has_setup(home, env=os.environ):
    """True when there is something to run: a config file, or the older single-agent environment variable."""
    return os.path.exists(config_path(home)) or bool(env.get("WHATSAPP_AGENT_TOKEN"))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    home = home_dir()
    if not argv:
        if not has_setup(home):  # first run after downloading: show what to do instead of an error
            print("Welcome to WhatsClaw. No agents are set up yet, so start with:  whatsclaw add\n")
            build_parser(home).print_help()
            return 0
        argv = ["run"]
    parser = build_parser(home)
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        code = args.func(args, home)
    except ConfigError as e:
        sys.exit(str(e))
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
