"""A small in-process feed of what happens in one agent's chat, so a terminal can watch it live.

The bot publishes an event for every message in, every reply out, every tool the agent runs and every approval
question. Anything that wants to follow along (the local socket behind `whatsclaw attach`) subscribes. Nothing here
talks to WhatsApp or to Claude, and a slow or broken subscriber can never hold up the chat: publishing never blocks,
and a subscriber that falls too far behind is dropped.
"""
import collections
import queue
import threading
import time
from dataclasses import dataclass

MAX_TEXT = 8000      # characters kept per event; a runaway tool output must not fill memory
BACKLOG = 200        # events remembered for someone who attaches later
QUEUE_SIZE = 500     # events a subscriber may fall behind by before it is dropped

KINDS = ("message", "reply", "tool", "approval", "notice")
SOURCES = ("phone", "terminal", "agent", "system")


@dataclass(frozen=True)
class Event:
    seq: int
    time: float
    kind: str      # message | reply | tool | approval | notice
    source: str    # phone | terminal | agent | system
    session: str
    text: str

    def as_dict(self):
        return {"seq": self.seq, "time": self.time, "kind": self.kind, "source": self.source,
                "session": self.session, "text": self.text}


def follows(event_session, wanted):
    """True when an event belongs to what a listener follows: everything (no `wanted`), or that one session. Events
    that belong to no session (WhatsClaw stopping, for example) reach everyone."""
    return not wanted or not event_session or event_session == wanted


class Subscription:
    """One listener's queue of events. Read with get(); close() when done."""

    def __init__(self, hub, replay, session=None):
        self._hub = hub
        self.session = session
        self._q = queue.Queue(QUEUE_SIZE)
        self._closed = threading.Event()
        self.dropped = False  # True when the hub closed it because it fell too far behind
        for event in replay:
            self._q.put_nowait(event)

    @property
    def closed(self):
        return self._closed.is_set()

    def get(self, timeout=None):
        """The next event, or None when the wait ran out or the subscription is closed and empty."""
        try:
            return self._q.get(timeout=timeout) if timeout else self._q.get_nowait()
        except queue.Empty:
            return None

    def _offer(self, event):
        if not follows(event.session, self.session):
            return True  # not this listener's session: skip it without counting it as a failure
        try:
            self._q.put_nowait(event)
            return True
        except queue.Full:
            self.dropped = True
            self._closed.set()
            return False

    def close(self):
        self._closed.set()
        self._hub.unsubscribe(self)


class Hub:
    def __init__(self, backlog=BACKLOG, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._seq = 0
        self._recent = collections.deque(maxlen=backlog)
        self._subs = []

    def publish(self, kind, source, text, session=""):
        """Record one event and hand it to every subscriber. Never blocks and never raises."""
        text = str(text or "")
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT] + f"\n... ({len(text) - MAX_TEXT} more characters not shown)"
        with self._lock:
            self._seq += 1
            event = Event(self._seq, self._clock(), kind, source, str(session or ""), text)
            self._recent.append(event)
            for sub in list(self._subs):
                if not sub._offer(event):
                    self._subs.remove(sub)
        return event

    def subscribe(self, replay=20, session=None):
        """A new subscription that first receives the last `replay` events, then everything new. With `session`,
        only that session's events (and the ones that belong to no session)."""
        with self._lock:
            mine = [e for e in self._recent if follows(e.session, session)]
            past = mine[-replay:] if replay else []
            sub = Subscription(self, past, session)
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub):
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def recent(self, n=20):
        with self._lock:
            return list(self._recent)[-n:] if n else []

    @property
    def listeners(self):
        with self._lock:
            return len(self._subs)

    def close_all(self, notice=None):
        """Tell every subscriber WhatsClaw is stopping, then close them all."""
        if notice:
            self.publish("notice", "system", notice)
        with self._lock:
            subs, self._subs = self._subs, []
        for sub in subs:
            sub._closed.set()
