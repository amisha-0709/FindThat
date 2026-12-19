"""Speech to text for voice search, on this computer (faster-whisper).

The web page and the desktop app both transcribe through this module.

    from search.voice import transcribe
    text = transcribe(recorded_bytes)      # "the hackathon page from last week"

The recording is decoded from memory and never written to disk or sent
anywhere. The Whisper model (``base``, multilingual, about 150 MB) downloads
once on the first voice search and is then loaded once per app process.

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
from itertools import takewhile

DEFAULT_MODEL = "base"
MAX_SECONDS = 60          # a search is a sentence, not a dictation
_lock = threading.Lock()  # one transcription at a time; the model is not thread-safe


class VoiceUnavailable(RuntimeError):
    """faster-whisper is not installed."""


def loaded() -> bool:
    return _model.cache_info().currsize > 0


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


@lru_cache(maxsize=1)
def _model():
    if not available():
        raise VoiceUnavailable("Voice search needs faster-whisper: pip install faster-whisper")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from faster_whisper import WhisperModel

    return WhisperModel(model_name(), device="cpu", compute_type="int8")


def model_name() -> str:
    return os.environ.get("FINDTHAT_WHISPER_MODEL", DEFAULT_MODEL)


def load_model():
    """The process-wide model, loaded (and downloaded) on the first call."""
    return _model()


def transcribe(audio, model=None, language: str | None = None) -> str:
    """The words in a short recording: the bytes of an audio file (WAV or any
    format ffmpeg reads), or 16 kHz mono float samples as a NumPy array.

    ``language`` is used when FINDTHAT_VOICE_LANGUAGE is unset.
    """
    if len(audio) == 0:
        return ""
    model = model or load_model()
    language = os.environ.get("FINDTHAT_VOICE_LANGUAGE") or language
    if isinstance(audio, bytes):
        audio = io.BytesIO(audio)
    with _lock:
        segments, _info = model.transcribe(
            audio, language=language, beam_size=1, vad_filter=True,
            condition_on_previous_text=False,
        )
        # Segments are decoded lazily, so this caps the work on a long clip.
        # (faster-whisper's clip_timestamps would switch vad_filter off.)
        words = " ".join(s.text.strip()
                         for s in takewhile(lambda s: s.start < MAX_SECONDS, segments))
    return " ".join(words.split()).strip(" .")
