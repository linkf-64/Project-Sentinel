"""Speak a simulated streamed LLM answer. Usage:
  uv run python scripts/tts_demo.py [--stop-after SECONDS] [--wav out.wav]
"""
from __future__ import annotations

import argparse
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import load_config  # noqa: E402
from voice.audio_out import WavSink  # noqa: E402
from voice.tts import make_tts  # noqa: E402

ANSWER = """The nmap scan of **172.30.0.11** finished. I found three open ports.

- Port 22/tcp runs OpenSSH 8.9, which looks current.
- Port 80/tcp runs Apache 2.4.41, e.g. the default Ubuntu build, and it is worth a closer look.
- Port 3306/tcp runs MySQL 5.7.

Apache 2.4.41 is affected by CVE-2021-41773, a path traversal flaw. Here is a follow-up command:

```bash
nmap -sV --script vuln 172.30.0.0/24
```

Do you want me to run it against the whole lab network?"""


def fake_llm(delay: float = 0.03):
    for tok in re.findall(r"\s*\S+|\s+", ANSWER):
        time.sleep(delay)
        yield tok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stop-after", type=float, help="seconds, then barge-in")
    ap.add_argument("--wav", help="write to WAV instead of speakers")
    a = ap.parse_args()
    cfg = load_config()
    sink = WavSink(a.wav) if a.wav else None
    tts = make_tts(cfg, sink)
    tts.warmup()
    if a.stop_after is not None:
        def barge():
            time.sleep(a.stop_after)
            t = time.monotonic()
            tts.stop()
            print(f"[barge-in] stop() took {(time.monotonic() - t) * 1000:.1f} ms")
        threading.Thread(target=barge, daemon=True).start()
    t0 = time.monotonic()
    tts.speak_stream(fake_llm())
    print(f"done in {time.monotonic() - t0:.1f}s; timing={tts.last_timing}")
    if a.wav:
        tts.sink.close()
        print("wrote", a.wav)


if __name__ == "__main__":
    main()
