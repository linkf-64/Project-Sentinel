"""find_file: search Sentinel's own allowed folders for files by name.

Read-only, offline. Searches tools.files.read_dirs, write_dirs and confirm_write_dirs from
config.yaml (the same roots read_file/write_file/list_dir use), and skips the deny list (git
data, venv, secrets, VM and model files) exactly like tools/files.py does. Matches on the
filename only, case-insensitive; '*' and '?' wildcards work.
"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path

from core.config import resolve
from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, schema
from tools.files import _contained, _denied

MAX_RESULTS = 200
MAX_SCANNED = 50_000


class FindFile(BaseTool):
    name, risk = "find_file", "read"
    schema = schema("find_file", "Search Sentinel's own allowed folders for files by name (not full path). "
                    "'*' and '?' wildcards work, matching is case-insensitive, and a plain word also matches "
                    "as a substring. Does not touch the network or any target.",
                    {"name": {"type": "string", "description": "Filename or pattern, e.g. '*.pem' or 'id_rsa'."},
                     "max_results": {"type": "integer", "description": "1-200 (default 50)."}}, ["name"])

    def _roots(self) -> list[Path]:
        files_cfg = self.cfg["tools"]["files"]
        seen, roots = set(), []
        for key in ("read_dirs", "write_dirs", "confirm_write_dirs"):
            for d in files_cfg.get(key, []) or []:
                p = resolve(d)
                rp = os.path.realpath(p)
                if rp not in seen and p.is_dir():
                    seen.add(rp)
                    roots.append(p)
        return roots

    def _deny(self) -> list[Path]:
        return [resolve(d) for d in self.cfg["tools"]["files"].get("deny", []) or []]

    def plan(self, kw):
        pat = str(kw.get("name", "")).strip()
        if not pat or "/" in pat or "\\" in pat or "\x00" in pat:
            raise ToolError("name must be a bare filename or pattern, no path separators (use list_dir for folders)")
        return Plan(command=f"find_file {pat}")

    def execute(self, kw, plan):
        pat = str(kw["name"]).strip()
        n = max(1, min(MAX_RESULTS, int(kw.get("max_results") or 50)))
        roots = self._roots()
        deny = self._deny()
        pat_l = pat.lower()
        matches: list[str] = []
        scanned = 0
        stopped_early = False
        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dp = Path(dirpath)
                if _denied(dp, deny):
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in sorted(dirnames) if not _denied(dp / d, deny)]
                for fname in sorted(filenames):
                    scanned += 1
                    if scanned > MAX_SCANNED:
                        stopped_early = True
                        break
                    low = fname.lower()
                    if fnmatch.fnmatch(low, pat_l) or pat_l in low:
                        p = dp / fname
                        if _contained(p, roots) and not _denied(p, deny):
                            matches.append(str(p))
                            if len(matches) >= n:
                                break
                if len(matches) >= n or stopped_early:
                    break
            if len(matches) >= n or stopped_early:
                break
        if not matches:
            return ToolResult(True, f"No files matching '{pat}' found in the allowed folders.",
                              "No files found.", {"exit_code": 0, "results": []})
        text = "\n".join(matches)
        note = ""
        if len(matches) >= n:
            note = f" (stopped at {n} results; there may be more)"
        elif stopped_early:
            note = " (stopped early after scanning many files; there may be more)"
        return ToolResult(True, text, f"Found {len(matches)} file(s) matching '{pat}'{note}.",
                          {"exit_code": 0, "results": matches})
