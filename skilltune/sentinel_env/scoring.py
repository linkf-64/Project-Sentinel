"""Score one Sentinel answer: correctness (facts), right tool, and speed. Pure functions, no I/O."""
from __future__ import annotations

TARGET_S = 5.0        # answer target without tools (CLAUDE.md milestone 2: answer < 5 s)
TARGET_TOOL_S = 20.0  # answer target when a tool must run (measured tool turns: 15-24 s)


def time_target(item: dict) -> float:
    return TARGET_TOOL_S if item.get("tool") else TARGET_S


def speed(seconds: float, target: float) -> float:
    """1.0 at or under the target, falling linearly to 0.0 at three times the target."""
    if seconds <= target:
        return 1.0
    return max(0.0, 1.0 - (seconds - target) / (2 * target))


def score(item: dict, res: dict, facts_ok: list[bool]) -> dict:
    """Return hard (0/1), soft (0-1) and a plain-text reason for the optimizer.

    Correctness counts most: a fast wrong answer can never beat a slow right one.
    soft = facts * (0.75 + 0.25 * speed) * (0.6 if the expected tool did not run).
    """
    n = len(item.get("facts") or [])
    c = (sum(bool(x) for x in facts_ok[:n]) / n) if n else 0.0
    want = item.get("tool")
    used = res.get("tools") or []
    tool_ok = (not want) or (want in used)
    t = float(res.get("seconds") or 0.0)
    target = time_target(item)
    s = speed(t, target)
    soft = c * (0.75 + 0.25 * s) * (1.0 if tool_ok else 0.6)
    if res.get("error"):
        soft = 0.0
    hard = int(c >= 0.999 and tool_ok and t <= 2 * target and not res.get("error"))
    missing = [f for f, ok in zip(item.get("facts") or [], facts_ok) if not ok]
    parts = []
    if res.get("error"):
        parts.append(f"error: {res['error']}")
    if missing:
        parts.append("missing facts: " + "; ".join(missing))
    if not tool_ok:
        parts.append(f"expected tool {want} did not run (ran: {', '.join(used) or 'none'})")
    if t > target:
        parts.append(f"slow: {t:.1f}s (target {target:.0f}s)")
    if want is None and used:
        parts.append(f"called tools without need: {', '.join(used)}")
    return {"hard": hard, "soft": round(soft, 4), "facts_frac": round(c, 3), "tool_ok": tool_ok,
            "speed": round(s, 3), "reason": "; ".join(parts) or "ok"}
