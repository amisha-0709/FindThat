"""Speech to text for voice search, on this computer (faster-whisper).

    from search.voice import transcribe
    text = transcribe(recorded_bytes)      # "the hackathon page from last week"

The recording is decoded from memory and never written to disk or sent
anywhere. The Whisper model (``base``, about 150 MB) downloads once on the
first voice search and is then loaded once per app process.

Settings (environment variables):
    FINDTHAT_WHISPER_MODEL   tiny | base | small ... (default: base)
    FINDTHAT_VOICE_LANGUAGE  language code such as "en" or "hi";
                             unset = detect it from the recording
"""

from __future__ import annotations

import importlib.util
import io
import os
import threading
from functools import lru_cache

DEFAULT_MODEL = "base"
MAX_SECONDS = 60          # a search is a sentence, not a dictation
_lock = threading.Lock()  # one transcription at a time; the model is not thread-safe


class VoiceUnavailable(RuntimeError):
    """faster-whisper is not installed."""


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


@lru_cache(maxsize=1)
def _model():
    if not available():
        raise VoiceUnavailable("Voice search needs faster-whisper: pip install faster-whisper")
    from faster_whisper import WhisperModel

    name = os.environ.get("FINDTHAT_WHISPER_MODEL", DEFAULT_MODEL)
    return WhisperModel(name, device="cpu", compute_type="int8")


def transcribe(audio: bytes, model=None) -> str:
    """The words in a short recording (WAV or any format ffmpeg reads)."""
    if not audio:
        return ""
    model = model or _model()
    language = os.environ.get("FINDTHAT_VOICE_LANGUAGE") or None
    with _lock:
        segments, _info = model.transcribe(
            io.BytesIO(audio), language=language, beam_size=1, vad_filter=True,
            condition_on_previous_text=False, clip_timestamps=[0, MAX_SECONDS],
        )
        words = " ".join(s.text.strip() for s in segments)
    return " ".join(words.split()).strip(" .")
