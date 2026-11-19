"""Memory CLI: uv run python -m memory.cli {reindex [--full]|search Q|stats|history list}"""
from __future__ import annotations

import argparse
import time

from .history import History
from .rag import NotesIndex


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="memory.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reindex")
    r.add_argument("--full", action="store_true")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("-k", type=int)
    sub.add_parser("stats")
    h = sub.add_parser("history")
    h.add_argument("action", choices=["list"])
    a = ap.parse_args(argv)

    if a.cmd == "reindex":
        t = time.perf_counter()
        st = NotesIndex().reindex(full=a.full)
        print(f"{st} in {time.perf_counter() - t:.2f}s")
    elif a.cmd == "search":
        idx = NotesIndex()
        t = time.perf_counter()
        hits = idx.search(a.query, a.k)
        dt = time.perf_counter() - t
        if not hits:
            print("No results (is the index empty? run: uv run python -m memory.cli reindex)")
        for i, x in enumerate(hits, 1):
            print(f"[{i}] {x.citation}  score={x.score:.3f}\n{x.snippet.strip()[:400]}\n")
        print(f"({dt * 1000:.0f} ms)")
    elif a.cmd == "stats":
        for k, v in NotesIndex().stats().items():
            print(f"{k}: {v}")
    elif a.cmd == "history":
        for s_ in History().list_sessions():
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(s_["created_at"]))
            print(f"{s_['id']}  {ts}  {s_['n']:>4} msgs  {s_['title'] or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
