import os
import tempfile
import unittest

from whatsclaw.whatsapp import AgentClient


class Resp:
    def __init__(self, status=200, js=None, content=b""):
        self.status_code, self._js, self.content, self.ok = status, js or {}, content, status < 400

    def json(self):
        return self._js

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class FakeHttp:
    def __init__(self):
        self.headers, self.calls = {}, []

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return Resp(js={"id": "MEDIA1"})

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        if url.endswith("/content"):
            return Resp(content=b"BYTES")
        return Resp(js={"url": "https://cdn/x/content", "mime_type": "image/png", "file_size": 5})


class ClientTest(unittest.TestCase):
    def test_send_document_uploads_then_sends_by_id(self):
        http = FakeHttp()
        c = AgentClient("TOKEN", session=http)
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as f:
            f.write(b"x")
        try:
            c.send_document("user:1", f.name, "cv.docx", "application/x")
        finally:
            os.unlink(f.name)
        (_, up_url, up), (_, msg_url, msg) = http.calls
        self.assertTrue(up_url.endswith("/media"))
        self.assertEqual(up["data"]["type"], "application/x")
        self.assertTrue(msg_url.endswith("/messages"))
        self.assertEqual(msg["json"]["document"], {"id": "MEDIA1", "filename": "cv.docx"})
        self.assertEqual(msg["json"]["to"], "user:1")
        self.assertEqual(http.headers["Authorization"], "Bearer TOKEN")

    def test_download_media(self):
        c = AgentClient("T", session=FakeHttp())
        self.assertEqual(c.download_media("abc"), (b"BYTES", "image/png"))

    def test_download_refuses_huge_files(self):
        http = FakeHttp()
        http.get = lambda url, **kw: Resp(js={"url": "u", "file_size": 10**9})
        with self.assertRaises(ValueError):
            AgentClient("T", session=http).download_media("abc", max_bytes=1000)


if __name__ == "__main__":
    unittest.main()
