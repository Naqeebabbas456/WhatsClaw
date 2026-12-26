"""The local socket behind `whatsclaw attach`: a terminal on this computer joins an agent's live chat.

How it works: the running `whatsclaw run` listens on a Unix socket inside the agent's own folder. A terminal connects,
proves it may with the secret token in `live.token`, and then receives every event from the agent's feed (see
hub.py) as one JSON object per line. It can send back `{"say": "..."}`, `{"stop": true}`, `{"detach": true}` and
`{"detach_all": true}`.

Only people on this computer, as this user, can connect: the socket and the token file are readable by the owner only,
and a connection must also present the token. Windows has no Unix sockets in Python's standard library, so this is
macOS and Linux for now (`available()` says why when it can't be used).
"""
import hmac
import json
import os
import re
import secrets
import socket
import threading

SESSION_RE = re.compile(r"^[a-z0-9_-]{1,30}$")   # the same shape as a session name in the chat
MAX_LINE = 64 * 1024        # a longer line is refused
MAX_CLIENTS = 8
HELLO_SECONDS = 5           # a connection must introduce itself within this long
SOCKET_NAME, TOKEN_NAME = "live.sock", "live.token"
MAX_PATH = 100              # a Unix socket path must fit in about 104 bytes


def paths(data_dir):
    return os.path.join(data_dir, SOCKET_NAME), os.path.join(data_dir, TOKEN_NAME)


def available(data_dir=None):
    """(True, "") when live terminals can work here, else (False, the reason)."""
    if not hasattr(socket, "AF_UNIX"):
        return False, "live terminals need Unix sockets, so they work on macOS and Linux only for now"
    if data_dir and len(os.fsencode(paths(data_dir)[0])) > MAX_PATH:
        return False, "the agent's folder path is too long for a Unix socket; set WHATSCLAW_HOME to a shorter path"
    return True, ""


def _send(sock, lock, obj):
    data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    with lock:
        sock.sendall(data)


class _Reader:
    """Splits a socket's bytes into lines, refusing one that is too long."""

    def __init__(self, sock):
        self.sock, self.buf = sock, b""

    def line(self):
        """The next line as text, or None when the other side closed. ValueError for a line that is too long."""
        while b"\n" not in self.buf:
            if len(self.buf) > MAX_LINE:
                raise ValueError("line too long")
            chunk = self.sock.recv(4096)
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        if len(line) > MAX_LINE:
            raise ValueError("line too long")
        return line.decode("utf-8", "replace")


