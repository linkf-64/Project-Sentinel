"""Plugin tools: drop a file into plugins/ and Sentinel loads it as a tool.

Two kinds:
- *.yaml  command plugin (no code). It runs one program with fixed arguments; the model fills
          only the named parameters. Each parameter becomes ONE argv item (no shell), so the model
          cannot add pipes, ; or extra options to the command.
- *.py    Python plugin. The file defines a BaseTool subclass (or a list TOOLS of them). It runs
          with full Python rights: only put your own, trusted code there (tools.plugins.allow_python).

Every plugin tool goes through BaseTool.run: scope check, confirmations and the audit log.
A plugin that fails to load is skipped with a message in plugin_errors(); it never stops Sentinel.

YAML format (see plugins/README.md):
    name: dns_lookup                    # tool name for the model: [a-z][a-z0-9_]*
    description: Look up DNS records for a domain.
    run_on: kali                        # kali (Kali VM/container) | host
    risk: read                          # read | write | network_active | destructive
    command: ["dig", "+short", "{domain}", "{type}"]
    params:
      domain: {description: "Domain name.", target: true}       # target: scope-checked
      type: {description: "Record type.", enum: [A, AAAA, MX, TXT, NS], default: A}
    modes: [kali, regular]              # optional; default: all modes
    timeout_s: 60                       # optional
    confirm: false                      # optional; true = ask the user before every run
"""
from __future__ import annotations

import importlib.util
import inspect
import logging
import re
import shlex
import sys
from pathlib import Path
from typing import Any

import yaml

from core.config import ROOT
from core.interfaces import ToolResult

from .cmdscan import NET_PROGS, WRAPPERS, base as _base, is_net_prog, unwrap
from .base import (BaseTool, Plan, ToolError, cap, is_destructive, is_exploit, kali_argv, netscan, run_process,
                   schema)

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
PARAM_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
RISKS = ("read", "write", "network_active", "destructive")
DEFAULTS = {"enabled": True, "dir": "plugins", "allow_python": True}
# A YAML plugin may run ONLY these programs (after unwrapping sudo/env/timeout...). It is an allowlist because a
# blocklist of shells/interpreters misses wrappers and tools that run commands (taskset, flock, su, watch, script,
# find -exec, sed -e, tar --checkpoint-action, git -c, ssh host cmd, docker exec, vim -c, make, ...).
# Not allowed on purpose: shells, interpreters, ssh/scp/sftp/nc/ncat/socat/msfconsole (run commands), find, xargs,
# sed, awk, tar, git, docker, make, editors. Need one of them? Write a Python plugin.
_PLUGIN_NET_DENY = {"ssh", "scp", "sftp", "nc", "ncat", "netcat", "socat", "msfconsole", "evil-winrm", "ftp", "telnet",
                    "rsync", "mount", "git", "sshfs", "ettercap", "responder", "vncviewer", "remmina"}
_PLUGIN_TEXT_PROGS = {
    "grep", "egrep", "fgrep", "jq", "cat", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "ls", "file", "stat",
    "df", "du", "free", "uname", "uptime", "whoami", "id", "date", "hostname", "ps", "lsblk", "lscpu", "lsusb",
    "lspci", "journalctl", "systemctl", "dmesg", "echo", "printf", "pwd", "which", "readlink", "basename",
    "dirname", "sha256sum", "md5sum", "base64", "xxd", "strings", "searchsploit", "john", "hashcat", "whatweb",
    "wafw00f", "nuclei", "httpx", "ss", "ip",
    "rm",   # destructive risk is decided by the safety gate (confirmation), not by the validator
}
PLUGIN_ALLOWED_PROGS = (set(NET_PROGS) - _PLUGIN_NET_DENY) | _PLUGIN_TEXT_PROGS
_errors: list[str] = []


def plugins_cfg(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("tools", {}).get("plugins") or {})}


def plugin_errors() -> list[str]:
    """Messages for plugin files that were skipped at the last load."""
    return list(_errors)


