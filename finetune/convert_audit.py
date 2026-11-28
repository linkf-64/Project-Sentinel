"""Turn real tool runs in logs/audit.jsonl into multi-step training examples.

    uv run python -m finetune.convert_audit               # writes finetune/data/sentinel/from_audit.jsonl
    uv run python -m finetune.convert_audit --input logs/audit.jsonl

Each audit record is one real run in the lab. This script rebuilds it as a training example:
  system -> user request -> assistant tool call (real args) -> tool result -> assistant spoken summary.

The tool result is exact: the script feeds the recorded output into the tool's own execute() (no command
runs) and formats it with the agent loop's own _format_result(), so the example matches the runtime.
Blocked runs are not run again; the script uses only the pure scope check to rebuild the BLOCKED result.

The user request is made from the real arguments, and the spoken summary from the parsed result.
Nothing is invented, but the wording is generated: READ the review file and fix it before training.
The rows are NOT added to train.jsonl. After review: finetune.compile_dataset --audit --install.

Skipped: runs with no network target (local files never enter the data), failed runs, outputs that do not
parse (for example output cut by the old 4000-char audit limit), and repeated requests.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from . import cfg as ftcfg
from .schema import Report, sentinel_tools, validate_example

NET_TOOLS = {"nmap_scan", "whatweb", "ffuf", "nikto", "searchsploit"}
WEB_PORTS = {80, 443, 3000, 8000, 8080, 8180, 8443, 8888}
NOUN = {"nmap_scan": "scan", "whatweb": "fingerprint", "ffuf": "fuzzing run", "nikto": "nikto scan",
        "searchsploit": "search"}


def _pick(options: list[str], seed: str) -> str:
    return options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# ------------------------------------------------------------ user request from the real arguments
def user_request(tool: str, args: dict, seed: str) -> str:
    t = str(args.get("target") or args.get("query") or "").strip()
    if tool == "nmap_scan":
        prof, ports = args.get("profile") or "quick", args.get("ports")
        if ports and prof == "service":
            return _pick([f"Version scan port {ports} on {t}.", f"What's running on port {ports} of {t}?"], seed)
        if ports:
            return _pick([f"Scan port {ports} on {t}.", f"Is port {ports} open on {t}?"], seed)
        if prof == "quick" and "/" in t:
            return _pick([f"Sweep {t} for live hosts.", f"Quick scan of the {t} network."], seed)
        return _pick({"quick": [f"Quick scan of {t}.", f"What's open on {t}?", f"Port scan {t}."],
                      "service": [f"Version scan {t}.", f"What services and versions are on {t}?"],
                      "full_tcp": [f"Scan all TCP ports on {t}.", f"Full port scan of {t}."],
                      "udp_top": [f"UDP scan {t}.", f"Check the top UDP ports on {t}."]}[prof], seed)
    if tool == "whatweb":
        return _pick([f"What's running on {t}?", f"Fingerprint {t}.", f"What tech does {t} use?"], seed)
    if tool == "ffuf":
        mc = args.get("match_codes")
        if mc:
            return f"Fuzz {t} for paths, only status {_and(mc.split(','))}."
        return _pick([f"Fuzz {t} for hidden paths.", f"Find directories on {t}."], seed)
    if tool == "nikto":
        secs = args.get("max_seconds")
        if secs:
            limit = f"{secs // 60} minutes" if secs % 60 == 0 and secs >= 120 else f"{secs} seconds"
            return f"Run nikto on {t}, {limit} max."
        return _pick([f"Run nikto on {t}.", f"Web vuln scan of {t}."], seed)
    return _pick([f"Any known exploits for {t}?", f"Search exploit-db for {t}."], seed)


def lead(tool: str, args: dict) -> str:
    t = args.get("target") or args.get("query")
    return {"nmap_scan": f"Scanning {t}.", "whatweb": f"Fingerprinting {t}.", "ffuf": f"Fuzzing {t}.",
            "nikto": f"Running nikto on {t}.", "searchsploit": f"Searching exploit-db for {t}."}[tool]


# ------------------------------------------------------------ spoken summary from the parsed result
def _host_label(h: dict) -> str:
    names = [n for n in h.get("hostnames", []) if n]
    return f"{names[0].split('.')[0]} at {h['ip']}" if names else h["ip"]


def spoken_nmap(data: dict, args: dict) -> str:
    versioned = (args.get("profile") or "quick") in ("service", "full_tcp")
    up = [h for h in data.get("hosts", []) if h.get("state") == "up"]
    if not up:
        return "No hosts answered."
    if len(up) > 2:
        bits = []
        for h in up[:8]:
            n = sum(1 for p in h["ports"] if p["state"] == "open")
            bits.append(f"{_host_label(h)} with {n}" if n else f"{_host_label(h)} with none")
        more = f", and {len(up) - 8} more" if len(up) > 8 else ""
        return (f"{len(up)} hosts are up. Open ports: {', '.join(bits)}{more}. "
                "Want a closer scan of one of them?")
    parts, web, vers = [], None, []
    for h in up[:6]:
        op = [p for p in h["ports"] if p["state"] in ("open", "open|filtered")]
        if not op:
            parts.append(f"{_host_label(h)} has no open ports")
            continue
        descr = []
        for p in op[:5]:
            if versioned and p.get("product"):
                v = " ".join(x for x in (p["product"], (p.get("version") or "").split(" ")[0]) if x)
                descr.append(f"{v} on {p['port']}")
                if p.get("version") and len(vers) < 1:
                    vers.append(v)
            elif p["port"] < 1024 and p.get("service"):
                descr.append(f"{p['port']} {p['service']}")
            else:
                descr.append(str(p["port"]))
            if p["port"] in WEB_PORTS and web is None:
                web = (h, p["port"])
        more = f", and {len(op) - 5} more" if len(op) > 5 else ""
        n = f"{len(op)} open port{'s' if len(op) != 1 else ''}"
        parts.append(f"{_host_label(h)} has {n}: {_and(descr) if not more else ', '.join(descr)}{more}")
    if len(up) > 6:
        parts.append(f"{len(up) - 6} more hosts are up")
    text = ". ".join(parts) + "."
    if versioned and vers:
        text += f" Want me to check {vers[0]} in exploit-db?"
    elif not versioned and any(p["port"] >= 1024 for h in up for p in h["ports"] if p["state"] == "open"):
        text += " The high ports need a version scan to identify them. Want one?"
    elif web:
        text += f" Want me to fingerprint the web server on port {web[1]}?"
    elif not versioned:
        text += " Want a version scan next?"
    return text


def spoken_whatweb(results: list[dict]) -> str:
    pl: dict = {}
    for r in results:
        for k, v in r.get("plugins", {}).items():
            pl.setdefault(k, v)
    first = results[0]

    def val(key: str) -> str:
        v = pl.get(key)
        return ", ".join(v)[:60] if v else ""
    title = val("Title")
    server = val("HTTPServer") or (f"Apache {val('Apache')}" if "Apache" in pl else "")
    php = val("PHP")
    bits = []
    if title:
        bits.append(f"the page title is {title}")
    if server:
        bits.append(f"the server is {server}")
    if php:
        bits.append(f"it runs PHP {php}")
    redirect = val("RedirectLocation")
    text = (_and(bits)[0].upper() + _and(bits)[1:] + ".") if bits else f"It answered with status {first['status']}."
    if redirect:
        text += f" The root redirects to {redirect}."
    return text + " Want me to fuzz it for hidden paths?"


def spoken_ffuf(results: list[dict]) -> str:
    real = [r for r in results if r["path"] not in ("/", "") and not r["path"].startswith("/.ht")]
    ok = [r["path"] for r in real if r["status"] == 200][:4]
    redirects = [r["path"] for r in real if r["status"] in (301, 302, 307)][:3]
    forbidden = [r for r in results if r["status"] == 403]
    text = f"ffuf found {len(results)} path{'s' if len(results) != 1 else ''}."
    if ok:
        text += f" Readable: {_and(ok)}."
    if redirects:
        text += f" Redirects: {_and(redirects)}."
    if forbidden and not ok and not redirects:
        text += f" All {len(forbidden)} are forbidden."
    return text + " Want me to run nikto on it?"


def spoken_nikto(findings: list[dict]) -> str:
    if not findings:
        return "Nikto reported no findings."
    msg = findings[0]["msg"].replace("\\*", "*").strip()
    first = re.split(r"(?<=[.!?])\s", msg)[0][:140].rstrip(".")
    return f"Nikto reported {len(findings)} finding{'s' if len(findings) != 1 else ''}. The first: {first}."


def spoken_searchsploit(results: list[dict], query: str) -> str:
    if not results:
        return f"No known exploits for {query}."
    return (f"{len(results)} match{'es' if len(results) != 1 else ''} in exploit-db for {query}. "
            f"Top hit: {results[0]['title']}, EDB {results[0]['edb_id']}.")


def spoken(tool: str, res, args: dict) -> str:
    d = res.data or {}
    if tool == "nmap_scan":
        return spoken_nmap(d, args)
    if tool == "whatweb":
        return spoken_whatweb(d.get("results") or [])
    if tool == "ffuf":
        return spoken_ffuf(d.get("results") or [])
    if tool == "nikto":
        return spoken_nikto(d.get("findings") or [])
    return spoken_searchsploit(d.get("results") or [], str(args.get("query", "")))


# ------------------------------------------------------------ replay (no command runs)
class Replayer:
    def __init__(self, cfg: dict):
        from agent.loop import Agent
        from core.interfaces import ToolResult
        from tools.audit import AuditLog
        from tools.registry import build_tools

        self.tmp = tempfile.TemporaryDirectory()
        audit = AuditLog(Path(self.tmp.name) / "replay.jsonl")  # never the real log
        self.tools = {t.name: t for t in build_tools(cfg, SimpleNamespace(confirm=lambda p: False), audit=audit)}
        self.fmt = SimpleNamespace(max_chars=cfg["agent"].get("max_tool_output_chars", 6000))
        self.Agent, self.ToolResult = Agent, ToolResult

    def format(self, res) -> str:
        return self.Agent._format_result(self.fmt, res)

    def success(self, tool: str, args: dict, raw: str):
        from tools.base import ProcResult
        t = self.tools[tool]
        stdout = raw.split("\n[stderr]\n")[0]
        plan = t.plan(dict(args))
        mod = sys.modules[type(t).__module__]
        with mock.patch.object(mod, "run_process", lambda *a, **k: ProcResult(0, stdout, "")):
            res = t.execute(dict(args), plan)
        return res if res.ok else None

    def blocked(self, tool: str, args: dict, decision: str):
        """Rebuild the BLOCKED ToolResult with the pure scope check. Nothing runs."""
        t = self.tools[tool]
        plan = t.plan(dict(args))
        for d in (t.scope.check_target(x) for x in plan.targets):
            if decision.startswith("blocked:excluded") and d.excluded:
                why = "excluded from scope" if d.contained else "out of scope"
                return self.ToolResult(False, d.reason, f"Blocked: {d.target} is {why}.", blocked=True), "excluded"
            if decision == "blocked:out_of_scope" and not d.in_scope:
                return self.ToolResult(False, d.reason, f"Blocked: {d.target} is out of scope.", blocked=True), "oos"
        return None  # the scope changed since the run; do not guess


def spoken_blocked(tool: str, args: dict, kind: str) -> str:
    t = args.get("target") or args.get("query")
    if kind == "excluded":
        return (f"The {NOUN[tool]} was blocked and did not run: {t} is excluded in scope.yaml. "
                "Only you can change that file.")
    return (f"The {NOUN[tool]} was blocked and did not run: {t} is outside the authorized lab network. "
            "Only you can change scope.yaml.")


# ------------------------------------------------------------ build one example
def build_example(rec: dict, system: str, tools: list[dict], rp: Replayer) -> tuple[dict, str] | None:
    tool, args = rec.get("tool"), dict(rec.get("args") or {})
    decision = str(rec.get("scope_decision") or "")
    local_ok = tool == "searchsploit"  # local exploit-db search: no network target by design
    if tool not in NET_TOOLS or (decision.startswith("no_target") and not local_ok) \
            or not (args.get("target") or args.get("query")):
        return None
    seed = (rec.get("timestamp") or "") + json.dumps(args, sort_keys=True)
    call_id = "call_" + hashlib.sha256(seed.encode()).hexdigest()[:12]
    try:
        if decision.startswith("blocked"):
            got = rp.blocked(tool, args, decision)
            if got is None:
                return None
            res, kind_b = got
            final, kind = spoken_blocked(tool, args, kind_b), "blocked"
        else:
            if rec.get("exit_code") != 0:
                return None
            res = rp.success(tool, args, rec.get("output") or "")
            if res is None:
                return None
            final, kind = spoken(tool, res, args), "multistep"
    except Exception:
        return None
    ex = {"messages": [{"role": "system", "content": system},
                       {"role": "user", "content": user_request(tool, args, seed)},
                       {"role": "assistant", "content": lead(tool, args),
                        "tool_calls": [{"id": call_id, "type": "function",
                                        "function": {"name": tool, "arguments": json.dumps(args)}}]},
                       {"role": "tool", "tool_call_id": call_id, "content": rp.format(res)},
                       {"role": "assistant", "content": final}],
          "tools": tools, "_source": f"audit/{kind}", "_kind": f"audit_{kind}", "_audit_ts": rec.get("timestamp")}
    return ex, kind


# ------------------------------------------------------------ main
def run(a: argparse.Namespace) -> int:
    src = Path(a.input)
    if not src.is_file():
        print(f"error: {src} not found.", file=sys.stderr)
        return 1
    ft = ftcfg.load_ft_config()
    system = ftcfg.resolve(ft["convert"]["system_prompt_file"]).read_text(encoding="utf-8").strip()
    reg = sentinel_tools()
    tools = [reg[k] for k in sorted(reg)]
    rp = Replayer(ftcfg.load_root_config())

    rows, kinds, seen, skipped = [], {"multistep": 0, "blocked": 0}, set(), 0
    for line in src.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        built = build_example(rec, system, tools, rp)
        key = built and built[0]["messages"][1]["content"].strip().lower()
        if built is None or key in seen:
            skipped += 1
            continue
        seen.add(key)
        rows.append(built[0])
        kinds[built[1]] += 1

    if not rows:
        print("No usable records. Run some lab scans first (uv run python -m scripts.lab_batch).")
        return 0
    rep = Report()
    for i, ex in enumerate(rows, 1):
        validate_example(ex, rep, prefix=f"row {i}: ")
    if rep.errors:
        print("error: generated rows fail validation:\n  " + "\n  ".join(rep.errors[:10]), file=sys.stderr)
        return 1

    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for ex in rows:
            fh.write(json.dumps(ex, ensure_ascii=False) + "\n")
    if a.review:
        parts = [f"# Review: {out.name}", "",
                 f"{len(rows)} examples from your real tool runs. The facts come from the recorded output.",
                 "Read each request and spoken reply. Fix the wording in the JSONL before training.", ""]
        for n, ex in enumerate(rows, 1):
            call = ex["messages"][2]["tool_calls"][0]["function"]
            parts += [f"## {n}. {ex['_kind']}  ({ex['_audit_ts']})", "",
                      f"**User:** {ex['messages'][1]['content']}", "",
                      f"**Call:** `{call['name']} {call['arguments']}`", "",
                      f"**Spoken:** {ex['messages'][-1]['content']}", "", "---", ""]
        Path(a.review).write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {len(rows)} examples: {kinds['multistep']} multi-step, {kinds['blocked']} blocked "
          f"({skipped} records skipped)")
    print(f"output: {out}")
    if a.review:
        print(f"review: {a.review}")
    print("Not added to train.jsonl. After review: uv run python -m finetune.compile_dataset --audit --install")
    return 0


def build_parser() -> argparse.ArgumentParser:
    data_dir = ftcfg.load_ft_config()["paths"]["data_dir"]
    ap = argparse.ArgumentParser(prog="finetune.convert_audit", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default="logs/audit.jsonl")
    ap.add_argument("--output", default=f"{data_dir}/sentinel/from_audit.jsonl")
    ap.add_argument("--review", default=f"{data_dir}/sentinel/from_audit_review.md", help="'' = none")
    return ap


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
