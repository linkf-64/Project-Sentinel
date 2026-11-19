"""Audit log viewer for logs/audit.jsonl.

Usage:
  uv run python scripts/audit_view.py                     # last 20 entries as a table
  uv run python scripts/audit_view.py -n 0                # all entries
  uv run python scripts/audit_view.py --tool nmap_scan --since 2026-11-19
  uv run python scripts/audit_view.py --blocked           # blocked / out-of-scope only
  uv run python scripts/audit_view.py --target dvwa       # args or command contain "dvwa"
  uv run python scripts/audit_view.py --show 3            # full detail of row #3
  uv run python scripts/audit_view.py --markdown > reports/activity.md
  uv run python scripts/audit_view.py --stats
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]


def default_log_path() -> Path:
    try:
        sys.path.insert(0, str(ROOT))
        from core.config import load_config

        return ROOT / load_config()["tools"]["audit_log"]
    except Exception:
        return ROOT / "logs" / "audit.jsonl"


def load_entries(path: Path) -> tuple[list[dict], int]:
    """Return (entries, number_of_bad_lines). Each entry gets a 1-based '_n'."""
    entries: list[dict] = []
    bad = 0
    if not path.exists():
        return entries, bad
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if not isinstance(e, dict):
                bad += 1
                continue
            e["_n"] = len(entries) + 1
            entries.append(e)
    return entries, bad


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def status(e: dict) -> str:
    decision = str(e.get("scope_decision") or "")
    if decision.startswith("blocked"):
        return "BLOCKED"
    if e.get("confirmed") is False:
        return "DECLINED"
    code = e.get("exit_code")
    if code is None:
        return "-"
    return "ok" if code == 0 else f"exit {code}"


def is_blocked(e: dict) -> bool:
    decision = str(e.get("scope_decision") or "")
    return decision.startswith("blocked") or "out_of_scope" in decision or e.get("confirmed") is False


def filter_entries(entries: Iterable[dict], tool: str | None = None, since: str | None = None,
                   until: str | None = None, blocked: bool = False, target: str | None = None,
                   risk: str | None = None) -> list[dict]:
    since_dt = parse_ts(since)
    until_dt = parse_ts(until)
    out = []
    for e in entries:
        if tool and e.get("tool") != tool:
            continue
        if risk and e.get("risk") != risk:
            continue
        if blocked and not is_blocked(e):
            continue
        ts = parse_ts(e.get("timestamp"))
        if since_dt and (ts is None or ts < since_dt):
            continue
        if until_dt and (ts is None or ts > until_dt):
            continue
        if target:
            hay = (json.dumps(e.get("args", {})) + " " + str(e.get("command") or "")).lower()
            if target.lower() not in hay:
                continue
        out.append(e)
    return out


def short_args(args: object, limit: int = 60) -> str:
    if isinstance(args, dict):
        text = ", ".join(f"{k}={v}" for k, v in args.items())
    else:
        text = str(args)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def local_time(value: str | None) -> str:
    ts = parse_ts(value)
    return ts.astimezone().strftime("%Y-%m-%d %H:%M:%S") if ts else str(value or "-")


def print_table(entries: list[dict]) -> None:
    from rich.console import Console
    from rich.table import Table

    t = Table(show_lines=False, header_style="bold")
    for col in ("#", "time", "tool", "risk", "args", "scope", "status", "secs"):
        t.add_column(col, overflow="fold")
    for e in entries:
        st = status(e)
        style = "red" if st in ("BLOCKED", "DECLINED") else ("yellow" if st.startswith("exit") else "")
        dur = e.get("duration_s")
        t.add_row(str(e["_n"]), local_time(e.get("timestamp")), str(e.get("tool", "-")),
                  str(e.get("risk", "-")), short_args(e.get("args", {})),
                  str(e.get("scope_decision") or "-"), st,
                  f"{dur:.1f}" if isinstance(dur, (int, float)) else "-", style=style)
    Console().print(t)


def print_detail(e: dict) -> None:
    from rich.console import Console

    c = Console()
    c.print(f"[bold]Entry #{e['_n']}[/]  {local_time(e.get('timestamp'))}")
    for key in ("tool", "risk", "scope_decision", "confirmed", "exit_code", "duration_s", "command"):
        c.print(f"[bold]{key}:[/] {e.get(key)}", markup=True, highlight=False)
    c.print("[bold]args:[/]", json.dumps(e.get("args", {}), indent=2), highlight=False)
    c.print(f"[bold]output_sha256:[/] {e.get('output_sha256', '-')}")
    c.print("[bold]output:[/]")
    c.print(str(e.get("output") or ""), markup=False, highlight=False)


def to_markdown(entries: list[dict], title: str = "Sentinel activity log") -> str:
    lines = [f"# {title}", "",
             f"Generated {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}. {len(entries)} entries.", "",
             "| # | Time | Tool | Risk | Arguments | Scope | Status | Command |",
             "|---|---|---|---|---|---|---|---|"]

    def cell(v: object) -> str:
        return str(v if v is not None else "-").replace("|", "\\|").replace("\n", " ")

    for e in entries:
        lines.append("| " + " | ".join(cell(x) for x in (
            e["_n"], local_time(e.get("timestamp")), e.get("tool"), e.get("risk"),
            short_args(e.get("args", {}), 80), e.get("scope_decision"), status(e),
            f"`{e.get('command')}`" if e.get("command") else "-")) + " |")
    return "\n".join(lines) + "\n"


def stats(entries: list[dict]) -> str:
    by_tool = Counter(str(e.get("tool")) for e in entries)
    by_status = Counter(status(e) for e in entries)
    out = [f"entries: {len(entries)}"]
    if entries:
        out.append(f"first: {local_time(entries[0].get('timestamp'))}")
        out.append(f"last:  {local_time(entries[-1].get('timestamp'))}")
    out.append("by tool:   " + ", ".join(f"{k}={v}" for k, v in by_tool.most_common()))
    out.append("by status: " + ", ".join(f"{k}={v}" for k, v in by_status.most_common()))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="View the Sentinel audit log")
    ap.add_argument("--log", type=Path, help="path to audit.jsonl (default from config.yaml)")
    ap.add_argument("-n", "--last", type=int, default=20, help="show the last N entries (0 = all)")
    ap.add_argument("--tool", help="only this tool name, e.g. nmap_scan")
    ap.add_argument("--risk", choices=["read", "write", "network_active", "destructive"])
    ap.add_argument("--since", help="ISO date/time, e.g. 2026-11-19 or 2026-11-19T10:00")
    ap.add_argument("--until", help="ISO date/time")
    ap.add_argument("--blocked", action="store_true", help="only blocked, out-of-scope or declined")
    ap.add_argument("--target", help="substring to match in args or command")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--show", type=int, metavar="N", help="full detail of entry #N")
    g.add_argument("--markdown", action="store_true", help="print a Markdown table (for reports)")
    g.add_argument("--json", action="store_true", help="print matching entries as JSON lines")
    g.add_argument("--stats", action="store_true", help="print counts by tool and status")
    a = ap.parse_args(argv)

    path = a.log or default_log_path()
    entries, bad = load_entries(path)
    if bad:
        print(f"warning: skipped {bad} unreadable line(s) in {path}", file=sys.stderr)

    if a.show is not None:
        match = [e for e in entries if e["_n"] == a.show]
        if not match:
            print(f"no entry #{a.show} (log has {len(entries)})", file=sys.stderr)
            return 1
        print_detail(match[0])
        return 0

    sel = filter_entries(entries, a.tool, a.since, a.until, a.blocked, a.target, a.risk)
    if a.last and not (a.markdown or a.stats):
        sel = sel[-a.last:]

    if a.stats:
        print(stats(sel))
    elif a.markdown:
        sys.stdout.write(to_markdown(sel))
    elif a.json:
        for e in sel:
            print(json.dumps({k: v for k, v in e.items() if k != "_n"}))
    elif not sel:
        print(f"no matching entries in {path}")
    else:
        print_table(sel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
