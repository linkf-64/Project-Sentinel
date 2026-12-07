"""Shared tool machinery: process runner with kill switch, Plan, BaseTool (the gate is in gate.py)."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from core.interfaces import Confirmer, ToolResult

from . import gate
from .audit import AuditLog
from .cmdrisk import MAX_ANALYSE, is_destructive, is_exploit  # noqa: F401  (re-exported for callers and tests)
from .cmdscan import extract_targets, scan_command  # noqa: F401  (re-exported for callers and tests)
from .scope import Scope

# ---------------------------------------------------------------- process runner
_active: set[subprocess.Popen] = set()
_jobs: dict[int, RemoteArgv] = {}   # pid of the local client -> its remote process tree
_aborted: set[int] = set()
_plock = threading.Lock()


@dataclass
class ProcResult:
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    aborted: bool = False

    @property
    def failed(self) -> bool:
        return self.returncode != 0 or self.aborted or self.timed_out


class RemoteArgv(list):
    """argv of a local client (docker exec, ssh) whose real process tree runs elsewhere, where killing the
    client does not reach it. run_process() calls kill() on timeout and abort(). See kali_box.KaliArgv."""

    def kill(self) -> None:
        raise NotImplementedError


def _killpg(p: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            p.kill()
        except OSError:
            pass


def run_process(argv: list[str], timeout: float = 300, cwd: str | None = None) -> ProcResult:
    """Run argv (no shell) in its own process group so abort() can kill the tree."""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             errors="replace", start_new_session=True, cwd=cwd)
    except FileNotFoundError as e:
        return ProcResult(127, "", str(e))
    remote = argv if isinstance(argv, RemoteArgv) else None
    with _plock:
        _active.add(p)
        if remote:
            _jobs[p.pid] = remote
    timed_out = False
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if remote:
            remote.kill()
        _killpg(p)
        out, err = p.communicate()
    finally:
        with _plock:
            _active.discard(p)
            _jobs.pop(p.pid, None)
            aborted = p.pid in _aborted
            _aborted.discard(p.pid)
    return ProcResult(p.returncode, out or "", err or "", timed_out, aborted)


def abort() -> int:
    """Kill switch: kill every running tool subprocess. Returns how many were killed."""
    with _plock:
        procs = list(_active)
        jobs = [_jobs[p.pid] for p in procs if p.pid in _jobs]
        for p in procs:
            _aborted.add(p.pid)
    threads = [threading.Thread(target=j.kill) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(12)
    for p in procs:
        _killpg(p)
    return len(procs)


# ---------------------------------------------------------------- BaseTool
def cap(text: str, n: int = 3000) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n] + f"\n... [{len(text) - n} more chars truncated]"


class ToolError(Exception):
    """Invalid arguments etc. Becomes ToolResult(ok=False)."""
    blocked = False   # True: a safety rule refused it (ToolResult.blocked)


class BlockedError(ToolError):
    blocked = True


@dataclass
class Plan:
    targets: list[str] = field(default_factory=list)
    destructive: bool = False
    exploit: bool = False
    command: str = ""          # human/audit string
    argv: list[str] = field(default_factory=list)
    timeout: float = 300
    excluded_ok: dict = field(default_factory=dict)  # target -> excluded addrs that will be skipped (nmap only)
    confirm: str = ""          # non-empty: ask the user this (type 'confirm') before running


class BaseTool:
    name = ""
    schema: dict = {}
    risk = "read"

    def __init__(self, cfg: dict, confirmer: Confirmer | None, scope: Scope, audit: AuditLog):
        self.cfg, self.confirmer, self.scope, self.audit = cfg, confirmer, scope, audit
        self.timeout = float(cfg.get("tools", {}).get("shell", {}).get("timeout_s", 300))

    # subclasses implement
    def plan(self, kw: dict) -> Plan:
        raise NotImplementedError

    def execute(self, kw: dict, plan: Plan) -> ToolResult:
        p = run_process(plan.argv, plan.timeout)
        return self.finish(p)

    def finish(
        self, p: ProcResult, summary: str = "", data: dict | None = None, output: str | None = None
    ) -> ToolResult:
        """Build a ToolResult. Non-zero exit / timeout / abort => ok=False with the stderr tail.
        `output` is the compact model-facing text; the full raw stdout goes to data["raw"] (and the audit log)."""
        data = dict(data or {})
        data["exit_code"] = p.returncode
        data["raw"] = p.stdout + (("\n[stderr]\n" + p.stderr) if p.stderr.strip() else "")
        tail = p.stderr.strip()[-500:] or p.stdout.strip()[-500:]
        if p.aborted:
            return ToolResult(False, tail, "Aborted.", data)
        if p.timed_out:
            return ToolResult(False, tail, f"{self.name} timed out.", data)
        if p.returncode != 0:
            last = tail.splitlines()[-1][:150] if tail else "no error text"
            return ToolResult(False, tail, f"{self.name} failed with exit code {p.returncode}: {last}", data)
        return ToolResult(True, cap(p.stdout if output is None else output), summary or "Done.", data)

    def finish_command(self, p: ProcResult, summary: str, output: str) -> ToolResult:
        """finish() for a free-form command: a failing command keeps its full stdout and stderr as output."""
        r = self.finish(p, summary, output=output)
        if p.returncode and not p.timed_out and not p.aborted:
            r.output = cap(p.stdout + p.stderr)
        return r

    def parse_failed(self, p: ProcResult, what: str) -> ToolResult:
        """Process exited 0 but its output could not be parsed: never report this as 'no results'."""
        return self.finish(ProcResult(1, p.stdout, p.stderr or f"could not parse {what} output"),
                           data={})

    # --------------------------------------------------------------
    def _confirm(self, prompt: str) -> bool:
        if self.confirmer is None:
            return False
        try:
            return bool(self.confirmer.confirm(prompt))
        except Exception:  # noqa: BLE001  (a broken confirmer counts as "no": fail closed)
            return False

    def run(self, **kw: Any) -> ToolResult:
        t0 = time.monotonic()
        rec = gate.AuditRecord()
        res = self._gated_run(kw, rec)
        self.audit.log(
            tool=self.name,
            args=kw,
            risk=self.risk,
            scope=rec.scope,
            confirmed=rec.confirmed,
            command=rec.command,
            exit_code=rec.exit_code,
            duration_s=time.monotonic() - t0,
            output=(res.data.get("raw") if isinstance(res.data, dict) else None) or res.output or res.summary,
        )
        return res

    def _gated_run(self, kw: dict, rec: gate.AuditRecord) -> ToolResult:
        """plan -> safety gate -> execute. Fills `rec` for the audit log."""
        try:
            plan = self.plan(kw)
        except ToolError as e:
            rec.scope = "invalid"
            return ToolResult(False, str(e), f"{'Blocked' if e.blocked else 'Invalid request'}: {e}",
                              blocked=e.blocked)
        except Exception as e:  # noqa: BLE001  (a parser fault must block the call, not crash the agent loop)
            rec.scope = "blocked:plan_error"
            return gate.blocked(f"Could not analyse the request: {e!r}", "Blocked: could not analyse it.")
        rec.command = plan.command or None
        refused = gate.check(self, plan, rec)
        if refused is not None:
            return refused
        try:
            res = self.execute(kw, plan)
        except ToolError as e:
            res = ToolResult(False, str(e), f"Error: {e}")
        except Exception as e:  # never crash the agent loop
            res = ToolResult(False, repr(e), f"Tool error: {e}")
        rec.exit_code = res.data.get("exit_code") if isinstance(res.data, dict) else None
        return res


def schema(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}
