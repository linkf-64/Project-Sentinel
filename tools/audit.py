"""Thread-safe JSONL audit log."""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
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
            "timestamp": datetime.now(timezone.utc).isoformat(),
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