# ---------------------------------------------------------------- YAML command plugins
def _argv(cmd: Any, src: str) -> list[str]:
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, (str, int, float)) for c in cmd):
        raise ValueError(f"{src}: command must be a non-empty list of strings")
    cmd = [str(c) for c in cmd]
    if PARAM_RE.search(cmd[0]):
        raise ValueError(f"{src}: the program name (first command item) cannot be a parameter")
    # every word before the real program must be a known wrapper (sudo, env, timeout...); the real program must
    # be fixed, and must be on the allowlist
    i = unwrap(cmd)
    if i >= len(cmd):
        raise ValueError(f"{src}: the command has no program")
    prog = cmd[i]
    if PARAM_RE.search(prog) or any(PARAM_RE.search(w) for w in cmd[:i]):
        raise ValueError(f"{src}: the program name (first command item) cannot be a parameter")
    b = _base(prog)
    if b in ("env", "eval", "exec"):
        raise ValueError(f"{src}: a plugin cannot use {b}; use a Python plugin instead")
    if "/" in prog and not prog.startswith(("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/", "/usr/local/bin/")):
        raise ValueError(f"{src}: the program {prog!r} must be a plain name or a system path")
    if b not in PLUGIN_ALLOWED_PROGS and not b.startswith("impacket-"):
        raise ValueError(f"{src}: {b!r} is not on the plugin allowlist (tools/plugins.py PLUGIN_ALLOWED_PROGS). "
                         "A plugin may only run known non-interpreter tools; use a Python plugin for anything else")
    return cmd


def validate_spec(spec: Any, src: str = "plugin") -> dict:
    """Check a YAML plugin spec. Returns it with defaults; raises ValueError with a clear message.

    One command (`command:`) or several (`actions:` name -> {command, risk, run_on, timeout_s,
    description}). Several actions make ONE tool with an `action` parameter: one schema in the
    prompt instead of one per command (the model context is small)."""
    if not isinstance(spec, dict):
        raise ValueError(f"{src}: the file must be a YAML mapping")
    name = str(spec.get("name", ""))
    if not NAME_RE.match(name):
        raise ValueError(f"{src}: name must match [a-z][a-z0-9_]* (got {name!r})")
    if not str(spec.get("description", "")).strip():
        raise ValueError(f"{src}: description is missing")
    if ("command" in spec) == ("actions" in spec):
        raise ValueError(f"{src}: give either command or actions")
    risk = spec.get("risk", "read")
    run_on = spec.get("run_on", "host")
    raw = spec["actions"] if "actions" in spec else {"": {"command": spec["command"]}}
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{src}: actions must be a non-empty mapping")
    actions: dict[str, dict] = {}
    for an, a in raw.items():
        where = f"{src}: action {an}" if an else src
        if an and not re.match(r"^[a-z][a-z0-9_]*$", str(an)):
            raise ValueError(f"{where}: bad action name")
        if not isinstance(a, dict):
            raise ValueError(f"{where}: must be a mapping with command")
        act = {"command": _argv(a.get("command"), where), "risk": a.get("risk", risk),
               "run_on": a.get("run_on", run_on), "timeout_s": a.get("timeout_s", spec.get("timeout_s")),
               "description": str(a.get("description", "")).strip(), "max_lines": a.get("max_lines")}
        if act["risk"] not in RISKS:
            raise ValueError(f"{where}: risk must be one of {', '.join(RISKS)}")
        if act["run_on"] not in ("host", "kali"):
            raise ValueError(f"{where}: run_on must be host or kali")
        act["uses"] = {m for c in act["command"] for m in PARAM_RE.findall(c)}
        actions[str(an)] = act
    params = spec.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError(f"{src}: params must be a mapping")
    if "action" in params and len(actions) > 1:
        raise ValueError(f"{src}: 'action' is a reserved parameter name")
    used = set().union(*(a["uses"] for a in actions.values()))
    missing = used - set(params)
    if missing:
        raise ValueError(f"{src}: command uses undefined parameter(s): {', '.join(sorted(missing))}")
    for p, ps in params.items():
        if not re.match(r"^[a-z][a-z0-9_]*$", str(p)) or not isinstance(ps, dict):
            raise ValueError(f"{src}: bad parameter {p!r}")
        if p not in used:
            raise ValueError(f"{src}: parameter {p!r} is not used in command")
    modes = spec.get("modes")
    if modes is not None and not (isinstance(modes, list) and all(isinstance(m, str) for m in modes)):
        raise ValueError(f"{src}: modes must be a list of mode names")
    top = max((a["risk"] for a in actions.values()), key=RISKS.index)
    return {**spec, "name": name, "actions": actions, "params": params, "risk": top}


