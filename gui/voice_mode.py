"""Hands-free voice mode and spoken replies for the GUI Engine (Qt-free).

VoiceMixin is part of gui.engine.Engine: it uses the Engine's session, state callbacks and busy/idle events.
"""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable


class VoiceMixin:
    """Methods of Engine. Engine.__init__ sets the state they use (_tts, _stt, _listener, _voice_on, _voice_q,
    _confirming, _ack_next) and provides session, stop(), _stop_tts(), _set_state(), _busy and _idle."""

    # ---- voice (optional, lazy)
    def set_speak(self, on: bool) -> None:
        """Enable spoken replies. Loads Piper/Kokoro lazily; raises if TTS cannot start."""
        if on and self._tts is None:
            from voice.tts import make_tts
            tts = make_tts(self.cfg)
            tts.warmup()
            self._tts = tts
        self.speak_replies = bool(on)

    def ptt_supported(self) -> bool:
        return self.cfg["voice"].get("activation", "push_to_talk") in ("push_to_talk", "both", "wakeword")

    @property
    def voice_active(self) -> bool:
        return self._voice_on

    @property
    def voice_ready(self) -> bool:
        """True when the mic listener runs (speech models loaded)."""
        return self._voice_on and self._listener is not None

    def start_voice(self, on_user_text: Callable[[str], None], on_error: Callable[[str], None] | None = None) -> None:
        """Start hands-free voice mode in background threads.

        on_user_text(text) is called (from a worker thread) when an utterance was transcribed
        and the engine is idle. The UI should display it and call send().
        """
        if self._voice_on:
            return
        self._voice_on = True
        q: queue.Queue[str | None] = queue.Queue()
        self._voice_q = q  # each start gets its own queue, so an old thread cannot end a new one
        threading.Thread(target=self._voice_main, args=(on_error, q), daemon=True, name="sentinel-voice").start()
        threading.Thread(target=self._voice_dispatch, args=(on_user_text, q), daemon=True,
                         name="sentinel-voice-dispatch").start()

    def _voice_main(self, on_error, q: queue.Queue) -> None:
        listener_ref: list = [None]
        try:
            self._set_state("loading")
            from voice.listener import Listener
            from voice.stt import WhisperSTT
            if self._stt is None:
                self._stt = WhisperSTT(self.cfg)
                self._stt.load()
            self.set_speak(True)
            from voice.turns import make_barge_in

            def on_kill() -> None:
                self.stop()

            def cancel_reply() -> None:
                if self.session is not None:
                    self.session.cancel.set()

            on_speech_start = make_barge_in(self.cfg, lambda: self._tts, lambda: self._confirming, cancel_reply)

            if q is not self._voice_q or not self._voice_on:  # switched off while models loaded
                return
            listener = Listener(self.cfg, stt=self._stt, on_kill=on_kill, on_speech_start=on_speech_start,
                                enable_ptt_socket=False)
            listener_ref[0] = listener
            self._listener = listener
            self._set_state("listening")
            for _ in listener.utterances():
                txt = (listener.last_text or "").strip()
                if txt and not self._confirming:
                    q.put(txt)
        except Exception as e:  # noqa: BLE001
            self._voice_on = False
            self._set_state("idle")
            if on_error:
                on_error(f"Voice mode failed: {type(e).__name__}: {e}")
        finally:
            if self._listener is listener_ref[0]:
                self._listener = None
            q.put(None)

    def _voice_dispatch(self, on_user_text, q: queue.Queue) -> None:
        while True:
            txt = q.get()
            if txt is None:
                return
            if not self._idle.wait(30):
                continue
            if self._voice_on and q is self._voice_q:
                self._ack_next = True   # the next spoken reply starts with a short pre-made phrase
                on_user_text(txt)

    def stop_voice(self) -> None:
        self._voice_on = False
        lst = self._listener
        if lst is not None:
            lst.close()
        self._voice_q.put(None)
        self._stop_tts()
        if not self._busy.is_set():
            self._set_state("idle")

    def set_confirming(self, on: bool) -> None:
        """UI tells the engine that a confirmation dialog is open (voice input is ignored meanwhile)."""
        self._confirming = on

    def ptt_press(self) -> bool:
        lst = self._listener
        if lst is None or not lst.use_ptt:
            return False
        lst.ptt_start()
        return True

    def ptt_release(self) -> None:
        lst = self._listener
        if lst is not None and lst.use_ptt:
            lst.ptt_stop()
