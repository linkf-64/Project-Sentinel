"""Sandboxed file tools with realpath containment."""
from __future__ import annotations

import os
from pathlib import Path

from core.config import resolve
from core.interfaces import ToolResult

from .base import BaseTool, Plan, ToolError, schema


def _contained(path: Path, roots: list[Path]) -> bool:
    rp = Path(os.path.realpath(path))
    for r in roots:
        rr = Path(os.path.realpath(r))
        if rp == rr or rr in rp.parents:
            return True
    return False


class _FileTool(BaseTool):
    def _roots(self, key: str) -> list[Path]:
        return [resolve(d) for d in self.cfg["tools"]["files"].get(key, [])]

    def _path(self, kw, roots_keys) -> Path:
        raw = str(kw.get("path", "")).strip()
        if not raw or "\x00" in raw:
            raise ToolError("missing or invalid path")
        p = resolve(raw)
        roots = [r for k in roots_keys for r in self._roots(k)]
        if not _contained(p, roots):
            raise ToolError(f"path '{raw}' is outside the allowed directories")
        return p

    def plan(self, kw):
        return Plan(command=f"{self.name} {kw.get('path', '')}")


class ReadFile(_FileTool):
    name, risk = "read_file", "read"
    schema = schema("read_file", "Read a text file from the allowed data/log/report directories.",
                    {"path": {"type": "string"}}, ["path"])

    def execute(self, kw, plan):
        p = self._path(kw, ["read_dirs"])
        cap = int(self.cfg["tools"]["files"].get("max_read_bytes", 100_000))
        if not p.is_file():
            raise ToolError("file not found")
        with p.open("rb") as f:
            raw = f.read(cap + 1)
        trunc = len(raw) > cap
        text = raw[:cap].decode("utf-8", "replace")
        return ToolResult(True, text, f"Read {p.name}" + (", truncated." if trunc else "."),
                          {"path": str(p), "truncated": trunc})


class WriteFile(_FileTool):
    name, risk = "write_file", "write"
    schema = schema("write_file", "Write a text file into the allowed notes/reports directories.",
                    {"path": {"type": "string"}, "content": {"type": "string"},
                     "append": {"type": "boolean"}}, ["path", "content"])

    def execute(self, kw, plan):
        p = self._path(kw, ["write_dirs"])
        content = str(kw.get("content", ""))
        if p.is_dir():
            raise ToolError("path is a directory")
        p.parent.mkdir(parents=True, exist_ok=True)
        if not _contained(p, self._roots("write_dirs")):  # re-check after mkdir
            raise ToolError("path is outside the allowed directories")
        with p.open("a" if kw.get("append") else "w", encoding="utf-8") as f:
            f.write(content)
        return ToolResult(True, f"wrote {len(content)} chars to {p}", f"Wrote {p.name}.", {"path": str(p)})


class ListDir(_FileTool):
    name, risk = "list_dir", "read"
    schema = schema("list_dir", "List files in an allowed directory.", {"path": {"type": "string"}}, ["path"])

    def execute(self, kw, plan):
        p = self._path(kw, ["read_dirs", "write_dirs"])
        if not p.is_dir():
            raise ToolError("not a directory")
        names = sorted(c.name + ("/" if c.is_dir() else "") for c in p.iterdir())
        return ToolResult(True, "\n".join(names), f"{len(names)} entries in {p.name}.", {"entries": names})
