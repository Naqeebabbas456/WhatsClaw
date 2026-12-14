import types
import unittest

from whatsclaw.stt import TranscribeError, Transcriber


class FakeModel:
    def __init__(self, duration=5, texts=("hello", " there ")):
        self.duration, self.texts = duration, texts

    def transcribe(self, path, **kw):
        if path == "bad":
            raise ValueError("cannot decode")
        segs = [types.SimpleNamespace(text=t) for t in self.texts]
        return iter(segs), types.SimpleNamespace(duration=self.duration)


def make(**kw):
    t = Transcriber(**kw)
    t._model = kw.pop("model_obj", None) or FakeModel()
    return t


class SttTest(unittest.TestCase):
    def test_joins_segments(self):
        self.assertEqual(make().transcribe("x.ogg"), "hello there")

    def test_silence_is_empty_string(self):
        t = Transcriber()
        t._model = FakeModel(texts=())
        self.assertEqual(t.transcribe("x"), "")

    def test_too_long_is_rejected(self):
        t = Transcriber(max_seconds=60)
        t._model = FakeModel(duration=300)
        with self.assertRaises(TranscribeError) as c:
            t.transcribe("x")
        self.assertIn("5 min", str(c.exception))

    def test_undecodable_audio_becomes_friendly_error(self):
        with self.assertRaises(TranscribeError):
            make().transcribe("bad")


if __name__ == "__main__":
    unittest.main()
