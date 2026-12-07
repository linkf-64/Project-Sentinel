"""Audio output sinks with abortable playback."""
from __future__ import annotations

import logging
import threading
import time
import wave
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)
CHUNK_S = 0.04  # write granularity; bounds stop latency


class AudioSink(Protocol):
    def play(self, samples: np.ndarray, sr: int, stop: threading.Event) -> bool:
        """Play int16 mono samples. Returns False if aborted by `stop`."""

    def abort(self) -> None: ...
    def close(self) -> None: ...


class SoundDeviceSink:
    def __init__(self, device: str | int | None = None):
        self.device = device
        self._stream = None
        self._sr = None
        self._lock = threading.Lock()

    def _open(self, sr: int):
        import sounddevice as sd
        with self._lock:
            if self._stream is not None and self._sr != sr:
                self._close_locked()
            if self._stream is None:
                self._stream = sd.RawOutputStream(samplerate=sr, channels=1, dtype="int16",
                                                  device=self.device, blocksize=0)
                self._stream.start()
                self._sr = sr
            return self._stream

    def play(self, samples: np.ndarray, sr: int, stop: threading.Event) -> bool:
        if stop.is_set():
            return False
        stream = self._open(sr)
        step = max(1, int(sr * CHUNK_S))
        data = np.ascontiguousarray(samples, dtype=np.int16)
        try:
            for i in range(0, len(data), step):
                if stop.is_set():
                    return False
                stream.write(data[i:i + step].tobytes())
        except Exception:
            if stop.is_set():
                return False
            raise
        return not stop.is_set()

    def _close_locked(self):
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.abort()
                s.close()
            except Exception:  # noqa: BLE001 - a dead device must not stop the abort; next play reopens
                log.debug("closing the output stream failed", exc_info=True)

    def abort(self) -> None:
        """Silence immediately (drops buffered audio); stream reopens on next play."""
        with self._lock:
            self._close_locked()

    def close(self) -> None:
        self.abort()


class FakeSink:
    """Test sink. Records chunks with timestamps; optionally paces in real time."""

    def __init__(self, realtime: bool = True, speedup: float = 1.0):
        self.realtime = realtime
        self.speedup = speedup
        self.played: list[tuple[float, int, int]] = []  # (t_start, n_samples, sr)
        self.chunks: list[np.ndarray] = []
        self.first_audio_at: float | None = None
        self.last_sample_at: float | None = None
        self.aborted = 0

    def play(self, samples: np.ndarray, sr: int, stop: threading.Event) -> bool:
        if stop.is_set():
            return False
        now = time.monotonic()
        if self.first_audio_at is None:
            self.first_audio_at = now
        self.played.append((now, len(samples), sr))
        self.chunks.append(np.asarray(samples, dtype=np.int16))
        aborted = False
        if self.realtime:
            end = now + len(samples) / sr / self.speedup
            while not aborted and (left := end - time.monotonic()) > 0:
                aborted = stop.wait(min(left, CHUNK_S))
        self.last_sample_at = time.monotonic()
        return not aborted

    def abort(self) -> None:
        self.aborted += 1

    def close(self) -> None:
        pass


class WavSink:
    """Collects audio and writes a WAV on close() (no playback)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._parts: list[np.ndarray] = []
        self._sr = 22050
        self.first_audio_at: float | None = None

    def play(self, samples: np.ndarray, sr: int, stop: threading.Event) -> bool:
        if stop.is_set():
            return False
        if self.first_audio_at is None:
            self.first_audio_at = time.monotonic()
        self._sr = sr
        self._parts.append(np.asarray(samples, dtype=np.int16))
        return True

    def abort(self) -> None:
        pass

    def close(self) -> None:
        if not self._parts:
            return
        data = np.concatenate(self._parts)
        with wave.open(str(self.path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self._sr)
            w.writeframes(data.tobytes())
        self._parts = []