class CommandPlugin(BaseTool):
    """A tool built from a YAML spec: fixed argv per action, model-filled parameters, no shell."""

    def __init__(self, cfg, confirmer, scope, audit, spec: dict):
        super().__init__(cfg, confirmer, scope, audit)
        self.plugin = True
        self.spec = spec
        self.name = spec["name"]
        self.risk = spec["risk"]
        self.modes = spec.get("modes")
        self.low_effort = bool(spec.get("low_effort", False))
        self._base_timeout = self.timeout
        acts = spec["actions"]
        multi = len(acts) > 1
        props: dict = {}
        required: list[str] = []
        if multi:
            desc = "; ".join(f"{n}: {a['description']}" if a["description"] else n for n, a in acts.items())
            props["action"] = {"type": "string", "enum": list(acts), "description": desc}
            required.append("action")
        for p, ps in spec["params"].items():
            prop: dict = {"type": "string", "description": str(ps.get("description", p))}
            if ps.get("enum"):
                prop["enum"] = [str(e) for e in ps["enum"]]
            props[p] = prop
            needed = "default" not in ps and not ps.get("optional")
            if needed and all(p in a["uses"] for a in acts.values()):
                required.append(p)
        self.schema = schema(self.name, str(spec["description"]).strip(), props, required)

    def _value(self, p: str, ps: dict, kw: dict) -> str | None:
        v = kw.get(p)
        if v is None or str(v).strip() == "":
            if "default" in ps:
                return None if ps["default"] is None else str(ps["default"])
            if ps.get("optional"):
                return None
            raise ToolError(f"missing parameter {p}")
        v = str(v).strip()
        if "\n" in v or "\x00" in v:
            raise ToolError(f"{p}: line breaks are not allowed")
        if v.startswith("-") and not ps.get("allow_dash"):
            raise ToolError(f"{p}: values that start with '-' are not allowed (no extra options)")
        if ps.get("enum") and v not in [str(e) for e in ps["enum"]]:
            raise ToolError(f"{p}: must be one of {', '.join(str(e) for e in ps['enum'])}")
        if ps.get("pattern") and not re.fullmatch(str(ps["pattern"]), v):
            raise ToolError(f"{p}: value does not match the allowed format")
        if len(v) > int(ps.get("max_len", 500)):
            raise ToolError(f"{p}: value is too long")
        return v

    def _action(self, kw: dict) -> dict:
        acts = self.spec["actions"]
        if len(acts) == 1:
            return next(iter(acts.values()))
        a = str(kw.get("action") or "").strip()
        if a not in acts:
            raise ToolError(f"action must be one of {', '.join(acts)}")
        return acts[a]

    def plan(self, kw):
        act = self._action(kw)
        self.risk = act["risk"]  # BaseTool.run reads it after plan(): the gate uses this action's risk
        self.timeout = float(act["timeout_s"]) if act["timeout_s"] else self._base_timeout
        params = {p: ps for p, ps in self.spec["params"].items() if p in act["uses"]}
        vals = {p: self._value(p, ps, kw) for p, ps in params.items()}
        argv: list[str] = []
        for item in act["command"]:
            names = PARAM_RE.findall(item)
            if item in {f"{{{n}}}" for n in names} and vals.get(names[0]) is None:
                continue  # an optional parameter that is the whole item: leave it out
            argv.append(PARAM_RE.sub(lambda m: vals.get(m.group(1)) or "", item))
        targets = [vals[p] for p, ps in params.items() if ps.get("target") and vals.get(p)]
        shown = shlex.join(argv)
        confirm = ""
        fixed = [w for w in argv]
        if is_net_prog(fixed[unwrap(fixed)] if unwrap(fixed) < len(fixed) else ""):
            # a network program: every parameter value can reach it, flagged `target` or not
            found, unchecked = netscan(shown)
            targets += [t for t in found if t not in targets]
            if unchecked and not any(ps.get("target") for ps in params.values()):
                confirm = ("Sentinel could not check every target of this plugin command against scope.yaml:\n  "
                           + shown)
        run_argv = kali_argv(self.cfg, shown) if act["run_on"] == "kali" else argv
        self._max_lines = int(act["max_lines"] or 0)
        return Plan(targets=targets, destructive=self.risk == "destructive" or is_destructive(shown),
                    exploit=is_exploit(shown), command=shown, argv=run_argv, timeout=self.timeout,
                    confirm=confirm)

    _max_lines = 0
    def run(self, **kw):
        if self.spec.get("confirm"):
            try:
                shown = self.plan(kw).command
            except ToolError:
                shown = self.name
            if not self._confirm(f"Plugin tool {self.name} wants to run:\n  {shown}\nSay 'confirm' to run it."):
                self.audit.log(tool=self.name, args=kw, risk=self.risk, scope="blocked:not_confirmed",
                               confirmed=False, command=shown, exit_code=None, duration_s=0.0, output="")
                return ToolResult(False, "Not confirmed.", f"Blocked: {self.name} was not confirmed.", blocked=True)
        return super().run(**kw)

    def execute(self, kw, plan):
        p = run_process(plan.argv, plan.timeout)
        out = (p.stdout or p.stderr).strip()
        first = out.splitlines()[0][:150] if out else "no output"
        text = p.stdout
        if self._max_lines:  # keep the model context small: first N lines only
            lines = text.splitlines()
            if len(lines) > self._max_lines:
                text = "\n".join(lines[:self._max_lines]) + f"\n... [{len(lines) - self._max_lines} more lines]"
        r = self.finish(p, f"Done. {first}", output=text)
        if p.returncode and not p.timed_out and not p.aborted:
            r.output = cap(p.stdout + p.stderr)
        return r


