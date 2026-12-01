"""kali_shell (in the Kali container) and host_shell (allowlisted binaries only)."""
from __future__ import annotations

import re
import shlex

from core.interfaces import ToolResult

from .base import BaseTool, Plan, ToolError, cap, extract_targets, is_destructive, is_exploit, kali_argv, schema

_CMD_SCHEMA = {"command": {"type": "string", "description": "The shell command to run."}}


class KaliShell(BaseTool):
    name = "kali_shell"
    risk = "network_active"
    schema = schema("kali_shell", "Run a shell command inside the Kali Linux lab container. Targets are scope-checked.",
                    _CMD_SCHEMA, ["command"])

    def plan(self, kw):
        cmd = str(kw.get("command", "")).strip()
        if not cmd:
            raise ToolError("empty command")
        return Plan(targets=extract_targets(cmd), destructive=is_destructive(cmd), exploit=is_exploit(cmd),
                    command=cmd, argv=kali_argv(self.cfg, cmd), timeout=self.timeout)

    def execute(self, kw, plan):
        p = self.run_proc(plan)
        out = (p.stdout or p.stderr).strip()
        first = out.splitlines()[0][:150] if out else "no output"
        from .digest import with_digest
        d, text = with_digest(str(kw.get("command", "")), p.stdout)
        r = self.finish(p, d or f"Done. {first}", output=text)
        if p.returncode and not p.timed_out and not p.aborted:
            r.summary = f"Command exited {p.returncode}. {first}"
            r.output = cap(p.stdout + p.stderr)  # a failing shell command's output is still informative
        return r

    def run_proc(self, plan):
        from .base import run_process
        return run_process(plan.argv, plan.timeout)


_META = re.compile(r"[|&;<>`\n\r]|\$\(|\$\{|\\\n")


class HostShell(BaseTool):
    name = "host_shell"
    risk = "write"  # runs arbitrary allowlisted binaries on the host
    schema = schema("host_shell", "Run an allowlisted read-only command on the host (no pipes/redirects).",
                    _CMD_SCHEMA, ["command"])

    hints: dict[str, str] = {}  # program -> "tool (action x)" for plugin tools that do it (set by the registry)

    def _hint(self, cmd: str) -> str:
        words = cmd.split()
        prog = words[1] if words[:1] == ["sudo"] and len(words) > 1 else (words[0] if words else "")
        h = self.hints.get(prog.rsplit("/", 1)[-1])
        return f" Use the {h} tool instead." if h else ""

    def plan(self, kw):
        try:
            return self._plan(kw)
        except ToolError as e:
            raise ToolError(str(e) + self._hint(str(kw.get("command", "")).strip())) from None

    def _plan(self, kw):
        cmd = str(kw.get("command", "")).strip()
        if not cmd:
            raise ToolError("empty command")
        if _META.search(cmd):
            raise ToolError("shell metacharacters (pipes, redirects, ;, &&, $(), backticks) are not allowed")
        try:
            argv = shlex.split(cmd)
        except ValueError as e:
            raise ToolError(f"cannot parse command: {e}")
        if not argv:
            raise ToolError("empty command")
        allow = self.cfg["tools"]["shell"].get("host_allowlist", [])
        if argv[0] not in allow:  # exact name, no paths
            raise ToolError(f"'{argv[0]}' is not in the host allowlist")
        return Plan(destructive=is_destructive(cmd), command=cmd, argv=argv, timeout=self.timeout)

    def execute(self, kw, plan):
        from .base import run_process
        p = run_process(plan.argv, plan.timeout)
        out = (p.stdout or p.stderr).strip()
        from .digest import with_digest
        d, text = with_digest(plan.command, p.stdout)
        r = self.finish(p, d or (out.splitlines()[0][:150] if out else "Done."), output=text)
        if p.returncode and not p.timed_out and not p.aborted:
            r.output = cap(p.stdout + p.stderr)
        return r
