import os
import tempfile
import unittest

from whatsclaw.bot import Bot
from whatsclaw.state import State


class FakeClient:
    def __init__(self):
        self.sent, self.marked = [], []

    def send_text(self, to, text):
        self.sent.append((to, text))

    def mark_read(self, mid, typing=True):
        self.marked.append(mid)


class FakeRouter:
    def __init__(self, fail=None):
        self.fail = fail

    def handle(self, text):
        if self.fail:
            raise self.fail
        return "re:" + text


def upd(*msgs):
    return {"entry": [{"changes": [{"value": {"messages": list(msgs)}}]}], "next_offset": 5}


def msg(mid, text, ts=1000, typ="text"):
    m = {"from": "user:1", "id": mid, "timestamp": str(ts), "type": typ}
    if typ == "text":
        m["text"] = {"body": text}
    return m


class BotTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(os.path.join(self.dir.name, "state.json"))
        self.client = FakeClient()

    def tearDown(self):
        self.dir.cleanup()

    def bot(self, router=None, now=1010):
        return Bot(self.client, router or FakeRouter(), self.state, max_age=900,
                   now=lambda: now, typing_every=3600)

    def test_replies(self):
        self.bot().process(upd(msg("a", "hi")))
        self.assertEqual(self.client.sent, [("user:1", "re:hi")])

    def test_duplicate_message_not_answered_twice(self):
        b = self.bot()
        b.process(upd(msg("a", "hi")))
        b.process(upd(msg("a", "hi")))
        self.assertEqual(len(self.client.sent), 1)

    def test_handled_ids_survive_restart(self):
        self.bot().process(upd(msg("a", "hi")))
        again = Bot(self.client, FakeRouter(), State(self.state.path), now=lambda: 1010)
        again.process(upd(msg("a", "hi")))
        self.assertEqual(len(self.client.sent), 1)

    def test_old_messages_are_skipped(self):
        self.bot(now=1000 + 5000).process(upd(msg("a", "old")))
        self.assertEqual(self.client.sent, [])

    def test_handler_crash_still_replies_and_loop_survives(self):
        b = self.bot(FakeRouter(fail=TimeoutError("slow")))
        b.process(upd(msg("a", "hi"), msg("b", "again")))
        self.assertEqual(len(self.client.sent), 2)
        self.assertIn("TimeoutError", self.client.sent[0][1])

    def test_offset_persists(self):
        self.state.set_offset(42)
        self.assertEqual(State(self.state.path).offset, 42)


if __name__ == "__main__":
    unittest.main()
