"""Latency check against the real models (Ollama must run). Not part of the normal test run.

    uv run pytest -m latency -s            # all models in llm.choices that are installed
    SENTINEL_LATENCY_MODELS=sentinel-ft uv run pytest -m latency -s

It warms each model the way the app does (load + prompt prefill), then asks short questions in
Regular mode at Medium effort. Each result goes to logs/latency_history.csv, so a slower build
shows up. Limits (seconds, model warm, first message of a chat): first word and full reply.
"""
from __future__ import annotations

import csv
import os
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.latency

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ["hello", "what port does smb use", "what is a reverse shell"]
FIRST_WORD_MAX_S = 3.0
REPLY_MAX_S = 8.0


def _ollama_up() -> bool:
    import httpx
    try:
        return httpx.get("http://127.0.0.1:11434/api/tags", timeout=3).status_code == 200
    except Exception:  # noqa: BLE001
        return False


def _models() -> list[str]:
    from core.config import load_config
    want = os.environ.get("SENTINEL_LATENCY_MODELS")
    if want:
        return [m.strip() for m in want.split(",") if m.strip()]
    return [c["name"] for c in load_config()["llm"].get("choices") or []]


def _app_open() -> bool:
    """A running Sentinel app keeps its own model warm and can push out the model under test."""
    try:
        return subprocess.run(["pgrep", "-f", "[g]ui\\.app"], capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _git_rev() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


@pytest.mark.skipif(not _ollama_up(), reason="Ollama is not running")
@pytest.mark.parametrize("model", _models())
def test_reply_latency(model):
    from core.config import load_config
    from gui.engine import Engine
    from memory.history import History
    cfg = load_config()
    cfg["llm"]["model"] = model
    cfg["agent"]["mode"] = "regular"
    if _app_open():
        print("\nWARNING: a Sentinel app window is open; its warm-up can load another model and skew these times.")
    e = Engine(cfg, history=History(":memory:"))
    t = time.monotonic()
    e.warm_llm(wait=True)
    warm_s = time.monotonic() - t
    rows, fails = [], []
    for q in QUESTIONS:
        e.session.agent.messages = []   # each question: first message of a new chat
        first: list[float] = []
        t = time.monotonic()
        out = e.session.agent.run(q, lambda c, first=first, t=t: first or first.append(time.monotonic() - t))
        total = time.monotonic() - t
        fw = first[0] if first else total
        rows.append([time.strftime("%Y-%m-%d %H:%M:%S"), _git_rev(), model, e.effort, q,
                     f"{warm_s:.1f}", f"{fw:.2f}", f"{total:.2f}", len(out.split())])
        print(f"{model:22} {q:26} first word {fw:5.2f}s  reply {total:5.2f}s  ({len(out.split())} words)")
        if fw > FIRST_WORD_MAX_S or total > REPLY_MAX_S:
            fails.append(f"{q!r}: first word {fw:.2f}s, reply {total:.2f}s")
    log = ROOT / "logs" / "latency_history.csv"
    log.parent.mkdir(exist_ok=True)
    new = not log.exists()
    with log.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "commit", "model", "effort", "question", "warm_s", "first_word_s", "reply_s", "words"])
        w.writerows(rows)
    assert not fails, f"{model} too slow (limits {FIRST_WORD_MAX_S}s / {REPLY_MAX_S}s): " + "; ".join(fails)
