"""`whatsclaw attach` and `whatsclaw detach`: watch an agent's chat from a terminal, and join in.

Attach opens a window onto the session that is running inside `whatsclaw run`. It shows what the phone says and does
(and what the agent answers, runs and asks), and what you type here goes into the same session. Leaving it (Ctrl+D or
/detach) only closes the window: the session, any running task and the phone chat carry on untouched.
"""
import os
import sys
import threading
import time

from . import config as C
from . import guard
from . import livesocket as L
from .manage import _pick_agent

HELP = ("Type a message and press Enter to send it to the session. Approvals: type yes, no or always.\n"
        "  /stop     stop the running task (Ctrl+C does the same)\n"
        "  /detach   leave this window; the session keeps running (Ctrl+D does the same)\n"
        "  /help     show this")

ICONS = {"phone": "\U0001F4F1", "terminal": "\U0001F4BB"}


def format_event(event, stamp=True):
    """One feed event as the text a terminal shows."""
    kind, source, text = event.get("kind", ""), event.get("source", ""), event.get("text", "")
    when = time.strftime("%H:%M", time.localtime(event.get("time") or 0)) if stamp else ""
    head = f"{when} " if when else ""
    if kind == "message":
        label = f"{ICONS.get(source, '')} {'you' if source in ICONS else source} ({source}):"
    elif kind == "reply":
        label = "\U0001F916 agent:"
    elif kind == "tool":
        label = "\U0001F527"
    elif kind == "approval":
        label = ""  # the text already starts with the lock and the request number
    else:
        label = "ℹ"
    body = text.rstrip()
    if kind == "approval":
        body += "\n   (answer here or on the phone: yes / no / always)"
    lines = body.split("\n")
    first = f"{head}{label} {lines[0]}".rstrip() if label else f"{head}{lines[0]}"
    return "\n".join([first] + ["   " + ln for ln in lines[1:]])


def cmd_attach(args, home, out=print, env=os.environ, stdin=None, stdout=None, ancestors=None,
               client_factory=L.LiveClient, read_line=input, write=None):
    """Join a running agent's live chat. Needs a person at a real terminal (an agent is refused)."""
    try:
        guard.require_human(env, stdin, stdout, ancestors)
    except guard.GuardError as e:
        out(str(e))
        return 2
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "attach")
    if agent is None:
        return 1
    if not agent.live_socket:
        out(f"Live terminals are turned off for agent {agent.name!r} (live_socket = false in config.toml).")
        return 1
    try:
        client = client_factory(C.agent_dir(home, agent.name), quiet=bool(args.quiet), replay=max(0, int(args.replay)))
    except L.LiveError as e:
        out(str(e))
        return 1
    write = write or (lambda text: (sys.stdout.write(text), sys.stdout.flush()))
    done = threading.Event()

    def show(text):
        write("\r\x1b[2K" + text + "\n> ")  # clear the half-typed line, print, bring the prompt back

    def listen():
        while not done.is_set():
            msg = client.read()
            if msg is None:
                if not done.is_set():
                    show("ℹ The connection closed (WhatsClaw stopped or this terminal was detached). Press Enter to exit.")
                done.set()
                return
            if "event" in msg:
                show(format_event(msg["event"]))
            elif "bye" in msg:
                show(f"ℹ Disconnected: {msg['bye']}. Press Enter to exit.")
                done.set()
                return
            elif "error" in msg:
                show(f"ℹ {msg['error']}")
                done.set()
                return

    out(f"Attached to agent {agent.name!r}" + (" (quiet: your messages and the replies stay off the phone)" if args.quiet else "") +
        ".\n" + HELP + "\n")
    listener = threading.Thread(target=listen, name="attach-listen", daemon=True)
    listener.start()
    write("> ")
    try:
        while not done.is_set():
            try:
                line = read_line()
            except EOFError:  # Ctrl+D
                break
            except KeyboardInterrupt:  # Ctrl+C stops the task; it does not leave
                try:
                    client.send({"stop": True})
                except OSError:
                    break
                show("ℹ Asked the agent to stop the running task. (Ctrl+D leaves this window.)")
                continue
            text = (line or "").strip()
            if not text:
                write("> ")
                continue
            low = text.lower()
            if low in ("/detach", "/quit", "/exit"):
                break
            if low == "/help":
                show(HELP)
            elif low == "/stop":
                client.send({"stop": True})
            else:
                try:
                    client.send({"say": text})
                except OSError:
                    show("ℹ The connection closed.")
                    break
    finally:
        done.set()
        try:
            client.send({"detach": True})
        except OSError:
            pass
        client.close()
    out("\nDetached. The session keeps running.")
    return 0


def cmd_detach(args, home, out=print, env=os.environ, client_factory=L.LiveClient):
    """Disconnect every terminal attached to an agent. Safe from anywhere: it only closes views."""
    cfg = C.load_config(home, env)
    agent = _pick_agent(cfg, args.name, out, "detach")
    if agent is None:
        return 1
    try:
        client = client_factory(C.agent_dir(home, agent.name), detach_all=True)
    except L.LiveError as e:
        out(f"Nothing is attached: {e}")
        return 0
    n = client.hello.get("detached", 0)
    client.close()
    out("No terminal was attached." if not n else
        f"Detached {n} terminal{'s' if n != 1 else ''}. The session keeps running.")
    return 0
