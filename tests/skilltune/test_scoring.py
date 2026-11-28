import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skilltune"))

import pytest  # noqa: E402

from sentinel_env.judge import parse  # noqa: E402
from sentinel_env.scoring import score, speed  # noqa: E402
from prepare_splits import split  # noqa: E402

ITEM = {"id": "r01", "q": "q", "facts": ["a", "b"]}
TOOL_ITEM = {"id": "r02", "q": "q", "facts": ["a"], "tool": "host_shell"}


def test_speed_curve():
    assert speed(4, 5) == 1.0 and speed(10, 5) == 0.5 and speed(15, 5) == 0.0 and speed(99, 5) == 0.0


def test_correct_and_fast_is_full_score():
    s = score(ITEM, {"seconds": 3, "tools": []}, [True, True])
    assert s["hard"] == 1 and s["soft"] == 1.0 and s["reason"] == "ok"


def test_fast_wrong_never_beats_slow_right():
    fast_wrong = score(ITEM, {"seconds": 1, "tools": []}, [True, False])
    slow_right = score(ITEM, {"seconds": 14, "tools": []}, [True, True])
    assert slow_right["soft"] > fast_wrong["soft"] and fast_wrong["hard"] == 0
    assert "missing facts: b" in fast_wrong["reason"]


def test_missing_tool_and_error():
    s = score(TOOL_ITEM, {"seconds": 5, "tools": []}, [True])
    assert s["hard"] == 0 and s["soft"] == pytest.approx(0.6) and "host_shell did not run" in s["reason"]
    assert score(ITEM, {"seconds": 1, "tools": [], "error": "boom"}, [True, True])["soft"] == 0.0


def test_judge_parse_pads_and_repairs():
    items = [ITEM, TOOL_ITEM]
    assert parse('x {"r01": [true], "r02": [1]} y', items) == {"r01": [True, False], "r02": [True]}
    with pytest.raises(ValueError):
        parse("no json", items)


def test_split_is_stratified_and_deterministic():
    rows = [{"id": f"r{i}", "mode": "regular", "tool": "t" if i % 3 == 0 else None} for i in range(40)]
    a, b = split(rows), split(rows)
    assert a == b and {k: len(v) for k, v in a.items()} == {"train": 20, "val": 11, "test": 9}
    assert not set(r["id"] for r in a["train"]) & set(r["id"] for r in a["test"])
