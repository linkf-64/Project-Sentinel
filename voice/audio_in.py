"""Microphone capture (sounddevice) and a pre-roll ring buffer."""
from __future__ import annotations

import queue
from collections import deque
from typing import Any

import numpy as np

SR = 16000


class RingBuffer:
    """Keeps the most recent `seconds` of audio."""

    def __init__(self, seconds: float = 0.3, sr: int = SR):
        self.max = int(seconds * sr)
        self._chunks: deque[np.ndarray] = deque()
        self._n = 0

    def push(self, x: np.ndarray) -> None:
        self._chunks.append(x)
        self._n += len(x)
        while self._chunks and self._n - len(self._chunks[0]) >= self.max:
            self._n -= len(self._chunks.popleft())

    def snapshot(self) -> np.ndarray:
        if not self._chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._chunks)[-self.max:] if self.max else np.zeros(0, np.float32)

    def clear(self) -> None:
        self._chunks.clear()
        self._n = 0


class AudioSource:
    """Queue-backed chunk source. `push()` is how tests / callbacks feed audio."""

    def __init__(self, maxsize: int = 2000):
        self._q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize)

    def push(self, chunk: np.ndarray | None) -> None:
        try:
            self._q.put_nowait(chunk)
        except queue.Full:  # consumer too slow: drop oldest
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self._q.put_nowait(chunk)

    def read(self, timeout: float | None = 0.5) -> np.ndarray | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def start(self) -> None: ...
    def stop(self) -> None: ...


class MicStream(AudioSource):
    """16 kHz mono float32 capture. Device from cfg['voice']['input_device']."""

    def __init__(self, cfg: dict[str, Any], block_ms: int = 32):
        super().__init__()
        v = cfg["voice"]
        self.device = v.get("input_device")
        self.sr = int(v.get("sample_rate", SR))
        self.block = int(self.sr * block_ms / 1000)
        self._stream = None

    def _cb(self, indata, frames, t, status):  # audio thread
        self.push(indata[:, 0].copy())

    def start(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd

        self._stream = sd.InputStream(
            samplerate=self.sr, channels=1, dtype="float32",
            blocksize=self.block, device=self.device, callback=self._cb,
        )
        self._stream.start()

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
