"""Shared tool machinery: process runner with kill switch, safety gate, BaseTool."""
from __future__ import annotations

import ipaddress
import os
import re
import shlex
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from core.interfaces import Confirmer, ToolResult

from .audit import AuditLog
from .cmdscan import FILE_EXT as _FILE_EXT
from .cmdscan import INTERPRETERS, NetInfo, analyse, destructive_tokens, is_hostname, split_commands, unwrap
from .cmdscan import base as _prog_base
from .scope import Scope

# ---------------------------------------------------------------- process runner
_active: set[subprocess.Popen] = set()
_jobs: dict[int, KaliArgv] = {}
_aborted: set[int] = set()
_plock = threading.Lock()


@dataclass
class ProcResult:
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    aborted: bool = False


def _killpg(p: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            p.kill()
        except Exception:
            pass


def kill_job(job: KaliArgv) -> None:
    """Kill the in-container process group of a kali job: TERM, then KILL after ~1s."""
    script = (f'p=$(cat {job.pidfile} 2>/dev/null) || exit 0; kill -TERM -- -"$p"; sleep 1; '
              f'kill -KILL -- -"$p"; rm -f {job.pidfile}')
    if job.ssh_prefix:
        argv = job.ssh_prefix + [shlex.join(["bash", "-c", script])]
    elif job.container:
        argv = ["docker", "exec", job.container, "bash", "-c", script]
    else:  # local backend: Sentinel runs inside the Kali machine
        argv = ["bash", "-c", script]
    try:
        subprocess.run(argv, capture_output=True, timeout=10, start_new_session=True)
    except Exception:
        pass


def run_process(argv: list[str], timeout: float = 300, cwd: str | None = None) -> ProcResult:
    """Run argv (no shell) in its own process group so abort() can kill the tree."""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             errors="replace", start_new_session=True, cwd=cwd)
    except FileNotFoundError as e:
        return ProcResult(127, "", str(e))
    job = argv if isinstance(argv, KaliArgv) else None
    with _plock:
        _active.add(p)
        if job:
            _jobs[p.pid] = job
    timed_out = False
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if job:
            kill_job(job)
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
    threads = [threading.Thread(target=kill_job, args=(j,)) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(12)
    for p in procs:
        _killpg(p)
    return len(procs)


# ---------------------------------------------------------------- patterns
DESTRUCTIVE_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*[rRf][a-zA-Z]*|--recursive|--force)\b",
    r"\bmkfs(\.\w+)?\b", r"\bshred\b", r"\bwipefs\b", r"\bfdisk\b", r"\bparted\b",
    r"\b(apt|apt-get|aptitude)\s+(-\S+\s+)*(remove|purge|autoremove)\b",
    r"\b(dnf|yum|zypper)\s+(-\S+\s+)*(remove|erase)\b",
    r"\bpacman\s+(-\S*R\S*|--remove)\b",
    r"\b(pip3?|npm|gem|cargo)\s+uninstall\b",
    r">>?\s*/etc/", r"\btee\s+(-\S+\s+)*/etc/", r"\bsed\s+(-\S+\s+)*-i\S*\s.*\s/etc/",
    r"\b(cp|mv|install|ln|touch|chown|chmod)\s+.*\s/etc/",
    r"\bchmod\s+(-\S+\s+)*-R\s+\S*\s*/(\s|$)", r"\bchmod\s+-R\s+/(\s|$)", r"\bchown\s+-R\s+\S+\s+/(\s|$)",
    r":\s*\(\s*\)\s*\{.*\|.*&.*\}\s*;?\s*:",
    r"\b(shutdown|reboot|poweroff|halt)\b", r"\b(init|telinit)\s+[06]\b", r">\s*/dev/(sd|vd|hd|xvd|nvme|mmcblk)",
    # redirects (> or >>) into system dirs or the home dir
    r">>?\s*[\"']?(/(etc|boot|usr|bin|sbin|lib\w*|var|root|sys)(/|\b)|~|\$HOME|\$\{HOME\})",
    # download-and-run, also bash <(curl ...) and sh -c "$(curl ...)"
    r"\|\s*(sudo\s+(-\S+\s+)*)?(env\s+)?(\S*/)?((ba|da|z|k|c|tc|fi|a)?sh|python[\d.]*(?!\d)(?!\s+-m\s+json\.tool\b)|perl|ruby|php|node)\b",
    r"\b(ba|da|z|k)?sh\s+(-\S+\s+)*<\(", r"-c\s+[\"']?\$\(\s*(curl|wget)\b",
]
EXPLOIT_PATTERN = re.compile(r"\b(msfconsole|msfvenom|metasploit|sqlmap|hydra|medusa|searchsploit\s+-m)\b", re.I)
_DESTRUCTIVE = [re.compile(p) for p in DESTRUCTIVE_PATTERNS]
MAX_ANALYSE = 8192   # longer commands are not pattern-scanned; they need a confirmation instead


