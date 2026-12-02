"""Sandboxed file tools with realpath containment."""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path

from core.config import ROOT, resolve
from core.interfaces import ToolResult

from .base import BaseTool, BlockedError, Plan, ToolError, schema


def _fold(p: Path) -> tuple[str, ...]:
    return tuple(x.lower() for x in p.parts)


def _contained(path: Path, roots: list[Path], fold: bool = False) -> bool:
    rp = Path(os.path.realpath(path))
    for r in roots:
        rr = Path(os.path.realpath(r))
        if fold:   # deny lists: also match on a case-insensitive file system
            a, b = _fold(rp), _fold(rr)
            if a[:len(b)] == b:
                return True
        elif rp == rr or rr in rp.parents:
            return True
    return False


PREVIEW_LINES = 12


def _denied(path: Path, deny: list[Path]) -> bool:
    rp = Path(os.path.realpath(path))
    if any(part.lower() == ".git" or part.lower().startswith(".env") for part in rp.parts):
        return True
    return _contained(rp, deny, fold=True)


def _preview(text: str, n: int = PREVIEW_LINES) -> str:
    lines = text.splitlines()
    more = f"\n  ... ({len(lines) - n} more lines)" if len(lines) > n else ""
    return "\n".join("  | " + ln[:160] for ln in lines[:n]) + more


def _roots(cfg: dict, key: str) -> list[Path]:
    return [resolve(d) for d in cfg["tools"]["files"].get(key, [])]


def check_path(cfg: dict, raw: str, roots_keys: list[str]) -> Path:
    """The read/write rules in one place (also used by host_shell): deny list, then containment."""
    raw = str(raw).strip()
    if not raw or "\x00" in raw:
        raise ToolError("missing or invalid path")
    p = resolve(raw)
    if _denied(p, _roots(cfg, "deny")):
        raise ToolError(f"path '{raw}' is protected (git data, virtual env, secrets, VM or model files)")
    roots = [r for k in roots_keys for r in _roots(cfg, k)]
    if not _contained(p, roots):
        raise ToolError(f"path '{raw}' is outside the allowed directories")
    return p


# The safety layer and its config: Sentinel may read these but never write them (not even with confirm).
WRITE_DENY_DEFAULT = ["scope.yaml", "config.yaml", "pyproject.toml", "uv.lock", "main.py", "core", "tools", "agent",
                      "llm", "gui", "voice", "memory", "logs", "scripts", "docker", "plugins/*.py"]
# Always denied, whatever tools.files.write_deny says: every file load_config()/load_scope() can read.
# (config.local.yaml is merged OVER config.yaml, so it could switch every other rule off.)
WRITE_DENY_ALWAYS = ["config*.yaml", "config*.yml", "scope*.yaml", "scope*.yml"]


def _norm_rel(rel: str) -> str:
    parts = [x for x in rel.replace("\\", "/").split("/") if x not in ("", ".")]
    return "/".join(parts).lower()


def write_denied(cfg: dict, p: Path) -> bool:
    files = cfg["tools"]["files"]
    patterns = list(files.get("write_deny", WRITE_DENY_DEFAULT)) + WRITE_DENY_ALWAYS
    if cfg["tools"].get("scope_file"):
        patterns.append(str(cfg["tools"]["scope_file"]))
    try:
        rel = _norm_rel(Path(os.path.realpath(p)).relative_to(os.path.realpath(ROOT)).as_posix())
    except ValueError:
        return False  # outside the project: the allowed-directories rule handles it
    for pat in patterns:
        pat = _norm_rel(str(pat))
        if not pat:
            continue
        if fnmatch.fnmatchcase(rel, pat) or rel == pat or rel.startswith(pat + "/"):
            return True
    return False


class _FileTool(BaseTool):
    def _roots(self, key: str) -> list[Path]:
        return _roots(self.cfg, key)

    def _path(self, kw, roots_keys) -> Path:
        return check_path(self.cfg, kw.get("path", ""), roots_keys)

    def _plugin_note(self, p: Path) -> str:
        """Extra text for the confirm dialog when the file is a plugin (a new tool for Sentinel)."""
        d = Path(str(((self.cfg["tools"].get("plugins") or {}).get("dir")) or "plugins")).expanduser()
        d = d if d.is_absolute() else resolve(str(d))
        if not _contained(p, [d]) or p.suffix not in (".py", ".yaml", ".yml"):
            return ""
        if p.suffix == ".py":
            return ("\n  WARNING: this is a Python plugin. After reload_tools its code runs on your laptop with "
                    "your full user rights, outside the Kali sandbox. Read all of it.")
        return "\n  This is a YAML plugin (one fixed command, no shell). It becomes a new tool after reload_tools."

    def _write_path(self, kw) -> tuple[Path, bool]:
        """(path, needs_confirmation). Free in write_dirs; confirm in confirm_write_dirs; else refused."""
        p = self._path(kw, ["write_dirs", "confirm_write_dirs"])
        if write_denied(self.cfg, p):
            raise BlockedError(f"'{kw.get('path')}' is part of Sentinel's safety layer or config; "
                               "Sentinel cannot write it (tools.files.write_deny)")
        return p, not _contained(p, self._roots("write_dirs"))

    def plan(self, kw):
        return Plan(command=f"{self.name} {kw.get('path', '')}")


