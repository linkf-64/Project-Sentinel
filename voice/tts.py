"""Streaming TTS: splitter -> synthesis thread -> playback thread.

PiperTTS implements core.interfaces.TTS. speak_stream() blocks until playback
finishes (or stop() is called); sentence N+1 is synthesized while N plays.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from voice.audio_out import AudioSink, SoundDeviceSink
from voice.text_clean import SentenceSplitter

log = logging.getLogger(__name__)
_END = object()


class _Session:
    def __init__(self):
        self.stop = threading.Event()
        self.done = threading.Event()
        self.sent_q: queue.Queue = queue.Queue()
        self.audio_q: queue.Queue = queue.Queue(maxsize=3)
        self.threads: list[threading.Thread] = []
        self.t_first_token: float | None = None
        self.t_first_audio: float | None = None          # first sample of anything (ack included)
        self.t_first_answer_audio: float | None = None   # first sample of the reply itself


def _put(q: queue.Queue, item: Any, stop: threading.Event) -> bool:
    while not stop.is_set():
        try:
            q.put(item, timeout=0.05)
            return True
        except queue.Full:
            continue
    return False


class _BaseTTS:
    """Engine-agnostic pipeline. Subclasses implement _synth()."""

    def __init__(self, cfg: dict | None = None, sink: AudioSink | None = None):
        self.cfg = cfg or {}
        t = self.cfg.get("voice", {}).get("tts", {})
        self.speed = float(t.get("speed", 1.0))
        self.sink: AudioSink = sink or SoundDeviceSink(t.get("output_device"))
        self._session: _Session | None = None
        self._lock = threading.Lock()
        self.last_timing: dict[str, float | None] = {}
        a = self.cfg.get("voice", {}).get("ack", {})
        self.ack_enabled = bool(a.get("enabled", False))
        self.ack_phrases: list[str] = list(a.get("phrases") or [])
        self._acks: list[list[tuple[np.ndarray, int]]] = []
        self._ack_i = 0

    # -- engine hooks -----------------------------------------------------
    def _synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        raise NotImplementedError

    def warmup(self) -> None:
        for _ in self._synth("Ready."):
            pass
        self.prepare_acks()

    def prepare_acks(self) -> None:
        """Synthesize the short acknowledgement phrases once, so they play with no synthesis delay."""
        if not self.ack_enabled or self._acks:
            return
        for p in self.ack_phrases:
            try:
                self._acks.append(list(self._synth(p)))
            except Exception:  # noqa: BLE001 - an ack is optional
                log.exception("ack synthesis failed for %r", p)

    def _next_ack(self) -> list[tuple[np.ndarray, int]]:
        if not self._acks:
            return []
        a = self._acks[self._ack_i % len(self._acks)]
        self._ack_i += 1
        return a

    # -- public -----------------------------------------------------------
    @property
    def is_speaking(self) -> bool:
        s = self._session
        return s is not None and not s.done.is_set()

    def speak(self, text: str) -> None:
        self.speak_stream(iter([text]))

    def speak_stream(self, text_chunks: Iterator[str], ack: bool = False) -> None:
        """Speak streamed text. ack=True first plays a pre-made short phrase ("On it.") at once."""
        self.stop()
        s = _Session()
        with self._lock:
            self._session = s
        if ack and self.ack_enabled:
            for audio, sr in self._next_ack():
                try:
                    s.audio_q.put_nowait((audio, sr, True))
                except queue.Full:  # an ack is at most a few chunks; never block here
                    break
        for target, args in ((self._feed, (s, text_chunks)), (self._synth_worker, (s,)),
                             (self._play_worker, (s,))):
            th = threading.Thread(target=target, args=args, daemon=True)
            th.start()
            s.threads.append(th)
        s.done.wait()
        self.last_timing = {
            "first_token": s.t_first_token,
            "first_audio": s.t_first_audio,
            "first_answer_audio": s.t_first_answer_audio,
            "first_audio_latency": (s.t_first_audio - s.t_first_token)
            if s.t_first_audio and s.t_first_token else None,
        }

    def stop(self) -> None:
        with self._lock:
            s = self._session
        if s is None or s.done.is_set():
            return
        s.stop.set()
        try:
            self.sink.abort()
        except Exception:
            log.exception("sink.abort failed")
        for q in (s.sent_q, s.audio_q):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        s.done.set()
        for th in list(s.threads):
            if th is not threading.current_thread() and th.is_alive():
                th.join(timeout=0.02)

    # -- workers ----------------------------------------------------------
    def _feed(self, s: _Session, chunks: Iterator[str]) -> None:
        sp = SentenceSplitter()
        try:
            for tok in chunks:
                if s.stop.is_set():
                    return
                if s.t_first_token is None:
                    s.t_first_token = time.monotonic()
                for sent in sp.feed(tok):
                    if not _put(s.sent_q, sent, s.stop):
                        return
            for sent in sp.flush():
                if not _put(s.sent_q, sent, s.stop):
                    return
        except Exception:
            log.exception("TTS feed thread failed")
            try:
                for sent in sp.flush():
                    if not _put(s.sent_q, sent, s.stop):
                        return
            except Exception:  # noqa: BLE001
                log.exception("TTS feed flush failed")
        finally:
            _put(s.sent_q, _END, s.stop)

    def _synth_worker(self, s: _Session) -> None:
        try:
            while not s.stop.is_set():
                try:
                    sent = s.sent_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if sent is _END:
                    break
                try:
                    for audio, sr in self._synth(sent):
                        if s.stop.is_set() or not _put(s.audio_q, (audio, sr), s.stop):
                            return
                except Exception:  # noqa: BLE001 - skip this sentence, keep speaking the rest
                    log.exception("TTS synthesis failed for one sentence; skipped")
        except Exception:
            log.exception("TTS synthesis thread failed (no audio for this turn)")
        finally:
            _put(s.audio_q, _END, s.stop)

    def _play_worker(self, s: _Session) -> None:
        try:
            while not s.stop.is_set():
                try:
                    item = s.audio_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if item is _END:
                    break
                audio, sr, is_ack = item if len(item) == 3 else (*item, False)
                now = time.monotonic()
                if s.t_first_audio is None:
                    s.t_first_audio = now
                if not is_ack and s.t_first_answer_audio is None:
                    s.t_first_answer_audio = now
                if not self.sink.play(audio, sr, s.stop):
                    break
        except Exception:
            log.exception("TTS playback thread failed (no audio for this turn)")
        finally:
            s.done.set()


class PiperTTS(_BaseTTS):
    def __init__(self, cfg: dict | None = None, sink: AudioSink | None = None, voice=None):
        super().__init__(cfg, sink)
        t = self.cfg.get("voice", {}).get("tts", {})
        if voice is None:
            from piper import PiperVoice
            from core.config import resolve
            name = t.get("piper_voice", "en_US-lessac-medium")
            path = Path(resolve(t.get("voice_dir") or t.get("piper_dir") or "models/piper")) / f"{name}.onnx"
            voice = PiperVoice.load(path)
        from piper import SynthesisConfig
        self.voice = voice
        # speed 1.0 = normal; length_scale is the inverse of speed
        self.syn_config = SynthesisConfig(length_scale=1.0 / max(self.speed, 0.1))

    @property
    def sample_rate(self) -> int:
        return self.voice.config.sample_rate

    def _synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        for ch in self.voice.synthesize(text, self.syn_config):
            f = np.clip(ch.audio_float_array, -1.0, 1.0)
            yield (f * 32767).astype(np.int16), ch.sample_rate


class KokoroTTS(_BaseTTS):
    """Optional; needs `kokoro-onnx` and models/kokoro/{kokoro-v1.0.onnx,voices-v1.0.bin}."""

    def __init__(self, cfg: dict | None = None, sink: AudioSink | None = None):
        super().__init__(cfg, sink)
        t = self.cfg.get("voice", {}).get("tts", {})
        from kokoro_onnx import Kokoro
        from core.config import resolve
        d = Path(resolve(t.get("kokoro_dir", "models/kokoro")))
        self.model = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
        self.voice_name = t.get("kokoro_voice", "af_heart")

    def _synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        samples, sr = self.model.create(text, voice=self.voice_name, speed=self.speed, lang="en-us")
        yield (np.clip(samples, -1, 1) * 32767).astype(np.int16), sr


def make_tts(cfg: dict, sink: AudioSink | None = None):
    engine = cfg.get("voice", {}).get("tts", {}).get("engine", "piper")
    return KokoroTTS(cfg, sink) if engine == "kokoro" else PiperTTS(cfg, sink)
