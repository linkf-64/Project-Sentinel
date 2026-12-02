"""kali_shell (in the Kali container) and host_shell (allowlisted binaries only)."""
from __future__ import annotations

import re
import shlex

from core.config import ROOT
from core.interfaces import ToolResult

from .files import check_path
from .base import MAX_ANALYSE, BaseTool, Plan, ToolError, cap, is_destructive, is_exploit, kali_argv, scan_command, schema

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
        targets, info = scan_command(cmd)
        # a network program with targets we cannot see (variables, input lists, bare hostnames): ask first
        confirm = ("Sentinel could not check every target of this command against scope.yaml:\n  " + cmd
                   if info.unchecked else "")
        if len(cmd) > MAX_ANALYSE:
            confirm = (f"This command is very long ({len(cmd)} characters) and was not fully analysed:\n  "
                       + cmd[:300] + " ...")
        return Plan(targets=targets, destructive=is_destructive(cmd), exploit=is_exploit(cmd),
                    command=cmd, argv=kali_argv(self.cfg, cmd), timeout=self.timeout, confirm=confirm,
                    excluded_ok=self._skipped(targets, info))

    def _skipped(self, targets, info) -> dict:
        """target -> excluded nets that an --exclude of the same command skips (nmap/masscan)."""
        import ipaddress
        out = {}
        for t in targets:
            specs = info.exclusions.get(t)
            ov = self.scope.excluded_overlaps(t) if specs else None
            if not ov:
                continue
            nets = []
            for sp in specs:
                try:
                    nets.append(ipaddress.ip_network(sp, strict=False))
                except ValueError:
                    pass
            if all(any(ipaddress.ip_network(o, strict=False).version == n.version and
                       ipaddress.ip_network(o, strict=False).subnet_of(n) for n in nets) for o in ov):
                out[t] = ov
        return out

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


_READERS = {"cat", "head", "tail", "wc", "file", "grep", "ls"}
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
        argv = self._guard(argv)
        return Plan(destructive=is_destructive(cmd), command=cmd, argv=argv, timeout=self.timeout)

    def _guard(self, argv: list[str]) -> list[str]:
        """Extra rules for allowlisted programs that can read files or run other programs."""
        prog, args = argv[0], argv[1:]
        if any(a.startswith("~") for a in args):
            raise ToolError("paths starting with ~ are not allowed (no shell expansion here); use the full path")
        if prog == "ip":
            # ip abbreviates subcommands, so also refuse prefixes of exec / -batch
            if any(x in ("e", "ex", "exe", "exec") or ("-batch".startswith(x.split("=")[0]) and len(x.split("=")[0]) >= 2)
                   or x.startswith("--batch") for x in args):
                raise ToolError("ip exec and ip -batch are not allowed")
            return argv
        if prog in ("date", "ss"):
            # date -f/--file and ss -F/--filter read a FILE and echo its lines in error text
            for a in args:
                if a == "--":
                    break
                if a.startswith("--"):
                    key = a.split("=", 1)[0]
                    if key in ("--file", "--filter", "--reference", "--set") or \
                            (len(key) > 2 and any(o.startswith(key) for o in ("--file", "--filter", "--reference", "--set"))):
                        raise ToolError(f"{prog} {key} reads a file or changes state and is not allowed")
                elif a.startswith("-") and len(a) > 1:
                    bad = "fFrs" if prog == "date" else "F"
                    if any(c in bad for c in a[1:]):
                        raise ToolError(f"{prog} option -{[c for c in a[1:] if c in bad][0]} reads a file "
                                        "or changes state and is not allowed")
            return argv
        if prog not in _READERS:
            return argv
        recursive = False
        for a in self._path_args(prog, args):
            try:
                check_path(self.cfg, a, ["read_dirs"])  # same deny list + containment as read_file
            except ToolError as e:
                raise ToolError(f"{e} (host_shell {prog} follows the read_file rules)") from None
        if prog == "grep":
            recursive = any(a in ("-r", "-R", "--recursive", "--dereference-recursive") or
                            (re.fullmatch(r"-[A-Za-z]+", a) and re.search("[rR]", a)) or
                            a == "--directories=recurse" or
                            (a in ("-d", "--directories") and k + 1 < len(args) and args[k + 1] == "recurse") or
                            (re.fullmatch(r"-[A-Za-z]*d", a) and k + 1 < len(args) and args[k + 1] == "recurse")
                            for k, a in enumerate(args))
        if recursive:  # do not walk into protected folders below an allowed one
            argv = argv[:1] + ["--exclude-dir=.git", "--exclude-dir=.venv", "--exclude-dir=vm",
                               "--exclude-dir=models", "--exclude=.env*"] + args
        return argv

    @staticmethod
    def _path_args(prog: str, args: list[str]) -> list[str]:
        """Every argument of a read-style program that is a path (grep: not the pattern)."""
        out: list[str] = []
        need_pattern = prog == "grep"
        value_flags = {"head": {"-n", "-c"}, "tail": {"-n", "-c"}, "grep": {"-A", "-B", "-C", "-m"}}.get(prog, set())
        k, only_paths = 0, False
        while k < len(args):
            a = args[k]
            if not only_paths and a == "--":
                only_paths = True
            elif not only_paths and a.startswith("--"):
                key, eq, val = a.partition("=")
                if eq and ("file" in key or "from" in key):
                    out.append(val)
                elif not eq and key in ("--file", "--files0-from", "--exclude-from") :
                    k += 1
                    if k < len(args):
                        out.append(args[k])
                elif not eq and key == "--regexp":
                    need_pattern = False
                    k += 1
            elif not only_paths and a.startswith("-") and len(a) > 1:
                last = a[-1]
                takes_next = a in value_flags or (prog == "grep" and last in "efABCm" and not a[1:].isdigit()) \
                    or (prog == "file" and last in "fm")
                if takes_next:
                    k += 1
                    if k < len(args) and ((prog == "grep" and last == "f") or (prog == "file" and last in "fm")):
                        out.append(args[k])
                    if prog == "grep" and last in "ef":
                        need_pattern = False
            elif a != "-":
                if need_pattern:
                    need_pattern = False
                else:
                    out.append(a)
            k += 1
        return out

    def execute(self, kw, plan):
        from .base import run_process
        p = run_process(plan.argv, plan.timeout, cwd=str(ROOT))
        out = (p.stdout or p.stderr).strip()
        from .digest import with_digest
        d, text = with_digest(plan.command, p.stdout)
        r = self.finish(p, d or (out.splitlines()[0][:150] if out else "Done."), output=text)
        if p.returncode and not p.timed_out and not p.aborted:
            r.output = cap(p.stdout + p.stderr)
        return r
