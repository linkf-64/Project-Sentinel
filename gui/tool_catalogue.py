"""What the Tools & plug-ins list shows (no widgets): built-in tools, loaded plug-ins, plug-in files that did not
load, and the samples in plugins/examples.

Each entry is a dict: name, desc, where, group, kind (builtin | plugin | sample), risk (label), on (bool),
locked (reason str or ""), and for samples the path of the file to copy.
"""
from __future__ import annotations

import ast
from pathlib import Path

import yaml

from core.config import ROOT
from gui.style import mode_label

BUILTIN_TOOLS = {  # name: (group, short description, where it runs)
    "nmap_scan": ("Recon", "Port and service scan of a target", "Kali"),
    "whatweb": ("Recon", "Identify the tech behind a website", "Kali"),
    "nikto": ("Web", "Web server checks for common issues", "Kali"),
    "ffuf": ("Web", "Find hidden paths and files", "Kali"),
    "searchsploit": ("Research", "Search Exploit-DB offline", "Kali"),
    "web_search": ("Research", "Search the web (SearXNG)", "Internet"),
    "fetch_page": ("Research", "Read a public web page", "Internet"),
    "search_notes": ("Research", "Search your notes", "Your notes"),
    "read_file": ("Files", "Read files in data, logs and reports", "This computer"),
    "list_dir": ("Files", "List a folder", "This computer"),
    "write_file": ("Files", "Save notes and reports", "This computer"),
    "kali_shell": ("Shell", "Run a command in the Kali box", "Kali"),
    "host_shell": ("Shell", "Run an allowlisted command on this computer", "This computer"),
}
DEFAULT_RISK = {
    "nmap_scan": "network_active",
    "whatweb": "network_active",
    "nikto": "network_active",
    "ffuf": "network_active",
    "kali_shell": "network_active",
    "host_shell": "write",
    "write_file": "write",
}
RISK_LABELS = {"read": "Read", "write": "Write", "network_active": "Network", "destructive": "Destructive"}


def plugin_dir(cfg: dict) -> tuple[Path, set[str]]:
    """(the plug-in folder, plug-in names switched off in config.yaml)."""
    pc = (cfg.get("tools") or {}).get("plugins") or {}
    d = Path(str(pc.get("dir") or "plugins")).expanduser()
    return (d if d.is_absolute() else ROOT / d), set(pc.get("disabled") or [])


def _read_spec(path: Path) -> dict | None:
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return None
    return spec if isinstance(spec, dict) and spec.get("name") else None


def _py_doc(path: Path) -> str:
    try:
        doc = (ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or "").strip()
    except (OSError, SyntaxError, ValueError):
        doc = ""
    return doc.splitlines()[0] if doc else "Python plug-in"


def _entry(name: str, desc: str, where: str, group: str, kind: str, risk: str, on: bool = False,
           locked: str = "", **extra) -> dict:
    """One row of the Tools list. `risk` is a tool risk key (read, write, ...)."""
    return {"name": name, "desc": desc, "where": where, "group": group, "kind": kind,
            "risk": RISK_LABELS.get(risk, "Read"), "on": on, "locked": locked, **extra}


def _yaml_where(spec: dict) -> str:
    return ("Kali" if spec.get("run_on") == "kali" else "This computer") + " · YAML"


def catalogue(cfg: dict, mode: str, tools: dict, off: set[str]) -> list[dict]:
    """Every entry of the Tools list. `tools`: every tool the session loaded (name -> tool), on or off."""
    out = _builtin_entries(cfg, mode, tools, off)
    for name, t in tools.items():
        if not getattr(t, "plugin", False):
            continue
        spec = getattr(t, "spec", None) or {}
        fn = (getattr(t, "schema", None) or {}).get("function") or {}
        where = {"kali": "Kali", "host": "This computer"}.get(spec.get("run_on"), "Plug-in")
        out.append(_entry(name, fn.get("description") or spec.get("description", ""),
                          where + (" · YAML" if spec else " · Python"), "Installed", "plugin",
                          getattr(t, "risk", "read"), on=name not in off))
    pdir, disabled = plugin_dir(cfg)
    have = {e["name"] for e in out}
    if not pdir.is_dir():
        return out
    for f in sorted([*pdir.glob("*.yaml"), *pdir.glob("*.yml")]):
        spec = _read_spec(f)
        if not spec or spec["name"] in have:
            continue
        why = ("Off in config.yaml" if spec["name"] in disabled else
               "Not for this mode" if spec.get("modes") and mode not in spec["modes"] else
               "Not loaded: see the terminal log")
        out.append(_entry(spec["name"], str(spec.get("description", "")), _yaml_where(spec), "Installed",
                          "plugin", spec.get("risk", "read"), locked=why))
    ex = pdir / "examples"
    for f in sorted(ex.iterdir()) if ex.is_dir() else []:
        if f.suffix not in (".yaml", ".yml", ".py") or (pdir / f.name).exists():
            continue
        spec = _read_spec(f) if f.suffix != ".py" else None
        out.append(_entry(
            spec["name"] if spec else f.stem, str(spec.get("description", "")) if spec else _py_doc(f),
            _yaml_where(spec) if spec else "Python", "Samples in plugins/examples", "sample",
            (spec or {}).get("risk", "read"), path=str(f)))
    return out


def _builtin_entries(cfg: dict, mode: str, tools: dict, off: set[str]) -> list[dict]:
    modes = (cfg.get("agent") or {}).get("modes") or {}

    def allowed(name: str, m: str) -> bool:
        al = (modes.get(m) or {}).get("tools", "all")
        return al == "all" or name in (al or [])

    out = []
    for name, (grp, desc, where) in BUILTIN_TOOLS.items():
        t = tools.get(name)
        locked = ""
        if t is None:
            others = [m for m in modes if m != mode and allowed(name, m)]
            locked = (f"{mode_label(others[0])} only" if others and not allowed(name, mode)
                      else "Not loaded at this effort level")
        risk = getattr(t, "risk", None) or DEFAULT_RISK.get(name, "read")
        out.append(_entry(name, desc, where, grp, "builtin", risk, on=t is not None and name not in off,
                          locked=locked))
    return out


def summary(entries: list[dict], mode: str) -> str:
    """The line under the list's title: how many tools are on."""
    real = [e for e in entries if e["kind"] != "sample"]
    on = sum(1 for e in real if e["on"])
    tail = "" if mode == "kali" else " Scan tools need Kali mode."
    return f"{on} of {len(real)} on in {mode_label(mode)}.{tail}"
