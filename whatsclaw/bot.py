"""The main loop: poll WhatsApp, run the router, send replies. Never dies on one bad message."""
import contextlib
import os
import sys
import threading
import time

from .media import SUPPORTED_KINDS, UNSUPPORTED_HELP, caption_of, save_inbound
from .stt import TranscribeError
from .whatsapp import AuthError, PollConflict, iter_messages

TYPING_REFRESH = 20  # seconds; WhatsApp hides the typing indicator after 25s
CONFLICT_WAIT = 30   # seconds to back off when another poller owns this key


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


class Bot:
    def __init__(self, client, router, state, staging, max_age=900, now=time.time, typing_every=TYPING_REFRESH,
                 transcriber=None, log=_stderr, limiter=None, stop=None, conflict_wait=CONFLICT_WAIT):
        self.client, self.router, self.state, self.staging = client, router, state, staging
        self.transcriber = transcriber
        self.log = log
        self.limiter = limiter or contextlib.nullcontext()  # shared cap on simultaneous AI calls
        self.stop = stop or threading.Event()
        self.conflict_wait = conflict_wait
        self.waiting = {}  # sender -> files received but not yet used in a request
        self.max_age, self.now, self.typing_every = max_age, now, typing_every

    def run(self):
        while not self.stop.is_set():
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
        if heard:
            reply.text = f'\U0001F399 You said: "{heard}"\n\n{reply.text}'
        if reply.text:
            self.client.send_text(sender, reply.text)
        for f in reply.files:
            try:
                self.client.send_document(sender, f.path, f.name, f.mime)
            except Exception as e:  # noqa: BLE001
                self.log(f"file send failed: {e!r}")
                self.client.send_text(sender, f"I made {f.name} but could not send it ({type(e).__name__}).")
