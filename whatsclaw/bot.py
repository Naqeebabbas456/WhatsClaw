"""The main loop: poll WhatsApp, run the router, send replies. Never dies on one bad message."""
import contextlib
import os
import sys
import threading
import time

from .approvals import short
from .backends.base import TurnHandle
from .hub import Hub
from .media import SUPPORTED_KINDS, UNSUPPORTED_HELP, caption_of, save_inbound
from .stt import TranscribeError
from .router import TurnIO
from .style import to_whatsapp
from .whatsapp import AuthError, PollConflict, iter_messages

TYPING_REFRESH = 20  # seconds; WhatsApp hides the typing indicator after 25s
CONFLICT_WAIT = 30   # seconds to back off when another poller owns this key
PROGRESS_EVERY = 10  # seconds between progress messages in a stream session (WhatsApp allows 12 sends a minute)


def _stderr(message):
    print(message, file=sys.stderr)


class Typing:
    """Keeps the typing indicator alive while a slow reply is being produced."""

    def __init__(self, client, message_id, every=TYPING_REFRESH, log=_stderr):
        self.client, self.message_id, self.every, self.log = client, message_id, every, log
        self._stop = threading.Event()

    def __enter__(self):
        self._safe_mark()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()

    def _safe_mark(self):
        try:
            self.client.mark_read(self.message_id)
        except Exception as e:  # noqa: BLE001
            self.log(f"typing indicator failed: {e}")

    def _run(self):
        while not self._stop.wait(self.every):
            self._safe_mark()


class Progress:
    """Batches tool-call lines so a busy agent doesn't flood the chat."""

    def __init__(self, send, interval=PROGRESS_EVERY, clock=time.monotonic):
        self.send, self.interval, self.clock = send, interval, clock
        self.lines, self.last = [], clock()
        self._lock = threading.Lock()

    def add(self, tool, tool_input):
        with self._lock:
            self.lines.append(short(tool, tool_input))
            due = self.clock() - self.last >= self.interval
        if due:
            self.flush()

    def drop_last(self):
        """The newest line is the action about to be asked about; the approval message already shows it."""
        with self._lock:
            if self.lines:
                self.lines.pop()

    def flush(self):
        with self._lock:
            all_lines, self.lines, self.last = self.lines, [], self.clock()
        lines = all_lines[-8:]
        if len(all_lines) > len(lines):
            lines.insert(0, f"(+{len(all_lines) - len(lines)} earlier, see audit.log)")
        if lines:
            try:
                self.send("\n".join(lines))
            except Exception:  # noqa: BLE001  (a lost progress line must not stop the task)
                pass