def is_destructive(cmd: str) -> bool:
    if len(cmd) > MAX_ANALYSE:
        return True                     # too long to vet cheaply: ask
    return any(p.search(cmd) for p in _DESTRUCTIVE) or destructive_tokens(cmd)


def is_exploit(cmd: str) -> bool:
    """Exploit-class tools anywhere in the command, or a program/script NAMED exploit* being run
    (`./exploit`, `python3 exploit.py`). A file name `exploit.py` given to chmod/cp/gcc/cat is not a run."""
    if EXPLOIT_PATTERN.search(cmd):
        return True
    if "exploit" not in cmd.lower():
        return False
    for seg in split_commands(cmd[:MAX_ANALYSE * 4]):
        i = unwrap(seg)
        if i >= len(seg):
            continue
        prog = _prog_base(seg[i])
        if prog.startswith("exploit"):
            return True
        if prog.startswith("python") or prog in INTERPRETERS or prog in ("bash", "sh", "zsh", "dash", "ruby", "perl"):
            script = next((a for a in seg[i + 1:] if not a.startswith("-")), "")
            if _prog_base(script).startswith("exploit"):
                return True
    return False


_URL_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]{0,31}://[^\s'\"<>|;&]+")
_IP_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2}|-\d{1,3}(?:\.\d{1,3}){0,3})?$")
_DEVNET_RE = re.compile(r"/(?:dev/(?:tcp|udp)|inet/(?:tcp|udp|tcp4|udp4)/\d+)/([^/\s'\"<>|;&]+)/")


def _extract_plain(cmd: str, hosts: bool = False) -> list[str]:
    """Basic extraction of IPs/CIDRs/ranges/URLs/IPv6 from a shell command. hosts=True also reports
    hostname-like words (only used for network-program arguments and inline code, never for file names)."""
    found: list[str] = []
    for u in _URL_RE.findall(cmd):
        found.append(u.rstrip(".,)"))
    for h in _DEVNET_RE.findall(cmd):          # bash /dev/tcp/HOST/PORT, gawk /inet/tcp/0/HOST/PORT
        found.append(h)
    rest = _URL_RE.sub(" ", cmd)
    try:
        toks = shlex.split(rest, posix=True)
    except ValueError:
        toks = rest.split()
    for tok in toks:
        if len(tok) > 2000:
            continue
        for part in re.split(r"[\s,;|&=()<>]+", tok):
            part = part.strip("'\"")
            if not part or part.startswith("/") or part.startswith("-") and not _IP_RE.match(part.lstrip("-")):
                continue
            part = part.lstrip("@")                    # dig @server
            part = part.split(":")[0] if re.match(r"^[\w.-]+:\d+$", part) else part
            if _IP_RE.match(part):
                found.append(part)
            elif _v6(part):
                found.append(_v6(part))
            elif part.lower() == "localhost":
                found.append(part)
            elif hosts and is_hostname(part) and part.rsplit(".", 1)[1].lower() not in _FILE_EXT:
                found.append(part)
    return list(dict.fromkeys(found))


def _v6(part: str) -> str:
    """The IPv6 address in `part` (also [addr] and [addr]:port), or ''."""
    m = re.fullmatch(r"\[([^\]]+)\](?::\d+)?", part)
    p = (m.group(1) if m else part).split("%")[0]
    try:
        ipaddress.IPv6Address(p)
        return m.group(1) if m else part
    except ValueError:
        return ""


