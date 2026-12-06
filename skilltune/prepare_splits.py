"""Make train/val/test splits of data/skillopt/questions.jsonl for each model (deterministic, 2:1:1).

Heretic gets regular + kali questions; the other models get regular questions only (they are
not allowed in Kali mode). Splits are stratified by mode and by tool / no tool.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "data/skillopt/questions.jsonl"
MODELS = {"sentinel-ft-heretic": ("regular", "kali"), "sentinel-ft": ("regular",), "qwen3.5-9b": ("regular",)}


def load() -> list[dict]:
    rows = [json.loads(ln) for ln in QUESTIONS.read_text().splitlines() if ln.strip()]
    n = {"regular": 0, "kali": 0}
    for r in rows:
        n[r["mode"]] += 1
        r["id"] = f"{r['mode'][0]}{n[r['mode']]:02d}"
    return rows


def split(rows: list[dict], seed: int = 42) -> dict[str, list[dict]]:
    out = {"train": [], "val": [], "test": []}
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["mode"], bool(r.get("tool"))), []).append(r)
    for key in sorted(groups):
        g = groups[key][:]
        random.Random(f"{seed}-{key}").shuffle(g)
        for i, r in enumerate(g):
            out[("train", "val", "train", "test")[i % 4]].append(r)
    return out


def main() -> None:
    rows = load()
    for model, modes in MODELS.items():
        parts = split([r for r in rows if r["mode"] in modes])
        for name, items in parts.items():
            d = Path(__file__).parent / "splits" / model / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items))
        print(model, {k: len(v) for k, v in parts.items()})


if __name__ == "__main__":
    main()