class Bot:
    def __init__(self, client, router, state, staging, max_age=900, now=time.time, typing_every=TYPING_REFRESH,
                 transcriber=None, log=_stderr, limiter=None, stop=None, conflict_wait=CONFLICT_WAIT, gate=None,
                 progress_every=PROGRESS_EVERY, file_gap=0, housekeeping=None, housekeeping_every=6 * 3600,
                 show_tools=False, hub=None):
        self.client, self.router, self.state, self.staging = client, router, state, staging
        self.hub = hub if hub is not None else Hub()  # a feed of everything said and done, for `whatsclaw attach`
        self.owner = None  # who the phone chat is with: the last person who messaged this agent
        self.transcriber = transcriber
        self.log = log
        self.limiter = limiter or contextlib.nullcontext()  # shared cap on simultaneous AI calls
        self.stop = stop or threading.Event()
        self.conflict_wait = conflict_wait
        self.gate = gate  # approvals for stream sessions; None when the agent doesn't allow +stream
        self.progress_every = progress_every
        self.show_tools = show_tools  # send a line per tool call; off: only questions and the answer reach the chat
        self.housekeeping, self.housekeeping_every, self._last_housekeeping = housekeeping, housekeeping_every, None
        self.file_gap = file_gap  # seconds between sent files (WhatsApp allows 12 sends a minute)
        self.active = None  # TurnHandle of the running stream turn, if any
        self._active_lock = threading.Lock()
        self.waiting = {}  # sender -> files received but not yet used in a request
        self.max_age, self.now, self.typing_every = max_age, now, typing_every

    def _session(self):
        """The session a message belongs to, for the feed. Best effort: the one used last."""
        return getattr(getattr(self.router, "store", None), "last", "") or ""

    def tidy(self):
        """Run the periodic clean-up (old files) at most every few hours; never lets it break the loop."""
        if self.housekeeping is None:
            return
        now = time.monotonic()
        if self._last_housekeeping is not None and now - self._last_housekeeping < self.housekeeping_every:
            return
        self._last_housekeeping = now
        try:
            removed = self.housekeeping()
            if removed:
                self.log(f"removed {removed} old file(s)")
        except Exception as e:  # noqa: BLE001
            self.log(f"clean-up failed: {e!r}")

    def run(self):
        while not self.stop.is_set():
            self.tidy()
            try:
                update = self.client.poll(self.state.offset)
            except AuthError:
                raise  # the key is bad: retrying is pointless, the supervisor disables this agent
            except PollConflict as e:
                self.log(f"WARNING: {e}. Waiting {self.conflict_wait}s; stop the other process or fix the duplicate key.")
                self.stop.wait(self.conflict_wait)
                continue
            except Exception as e:  # noqa: BLE001
                self.log(f"poll error: {e}")
                self.stop.wait(5)
                continue
            if update is None:
                continue
            self.process(update)
            self.state.set_offset(update["next_offset"])

    def process(self, update):
        need_ack = []  # senders who sent files without any text
        for m in iter_messages(update):
            if self.state.seen(m["id"]):
                continue
            self.state.mark(m["id"])  # mark first: a crash must not cause a double reply
            try:
                age = self.now() - int(m.get("timestamp", self.now()))
            except ValueError:
                age = 0
            if age > self.max_age:
                self.log(f"skipping old message ({int(age)}s old)")
                continue
            self.handle_message(m, need_ack)
        for sender in need_ack:
            files = self.waiting.get(sender)
            if files:
                names = ", ".join(a.name for a in files)
                self.client.send_text(sender, f"Got {len(files)} file(s): {names}. "
                                              "Tell me what to do with them (add @name to pick a session).")

    def transcribe(self, m):
        """Download a voice note, transcribe it, and delete the audio afterwards."""
        if self.transcriber is None:
            raise TranscribeError("Voice notes are turned off or not installed. "
                                  "On the host run: pip install -e '.[voice]'")
        att = save_inbound(self.client, m, self.staging)
        try:
            return self.transcriber.transcribe(att.path)
        finally:
            try:
                os.remove(att.path)
            except OSError:
                pass

    def handle_message(self, m, need_ack):
        sender, kind = m["from"], m["type"]
        if kind == "reaction":
            return
        if kind not in ("text", *SUPPORTED_KINDS):
            self.client.send_text(sender, UNSUPPORTED_HELP)
            return
        heard = None
        try:
            with Typing(self.client, m["id"], self.typing_every, self.log):
                if kind == "audio":
                    heard = self.transcribe(m)
                    if not heard:
                        self.client.send_text(sender, "I couldn't hear any speech in that voice note.")
                        return
                    text = heard
                else:
                    if kind != "text":
                        self.waiting.setdefault(sender, []).append(save_inbound(self.client, m, self.staging))
                    text = caption_of(m)
                    if not text.strip():
                        need_ack.append(sender)
                        return
                self.owner = sender
                self.hub.publish("message", "phone", text, self._session())
                if self.special(m, sender, text):
                    return
                files, self.waiting[sender] = self.waiting.get(sender, []), []
                with self.limiter:
                    reply = self.router.handle(text, files)
        except TranscribeError as e:
            self.client.send_text(sender, str(e))
            return
        except Exception as e:  # noqa: BLE001  (includes subprocess timeouts)
            self.log(f"handler error: {e!r}")
            self.client.send_text(sender, f"Sorry, I hit an error ({type(e).__name__}). Please send that again.")
            return
        self.deliver(sender, reply, heard)

    def deliver(self, sender, reply, heard=None):
        reply.text = to_whatsapp(reply.text)
        if heard:
            reply.text = f'\U0001F399 You said: "{heard}"\n\n{reply.text}'
        if reply.text:
            self.hub.publish("reply", "agent", reply.text, self._session())
        if reply.text:
            self.client.send_text(sender, reply.text)
        for n, f in enumerate(reply.files):
            if n and self.file_gap:
                time.sleep(self.file_gap)
            try:
                media_id = self.client.send_document(sender, f.path, f.name, f.mime)
            except Exception as e:  # noqa: BLE001
                self.log(f"file send failed: {e!r}")
                self.client.send_text(sender, f"I made {f.name} but could not send it ({type(e).__name__}).")
                continue
            self._remember_media(media_id)

    def _remember_media(self, media_id):
        """Note a sent file's WhatsApp id for !delete. Losing it is harmless, so it never breaks a reply."""
        note = getattr(self.router, "note_media", None)
        if note is None or not media_id:
            return
        try:
            note([media_id])
        except Exception as e:  # noqa: BLE001
            self.log(f"could not note media id: {e!r}")

    def special(self, m, sender, text):
        """Approval answers, !stop, !pending and stream sessions. True when the message was fully dealt with."""
        if self.gate is None:
            return False
        low = text.strip().lower()
        answer = self.gate.broker.intercept(text)
        if answer is not None:
            if answer:
                self.hub.publish("notice", "phone", answer, self._session())
                self.client.send_text(sender, answer)
            return True
        if low == "!stop":
            with self._active_lock:
                handle = self.active
            if handle is None:
                self.client.send_text(sender, "Nothing is running.")
            else:
                handle.cancel()
                self.gate.broker.cancel()
                self.client.send_text(sender, "Stopping the running task.")
            return True
        if low in ("!stream disable", "!stream off"):
            with self._active_lock:
                handle = self.active
            if handle is not None:  # turning stream mode off also stops a running task
                handle.cancel()
                self.gate.broker.cancel()
            return False  # the router does the rest
        if (low == "!delete" or low.startswith("!delete ")) and self.active is not None:
            self.client.send_text(sender, "A task is still running. Wait for it, or send !stop, then try again.")
            return True
        if low == "!pending":
            req = self.gate.broker.pending
            self.client.send_text(sender, f"Waiting for you: #{req.number} [@{req.session}] {req.summary[:300]}\n"
                                          "Reply yes / no / always." if req else "No approval is waiting.")
            return True
        if self.router.wants_stream(text):
            with self._active_lock:
                if self.active is not None:
                    self.client.send_text(sender, "A task is still running. Wait for it, or send !stop.")
                    return True
                self.active = handle = TurnHandle()
            files, self.waiting[sender] = self.waiting.get(sender, []), []
            threading.Thread(target=self.stream_turn, args=(m["id"], sender, text, files, handle), daemon=True).start()
            return True
        return False

    def stream_turn(self, message_id, sender, text, files, handle):
        """One stream turn, in its own thread so the poll loop keeps running and can deliver yes/no answers."""
        progress = Progress((lambda t: self.client.send_text(sender, t)) if self.show_tools else (lambda t: None),
                            self.progress_every)
        session = self._session()

        def notify(t):
            self.hub.publish("approval" if t.startswith("\U0001F510") else "notice", "agent", t, session)
            self.client.send_text(sender, t)

        self.gate.notify = notify

        def tool_seen(tool, tool_input):  # the feed always shows every tool; the chat shows them only if show_tools is on
            self.hub.publish("tool", "agent", short(tool, tool_input), session)
            progress.add(tool, tool_input)

        def decide(session, tool, tool_input):
            progress.drop_last()
            progress.flush()  # show what happened so far before asking about the next step
            return self.gate.decide(session, tool, tool_input)

        io = TurnIO(decide=decide, progress=tool_seen, handle=handle, record=self.gate.record)
        try:
            with Typing(self.client, message_id, self.typing_every, self.log):
                reply = self.router.handle(text, files, io=io)
            if io.visible:
                progress.flush()  # modes that never ask: show everything that ran, before the answer
        except Exception as e:  # noqa: BLE001
            if io.visible:
                progress.flush()
            if handle.cancelled:
                self.client.send_text(sender, f"Task stopped ({handle.reason})." if handle.reason else "Task stopped.")
            else:
                self.log(f"stream turn error: {e!r}")
                self.client.send_text(sender, f"Sorry, the task hit an error ({type(e).__name__}: {str(e)[:200]}). "
                                               "Send your message again or !stop.")
            return
        finally:
            with self._active_lock:
                self.active = None
        try:
            self.deliver(sender, reply)
        except Exception as e:  # noqa: BLE001
            self.log(f"could not deliver stream reply: {e!r}")
