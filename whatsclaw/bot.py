"""The main loop: poll WhatsApp, run the router, send replies. Never dies on one bad message."""
import sys
import threading
import time

from .whatsapp import iter_messages

TYPING_REFRESH = 20  # seconds; WhatsApp hides the typing indicator after 25s


class Typing:
    """Keeps the typing indicator alive while a slow reply is being produced."""

    def __init__(self, client, message_id, every=TYPING_REFRESH):
        self.client, self.message_id, self.every = client, message_id, every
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
            print("typing indicator failed:", e, file=sys.stderr)

    def _run(self):
        while not self._stop.wait(self.every):
            self._safe_mark()


class Bot:
    def __init__(self, client, router, state, max_age=900, now=time.time, typing_every=TYPING_REFRESH):
        self.client, self.router, self.state = client, router, state
        self.max_age, self.now, self.typing_every = max_age, now, typing_every

    def run(self):
        while True:
            try:
                update = self.client.poll(self.state.offset)
            except Exception as e:  # noqa: BLE001
                print("poll error:", e, file=sys.stderr)
                time.sleep(5)
                continue
            if update is None:
                continue
            self.process(update)
            self.state.set_offset(update["next_offset"])

    def process(self, update):
        for m in iter_messages(update):
            if self.state.seen(m["id"]):
                continue
            self.state.mark(m["id"])  # mark first: a crash must not cause a double reply
            try:
                age = self.now() - int(m.get("timestamp", self.now()))
            except ValueError:
                age = 0
            if age > self.max_age:
                print(f"skipping old message ({int(age)}s old)", file=sys.stderr)
                continue
            self.handle_message(m)

    def handle_message(self, m):
        sender = m["from"]
        if m["type"] != "text":
            self.client.send_text(sender, "I can only read text messages for now.")
            return
        try:
            with Typing(self.client, m["id"], self.typing_every):
                reply = self.router.handle(m["text"]["body"])
        except Exception as e:  # noqa: BLE001  (includes subprocess timeouts)
            print("handler error:", repr(e), file=sys.stderr)
            reply = f"Sorry, I hit an error ({type(e).__name__}). Please send that again."
        self.client.send_text(sender, reply)
