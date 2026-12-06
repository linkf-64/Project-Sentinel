"""gtfobins: how a Unix binary can be abused to escalate privileges, get a shell, or read/write
files (GTFOBins: sudo, SUID, capabilities, shell, file-read, file-write, library-load, etc.).

Data from the public GTFOBins project (github.com/GTFOBins/GTFOBins.github.io), read-only
internet, no key. Obeys tools.internet.enabled. Output is community-maintained public data and is
marked as untrusted. Kali mode only: this is post-exploitation / privilege-escalation lookup.
"""
from __future__ import annotations

import re

import httpx
import yaml

from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, cap, schema
from tools.internet import UNTRUSTED, net_cfg

RAW = "https://raw.githubusercontent.com/GTFOBins/GTFOBins.github.io/master/_gtfobins/{bin}"
BIN_RE = re.compile(r"^[A-Za-z0-9_.+-]{1,40}$")


class Gtfobins(BaseTool):
    name, risk = "gtfobins", "read"
    modes = ["kali"]
    schema = schema("gtfobins", "GTFOBins: how a given Unix binary can be abused to break out to a shell, "
                    "escalate privileges, or read/write files, under sudo, SUID, file capabilities or plain "
                    "unprivileged use. Give the bare binary name, e.g. 'find', 'vim', 'python3', 'docker'. "
                    "Optionally filter to one function such as 'sudo', 'suid' or 'shell'.",
                    {"binary": {"type": "string", "description": "Binary name, e.g. 'find'."},
                     "function": {"type": "string", "description": "Optional: one function to show, e.g. "
                                 "'shell', 'sudo', 'suid', 'capabilities', 'file-read', 'file-write'."}},
                    ["binary"])

    http = None  # injectable httpx.Client for tests

    def plan(self, kw):
        if not net_cfg(self.cfg).get("enabled", True):
            raise ToolError("internet access is disabled in config.yaml (tools.internet.enabled)")
        b = str(kw.get("binary", "")).strip()
        if not BIN_RE.match(b):
            raise ToolError("binary must be a bare program name, e.g. 'find' or 'python3' (no path, no spaces)")
        return Plan(command=f"GET GTFOBins/{b}")

    def execute(self, kw, plan):
        b = str(kw["binary"]).strip()
        fn = str(kw.get("function") or "").strip().lower() or None
        nc = net_cfg(self.cfg)
        c = self.http or httpx.Client(timeout=float(nc["timeout_s"]), headers={"User-Agent": nc["user_agent"]})
        try:
            r = c.get(RAW.format(bin=b))
        except httpx.HTTPError as e:
            raise ToolError(f"GTFOBins is not reachable: {e}") from None
        if r.status_code == 404:
            return ToolResult(True, f"No GTFOBins entry for '{b}'.", f"No GTFOBins entry for '{b}'.",
                              {"exit_code": 0})
        if r.status_code != 200:
            raise ToolError(f"GTFOBins answered HTTP {r.status_code}")
        try:
            data = yaml.safe_load(r.text) or {}
        except yaml.YAMLError as e:
            raise ToolError(f"could not parse GTFOBins data for '{b}': {e}") from None
        funcs = data.get("functions") if isinstance(data, dict) else None
        if not isinstance(funcs, dict) or not funcs:
            return ToolResult(True, f"'{b}' has a GTFOBins entry with no listed functions.",
                              f"No functions listed for '{b}'.", {"exit_code": 0})
        funcs = resolve_inherits(b, funcs, c)
        if fn:
            if fn not in funcs:
                avail = ", ".join(sorted(funcs))
                return ToolResult(True, f"'{b}' has no '{fn}' function. Available: {avail}.",
                                  f"'{b}' has no '{fn}' function.", {"exit_code": 0, "available": sorted(funcs)})
            funcs = {fn: funcs[fn]}
        text = summarize(funcs)
        head = (f"{UNTRUSTED}\nGTFOBins entry for '{b}' "
                "(community-maintained public data; read it before you run anything):")
        return ToolResult(True, cap(head + "\n\n" + text, 3000), f"GTFOBins: {len(funcs)} function(s) for '{b}'.",
                          {"exit_code": 0, "functions": sorted(funcs)})


def resolve_inherits(binary: str, funcs: dict, client: httpx.Client, _depth: int = 0) -> dict:
    """Some binaries (vim, nano, man, less...) list an 'inherit' function pointing at another
    binary's real techniques (e.g. vim inherits from vi) instead of repeating them. Fetch the
    referenced binary once and fold its functions in, with the binary name swapped into the code,
    so the model sees the actual command instead of an opaque placeholder. One hop only."""
    entries = funcs.get("inherit")
    if not isinstance(entries, list) or _depth >= 1:
        return funcs
    out = {k: v for k, v in funcs.items() if k != "inherit"}
    seen_sources: set[str] = set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        src = str(e.get("from") or "").strip()
        if not src or not BIN_RE.match(src) or src in seen_sources:
            continue
        seen_sources.add(src)
        try:
            r = client.get(RAW.format(bin=src))
        except httpx.HTTPError:
            continue
        if r.status_code != 200:
            continue
        try:
            src_data = yaml.safe_load(r.text) or {}
        except yaml.YAMLError:
            continue
        src_funcs = src_data.get("functions") if isinstance(src_data, dict) else None
        if not isinstance(src_funcs, dict):
            continue
        name_re = re.compile(rf"\b{re.escape(src)}\b")
        for fname, src_entries in src_funcs.items():
            if fname == "inherit" or not isinstance(src_entries, list):
                continue
            swapped = []
            for se in src_entries:
                if not isinstance(se, dict):
                    continue
                se = dict(se)
                if se.get("code"):
                    se["code"] = name_re.sub(binary, se["code"])
                se["comment"] = (f"(inherited from '{src}') " + se.get("comment", "")).strip()
                contexts = se.get("contexts")
                if isinstance(contexts, dict):
                    new_contexts = {}
                    for cname, cval in contexts.items():
                        if isinstance(cval, dict):
                            cval = dict(cval)
                            if cval.get("code"):
                                cval["code"] = name_re.sub(binary, cval["code"])
                        new_contexts[cname] = cval
                    se["contexts"] = new_contexts
                swapped.append(se)
            out[fname] = out.get(fname, []) + swapped
    return out


def summarize(funcs: dict) -> str:
    blocks = []
    for fname, entries in funcs.items():
        if not isinstance(entries, list):
            continue
        lines = [f"## {fname}"]
        for e in entries:
            if not isinstance(e, dict):
                continue
            code = (e.get("code") or "").strip()
            comment = (e.get("comment") or "").strip()
            contexts = e.get("contexts") or {}
            names, overrides = [], []
            for cname, cval in contexts.items():
                if isinstance(cval, dict):
                    names.append(f"{cname}*")
                    overrides.append((cname, cval))
                else:
                    names.append(str(cname))
            if code:
                lines.append(f"  {code}")
            if names:
                lines.append(f"    contexts: {', '.join(names)}  (* = different command for that context)")
            if comment:
                lines.append(f"    note: {comment}")
            for cname, cval in overrides:
                occ = (cval.get("code") or "").strip()
                if occ and occ != code:
                    lines.append(f"    {cname}: {occ}")
                ocm = (cval.get("comment") or "").strip()
                if ocm:
                    lines.append(f"    {cname} note: {ocm}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
