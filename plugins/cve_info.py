"""cve_info: facts about one CVE from the official CVE.org record (public API, no key).

Gives the model exact data (description, CVSS, affected products, references) instead of its memory.
Read-only internet; obeys tools.internet.enabled; text is marked as untrusted.
"""
from __future__ import annotations

import re

import httpx

from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, schema
from tools.internet import UNTRUSTED, net_cfg

API = "https://cveawg.mitre.org/api/cve/{id}"
CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,7}$", re.I)


class CveInfo(BaseTool):
    name, risk = "cve_info", "read"
    schema = schema("cve_info", "Official CVE.org record of a CVE: description, CVSS, affected versions. "
                    "Use it before you state CVE details.",
                    {"cve_id": {"type": "string", "description": "CVE-YYYY-NNNN"}}, ["cve_id"])

    http = None  # injectable httpx.Client for tests

    def plan(self, kw):
        if not net_cfg(self.cfg).get("enabled", True):
            raise ToolError("internet access is disabled in config.yaml (tools.internet.enabled)")
        cid = str(kw.get("cve_id", "")).strip().upper()
        if not CVE_RE.match(cid):
            raise ToolError("cve_id must look like CVE-2021-44228")
        return Plan(command=f"GET {API.format(id=cid)}")

    def execute(self, kw, plan):
        cid = str(kw["cve_id"]).strip().upper()
        nc = net_cfg(self.cfg)
        c = self.http or httpx.Client(timeout=float(nc["timeout_s"]), headers={"User-Agent": nc["user_agent"]})
        try:
            r = c.get(API.format(id=cid))
        except httpx.HTTPError as e:
            raise ToolError(f"CVE.org is not reachable: {e}") from None
        if r.status_code == 404:
            return ToolResult(False, f"{cid} was not found at CVE.org.", f"{cid} not found", {"exit_code": 1})
        if r.status_code != 200:
            raise ToolError(f"CVE.org answered HTTP {r.status_code}")
        return ToolResult(True, f"{UNTRUSTED}\n{summarize(r.json())}", cid, {"exit_code": 0})


def summarize(rec: dict) -> str:
    meta = rec.get("cveMetadata") or {}
    cna = (rec.get("containers") or {}).get("cna") or {}
    adp = (rec.get("containers") or {}).get("adp") or []
    lines = [f"{meta.get('cveId')} ({meta.get('state')}), published {str(meta.get('datePublished', ''))[:10]}"]
    if cna.get("title"):
        lines.append(f"Title: {cna['title']}")
    desc = next((d.get("value") for d in cna.get("descriptions") or [] if str(d.get("lang", "")).startswith("en")), "")
    if desc:
        lines.append(f"Description: {desc[:1200]}")
    if meta.get("state") == "REJECTED":
        rej = next((d.get("value") for d in cna.get("rejectedReasons") or []), "")
        lines.append(f"Rejected: {rej[:400]}")
    scores = []
    for m in (cna.get("metrics") or []) + [m for a in adp for m in a.get("metrics") or []]:
        for k, v in m.items():
            if k.startswith("cvss") and isinstance(v, dict) and v.get("baseScore") is not None:
                scores.append(f"{k} {v.get('baseScore')} {v.get('baseSeverity', '')} ({v.get('vectorString', '')})")
    lines.append("CVSS: " + ("; ".join(dict.fromkeys(scores)) if scores else "not given"))
    cwes = {d.get("cweId") or d.get("description") for p in cna.get("problemTypes") or []
            for d in p.get("descriptions") or []}
    if cwes - {None}:
        lines.append("Weakness: " + ", ".join(sorted(c for c in cwes if c)))
    aff = []
    for a in (cna.get("affected") or [])[:8]:
        vers = []
        for v in (a.get("versions") or [])[:4]:
            s = v.get("version", "")
            if v.get("lessThan"):
                s += f" to <{v['lessThan']}"
            elif v.get("lessThanOrEqual"):
                s += f" to <={v['lessThanOrEqual']}"
            vers.append(f"{s} ({v.get('status', '')})")
        aff.append(f"{a.get('vendor', '?')} {a.get('product', '?')}: {', '.join(vers) or 'versions not given'}")
    if aff:
        lines.append("Affected: " + "; ".join(aff))
    refs = [r.get("url") for r in cna.get("references") or [] if r.get("url")][:6]
    if refs:
        lines.append("References: " + " ".join(refs))
    return "\n".join(lines)
