"""Streaming Silero VAD (ONNX, no torch) and utterance endpointing."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from .audio_in import RingBuffer

SR = 16000
FRAME = 512  # 32 ms at 16 kHz
CTX = 64


def _model_path() -> str:
    import faster_whisper

    return os.path.join(os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx")


class SileroVAD:
    """Stateful per-frame speech probability. Feed exactly 512-sample frames."""

    def __init__(self, path: str | None = None):
        import onnxruntime as ort

        o = ort.SessionOptions()
        o.inter_op_num_threads = 1
        o.intra_op_num_threads = 1
        o.log_severity_level = 4
        self.sess = ort.InferenceSession(path or _model_path(), sess_options=o,
                                         providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.ctx = np.zeros(CTX, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.ctx, frame.astype(np.float32)])[None]
        out, self.h, self.c = self.sess.run(None, {"input": x, "h": self.h, "c": self.c})
        self.ctx = frame[-CTX:].astype(np.float32)
        return float(out[0])


@dataclass
class VADEvent:
    kind: str  # "start" | "end"
    audio: np.ndarray | None = None  # for "end": whole utterance incl. pre-roll
    reason: str = ""  # "silence" | "max_length" | "forced"


class Endpointer:
    """Turns a stream of audio chunks into start/end events."""

    def __init__(self, cfg: dict[str, Any], preroll_ms: int = 300,
                 start_frames: int = 3, trailing_keep_ms: int = 200):
        v = cfg["voice"]["vad"]
        self.threshold = float(v.get("threshold", 0.5))
        self.neg_threshold = max(self.threshold - 0.15, 0.01)
        self.end_frames = int(v.get("end_silence_ms", 700) / 32)
        self.max_frames = int(v.get("max_utterance_s", 30) * SR / FRAME)
        self.min_speech_frames = int(v.get("min_speech_ms", 160) / 32)
        self.start_frames = start_frames
        self.keep_frames = int(trailing_keep_ms / 32)
        self.vad = SileroVAD()
        self.preroll = RingBuffer((preroll_ms + start_frames * 32) / 1000)
        self._rem = np.zeros(0, np.float32)
        self.reset()

    def reset(self) -> None:
        self.vad.reset()
        self.preroll.clear()
        self._rem = np.zeros(0, np.float32)
        self._reset_utt()

    def _reset_utt(self) -> None:
        self.active = False
        self._frames: list[np.ndarray] = []
        self._hits = 0
        self._sil = 0
        self._speech = 0

    def process(self, chunk: np.ndarray) -> list[VADEvent]:
        events: list[VADEvent] = []
        buf = np.concatenate([self._rem, chunk.astype(np.float32)])
        n = len(buf) // FRAME * FRAME
        self._rem = buf[n:]
        for i in range(0, n, FRAME):
            f = buf[i:i + FRAME]
            p = self.vad(f)
            ev = self._step(f, p)
            if ev:
                events.extend(ev)
        return events

    def _step(self, f: np.ndarray, p: float) -> list[VADEvent]:
        out: list[VADEvent] = []
        if not self.active:
            self._hits = self._hits + 1 if p >= self.threshold else 0
            self.preroll.push(f)
            if self._hits >= self.start_frames:
                self.active = True
                # preroll ring already contains the triggering frames
                self._frames = [self.preroll.snapshot()]
                self._sil = 0
                self._speech = self._hits
                out.append(VADEvent("start"))
            return out
        self._frames.append(f)
        if p >= self.neg_threshold:
            self._sil = 0
            if p >= self.threshold:
                self._speech += 1
        else:
            self._sil += 1
        if self._sil >= self.end_frames:
            out.append(self._finish("silence"))
        elif len(self._frames) >= self.max_frames:
            out.append(self._finish("max_length"))
        return out

    def _finish(self, reason: str) -> VADEvent:
        audio = np.concatenate(self._frames)
        if reason == "silence":
            drop = max(self._sil - self.keep_frames, 0) * FRAME
            if drop:
                audio = audio[:-drop]
        speech = self._speech
        self._reset_utt()
        self.preroll.clear()
        self.vad.reset()
        if speech < self.min_speech_frames:
            return VADEvent("end", None, "too_short")
        return VADEvent("end", audio, reason)

    def flush(self) -> VADEvent | None:
        """Force-end any active utterance."""
        if self.active:
            ev = self._finish("forced")
            return ev if ev.audio is not None else None
        return None