class ReadFile(_FileTool):
    name, risk = "read_file", "read"
    schema = schema("read_file", "Read a text file in the Sentinel project folder (code, config, notes, logs).",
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
    schema = schema("write_file", "Create or overwrite a text file in the Sentinel project folder. Missing parent "
                    "folders are created automatically, so write to the exact path you need. Files outside "
                    "data/notes and reports need the user to confirm.",
                    {"path": {"type": "string"}, "content": {"type": "string"},
                     "append": {"type": "boolean"}}, ["path", "content"])

    def plan(self, kw):
        p, ask = self._write_path(kw)
        content = str(kw.get("content", ""))
        how = "append to" if kw.get("append") else ("overwrite" if p.exists() else "create")
        cmd = f"write_file {p}"
        note = self._plugin_note(p)
        lines = 400 if note else PREVIEW_LINES  # a new tool: show all of its code
        confirm = (f"Sentinel wants to {how} a file:\n  {p}\n  {len(content)} characters:{note}\n"
                   f"{_preview(content, lines)}" if ask else "")
        return Plan(command=cmd, confirm=confirm)

    def execute(self, kw, plan):
        p, _ = self._write_path(kw)
        content = str(kw.get("content", ""))
        if p.is_dir():
            raise ToolError("path is a directory")
        p.parent.mkdir(parents=True, exist_ok=True)
        self._write_path(kw)  # re-check after mkdir (symlinks)
        with p.open("a" if kw.get("append") else "w", encoding="utf-8") as f:
            f.write(content)
        return ToolResult(True, f"wrote {len(content)} chars to {p}", f"Wrote {p.name}.", {"path": str(p)})


class EditFile(_FileTool):
    name, risk = "edit_file", "write"
    schema = schema("edit_file", "Change part of a text file in the Sentinel project folder: replace old_text "
                    "(must match exactly once) with new_text. Files outside data/notes and reports need the user "
                    "to confirm.",
                    {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
                    ["path", "old_text", "new_text"])

    def _load(self, kw) -> tuple[Path, bool, str, str, str]:
        p, ask = self._write_path(kw)
        if not p.is_file():
            raise ToolError("file not found; use write_file to create it")
        old, new = str(kw.get("old_text", "")), str(kw.get("new_text", ""))
        if not old:
            raise ToolError("old_text is empty")
        text = p.read_text(encoding="utf-8")
        n = text.count(old)
        if n != 1:
            raise ToolError(f"old_text matches {n} times; it must match exactly once")
        return p, ask, text, old, new

    def plan(self, kw):
        p, ask, _, old, new = self._load(kw)
        note = self._plugin_note(p)
        n = 400 if note else 8
        confirm = (f"Sentinel wants to edit:\n  {p}{note}\n  Replace:\n{_preview(old, n)}\n  With:\n{_preview(new, n)}"
                   if ask else "")
        return Plan(command=f"edit_file {p}", confirm=confirm)

    def execute(self, kw, plan):
        p, _, text, old, new = self._load(kw)
        p.write_text(text.replace(old, new, 1), encoding="utf-8")
        return ToolResult(True, f"edited {p} ({len(old)} -> {len(new)} chars)", f"Edited {p.name}.", {"path": str(p)})


class ListDir(_FileTool):
    name, risk = "list_dir", "read"
    schema = schema("list_dir", "List files in a folder of the Sentinel project.", {"path": {"type": "string"}},
                    ["path"])

    def execute(self, kw, plan):
        p = self._path(kw, ["read_dirs", "write_dirs"])
        if not p.exists():
            raise ToolError("folder does not exist; write_file creates missing folders when it writes a file there")
        if not p.is_dir():
            raise ToolError("not a directory")
        names = sorted(c.name + ("/" if c.is_dir() else "") for c in p.iterdir())
        return ToolResult(True, "\n".join(names), f"{len(names)} entries in {p.name}.", {"entries": names})
