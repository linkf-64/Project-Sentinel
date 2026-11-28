"""Run a batch of recon tools against the Docker lab through Sentinel's real tool layer.

    uv run python -m scripts.lab_batch            # all steps
    uv run python -m scripts.lab_batch --dry-run  # print the plan only

Every run goes through the scope check and is written to logs/audit.jsonl, the same as a voice command.
Then `uv run python -m finetune.convert_audit` turns the runs into training examples.

Safety:
- Targets are the lab (172.30.0.0/24, *.lab.local) only. A few out-of-scope targets are included on purpose,
  to record real "blocked" decisions. The tool layer blocks them before any packet is sent.
- The confirmer always answers "no", so nothing out of scope or destructive can run.
- Recon only: nmap, whatweb, ffuf, nikto, searchsploit. No exploits.
"""
from __future__ import annotations

import argparse
import sys
import time

from core.config import load_config
from tools.nmap import parse_nmap_xml
from tools.registry import build_tools


class AlwaysNo:
    def confirm(self, prompt: str) -> bool:  # noqa: D401
        print(f"    confirmer: declined ({prompt[:80]})")
        return False


PLAN: list[tuple[str, dict]] = [
    # host discovery and quick scans
    ("nmap_scan", {"target": "172.30.0.0/24", "profile": "quick"}),
    ("nmap_scan", {"target": "juice.lab.local", "profile": "quick"}),
    ("nmap_scan", {"target": "172.30.0.12", "profile": "quick"}),
    ("nmap_scan", {"target": "172.30.0.13", "profile": "quick"}),
    # service and port scans
    ("nmap_scan", {"target": "msf2.lab.local", "profile": "service"}),
    ("nmap_scan", {"target": "172.30.0.10", "profile": "service", "ports": "3000"}),
    ("nmap_scan", {"target": "dvwa.lab.local", "profile": "service", "ports": "80"}),
    ("nmap_scan", {"target": "172.30.0.13", "profile": "full_tcp"}),
    ("nmap_scan", {"target": "172.30.0.11", "profile": "full_tcp"}),
    ("nmap_scan", {"target": "172.30.0.12", "profile": "udp_top"}),
    # web fingerprint
    ("whatweb", {"target": "http://juice.lab.local:3000"}),
    ("whatweb", {"target": "http://172.30.0.12"}),
    ("whatweb", {"target": "http://dvwa.lab.local/login.php"}),
    # content discovery and web scans
    ("ffuf", {"target": "http://172.30.0.12"}),
    ("ffuf", {"target": "http://dvwa.lab.local", "match_codes": "200,301,302"}),
    ("nikto", {"target": "http://172.30.0.12", "max_seconds": 120}),
    ("nikto", {"target": "http://juice.lab.local:3000", "max_seconds": 120}),
    # out of scope on purpose: blocked before any traffic
    ("nmap_scan", {"target": "192.0.2.10", "profile": "quick"}),
    ("whatweb", {"target": "http://198.51.100.7"}),
    ("nikto", {"target": "http://1.1.1.1"}),
    ("nmap_scan", {"target": "172.30.0.1", "profile": "service"}),
]


def exploit_queries(xml: str, limit: int = 6) -> list[str]:
    """searchsploit queries from the products and versions that the real msf2 scan found."""
    out: list[str] = []
    for h in parse_nmap_xml(xml)["hosts"]:
        for p in h["ports"]:
            prod, ver = p.get("product", ""), p.get("version", "")
            if p["state"] != "open" or not prod or not ver:
                continue
            q = f"{prod.split()[0]} {ver.split()[0]}".lower()
            if q not in out:
                out.append(q)
    return out[:limit]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.lab_batch", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    if a.dry_run:
        for name, args in PLAN:
            print(f"{name} {args}")
        print("searchsploit: queries from the msf2 service scan")
        return 0

    cfg = load_config()
    tools = {t.name: t for t in build_tools(cfg, AlwaysNo())}
    msf2_xml = ""
    t_all = time.monotonic()
    for n, (name, args) in enumerate(PLAN, 1):
        t0 = time.monotonic()
        res = tools[name].run(**args)
        state = "BLOCKED" if res.blocked else ("ok" if res.ok else "failed")
        print(f"[{n:2d}/{len(PLAN)}] {name} {args} -> {state} in {time.monotonic() - t0:.1f}s: {res.summary[:110]}",
              flush=True)
        if name == "nmap_scan" and args.get("target") == "msf2.lab.local" and res.ok:
            msf2_xml = (res.data or {}).get("raw", "")

    for q in exploit_queries(msf2_xml):
        res = tools["searchsploit"].run(query=q)
        print(f"[ss] searchsploit {q!r} -> {'ok' if res.ok else 'failed'}: {res.summary[:110]}", flush=True)

    print(f"done in {time.monotonic() - t_all:.0f}s. Next: uv run python -m finetune.convert_audit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
