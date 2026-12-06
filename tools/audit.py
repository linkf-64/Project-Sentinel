"""Thread-safe JSONL audit log (AuditLog writes it) and helpers to read and filter it."""
from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from core.config import resolve

MAX_OUT = 65536  # full tool output for reports and finetune.convert_audit (4000 cut nmap -sV XML)
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _lock_for(path: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(path, threading.Lock())


class AuditLog:
    def __init__(self, path: str | Path):
        self.path = resolve(path)
        self._lock = _lock_for(str(self.path))

    def log(self, *, tool: str, args: dict, risk: str, scope: str, confirmed: bool | None,
            command: str | None, exit_code: int | None, duration_s: float, output: str = "") -> dict:
        output = output or ""
        rec = {
            "timestamp": datetime.now(UTC).isoformat(),
            "tool": tool,
            "args": args,
            "risk": risk,
            "scope_decision": scope,
            "confirmed": confirmed,
            "command": command,
            "exit_code": exit_code,
            "duration_s": round(duration_s, 3),
            "output": output[:MAX_OUT],
            "output_sha256": hashlib.sha256(output.encode("utf-8", "replace")).hexdigest(),
        }
        line = json.dumps(rec, default=str, ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        return rec


# ------------------------------------------------------------------ reading
def load_entries(path: Path) -> tuple[list[dict], int]:
    """Return (entries, number_of_bad_lines). Each entry gets a 1-based '_n'."""
    entries: list[dict] = []
    bad = 0
    if not path.exists():
        return entries, bad
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if not isinstance(e, dict):
                bad += 1
                continue
            e["_n"] = len(entries) + 1
            entries.append(e)
    return entries, bad


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def status(e: dict) -> str:
    decision = str(e.get("scope_decision") or "")
    if decision.startswith("blocked"):
        return "BLOCKED"
    if e.get("confirmed") is False:
        return "DECLINED"
    code = e.get("exit_code")
    if code is None:
        return "-"
    return "ok" if code == 0 else f"exit {code}"


def is_blocked(e: dict) -> bool:
    decision = str(e.get("scope_decision") or "")
    return decision.startswith("blocked") or "out_of_scope" in decision or e.get("confirmed") is False


def filter_entries(entries: Iterable[dict], tool: str | None = None, since: str | None = None,
                   until: str | None = None, blocked: bool = False, target: str | None = None,
                   risk: str | None = None) -> list[dict]:
    since_dt = parse_ts(since)
    until_dt = parse_ts(until)
    out = []
    for e in entries:
        if tool and e.get("tool") != tool:
            continue
        if risk and e.get("risk") != risk:
            continue
        if blocked and not is_blocked(e):
            continue
        ts = parse_ts(e.get("timestamp"))
        if since_dt and (ts is None or ts < since_dt):
            continue
        if until_dt and (ts is None or ts > until_dt):
            continue
        if target:
            hay = (json.dumps(e.get("args", {})) + " " + str(e.get("command") or "")).lower()
            if target.lower() not in hay:
                continue
        out.append(e)
    return out


def short_args(args: object, limit: int = 60) -> str:
    if isinstance(args, dict):
        text = ", ".join(f"{k}={v}" for k, v in args.items())
    else:
        text = str(args)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def local_time(value: str | None) -> str:
    ts = parse_ts(value)
    return ts.astimezone().strftime("%Y-%m-%d %H:%M:%S") if ts else str(value or "-")
