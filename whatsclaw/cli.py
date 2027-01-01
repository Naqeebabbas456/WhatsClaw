"""Entry point: whatsclaw [run [NAME...]]  (or python -m whatsclaw)"""
import argparse
import os
import sys

from . import __version__, deps, manage, setup, start
from .backends import available
from .commands import backends_help, chat_help, files_help, modes_help
from .config import ConfigError, config_path, home_dir, load_config
from .supervisor import Supervisor

TOPICS = ("chat", "agents", "modes", "files")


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
            "\n\nExamples:\n  whatsclaw add\n  whatsclaw add --name coder --backend codex-cli --account work"
            "\n\nModels: Claude agents use sonnet unless you change it. Set the default for every session with\n"
            "  whatsclaw model opus            (or one agent: whatsclaw model opus --agent work)\n"
            "and let a chat pick per session with +model NAME in WhatsApp.")


def modes_section():
    return ("Permission modes (send in WhatsApp, for example '@dev +plan fix the bug'):\n" + modes_help() +
            "\n\nDangerous mode can't be turned on from WhatsApp. Run this yourself in a terminal, then send +danger:\n"
            "  whatsclaw allow-dangerous NAME        (undo: whatsclaw disallow-dangerous NAME)")


def epilog(home):
    return "\n\n".join([
        "Getting started (whatsclaw setup --check shows what is installed and what is missing):\n  1. whatsclaw add      add an agent (you need its WhatsApp API key)\n"
        "  2. whatsclaw doctor   check that everything is ready\n"
        "  3. whatsclaw run      start it, then message your agent in WhatsApp",
        agents_section(),
        modes_section(),
        "Files (whatsclaw help files for the full list):\n  Send PDF, Word, Excel, PowerPoint, images, voice notes and more;\n"
        "  ask for changes and the edited file comes back to you in WhatsApp.",
        "Sessions: !resume lists them and !resume 2 switches. To carry on a Claude session from this computer\n"
        "  (!resume all, !resume ID), unlock it once yourself: whatsclaw allow-resume\n"
        "  whatsclaw start NAME  open the session @NAME in Claude Code here in the terminal (the chat carries on from it)\n"
        "  whatsclaw resume NAME the same, for a session that already exists      whatsclaw list   see them all\n"
        "  whatsclaw purge NAME  delete a session for good (here, Claude's saved copy and the files on WhatsApp)",
        chat_section(),
        _config_hint(home),
    ])


