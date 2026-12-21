import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from whatsclaw.media import save_inbound
from whatsclaw.sessions import SessionStore
from whatsclaw.whatsapp import AgentClient


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.clock = Clock()
        self.store = SessionStore(os.path.join(self.tmp, "s.json"), clock=self.clock)

    def test_ids_are_remembered_per_session_in_order(self):
        self.store.add_media("a", ["m1", "m2"])
        self.store.add_media("b", ["m3"])
        self.store.add_media("a", ["m4"])
        self.assertEqual(self.store.media_of("a"), ["m1", "m2", "m4"])
        self.assertEqual(self.store.media_of("b"), ["m3"])
        self.assertEqual(self.store.media_of("none"), [])

    def test_junk_and_duplicates_are_ignored(self):
        self.store.add_media("a", [None, "", 5, "m1", "m1"])
        self.assertEqual(self.store.media_of("a"), ["m1"])
        self.store.add_media("a", [])

    def test_only_the_newest_200_are_kept(self):
        self.store.add_media("a", [f"m{i}" for i in range(250)])
        ids = self.store.media_of("a")
        self.assertEqual(len(ids), 200)
        self.assertEqual(ids[-1], "m249")
        self.assertEqual(ids[0], "m50")

    def test_ids_older_than_30_days_are_dropped(self):
        self.store.add_media("a", ["old"])
        self.clock.t += 31 * 86400
        self.store.add_media("a", ["new"])
        self.assertEqual(self.store.media_of("a"), ["new"])

    def test_drop_and_forget_remove_them(self):
        self.store.add_media("a", ["m1", "m2"])
        self.store.drop_media("a", ["m1"])
        self.assertEqual(self.store.media_of("a"), ["m2"])
        self.store.drop_media("a", ["m2"])
        self.assertEqual(self.store.media_of("a"), [])
        self.store.add_media("a", ["m3"])
        self.store.forget("a")
        self.assertEqual(self.store.media_of("a"), [])

    def test_an_old_file_without_media_loads(self):
        with open(self.store.path, "w") as f:
            json.dump({"last": "main", "sessions": {"x": {"backend": "claude-cli", "id": "1"}}}, f)
        self.assertEqual(self.store.media_of("x"), [])
        self.assertEqual(self.store.names(), ["x"])


class ClientTests(unittest.TestCase):
    def client(self, status, raises=None):
        http = mock.MagicMock()
        http.headers = {}
        if raises:
            http.delete.side_effect = raises
        else:
            resp = mock.MagicMock(status_code=status, ok=200 <= status < 300)
            http.delete.return_value = resp
        return AgentClient("tok", session=http), http

    def test_delete_results(self):
        self.assertEqual(self.client(200)[0].delete_media("m1"), "deleted")
        self.assertEqual(self.client(400)[0].delete_media("m1"), "gone")
        self.assertEqual(self.client(500)[0].delete_media("m1"), "failed")
        self.assertEqual(self.client(0, raises=OSError("down"))[0].delete_media("m1"), "failed")

    def test_delete_calls_the_media_url(self):
        c, http = self.client(200)
        c.delete_media("abc123")
        self.assertTrue(http.delete.call_args[0][0].endswith("/media/abc123"))

    def test_send_document_returns_the_media_id(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "a.txt")
        open(path, "w").write("hi")
        http = mock.MagicMock()
        http.headers = {}
        http.post.return_value = mock.MagicMock(ok=True, json=lambda: {"id": "up-77"})
        self.assertEqual(AgentClient("tok", session=http).send_document("user:1", path, "a.txt", "text/plain"), "up-77")


class InboundTests(unittest.TestCase):
    def test_a_downloaded_file_keeps_its_media_id(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        client = mock.MagicMock()
        client.download_media.return_value = (b"data", "application/pdf")
        msg = {"type": "document", "document": {"id": "in-9", "filename": "cv.pdf", "mime_type": "application/pdf"}}
        att = save_inbound(client, msg, tmp)
        self.assertEqual(att.media_id, "in-9")


class BotRemembersTests(unittest.TestCase):
    def make(self, router, send_result):
        from whatsclaw.bot import Bot
        from whatsclaw.outbound import OutFile
        from whatsclaw.router import Reply

        class Client:
            def __init__(self):
                self.texts = []

            def send_text(self, to, text):
                self.texts.append(text)

            def send_document(self, to, path, name, mime):
                if isinstance(send_result, Exception):
                    raise send_result
                return send_result

        client = Client()
        bot = Bot(client, router, mock.MagicMock(), tempfile.mkdtemp())
        return bot, client, Reply("", [OutFile("/x/a.txt", "a.txt", "text/plain")])

    def test_a_sent_file_id_is_noted(self):
        seen = []
        router = mock.MagicMock()
        router.note_media = seen.append
        bot, client, reply = self.make(router, "up-1")
        bot.deliver("user:1", reply)
        self.assertEqual(seen, [["up-1"]])

    def test_a_failed_note_never_breaks_the_reply(self):
        router = mock.MagicMock()
        router.note_media.side_effect = RuntimeError("disk full")
        bot, client, reply = self.make(router, "up-1")
        bot.log = lambda *_: None
        bot.deliver("user:1", reply)
        self.assertEqual(client.texts, [])

    def test_a_failed_send_notes_nothing(self):
        router = mock.MagicMock()
        bot, client, reply = self.make(router, OSError("down"))
        bot.log = lambda *_: None
        bot.deliver("user:1", reply)
        router.note_media.assert_not_called()
        self.assertIn("could not send", client.texts[0])

    def test_a_router_without_note_media_still_sends(self):
        class Plain:
            pass
        bot, client, reply = self.make(Plain(), "up-1")
        bot.deliver("user:1", reply)
        self.assertEqual(client.texts, [])


if __name__ == "__main__":
    unittest.main()