class LiveServer:
    """One per agent. `hub` is the feed. `on_say(text, quiet)` and `on_stop()` are how a terminal acts; both must
    return quickly (start a thread for anything slow)."""

    def __init__(self, data_dir, hub, agent="", on_say=None, on_stop=None, audit=None):
        self.data_dir, self.hub, self.agent = data_dir, hub, agent
        self.on_say = on_say or (lambda text, quiet: None)
        self.on_stop = on_stop or (lambda: None)
        self.audit = audit or (lambda action: None)  # called with a short line; never with message text
        self.sock_path, self.token_path = paths(data_dir)
        self.token = None
        self._server = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._clients = set()
        self._thread = None

    # -- starting and stopping ---------------------------------------------
    def start(self):
        """Begin listening. Returns (True, "") or (False, the reason it can't)."""
        ok, why = available(self.data_dir)
        if not ok:
            return False, why
        os.makedirs(self.data_dir, exist_ok=True)
        self._remove_stale()
        self.token = secrets.token_hex(24)
        fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(self.token)
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass
        old_umask = os.umask(0o177)  # the socket is created owner-only, with no window where it is wider
        try:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(self.sock_path)
        except OSError as e:
            return False, f"could not listen on {self.sock_path}: {e}"
        finally:
            os.umask(old_umask)
        try:
            os.chmod(self.sock_path, 0o600)
        except OSError:
            pass
        server.listen(MAX_CLIENTS)
        server.settimeout(0.1)
        self._server = server
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="live-socket", daemon=True)
        self._thread.start()
        return True, ""

    def _remove_stale(self):
        """A socket file left by a crash would make bind() fail; remove it only if nobody is listening on it."""
        if not os.path.exists(self.sock_path):
            return
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1)
        try:
            probe.connect(self.sock_path)
        except OSError:
            try:
                os.remove(self.sock_path)
            except OSError:
                pass
        else:
            raise RuntimeError(f"another WhatsClaw is already listening on {self.sock_path}")
        finally:
            probe.close()

    def stop(self, notice="WhatsClaw stopped"):
        """Tell every attached terminal, close everything and remove the files."""
        self._stop.set()
        self.hub.close_all(notice)
        with self._lock:
            clients, self._clients = list(self._clients), set()
        for c in clients:
            c.close(notice)
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
        for path in (self.sock_path, self.token_path):
            try:
                os.remove(path)
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(2)

    @property
    def clients(self):
        with self._lock:
            return len(self._clients)

    def detach_all(self, reason="detached"):
        """Disconnect every attached terminal. Returns how many there were. The sessions are not touched."""
        with self._lock:
            clients, self._clients = list(self._clients), set()
        for c in clients:
            c.close(reason)
        if clients:
            self.audit(f"detached {len(clients)} terminal(s)")
        return len(clients)

    # -- one connection ------------------------------------------------------
    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), name="live-client", daemon=True).start()

    def _serve(self, conn):
        client = _Client(conn)
        try:
            conn.settimeout(HELLO_SECONDS)
            reader = _Reader(conn)
            try:
                first = reader.line()
                hello = json.loads(first) if first else None
            except (ValueError, OSError):
                hello = None
            if not isinstance(hello, dict) or not isinstance(hello.get("hello"), str) or \
                    not hmac.compare_digest(hello["hello"].encode("utf-8"), (self.token or "").encode("utf-8")):
                client.say({"error": "not allowed"})
                return
            conn.settimeout(None)
            quiet, replay = bool(hello.get("quiet")), min(max(int(hello.get("replay", 20) or 0), 0), 200)
            session = str(hello.get("session") or "").strip().lower()
            if session and not SESSION_RE.match(session):
                client.say({"error": "that isn't a session name (letters, digits, - and _ only)"})
                return
            if hello.get("detach_all"):  # `whatsclaw detach`: drop every other terminal, and leave
                n = self.detach_all("detached from another terminal")
                client.say({"ok": True, "detached": n})
                return
            if hello.get("status"):
                client.say({"ok": True, "listeners": self.clients})
                return
            with self._lock:
                if len(self._clients) >= MAX_CLIENTS:
                    client.say({"error": "too many terminals are attached"})
                    return
                self._clients.add(client)
            client.say({"ok": True, "agent": self.agent, "session": session, "listeners": self.clients})
            self.audit("terminal attached" + (f" to @{session}" if session else ""))
            sub = self.hub.subscribe(replay, session or None)
            client.sub = sub
            threading.Thread(target=self._pump, args=(client, sub), name="live-pump", daemon=True).start()
            self._listen(client, reader, quiet, session)
        except OSError:
            pass
        finally:
            was_attached = client.attached
            with self._lock:
                self._clients.discard(client)
            client.close()
            if was_attached:
                self.audit("terminal detached")

    def _listen(self, client, reader, quiet, session=""):
        while not client.closed and not self._stop.is_set():
            try:
                line = reader.line()
            except (ValueError, OSError):
                client.say({"error": "bad message"})
                return
            if line is None:
                return
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("detach"):
                return
            if msg.get("stop"):
                self.on_stop()
            elif isinstance(msg.get("say"), str) and msg["say"].strip():
                if session:  # attached to one session: what is typed belongs to it
                    self.on_say(msg["say"], quiet, session)
                else:
                    self.on_say(msg["say"], quiet)

    def _pump(self, client, sub):
        """Copy feed events to one terminal until it leaves, falls too far behind, or WhatsClaw stops."""
        while not client.closed:
            event = sub.get(timeout=0.5)
            if event is None:
                if sub.closed:
                    client.close("you fell too far behind; attach again" if sub.dropped else "WhatsClaw stopped")
                    return
                continue
            if not client.say({"event": event.as_dict()}):
                return


class _Client:
    def __init__(self, conn):
        self.conn = conn
        self.lock = threading.Lock()
        self.closed = False
        self.sub = None
        self.attached = False

    def say(self, obj):
        """Send one line. False when the terminal is gone."""
        if self.closed:
            return False
        try:
            _send(self.conn, self.lock, obj)
            if obj.get("ok") and "agent" in obj:
                self.attached = True
            return True
        except OSError:
            self.close()
            return False

    def close(self, reason=None):
        if self.closed:
            return
        if reason:
            try:
                _send(self.conn, self.lock, {"bye": reason})
            except OSError:
                pass
        self.closed = True
        if self.sub is not None:
            self.sub.close()
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.conn.close()
        except OSError:
            pass


# -- the terminal side ---------------------------------------------------------
class LiveError(Exception):
    """Could not reach or log in to a running agent."""


class LiveClient:
    """What `whatsclaw attach` and `whatsclaw detach` use to talk to the server."""

    def __init__(self, data_dir, **hello):
        sock_path, token_path = paths(data_dir)
        ok, why = available(data_dir)
        if not ok:
            raise LiveError(why)
        try:
            with open(token_path, encoding="utf-8") as f:
                token = f.read().strip()
        except OSError:
            raise LiveError("WhatsClaw isn't running for this agent. Start it first with: whatsclaw run") from None
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(HELLO_SECONDS)
        try:
            self.sock.connect(sock_path)
        except OSError:
            self.sock.close()
            raise LiveError("WhatsClaw isn't running for this agent. Start it first with: whatsclaw run") from None
        self.lock = threading.Lock()
        self.reader = _Reader(self.sock)
        self.send({"hello": token, **hello})
        reply = self.read()
        if not reply or reply.get("error"):
            self.close()
            raise LiveError((reply or {}).get("error", "the agent closed the connection"))
        self.hello = reply
        self.sock.settimeout(None)

    def send(self, obj):
        _send(self.sock, self.lock, obj)

    def read(self):
        """The next message from the agent as a dict, or None when it hung up."""
        try:
            line = self.reader.line()
        except (OSError, ValueError):
            return None
        if line is None:
            return None
        try:
            obj = json.loads(line)
        except ValueError:
            return {}
        return obj if isinstance(obj, dict) else {}

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