def cmd_help(args, home):
    if args.topic == "chat":
        print(chat_section())
    elif args.topic == "agents":
        print(agents_section())
    elif args.topic == "modes":
        print(modes_section())
    elif args.topic == "files":
        print(files_help())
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

    ls = sub.add_parser("list", formatter_class=raw, help="show your sessions and whether each is open or busy",
                        description="Every session of every agent, newest first: its mode, model, when it was last used, and\n"
                                    "whether it is idle, answering in the chat or open in a terminal. A session whose window closed\n"
                                    "unexpectedly shows as 'not saved' until you open it again with whatsclaw resume NAME.\n"
                                    "With --agents it shows your agents instead: account, backend, key and whether each is running.",
                        epilog="Examples:\n  whatsclaw list\n  whatsclaw list --agent work\n  whatsclaw list --agents")
    ls.add_argument("--agent", metavar="NAME", help="only this agent's sessions")
    ls.add_argument("--agents", action="store_true", help="show the agents (account, backend, key, running) instead")
    ls.set_defaults(func=lambda args, home: manage.cmd_list(args, home))

    rm = sub.add_parser("remove", help="remove an agent (its key and data are kept unless you ask)")
    rm.add_argument("name", help="the agent to remove (see 'whatsclaw list --agents')")
    rm.add_argument("--yes", action="store_true", help="don't ask before removing")
    rm.add_argument("--delete-key", action="store_true", help="also delete its saved key")
    rm.add_argument("--delete-data", action="store_true", help="also delete its sessions and files")
    rm.set_defaults(func=lambda args, home: manage.cmd_remove(args, home))

    doc = sub.add_parser("doctor", help="check keys, backends and voice; --online also tests the keys")
    doc.add_argument("names", nargs="*", metavar="NAME", help="agents to check (default: all)")
    doc.add_argument("--online", action="store_true", help="also test each key against WhatsApp")
    doc.set_defaults(func=lambda args, home: manage.cmd_doctor(args, home))

    delete_text = ("Delete one session: its WhatsClaw history and files, Claude's saved conversation (only\n"
                   "when it started in WhatsClaw's own folder), and the files WhatsClaw put on WhatsApp.\n"
                   "It refuses while the session is open in a terminal or answering in the chat.\n"
                   "WhatsApp chat messages can't be deleted by an agent; delete them in the app.")

    def delete_arguments(p):
        p.add_argument("name", help="the session to delete (the name after @ in WhatsApp)")
        p.add_argument("--agent", help="the agent that owns it (needed when you have several)")
        p.add_argument("--dry-run", action="store_true", help="only show what would be deleted")
        p.add_argument("--yes", action="store_true", help="don't ask you to type the name first")
        p.add_argument("--keep-whatsapp", action="store_true", help="leave the files on WhatsApp's side alone")
        p.set_defaults(func=lambda args, home: manage.cmd_sessions_delete(args, home))

    ses = sub.add_parser("sessions", help="manage a session from the terminal (delete it for good)")
    ses_sub = ses.add_subparsers(dest="action", metavar="ACTION", required=True)
    delete_arguments(ses_sub.add_parser(
        "delete", formatter_class=raw, help="delete one session for good (the same as whatsclaw purge NAME)",
        description=delete_text,
        epilog="Examples:\n  whatsclaw sessions delete cv --dry-run\n  whatsclaw sessions delete cv\n"
               "  whatsclaw sessions delete cv --agent work --yes"))
    delete_arguments(sub.add_parser(
        "purge", formatter_class=raw, help="delete one session for good, here and on WhatsApp's side",
        description=delete_text,
        epilog="Examples:\n  whatsclaw purge cv --dry-run\n  whatsclaw purge cv\n  whatsclaw purge cv --agent work --yes"))

    dep = sub.add_parser("deps", formatter_class=raw,
                         help="show the optional programs (LibreOffice, OCR) and how to install them here",
                         description="Optional programs WhatsClaw can use: LibreOffice (old Office files, DOC/XLS/PPT/ODS/ODP\n"
                                     "output), Tesseract and Poppler (scanned PDFs). Shows what is installed and the\n"
                                     "exact commands for this computer: Homebrew on macOS, apt/dnf/pacman/zypper on\n"
                                     "Linux, winget (or Chocolatey) on Windows.",
                         epilog="Examples:\n  whatsclaw deps\n  whatsclaw deps --install\n"
                                "  whatsclaw deps libreoffice --install\n  whatsclaw deps tesseract --languages --install")
    dep.add_argument("tools", nargs="*", metavar="TOOL",
                     help="libreoffice, tesseract or poppler (default: all)")
    dep.add_argument("--install", action="store_true", help="run the install commands (asks first)")
    dep.add_argument("--languages", action="store_true", help="also install the Urdu and Arabic OCR language packs")
    dep.add_argument("--yes", action="store_true", help="don't ask before running the commands")
    dep.set_defaults(func=lambda args, home: deps.cmd_deps(args))

    mdl = sub.add_parser("model", formatter_class=raw, help="show or set the default model for every session",
                         description="Show the default model, or set it. With no --agent it applies to every Claude\n"
                                     "agent that has no model of its own. A running WhatsClaw picks it up on the next\n"
                                     "message. Sessions that chose their own with +model keep it, unless --all-sessions.",
                         epilog="Examples:\n  whatsclaw model\n  whatsclaw model sonnet\n  whatsclaw model opus --agent work")
    mdl.add_argument("model", nargs="?", metavar="MODEL", help="haiku, sonnet, opus, fable or a full name (default: sonnet)")
    mdl.add_argument("--agent", metavar="NAME", help="set it for this agent only")
    mdl.add_argument("--all-sessions", action="store_true", help="also reset sessions that chose their own model")
    mdl.set_defaults(func=lambda args, home: manage.cmd_model(args, home))

    dang = sub.add_parser("allow-dangerous", formatter_class=raw,
                          help="allow dangerous mode for an agent (you must run this yourself, in a terminal)",
                          description="Unlock +danger (no permission checks) for one agent. Only a person at a terminal\n"
                                      "can do this: it refuses to run inside an agent or without a terminal, shows a\n"
                                      "warning and asks you to type a code. The chat can't unlock it, and agents are\n"
                                      "blocked from running this command.",
                          epilog="Undo it with: whatsclaw disallow-dangerous NAME")
    dang.add_argument("name", nargs="?", metavar="NAME", help="the agent (optional when you have only one)")
    dang.set_defaults(func=lambda args, home: manage.cmd_allow_dangerous(args, home))

    undang = sub.add_parser("disallow-dangerous", help="lock dangerous mode again for an agent")
    undang.add_argument("name", nargs="?", metavar="NAME", help="the agent (optional when you have only one)")
    undang.set_defaults(func=lambda args, home: manage.cmd_disallow_dangerous(args, home))

    snd = sub.add_parser("allow-send", formatter_class=raw,
                         help="let '!send PATH' send files from this computer (you must run this yourself)",
                         description="Turn on '!send /path/to/file' in the WhatsApp chat for an agent: WhatsClaw then uploads\n"
                                     "that file straight from this computer, with no copy and no agent. You must run this\n"
                                     "yourself in a terminal and type back a code. Turn it off with disallow-send.",
                         epilog="Examples:\n  whatsclaw allow-send\n  whatsclaw allow-send work")
    snd.add_argument("name", nargs="?", help="the agent (needed only if you have more than one)")
    snd.set_defaults(func=lambda args, home: manage.cmd_allow_send(args, home))

    unsnd = sub.add_parser("disallow-send", help="turn '!send PATH' off again for an agent")
    unsnd.add_argument("name", nargs="?", help="the agent (needed only if you have more than one)")
    unsnd.set_defaults(func=lambda args, home: manage.cmd_disallow_send(args, home))

    rsm = sub.add_parser("allow-resume", formatter_class=raw,
                         help="let the chat list and carry on Claude sessions from this computer (you must run this yourself)",
                         description="Turn on '!resume all' and '!resume ID' in the WhatsApp chat for an agent: the chat can then list the\n"
                                     "recent Claude Code sessions on this computer and carry one on (a copy; the original is not changed).\n"
                                     "The chat can always resume its own sessions without this. You must run this yourself in a terminal\n"
                                     "and type back a code. Turn it off with disallow-resume.",
                         epilog="Examples:\n  whatsclaw allow-resume\n  whatsclaw allow-resume work")
    rsm.add_argument("name", nargs="?", help="the agent (needed only if you have more than one)")
    rsm.set_defaults(func=lambda args, home: manage.cmd_allow_resume(args, home))

    unrsm = sub.add_parser("disallow-resume", help="turn '!resume all' and '!resume ID' off again for an agent")
    unrsm.add_argument("name", nargs="?", help="the agent (needed only if you have more than one)")
    unrsm.set_defaults(func=lambda args, home: manage.cmd_disallow_resume(args, home))

    tok = sub.add_parser("claude-token", formatter_class=raw,
                         help="add, list or remove the Claude tokens an agent uses one after another",
                         description="Claude tokens (from 'claude setup-token') for a claude-cli agent. They are used in order: when\n"
                                     "Claude says one has reached its usage limit, WhatsClaw carries on with the next, in the same\n"
                                     "session. Adding or removing one needs a person at a terminal; a running WhatsClaw uses the\n"
                                     "change from the next message.",
                         epilog="Examples:\n  whatsclaw claude-token add work\n  whatsclaw claude-token add work --env CLAUDE_TOKEN_2\n"
                                "  whatsclaw claude-token list\n  whatsclaw claude-token remove work-claude-2.token --agent work")
    tok.add_argument("action", choices=("add", "list", "remove"))
    tok.add_argument("target", nargs="?", help="add/list: the agent. remove: the token's label (see 'list')")
    tok.add_argument("--agent", help="remove: the agent the token belongs to (optional with one agent)")
    tok.add_argument("--env", metavar="NAME", help="add: use this environment variable instead of pasting the token")
    tok.add_argument("--yes", action="store_true", help="remove: don't ask first")
    tok.set_defaults(func=lambda args, home: manage.cmd_claude_token(args, home))

    st = sub.add_parser("start", formatter_class=raw,
                        help="open a session in Claude Code here in the terminal (the chat can carry on from it)",
                        description="Open the session @NAME of a claude-cli agent in Claude Code, in this terminal. It is the same\n"
                                    "session the chat uses, so what you type here and what you send from WhatsApp continue one\n"
                                    "conversation. A new name starts a new session, saved once something was said. It signs in with the\n"
                                    "agent's Claude token (the first one not at its limit) or, without tokens, the Claude login on this\n"
                                    "computer. While it is open the chat answers that session with 'open in a terminal'. You must run\n"
                                    "it yourself in a terminal; an agent cannot.",
                        epilog="Examples:\n  whatsclaw start work\n  whatsclaw start work --mode plan\n"
                               "  whatsclaw start work --token work-claude-2.token\n  whatsclaw start work --agent sales --model opus\n"
                               "  whatsclaw start\n  whatsclaw start work cv notes")
    st.add_argument("names", metavar="NAME", nargs="*",
                    help="the session name (letters, digits, - and _), as in @NAME in the chat; leave it out to pick from a list, "
                         "or give several to open each in its own tab or window")
    st.add_argument("--agent", metavar="NAME", help="the agent (needed only if you have more than one)")
    st.add_argument("--token", metavar="LABEL", help="sign in with this Claude token (see: whatsclaw claude-token list)")
    st.add_argument("--model", metavar="MODEL", help="the model: sonnet, opus, haiku, fable or a full claude-... name")
    st.add_argument("--mode", choices=tuple(start.MODES), help="Claude Code's own permission mode (default: it asks)")
    st.set_defaults(func=lambda args, home: start.cmd_start(args, home))

    rs = sub.add_parser("resume", formatter_class=raw,
                        help="open a session that already exists in Claude Code here in the terminal",
                        description="Open an existing session in Claude Code, in this terminal, and carry on where it left off. It never\n"
                                    "creates one: an unknown name is an error (use whatsclaw start NAME to begin a new session). See what\n"
                                    "exists with whatsclaw list. With --id it first links a Claude conversation that has no name yet, for\n"
                                    "example after a window crashed, to NAME. You must run it yourself in a terminal; an agent cannot.",
                        epilog="Examples:\n  whatsclaw resume work\n  whatsclaw resume work --mode plan\n"
                               "  whatsclaw resume work --id 3f2a91c4\n  whatsclaw resume work --agent sales --model opus\n"
                               "  whatsclaw resume\n  whatsclaw resume work cv notes")
    rs.add_argument("names", metavar="NAME", nargs="*",
                    help="the session name, as in @NAME in the chat; leave it out to pick from a list, "
                         "or give several to open each in its own tab or window")
    rs.add_argument("--id", metavar="ID", help="first link the Claude conversation with this id (8+ characters) to NAME")
    rs.add_argument("--agent", metavar="NAME", help="the agent (needed only if you have more than one)")
    rs.add_argument("--token", metavar="LABEL", help="sign in with this Claude token (see: whatsclaw claude-token list)")
    rs.add_argument("--model", metavar="MODEL", help="the model: sonnet, opus, haiku, fable or a full claude-... name")
    rs.add_argument("--mode", choices=tuple(start.MODES), help="Claude Code's own permission mode (default: it asks)")
    rs.set_defaults(func=lambda args, home: start.cmd_resume(args, home))

    su = sub.add_parser("setup", formatter_class=raw,
                        help="see what WhatsClaw needs on this computer (Python, Claude, Codex, extras) and what is missing",
                        description="Gets WhatsClaw working on this computer. It looks at what is installed (Python, Claude Code, Codex,\n"
                                    "LibreOffice, Tesseract, Poppler, voice notes), installs what is missing after asking you, adds your\n"
                                    "WhatsApp agent, and checks it works. Safe to run again: it only does what is still missing.\n"
                                    "--check only looks and changes nothing; --dry-run shows what it would do.",
                        epilog="Examples:\n  whatsclaw setup --check\n  whatsclaw setup --dry-run\n  whatsclaw setup --yes --minimal")
    su.add_argument("--check", action="store_true", help="only look and report; change nothing")
    su.add_argument("--dry-run", action="store_true", help="show everything setup would do, and do none of it")
    su.add_argument("--yes", action="store_true", help="take the default answer to every yes/no question (keys are still asked for)")
    su.add_argument("--minimal", action="store_true", help="skip the optional extras (LibreOffice, OCR, voice notes)")
    su.add_argument("--skip-ai", action="store_true", help="don't install Claude Code or Codex")
    su.add_argument("--pin-claude", action="store_true", help="install the Claude Code version WhatsClaw was tested with")
    su.set_defaults(func=lambda args, home: setup.cmd_setup(args, home))

    hlp = sub.add_parser("help", help="show this help, or just one part: chat, agents, modes or files")
    hlp.add_argument("topic", nargs="?", choices=TOPICS, help="chat: WhatsApp commands. agents: agent types. modes: permission modes. files: supported files")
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
