"""Speech-to-text for voice notes, run locally with faster-whisper (no API key, audio stays on this machine)."""
import threading


class TranscribeError(RuntimeError):
    """A voice note could not be transcribed (user-facing message in str(e))."""


class Transcriber:
    def __init__(self, model="base", device="cpu", compute_type="int8", language=None, max_seconds=900):
        self.model_name, self.device, self.compute_type = model, device, compute_type
        self.language, self.max_seconds = language, max_seconds
        self._model, self._lock = None, threading.Lock()

    def load(self):
        """Load the model (downloads it on first use). Safe to call from several threads."""
        with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as e:
                    raise TranscribeError(
                        "Voice notes need an extra install: pip install -e '.[voice]'") from e
                self._model = WhisperModel(self.model_name, device=self.device,
                                           compute_type=self.compute_type)
        return self._model

    def transcribe(self, path):
        """Return the transcript ('' if nothing was said)."""
        model = self.load()
        try:
            segments, info = model.transcribe(path, language=self.language, vad_filter=True)
            if info.duration > self.max_seconds:
                raise TranscribeError(
                    f"That voice note is {int(info.duration // 60)} min long; the limit is "
                    f"{self.max_seconds // 60} min. Please send a shorter one.")
            return " ".join(s.text.strip() for s in segments).strip()
        except TranscribeError:
            raise
        except Exception as e:  # noqa: BLE001  (undecodable / corrupt audio)
            raise TranscribeError(f"I couldn't read that audio ({type(e).__name__}).") from e