def scan_command(cmd: str) -> tuple[list[str], NetInfo]:
    """(targets, info): every target we can find; info.unchecked says a network program may reach targets
    we could not check; info.exclusions maps a target to the --exclude specs that apply to it."""
    info = analyse(cmd, _extract_plain)
    raw = cmd
    for v in info.ignored:      # header/body/cookie values and --exclude lists are not connection targets
        if len(v) >= 4:
            raw = re.sub(r"(?<![\w.])" + re.escape(v) + r"(?![\w.])", " ", raw)
    out = list(_extract_plain(raw))
    out += [t for t in info.targets if t not in out]
    return out, info


def netscan(cmd: str):
    """(targets, unchecked): every target we can find, and whether a network program may reach
    targets we could not check (variables, input lists, bare hostnames, no target at all)."""
    out, info = scan_command(cmd)
    return out, info.unchecked


def extract_targets(cmd: str) -> list[str]:
    """Best-effort extraction of IPs/CIDRs/ranges/hostnames/URLs from a shell command."""
    return netscan(cmd)[0]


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


class KaliArgv(list):
    """argv for a command in the Kali box (container or VM); remembers how to kill it there."""
    container: str = ""
    pidfile: str = ""
    ssh_prefix: list[str] | None = None  # set for the VM backend