# ---------------------------------------------------------------- Python plugins
def _python_tools(path: Path) -> list[type]:
    mod_name = f"sentinel_plugin_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"{path.name}: cannot load")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise
    classes = getattr(mod, "TOOLS", None)
    if classes is None:
        classes = [c for _, c in inspect.getmembers(mod, inspect.isclass)
                   if issubclass(c, BaseTool) and c is not BaseTool and c.__module__ == mod_name and c.name]
    if not classes:
        raise ValueError(f"{path.name}: no BaseTool subclass with a name found")
    for c in classes:
        if not (inspect.isclass(c) and issubclass(c, BaseTool)):
            raise ValueError(f"{path.name}: TOOLS must contain BaseTool subclasses")
        if not NAME_RE.match(str(c.name)) or not c.schema:
            raise ValueError(f"{path.name}: {c.__name__} needs a valid name and schema")
    return list(classes)


# ---------------------------------------------------------------- loader
def load_plugins(cfg: dict, confirmer, scope, audit, taken: set[str] | None = None) -> list[BaseTool]:
    """Build every plugin tool in tools.plugins.dir. Bad files are skipped (see plugin_errors())."""
    _errors.clear()
    pc = plugins_cfg(cfg)
    if not pc.get("enabled", True):
        return []
    d = Path(pc["dir"]).expanduser()
    d = d if d.is_absolute() else ROOT / d  # not relative to the current working directory
    if not d.is_dir():
        return []
    taken = set(taken or ())
    tools: list[BaseTool] = []
    disabled = set(pc.get("disabled") or [])
    for path in sorted(d.iterdir()):
        if path.name.startswith((".", "_")) or not path.is_file():
            continue
        try:
            if path.suffix in (".yaml", ".yml"):
                spec = validate_spec(yaml.safe_load(path.read_text()), path.name)
                built = [CommandPlugin(cfg, confirmer, scope, audit, spec)]
            elif path.suffix == ".py":
                if not pc.get("allow_python", True):
                    raise ValueError(f"{path.name}: Python plugins are off (tools.plugins.allow_python)")
                built = [c(cfg, confirmer, scope, audit) for c in _python_tools(path)]
                for t in built:
                    t.plugin = True
                    t.low_effort = bool(getattr(t, "low_effort", False))
            else:
                continue
        except Exception as e:  # noqa: BLE001  (one bad plugin must not stop Sentinel)
            _errors.append(f"{path.name}: {e}")
            logging.getLogger(__name__).warning("plugin skipped: %s: %s", path.name, e)
            continue
        for t in built:
            if t.name in disabled:
                continue
            if t.name in taken:
                _errors.append(f"{path.name}: tool name {t.name!r} is already used; skipped")
                continue
            taken.add(t.name)
            tools.append(t)
    return tools


def mode_allows(tool: Any, mode: str) -> bool:
    modes = getattr(tool, "modes", None)
    return not modes or mode in modes


def host_hints(tools: list) -> dict[str, str]:
    """program -> 'tool (action x)' for host command plugins, so host_shell can point the model to them."""
    out: dict[str, str] = {}
    for t in tools:
        spec = getattr(t, "spec", None)
        if not spec:
            continue
        for an, a in spec["actions"].items():
            if a["run_on"] == "host":
                out.setdefault(a["command"][0], f"{t.name} (action {an})" if an else t.name)
    return out
