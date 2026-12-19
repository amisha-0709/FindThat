"""Push-to-talk: record from the microphone and transcribe on this computer.

Audio is held in memory only and never leaves the machine. The speech model
(faster-whisper) is downloaded once, on first use, and then works offline.
The microphone is open only between `start()` and `stop()`.
"""

from __future__ import annotations

import os
import threading

import numpy as np

SAMPLE_RATE = 16_000
MODEL_NAME = os.getenv("FINDTHAT_WHISPER_MODEL", "base.en")
MAX_SECONDS = 20.0
SILENCE_SECONDS = 1.5   # quiet this long after speech ends the recording
NO_SPEECH_SECONDS = 6.0  # nothing said at all: give up
SPEECH_RMS = 0.012


class VoiceError(RuntimeError):
    """A readable reason why voice input can't be used."""


class Endpointer:
    """Decides when the speaker has finished, from block loudness."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self.quiet = 0.0
        self.heard = False

    def feed(self, block: np.ndarray) -> bool:
        """Take a block of float audio; True when recording should stop."""
        seconds = len(block) / SAMPLE_RATE
        self.elapsed += seconds
        if len(block) and float(np.sqrt(np.mean(np.square(block)))) >= SPEECH_RMS:
            self.heard, self.quiet = True, 0.0
        else:
            self.quiet += seconds
        if self.elapsed >= MAX_SECONDS:
            return True
        if self.heard:
            return self.quiet >= SILENCE_SECONDS
        return self.elapsed >= NO_SPEECH_SECONDS


class Recorder:
    def __init__(self) -> None:
        self._stream = None
        self._blocks: list[np.ndarray] = []
        self.finished = threading.Event()  # set when the speaker has stopped

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        try:
            import sounddevice as sd
        except (ImportError, OSError) as exc:  # OSError: PortAudio is missing
            raise VoiceError(f"Voice needs the sounddevice package: {exc}") from exc
        self._blocks = []
        self.finished.clear()
        endpointer = Endpointer()

        def on_audio(data, _frames, _time, _status):
            block = data[:, 0].copy()
            self._blocks.append(block)
            if endpointer.feed(block):
                self.finished.set()

        try:
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                          blocksize=SAMPLE_RATE // 10, callback=on_audio)
            self._stream.start()
        except Exception as exc:  # no device, or access denied by the system
            self._stream = None
            raise VoiceError("Can't open the microphone. Check that one is connected and that "
                             "apps are allowed to use it.") from exc

    def stop(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        blocks, self._blocks = self._blocks, []
        return np.concatenate(blocks) if blocks else np.zeros(0, dtype=np.float32)


class Transcriber:
    def __init__(self, model_name: str = MODEL_NAME) -> None:
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is None:
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
            except Exception as exc:
                raise VoiceError(f"Couldn't load the speech model '{self.model_name}'. The first "
                                 f"use needs internet to download it. ({exc})") from exc
        return self._model

    def transcribe(self, audio: np.ndarray) -> str:
        """Speech to text; empty when nothing was said."""
        if len(audio) < SAMPLE_RATE // 4:
            return ""
        with self._lock:
            segments, _ = self._load().transcribe(audio, language="en", beam_size=1,
                                                  vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
