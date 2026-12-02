"""Listener: yields utterances from the mic (push-to-talk or VAD always-on)."""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

from .audio_in import AudioSource, MicStream, RingBuffer
from .ptt import PTTServer
from .vad import Endpointer

log = logging.getLogger(__name__)
SR = 16000


def _norm(t: str) -> str:
    return re.sub(r"[^a-z ]", "", t.lower().replace("-", " ")).strip()


def is_stop_phrase(text: str, phrases: list[str]) -> bool:
    t = " ".join(_norm(text).split())
    if not t:
        return False
    t = f" {t} "
    for p in phrases:
        n = " ".join(_norm(str(p)).split())
        if n and f" {n} " in t:
            return True
    return False


class Listener:
    """
    activation: push_to_talk -> utterance = audio between PTT start/stop.
                anything else (wakeword/both/always) -> VAD endpointing, always on
                (stand-in until a wake word exists). In 'both', PTT also works.
    speech_started: Event set when the user begins speaking / presses PTT.
                    TTS code should check/clear it for barge-in.
    If `stt` is given, each utterance is transcribed (text in `last_text`) and
    stop phrases fire `on_kill` instead of being yielded.
    """

    def __init__(self, cfg: dict[str, Any], stt=None, source: AudioSource | None = None,
                 on_kill: Callable[[], None] | None = None,
                 on_speech_start: Callable[[], None] | None = None,
                 ptt: PTTServer | None = None, enable_ptt_socket: bool = True):
        self.cfg = cfg
        v = cfg["voice"]
        self.mode = v.get("activation", "push_to_talk")
        self.use_vad = self.mode != "push_to_talk"
        self.use_ptt = self.mode in ("push_to_talk", "both", "wakeword")
        self.stop_phrases = v.get("stop_phrases", [])
        self.max_s = float(v.get("vad", {}).get("max_utterance_s", 30))
        self.stt, self.on_kill, self.on_speech_start = stt, on_kill, on_speech_start
        self.source = source or MicStream(cfg)
        self.speech_started = threading.Event()
        self.last_text: str | None = None
        self._stop = threading.Event()
        self._ptt_start = threading.Event()
        self._ptt_stop = threading.Event()
        self.ptt = ptt
        if self.ptt is None and self.use_ptt and enable_ptt_socket:
            self.ptt = PTTServer(self.ptt_start, self.ptt_stop, self.kill, cfg=cfg)

    # controls ---------------------------------------------------------
    def ptt_start(self) -> None:
        self._ptt_stop.clear()
        self._ptt_start.set()

    def ptt_stop(self) -> None:
        self._ptt_stop.set()

    def kill(self) -> None:
        if self.on_kill:
            self.on_kill()

    def close(self) -> None:
        self._stop.set()

    def _speech_began(self) -> None:
        self.speech_started.set()
        if self.on_speech_start:
            self.on_speech_start()

    # main loop --------------------------------------------------------
    def utterances(self) -> Iterator[np.ndarray]:
        ep = Endpointer(self.cfg) if self.use_vad else None
        ring = RingBuffer(0.3)
        rec: list[np.ndarray] | None = None
        self.source.start()
        if self.ptt and self.ptt.path and not self.ptt._thread:
            self.ptt.start()
        try:
            while not self._stop.is_set():
                chunk = self.source.read(0.2)
                if self._ptt_start.is_set():
                    self._ptt_start.clear()
                    if rec is None:
                        rec = [ring.snapshot()]  # a stop already set (quick tap) is kept
                        self._speech_began()
                if chunk is not None:
                    if rec is not None:
                        rec.append(chunk)
                    else:
                        ring.push(chunk)
                        if ep:
                            for ev in ep.process(chunk):
                                if ev.kind == "start":
                                    self._speech_began()
                                elif ev.audio is not None:
                                    u = self._accept(ev.audio)
                                    if u is not None:
                                        yield u
                if rec is not None and (
                    self._ptt_stop.is_set() or sum(map(len, rec)) > self.max_s * SR
                ):
                    self._ptt_stop.clear()
                    if self.ptt:
                        self.ptt.active = False
                    audio = np.concatenate(rec)
                    rec = None
                    ring.clear()
                    if ep:
                        ep.reset()
                    u = self._accept(audio)
                    if u is not None:
                        yield u
        finally:
            self.source.stop()
            if self.ptt:
                self.ptt.close()

    def _accept(self, audio: np.ndarray) -> np.ndarray | None:
        self.last_text = None
        if self.stt is None:
            return audio
        try:
            text = self.stt.transcribe(audio, SR)
        except Exception:  # noqa: BLE001 - one bad utterance must not end the listener
            log.exception("speech-to-text failed for one utterance; skipped")
            return None
        self.last_text = text
        if is_stop_phrase(text, self.stop_phrases):
            log.warning("stop phrase heard: %r", text)
            self.kill()
            return None
        return audio
