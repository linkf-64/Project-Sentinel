"""cve_search: find CVEs by product and version from the official NVD API (public, no key).

Read-only internet. Obeys tools.internet.enabled. Output text is marked as untrusted.
For the full record of one CVE, use cve_info.
"""
from __future__ import annotations

import httpx

from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, schema
from tools.internet import UNTRUSTED, net_cfg

API = "https://services.nvd.nist.gov/rest/json/cves/2.0"


class CveSearch(BaseTool):
    name, risk = "cve_search", "read"
    plugin = True
    schema = schema("cve_search", "Find CVEs for a product by keyword, newest first. Example query: "
                    "'vsftpd 2.3.4'. Returns CVE ids, CVSS and a short description. For one CVE's full "
                    "record use cve_info.",
                    {"query": {"type": "string", "description": "Product and version words."},
                     "max_results": {"type": "integer", "description": "1-10 (default 5)."}}, ["query"])

    http = None  # injectable httpx.Client for tests

    def plan(self, kw):
        if not net_cfg(self.cfg).get("enabled", True):
            raise ToolError("internet access is disabled in config.yaml (tools.internet.enabled)")
        q = str(kw.get("query", "")).strip()
        if not q:
            raise ToolError("missing query")
        if len(q) > 200:
            raise ToolError("query is too long (max 200 characters)")
        return Plan(command=f"NVD keyword search {q!r}")

    def execute(self, kw, plan):
        q = str(kw["query"]).strip()
        n = max(1, min(10, int(kw.get("max_results") or 5)))
        nc = net_cfg(self.cfg)
        c = self.http or httpx.Client(timeout=float(nc["timeout_s"]), headers={"User-Agent": nc["user_agent"]})
        try:
            r = c.get(API, params={"keywordSearch": q, "resultsPerPage": 20})
        except httpx.HTTPError as e:
            raise ToolError(f"NVD is not reachable: {e}") from None
        if r.status_code == 403:
            raise ToolError("NVD rate-limited the request (HTTP 403); wait a minute and try again")
        if r.status_code != 200:
            raise ToolError(f"NVD answered HTTP {r.status_code}")
        vulns = (r.json() or {}).get("vulnerabilities") or []
        rows = [summarize(v.get("cve") or {}) for v in vulns[:n]]
        if not rows:
            return ToolResult(True, f"No CVEs found for {q!r}.", "No CVEs found.", {"exit_code": 0})
        head = f"{UNTRUSTED}\n{len(rows)} of {len(vulns)} results for {q!r} (newest first):"
        return ToolResult(True, head + "\n\n" + "\n\n".join(rows), f"Found {len(rows)} CVEs for {q}.",
                          {"exit_code": 0})


def _score(cve: dict) -> str:
    for ver in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        for m in (cve.get("metrics") or {}).get(ver) or []:
            d = m.get("cvssData") or {}
            if d.get("baseScore") is not None:
                return f"CVSS {d['baseScore']} {d.get('baseSeverity') or m.get('baseSeverity') or ''}".strip()
    return "CVSS not given"


def summarize(cve: dict) -> str:
    cid = cve.get("id", "?")
    pub = str(cve.get("published", ""))[:10]
    desc = next((d.get("value") for d in cve.get("descriptions") or [] if d.get("lang") == "en"), "")
    return f"{cid} ({pub}) {_score(cve)}\n  {desc[:300]}"
