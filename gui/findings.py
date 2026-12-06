"""Qt-free helpers for the tool cards and the Kali scope panel.

- read_audit_record(): the activity-log entry for a tool run that just ended (output, exit code, time, scope)
- parse_findings(): short findings pulled from tool output (nmap ports, nikto items, ffuf hits, ...)
- targets_from_args(): the hosts a tool call aimed at
- load_scope(): the parts of scope.yaml the radar draws
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

TARGET_KEYS = ("target", "targets", "host", "hosts", "url", "ip", "domain", "address")


def _host(value: str) -> str:
    v = value.strip()
    if not v:
        return ""
    if "://" in v:
        try:
            return urlparse(v).hostname or ""
        except ValueError:  # e.g. "http://[::1"
            return ""
    v = v.split("/", 1)[0] if not re.match(r"^\d{1,3}(\.\d{1,3}){3}/\d{1,2}$", v) else v
    if v.count(":") == 1:  # host:port
        v = v.split(":", 1)[0]
    return v


def targets_from_args(args) -> list[str]:
    """Hosts, IPs or CIDRs a tool call aimed at, from its arguments."""
    if not isinstance(args, dict):
        return []
    out: list[str] = []
    for key in TARGET_KEYS:
        val = args.get(key)
        vals = val if isinstance(val, (list, tuple)) else [val]
        for v in vals:
            if isinstance(v, str):
                for part in re.split(r"[,\s]+", v):
                    h = _host(part)
                    if h and h not in out:
                        out.append(h)
    return out


def scope_kind(decision: str | None) -> str:
    """Activity-log scope_decision -> 'in' | 'out' | 'excluded' | 'none'."""
    d = (decision or "").lower()
    if "excluded" in d and "skipped" not in d:
        return "excluded"
    if "out_of_scope" in d:
        return "out"
    if d.startswith("in_scope"):
        return "in"
    return "none"


def read_audit_record(path: str | Path, tool: str, args: dict | None = None, tail_bytes: int = 512_000) -> dict | None:
    """The newest activity-log record for `tool` (preferring one whose args match). None if not found."""
    p = Path(path)
    try:
        size = p.stat().st_size
        with p.open("rb") as f:
            f.seek(max(0, size - tail_bytes))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    fallback = None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue  # first line of the tail may be cut
        if rec.get("tool") != tool:
            continue
        if args is None or rec.get("args") == args:
            return rec
        if fallback is None:
            fallback = rec
    return fallback


_NIKTO_SKIP = re.compile(
    r"^(Target (IP|Hostname|Port|Host)|Start Time|End Time|Server:|SSL Info|Platform"
    r"|\d+ requests?:|\d+ host\(s\) tested)",
    re.I,
)


def _sev_for(text: str) -> str:
    t = text.lower()
    if any(
        k in t
        for k in (
            "directory indexing",
            "directory listing",
            "cve-",
            "osvdb",
            "backdoor",
            "default credentials",
            "default password",
            "remote code",
            "sql injection",
            "/admin",
        )
    ):
        return "Medium"
    return "Low"


def parse_findings(tool: str, output: str, args: dict | None = None) -> list[dict]:
    """Findings as dicts: {"sev": Info|Low|Medium, "text": str, "chip": short label}. Best effort, never raises."""
    try:
        return _parse(tool, output or "", args or {})
    except Exception:  # noqa: BLE001  (display only)
        return []


def _parse(tool: str, out: str, args: dict) -> list[dict]:
    host = (targets_from_args(args) or [""])[0]
    if tool == "nmap_scan":
        res: list[dict] = []
        ports = re.findall(r"^(\d+)/(tcp|udp)\s+open\s+(\S+)(.*)$", out, re.M)
        if ports:
            names = ", ".join(f"{p} {s}" for p, _proto, s, _rest in ports[:8])
            where = f" on {host}" if host else ""
            res.append(
                {
                    "sev": "Info",
                    "text": f"{len(ports)} open port{'s' if len(ports) != 1 else ''}{where}: {names}",
                    "chip": f"{len(ports)} open ports",
                }
            )
        for p, proto, s, _rest in ports[:6]:
            res.append({"sev": "Info", "text": "", "chip": f"{p}/{proto} {s}", "chip_only": True})
        return res
    if tool == "nikto":
        res = []
        for line in out.splitlines():
            m = re.match(r"^\+\s+(.*)$", line.strip())
            if not m:
                continue
            item = m.group(1).strip()
            if _NIKTO_SKIP.match(item):
                continue
            item = re.sub(r"^(/[^\s:]*):\s*", r"\1: ", item)
            short = item.split(":", 1)[0] if item.startswith("/") and len(item.split(":", 1)[0]) < 28 else item[:28]
            res.append({"sev": _sev_for(item), "text": item.rstrip("."), "chip": short})
        return res[:12]
    if tool == "ffuf":
        hits = re.findall(r"^(\S+)\s+\[Status:\s*(\d+)", out, re.M)
        return [{"sev": "Info", "text": f"Found /{h.lstrip('/')} (HTTP {code})", "chip": f"/{h.lstrip('/')} {code}"}
                for h, code in hits[:12]]
    if tool == "searchsploit":
        rows = [
            r.split("|")[0].strip() for r in out.splitlines() if "|" in r and not r.startswith(("-", " Exploit Title"))
        ]
        rows = [r for r in rows if r and not r.lower().startswith("exploit title")]
        return [{"sev": "Medium", "text": f"Exploit-DB: {r}", "chip": r[:28]} for r in rows[:8]]
    if tool == "whatweb":
        line = next((ln for ln in out.splitlines() if "[" in ln), "")
        techs = re.findall(r"([A-Za-z][\w.\- ]+)\[", line)
        if techs:
            return [{"sev": "Info", "text": "Tech: " + ", ".join(t.strip() for t in techs[:8]), "chip": t.strip()[:28]}
                    for t in techs[:1]] + [{"sev": "Info", "text": "", "chip": t.strip()[:28], "chip_only": True}
                                           for t in techs[1:5]]
    return []


def load_scope(text: str) -> dict:
    """{"engagement", "cidrs", "domains", "excluded"} from scope.yaml text; empty lists when unreadable."""
    out = {"engagement": "", "cidrs": [], "domains": [], "excluded": []}
    try:
        import yaml
        d = yaml.safe_load(text) or {}
    except Exception:  # noqa: BLE001
        return out
    if not isinstance(d, dict):
        return out
    auth = d.get("authorized_targets") or {}
    out["engagement"] = str(d.get("engagement") or "")
    out["cidrs"] = [str(x) for x in (auth.get("cidrs") or [])]
    out["domains"] = [str(x) for x in (auth.get("domains") or [])]
    out["excluded"] = [str(x) for x in (d.get("excluded") or [])]
    return out