def kali_argv(cfg: dict, shell_cmd: str) -> list[str]:
    k = cfg["tools"]["kali"]
    pidfile = f"/tmp/sentinel-{uuid.uuid4().hex}.pid"
    wrapper = f'echo $$ > {pidfile}; bash -lc "$1"; rc=$?; rm -f {pidfile}; exit $rc'
    if k.get("backend", "docker") == "local":  # Sentinel itself runs on Kali: no container, no SSH
        a = KaliArgv(["setsid", "-w", "bash", "-c", wrapper, "_", shell_cmd])
        a.pidfile = pidfile
        return a
    if k.get("backend", "docker") == "vm":
        from .kali_box import ssh_prefix
        pre = ssh_prefix(cfg)
        a = KaliArgv(pre + [shlex.join(["setsid", "-w", "bash", "-c", wrapper, "_", shell_cmd])])
        a.ssh_prefix, a.pidfile = pre, pidfile
        return a
    c = k["container"]
    a = KaliArgv(["docker", "exec", c, "setsid", "-w", "bash", "-c", wrapper, "_", shell_cmd])
    a.container, a.pidfile = c, pidfile
    return a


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
        except Exception:
            return False

    def run(self, **kw: Any) -> ToolResult:
        t0 = time.monotonic()
        state = {"scope": "n/a", "confirmed": None, "command": None, "exit": None}

        def done(res: ToolResult) -> ToolResult:
            self.audit.log(
                tool=self.name,
                args=kw,
                risk=self.risk,
                scope=state["scope"],
                confirmed=state["confirmed"],
                command=state["command"],
                exit_code=state["exit"],
                duration_s=time.monotonic() - t0,
                output=(res.data.get("raw") if isinstance(res.data, dict) else None) or res.output or res.summary,
            )
            return res

        try:
            plan = self.plan(kw)
        except ToolError as e:
            state["scope"] = "invalid"
            return done(ToolResult(False, str(e), f"{'Blocked' if e.blocked else 'Invalid request'}: {e}",
                                   blocked=e.blocked))
        except Exception as e:  # noqa: BLE001  (a parser fault must block the call, not crash the agent loop)
            state["scope"] = "blocked:plan_error"
            return done(ToolResult(False, f"Could not analyse the request: {e!r}", "Blocked: could not analyse it.",
                                   blocked=True))
        state["command"] = plan.command or None

        if self.risk == "network_active" and not self.scope.active_scanning:
            state["scope"] = "blocked:active_scanning_disabled"
            return done(ToolResult(False, "Active scanning is disabled in scope.yaml.",
                                   "Blocked: active scanning is disabled.", blocked=True))

        req = self.scope.require_confirmation_for
        try:
            decisions = [self.scope.check_target(t) for t in plan.targets]
        except Exception as e:  # noqa: BLE001
            state["scope"] = "blocked:scope_error"
            return done(ToolResult(False, f"Scope check failed: {e!r}", "Blocked: scope check failed.", blocked=True))
        soft: list = []   # a range that merely COVERS an excluded address: the user may confirm it
        for d in decisions:
            if d.excluded and d.target in plan.excluded_ok:
                d.excluded, d.in_scope = False, True
            elif d.excluded and d.span and d.contained:
                soft.append(d)
            elif d.excluded:
                state["scope"] = f"blocked:excluded:{d.target}"
                why = "excluded from scope" if d.contained else "out of scope"
                return done(ToolResult(False, d.reason, f"Blocked: {d.target} is {why}.", blocked=True))
        oos = [d for d in decisions if not d.in_scope and d not in soft]
        state["scope"] = (
            "in_scope"
            if plan.targets and not oos and not soft
            else ("no_target" if not plan.targets else "out_of_scope")
        )

        if plan.excluded_ok:
            state["scope"] += ";excluded_skipped:" + ",".join(a for v in plan.excluded_ok.values() for a in v)
        shown = plan.command or self.name
        if plan.destructive:
            if "destructive" in req:
                ok = self._confirm(f"DESTRUCTIVE command requested:\n  {shown}\nSay 'confirm' to run it.")
                state["confirmed"] = ok
                if not ok:
                    state["scope"] += ";blocked:destructive"
                    return done(ToolResult(False, "Destructive command not confirmed.",
                                           "Blocked: destructive command was not confirmed.", blocked=True))
        if soft:
            notes = []
            for d in soft:
                ov = self.scope.excluded_overlaps(d.target) or []
                notes.append(f"  {d.target} contains the EXCLUDED host(s) {', '.join(ov) or '?'}")
            ok = self._confirm("A range in this command includes excluded hosts (scope.yaml 'excluded'):\n"
                               + "\n".join(notes) + f"\n  Command: {shown}\n"
                               "Use --exclude to skip them. Say 'confirm' to scan them anyway.")
            state["confirmed"] = ok
            if not ok:
                state["scope"] = f"blocked:excluded_in_range:{soft[0].target}"
                return done(ToolResult(False, "; ".join(d.reason for d in soft),
                                       f"Blocked: {soft[0].target} includes an excluded host.", blocked=True))
        if plan.confirm:
            ok = self._confirm(plan.confirm + "\nSay 'confirm' to do it.")
            state["confirmed"] = ok
            if not ok:
                state["scope"] += ";blocked:not_confirmed"
                return done(ToolResult(False, "The user did not confirm this change.",
                                       "Blocked: the change was not confirmed.", blocked=True))
        if oos:
            names = ", ".join(d.target for d in oos)
            ok = False
            if "out_of_scope" in req:
                ok = self._confirm(f"OUT OF SCOPE target(s): {names}\n  {oos[0].reason}\n  Command: {shown}\n"
                                   f"Say 'confirm' to proceed anyway.")
                state["confirmed"] = ok
            if not ok:
                state["scope"] = "blocked:out_of_scope"
                return done(ToolResult(False, "; ".join(d.reason for d in oos),
                                       f"Blocked: {oos[0].target} is out of scope.", blocked=True))
        if plan.exploit and "exploit" in req:
            ok = self._confirm(f"EXPLOIT-class tool requested:\n  {shown}\nSay 'confirm' to run it.")
            state["confirmed"] = ok
            if not ok:
                state["scope"] = state["scope"] + ";blocked:exploit"
                return done(ToolResult(False, "Exploit usage not confirmed.",
                                       "Blocked: exploit usage was not confirmed.", blocked=True))

        try:
            res = self.execute(kw, plan)
        except ToolError as e:
            res = ToolResult(False, str(e), f"Error: {e}")
        except Exception as e:  # never crash the agent loop
            res = ToolResult(False, repr(e), f"Tool error: {e}")
        state["exit"] = res.data.get("exit_code") if isinstance(res.data, dict) else None
        return done(res)


def schema(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}
