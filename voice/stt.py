"""faster-whisper speech-to-text implementing core.interfaces.STT."""
from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

TARGET_SR = 16000

DEFAULT_PROMPT = (
    "Sentinel commands: scan the lab web server, run nmap on 192.168.56.10, "
    "enumerate DVWA, ffuf, gobuster, nikto, sqlmap, hydra, Kerberoasting, "
    "SQL injection, Metasploit, enum4linux, port 443."
)


def resample(audio: np.ndarray, sr: int, target: int = TARGET_SR) -> np.ndarray:
    """Resample mono float32 audio (polyphase if scipy is present, else linear)."""
    if sr == target:
        return audio
    if len(audio) == 0:
        return np.zeros(0, np.float32)
    try:
        from math import gcd

        from scipy.signal import resample_poly

        g = gcd(sr, target)
        return resample_poly(audio, target // g, sr // g).astype(np.float32)
    except ImportError:
        if sr > target:  # anti-alias low-pass (windowed sinc) before decimating
            fc = 0.45 * target / sr
            k = np.arange(-32, 33)
            h = np.sinc(2 * fc * k) * np.hanning(65)
            audio = np.convolve(audio, h / h.sum(), mode="same")
        n = int(round(len(audio) * target / sr))
        x = np.linspace(0, len(audio) - 1, n)
        return np.interp(x, np.arange(len(audio)), audio).astype(np.float32)


def to_mono_float32(audio: np.ndarray) -> np.ndarray:
    a = np.asarray(audio)
    if a.ndim > 1:
        a = a.mean(axis=1 if a.shape[1] <= 8 else 0)
    if a.dtype == np.int16:
        a = a.astype(np.float32) / 32768.0
    elif a.dtype == np.int32:
        a = (a.astype(np.float64) / 2147483648.0).astype(np.float32)
    a = np.ascontiguousarray(a, dtype=np.float32)
    if not np.isfinite(a).all():
        a = np.nan_to_num(a, nan=0.0, posinf=0.0, neginf=0.0)
    return a


def resolve_device(device: str | None, compute_type: str | None) -> tuple[str, str]:
    if device in (None, "auto"):
        try:
            import ctranslate2

            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:  # noqa: BLE001 - no ctranslate2 or no CUDA driver: run on the CPU
            log.debug("CUDA probe failed; using the CPU", exc_info=True)
            device = "cpu"
    if compute_type in (None, "auto"):
        compute_type = "float16" if device == "cuda" else "int8"
    return device, compute_type


class WhisperSTT:
    def __init__(self, cfg: dict[str, Any], model: str | None = None):
        v = cfg["voice"]
        s = v.get("stt", {})
        self.model_name = model or s.get("model", "small.en")
        self.device, self.compute_type = resolve_device(
            s.get("device", "auto"), s.get("compute_type", "auto")
        )
        self.language = s.get("language") or None
        self.beam_size = int(s.get("beam_size", 1))
        self.initial_prompt = s.get("initial_prompt", DEFAULT_PROMPT)
        self.cpu_threads = int(s.get("cpu_threads", 8))
        self._model = None
        self._lock = threading.Lock()

    @property
    def model(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from faster_whisper import WhisperModel

                    log.info("loading whisper %s (%s/%s)", self.model_name,
                             self.device, self.compute_type)
                    self._model = WhisperModel(
                        self.model_name,
                        device=self.device,
                        compute_type=self.compute_type,
                        cpu_threads=self.cpu_threads if self.device == "cpu" else 0,
                    )
        return self._model

    def load(self) -> None:
        """Force model load now (call at startup to avoid first-utterance delay)."""
        _ = self.model

    def transcribe(self, audio: np.ndarray, sr: int = TARGET_SR) -> str:
        a = resample(to_mono_float32(audio), sr)
        if len(a) < TARGET_SR // 10:
            return ""
        segments, _info = self.model.transcribe(
            a,
            language=self.language,
            beam_size=self.beam_size,
            initial_prompt=self.initial_prompt or None,
            condition_on_previous_text=False,
            vad_filter=False,
            temperature=0.0,
            without_timestamps=True,
        )
        return " ".join(s.text.strip() for s in segments).strip()
