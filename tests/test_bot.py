import os
import tempfile
import unittest

from whatsclaw.bot import Bot
from whatsclaw.router import Reply
from whatsclaw.state import State


class FakeClient:
    def __init__(self):
        self.sent, self.marked = [], []
        self.media = {"m1": (b"IMGBYTES", "image/png"), "d1": (b"hello doc", "text/plain")}

    def send_document(self, to, path, filename, mime):
        if getattr(self, "fail_files", False):
            raise OSError("nope")
        self.sent.append((to, f"FILE:{filename}:{mime}"))

    def download_media(self, media_id):
        return self.media[media_id]

    def send_text(self, to, text):
        self.sent.append((to, text))

    def mark_read(self, mid, typing=True):
        self.marked.append(mid)


class FakeRouter:
    def __init__(self, fail=None):
        self.fail, self.calls = fail, []

    def handle(self, text, attachments=()):
        if self.fail:
            raise self.fail
        self.calls.append((text, list(attachments)))
        return Reply("re:" + text)


def upd(*msgs):
    return {"entry": [{"changes": [{"value": {"messages": list(msgs)}}]}], "next_offset": 5}


def msg(mid, text, ts=1000, typ="text", **payload):
    m = {"from": "user:1", "id": mid, "timestamp": str(ts), "type": typ}
    if typ == "text":
        m["text"] = {"body": text}
    else:
        m[typ] = payload
    return m


class BotTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(os.path.join(self.dir.name, "state.json"))
        self.client = FakeClient()

    def tearDown(self):
        self.dir.cleanup()

    def bot(self, router=None, now=1010):
        self.router = router or FakeRouter()
        return Bot(self.client, self.router, self.state, os.path.join(self.dir.name, "stage"), max_age=900,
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
        again = Bot(self.client, FakeRouter(), State(self.state.path), self.dir.name, now=lambda: 1010)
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

    def test_image_with_caption_is_sent_with_the_request(self):
        self.bot().process(upd(msg("a", "", typ="image", id="m1", mime_type="image/png", caption="what is this?")))
        text, files = self.router.calls[0]
        self.assertEqual(text, "what is this?")
        self.assertEqual(files[0].kind, "image")
        self.assertEqual(open(files[0].path, "rb").read(), b"IMGBYTES")

    def test_files_without_text_wait_then_join_the_next_message(self):
        b = self.bot()
        b.process(upd(msg("a", "", typ="image", id="m1", mime_type="image/png"),
                      msg("b", "", typ="document", id="d1", mime_type="text/plain", filename="cv.txt")))
        self.assertIn("Got 2 file(s)", self.client.sent[0][1])
        self.assertEqual(self.router.calls, [])
        b.process(upd(msg("c", "improve my cv")))
        self.assertEqual(len(self.router.calls[0][1]), 2)
        b.process(upd(msg("d", "thanks")))
        self.assertEqual(self.router.calls[1][1], [])  # files are used once

    def test_unsupported_types_get_help_and_reactions_are_ignored(self):
        self.bot().process(upd(msg("a", "", typ="audio", id="x"), msg("b", "", typ="reaction", message_id="z", emoji="x")))
        self.assertEqual(len(self.client.sent), 1)
        self.assertIn("Voice notes", self.client.sent[0][1])

    def test_files_in_a_reply_are_sent_after_the_text(self):
        from whatsclaw.outbound import OutFile
        self.router = FakeRouter()
        self.router.handle = lambda text, attachments=(): Reply("done", [OutFile("/p/a.docx", "a.docx", "m/x")])
        Bot(self.client, self.router, self.state, self.dir.name, now=lambda: 1010).process(upd(msg("a", "go")))
        self.assertEqual(self.client.sent, [("user:1", "done"), ("user:1", "FILE:a.docx:m/x")])

    def test_failed_file_upload_tells_the_user(self):
        from whatsclaw.outbound import OutFile
        self.client.fail_files = True
        r = FakeRouter()
        r.handle = lambda text, attachments=(): Reply("done", [OutFile("/p/a.docx", "a.docx", "m/x")])
        Bot(self.client, r, self.state, self.dir.name, now=lambda: 1010).process(upd(msg("a", "go")))
        self.assertIn("could not send it", self.client.sent[-1][1])

    def test_offset_persists(self):
        self.state.set_offset(42)
        self.assertEqual(State(self.state.path).offset, 42)


if __name__ == "__main__":
    unittest.main()
