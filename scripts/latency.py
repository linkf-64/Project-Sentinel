"""Measure voice-loop latency (milestone 2) without a microphone or speaker.

Path measured: end of user speech -> STT -> agent/LLM (real model, real tools) -> Piper -> first audio sample.
Audio goes to a FakeSink, so nothing plays. The turn is stopped as soon as the first audio arrives.

  uv run python scripts/latency.py                                  # default fixtures, 3 runs each
  uv run python scripts/latency.py --runs 5 tests/fixtures/kerberoast.wav

Reported:
  stt      transcription time
  llm_1st  turn start -> first text token from the agent
  audio    turn start -> first audio sample (includes llm_1st + first sentence + Piper synthesis)
  total    stt + audio  (push-to-talk: time from releasing the key to hearing the reply)
  +vad     total + voice.vad.end_silence_ms (hands-free VAD mode waits this long before STT)
"""
from __future__ import annotations

import argparse
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import soundfile as sf  # noqa: E402

import main  # noqa: E402
from core.config import load_config  # noqa: E402
from memory.history import History  # noqa: E402
from voice.audio_out import FakeSink  # noqa: E402
from voice.stt import WhisperSTT  # noqa: E402
from voice.tts import make_tts  # noqa: E402

DEFAULT = ["tests/fixtures/kerberoast.wav", "tests/fixtures/scan_lab.wav"]


class Decline:
    def confirm(self, prompt: str) -> bool:  # never approve anything during a benchmark
        return False


def one_turn(cfg, stt, tts, sink, audio, sr, history) -> dict:
    t0 = time.monotonic()
    text = stt.transcribe(audio, sr)
    t_stt = time.monotonic() - t0

    sess = main.Session(cfg, Decline(), history, None)
    put, close, chunks = main.text_bridge()
    first_text: list[float] = []

    def on_text(c: str) -> None:
        if not first_text and c.strip():
            first_text.append(time.monotonic())
        put(c)

    def worker() -> None:
        try:
            sess.turn(text, on_text)
        finally:
            close()

    sink.first_audio_at = None
    t1 = time.monotonic()
    th = threading.Thread(target=worker, daemon=True)
    th.start()
    speaker = threading.Thread(target=tts.speak_stream, args=(chunks,), daemon=True)
    speaker.start()
    deadline = t1 + float(cfg["llm"].get("timeout_s", 600))
    while sink.first_audio_at is None and th.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    t_audio = (sink.first_audio_at - t1) if sink.first_audio_at else None
    sess.stop()
    tts.stop()
    th.join(timeout=30)
    speaker.join(timeout=10)
    return {
        "text": text,
        "stt": t_stt,
        "llm_1st": (first_text[0] - t1) if first_text else None,
        "audio": t_audio,
        "total": (t_stt + t_audio) if t_audio is not None else None,
    }


def fmt(v: float | None) -> str:
    return f"{v:6.2f}" if isinstance(v, (int, float)) else "   n/a"


def main_cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wavs", nargs="*", default=DEFAULT)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--target", type=float, default=2.5, help="pass/fail threshold in seconds")
    a = ap.parse_args(argv)

    cfg = load_config()
    vad_s = cfg["voice"]["vad"]["end_silence_ms"] / 1000
    stt = WhisperSTT(cfg)
    sink = FakeSink(realtime=False)
    tts = make_tts(cfg, sink=sink)
    tts.warmup()
    history = History(db_path=":memory:")  # benchmark turns stay out of the real history

    print(f"model={cfg['llm']['model']}  stt={cfg['voice']['stt']['model']}  tts={cfg['voice']['tts']['engine']}")
    print("warm-up turn (not counted) ...", flush=True)
    audio, sr = sf.read(ROOT / a.wavs[0], dtype="float32")
    one_turn(cfg, stt, tts, sink, audio, sr, history)

    totals: list[float] = []
    print(f"\n{'clip':22} {'run':>3} {'stt':>6} {'llm_1st':>7} {'audio':>6} {'total':>6} {'+vad':>6}  transcript")
    for wav in a.wavs:
        audio, sr = sf.read(ROOT / wav, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        for i in range(1, a.runs + 1):
            r = one_turn(cfg, stt, tts, sink, audio, sr, history)
            if r["total"] is not None:
                totals.append(r["total"])
            vad = r["total"] + vad_s if r["total"] is not None else None
            print(f"{Path(wav).name:22} {i:>3} {fmt(r['stt'])} {fmt(r['llm_1st']):>7} {fmt(r['audio'])} "
                  f"{fmt(r['total'])} {fmt(vad)}  {r['text'][:50]!r}", flush=True)

    if not totals:
        print("\nno audio was produced")
        return 1
    med = statistics.median(totals)
    print(f"\nmedian total {med:.2f} s (push-to-talk), {med + vad_s:.2f} s with VAD end-of-speech wait; "
          f"target {a.target:.1f} s -> {'PASS' if med < a.target else 'FAIL'} (push-to-talk)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_cli())
