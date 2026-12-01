"""nmap_scan via the Kali container, XML parsed into structured data."""
from __future__ import annotations

import re
import shlex
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

from core.interfaces import ToolResult

from .cmdscan import ambiguous_ip
from .base import BaseTool, Plan, ToolError, kali_argv, run_process, schema

PROFILES = {
    "quick": "-T4 -F",
    "service": "-T4 -sV",
    "full_tcp": "-T4 -p- -sV",
    "udp_top": "-sU --top-ports 50 -T4",
}
_PORTS_RE = re.compile(r"^[0-9TU:,\-]+$")
_TARGET_RE = re.compile(r"^[A-Za-z0-9_.:/\-]+$")


_HOSTPORT_RE = re.compile(r"^([^/:\s]+):(\d{1,5})(?:/.*)?$")


def normalize_target(raw: str) -> tuple[str, str]:
    """Return (host_or_net, port) from host, host:port, or URL. port is '' if none."""
    t = raw.strip()
    if "://" in t:
        u = urlparse(t)
        try:
            return u.hostname or "", str(u.port or "")
        except ValueError:
            return "", ""
    m = _HOSTPORT_RE.match(t)
    if m:
        return m.group(1), m.group(2)
    return t, ""


def parse_nmap_xml(xml: str) -> dict:
    root = ET.fromstring(xml)
    hosts = []
    for h in root.findall("host"):
        ip = ""
        for a in h.findall("address"):
            if a.get("addrtype") in ("ipv4", "ipv6"):
                ip = a.get("addr", "")
        st = h.find("status")
        names = [n.get("name", "") for n in h.findall("hostnames/hostname")]
        ports = []
        for p in h.findall("ports/port"):
            s = p.find("state")
            sv = p.find("service")
            ports.append({
                "port": int(p.get("portid", 0)), "proto": p.get("protocol", ""),
                "state": s.get("state", "") if s is not None else "",
                "service": sv.get("name", "") if sv is not None else "",
                "product": sv.get("product", "") if sv is not None else "",
                "version": sv.get("version", "") if sv is not None else "",
                "extrainfo": sv.get("extrainfo", "") if sv is not None else "",
                "scripts": [{"id": sc.get("id", ""), "output": sc.get("output", "")} for sc in p.findall("script")],
            })
        om = h.find("os/osmatch")
        hosts.append({"ip": ip, "hostnames": names, "state": st.get("state", "") if st is not None else "",
                      "os": om.get("name", "") if om is not None else "", "ports": ports})
    return {"hosts": hosts}


def _short_version(v: str) -> str:
    m = re.match(r"\d+(\.\d+)?", v or "")
    return m.group(0) if m else (v or "")


def render_nmap(data: dict, max_lines: int = 80) -> str:
    """Compact text: one line per host, one per open port, plus OS/script lines."""
    lines = []
    for h in data["hosts"]:
        names = f" ({','.join(h['hostnames'])})" if h["hostnames"] else ""
        lines.append(f"host {h['ip']}{names} {h['state']}" + (f" os: {h['os']}" if h.get("os") else ""))
        for p in h["ports"]:
            if p["state"] not in ("open", "open|filtered"):
                continue
            ex = p.get("extrainfo", "")
            ex = f" ({ex.strip('()')})" if ex else ""
            svc = " ".join(x for x in (p["service"], p["product"], p["version"]) if x)
            lines.append(f"{p['port']}/{p['proto']} {p['state']} {svc}{ex}".rstrip())
            for sc in p.get("scripts", []):
                out = " ".join(sc["output"].split())[:200]
                lines.append(f"  script {sc['id']}: {out}")
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... {len(lines) - max_lines} more lines"]
    return "\n".join(lines) or "no hosts"


def summarize_nmap(data: dict, max_ports: int = 6) -> str:
    parts = []
    for h in data["hosts"]:
        if h["state"] != "up":
            continue
        op = [p for p in h["ports"] if p["state"] == "open"]
        if not op:
            parts.append(f"{h['ip']}: no open ports")
            continue
        desc = []
        for p in op[:max_ports]:
            bits = [str(p["port"]), p["service"], p["product"], _short_version(p["version"])]
            desc.append(" ".join(b for b in bits if b))
        more = f", and {len(op) - max_ports} more" if len(op) > max_ports else ""
        parts.append(f"{h['ip']}: {len(op)} open port{'s' if len(op) != 1 else ''}, " + ", ".join(desc) + more)
    return ". ".join(parts) + "." if parts else "No hosts up."


class NmapScan(BaseTool):
    name, risk = "nmap_scan", "network_active"
    schema = schema("nmap_scan", "Run an nmap scan from the Kali container against an in-scope target.", {
        "target": {"type": "string", "description": "IP, CIDR, range (172.30.0.1-20) or hostname."},
        "ports": {"type": "string", "description": "Optional port spec, e.g. 22,80,443 or 1-1000."},
        "profile": {"type": "string", "enum": list(PROFILES), "description": "Default quick."},
    }, ["target"])

    def plan(self, kw):
        target, urlport = normalize_target(str(kw.get("target", "")))
        if not target or target.startswith("-") or not _TARGET_RE.match(target):
            raise ToolError("invalid target")
        if ambiguous_ip(target):
            raise ToolError("ambiguous IP notation; write the address as a.b.c.d")
        prof = kw.get("profile") or "quick"
        if prof not in PROFILES:
            raise ToolError(f"unknown profile {prof}")
        ports = str(kw.get("ports") or "").strip()
        if urlport:
            ports = f"{ports},{urlport}" if ports else urlport
        if ports and not _PORTS_RE.match(ports):
            raise ToolError("invalid ports")
        flags = PROFILES[prof]
        if ports:
            flags = flags.replace("-F", "").replace("-p-", "") + f" -p {ports}"
        skipped = {}
        if self.scope.check_target(target).excluded:
            ov = self.scope.excluded_overlaps(target)
            if ov:
                skipped[target] = ov
                flags += " --exclude " + ",".join(ov)
        cmd = f"nmap {flags} -oX - {shlex.quote(target)}"
        return Plan(targets=[target], command=cmd, argv=kali_argv(self.cfg, cmd), timeout=self.timeout,
                    excluded_ok=skipped)

    def execute(self, kw, plan):
        p = run_process(plan.argv, plan.timeout)
        if p.returncode != 0 or p.aborted or p.timed_out:
            return self.finish(p)
        try:
            data = parse_nmap_xml(p.stdout)
        except ET.ParseError:
            return self.parse_failed(p, "nmap")
        summ = summarize_nmap(data)
        if plan.excluded_ok:
            (t, ov), = plan.excluded_ok.items()
            summ = f"Scanned {t}, skipped excluded {', '.join(ov)}. " + summ
        return self.finish(p, summ, data, render_nmap(data))
