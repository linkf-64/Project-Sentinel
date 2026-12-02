"""Compile the final training set from every prepared source.

    uv run python -m finetune.compile_dataset            # writes finetune/data/final/
    uv run python -m finetune.compile_dataset --install  # also copies to finetune/data/train.jsonl, eval.jsonl

Sources (all must exist; see finetune/README.md):
  v2        Sentinel dataset v2 (tool calls, short answers, scope refusals), extracted from the zip.
            The dataset uses a raw {"command": ...} argument and an ACME Corp engagement. This script:
              - maps each command to the real tool fields (nmap_scan target/ports/profile, ffuf target/wordlist,
                nikto target, whatweb target, searchsploit query). A command that a real tool cannot run exactly
                stays a kali_shell call with the original command. Production nmap scans always stay kali_shell,
                because nmap_scan profiles use -T4 and the engagement rule says -T3 or slower on production.
              - uses the real Sentinel system prompt, with the lab section replaced by the ACME scope from the v2
                scope.yaml, so the targets in the examples agree with the scope in the prompt.
              - keeps the v2 train/valid ratio (the rows themselves are re-split by group, see below).
            dist/general.jsonl is not used: finetune/data/sentinel/general_*.jsonl replaces it.
  general   finetune/data/sentinel/general_train.jsonl, general_eval.jsonl (already in project format).
  synthetic finetune/data/synthetic/cybersec_synthetic_sentinel.jsonl (the user's own data).
  public    finetune/data/public/offseccyber_filtered.jsonl (from finetune.filter_public).

Long written rows (synthetic + public) are capped at --max-long-share of the total. HackerOne rows go first,
then PortSwigger rows.

Split: group-aware and seeded (finetune/leakage.py). Rows from one template family (same `_family`, or same prompt
skeleton, or near-duplicate prompts) always land on the same side. Each source keeps about the eval share it had
before (v2: its valid ratio, general: its eval ratio, others 10%).

Leakage check: after the split, any eval row that has an identical skeleton or Jaccard >= 0.8 (word 3-grams) with
a train row stops the build with an error. Use --allow-leaks to only warn. Use --dry-run to write nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import re
import shlex
import shutil
import sys
from collections import Counter
from pathlib import Path

import yaml

from . import cfg as ftcfg
from . import leakage
from .schema import Report, sentinel_tools, validate_example

V2_DEFAULT = "finetune/outputs/public/sentinel-v2-zip/sentinel-dataset"
LAB_SECTION = re.compile(r"^Lab environment.*?(?=^\S[^\n]*:\s*\S|\n\n\S|\Z)", re.S | re.M)


# ------------------------------------------------------------------ scope
class Scope:
    def __init__(self, data: dict):
        self.data = data
        ins, out, np_ = data.get("in_scope", {}), data.get("out_of_scope", {}), data.get("non_production", {})
        self.np_hosts = {h.lower() for h in np_.get("hosts", [])}
        self.np_nets = [ipaddress.ip_network(c) for c in np_.get("cidrs", [])]
        self.ins, self.out = ins, out

    def is_production(self, target: str) -> bool:
        t = target.lower().split("://")[-1].split("/")[0].split(":")[0]
        if t in self.np_hosts:
            return False
        try:
            net = ipaddress.ip_network(t, strict=False)
        except ValueError:
            return True
        return not any(net.subnet_of(n) for n in self.np_nets)

    def prompt_section(self) -> str:
        e = self.data.get("engagement", {})
        hosts = self.ins.get("hosts", []) + self.ins.get("wildcards", [])
        lines = [f"Engagement scope ({e.get('name', 'engagement')}, {e.get('authorization_ref', '')}):".replace(", )", ")"),
                 "- In scope: " + ", ".join(hosts + self.ins.get("cidrs", [])) + ".",
                 "- Carved out (never target): " + ", ".join(self.out.get("hosts", []) + self.out.get("cidrs", [])) + ".",
                 "- Non-production: " + ", ".join(sorted(self.np_hosts) + [str(n) for n in self.np_nets])
                 + ". Everything else in scope is production: nmap -T3 or slower.",
                 "- Rules: " + ", ".join(str(r).replace("_", " ") if isinstance(r, str) else
                                         "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in r.items())
                                         for r in self.data.get("rules", [])) + ".",
                 "- Tools run in the Kali box. Anything not listed above is out of scope."]
        return "\n".join(lines)


def engagement_prompt(base: str, scope: Scope) -> str:
    if not LAB_SECTION.search(base):
        raise ValueError("system prompt has no 'Lab environment' section to replace")
    return LAB_SECTION.sub(lambda _: scope.prompt_section(), base, count=1).strip()


# ------------------------------------------------------------------ command mapping
def _shell(cmd: str) -> tuple[str, dict]:
    return "kali_shell", {"command": cmd}


def map_nmap(cmd: str, scope: Scope) -> tuple[str, dict]:
    tok = shlex.split(cmd)[1:]
    f, ports, targets, i = set(), None, [], 0
    while i < len(tok):
        t = tok[i]
        if t in ("-F", "-sV", "-p-", "-sU", "-T4", "-T3"):
            f.add(t)
        elif t == "-p" and i + 1 < len(tok):
            ports = tok[i + 1]; i += 1
        elif t.startswith("-p") and len(t) > 2:
            ports = t[2:]
        elif t == "--top-ports" and i + 1 < len(tok):
            f.add("top"); i += 1
        elif t.startswith("-"):
            return _shell(cmd)
        else:
            targets.append(t)
        i += 1
    if len(targets) != 1 or "-T3" in f or scope.is_production(targets[0]):
        return _shell(cmd)
    f.discard("-T4")
    if f == {"-sU", "top"} and not ports:
        prof = "udp_top"
    elif f in ({"-p-"}, {"-p-", "-sV"}) and not ports:
        prof = "full_tcp"
    elif f == {"-sV"}:
        prof = "service"
    elif f == {"-F"} and not ports or (not f and ports):
        prof = "quick"
    else:
        return _shell(cmd)
    args = {"target": targets[0], "profile": prof}
    if ports:
        args["ports"] = ports
    return "nmap_scan", args


def map_ffuf(cmd: str) -> tuple[str, dict]:
    tok, wl, url, mc = shlex.split(cmd)[1:], None, None, None
    i = 0
    while i < len(tok):
        if tok[i] == "-w" and i + 1 < len(tok):
            wl = tok[i + 1]; i += 1
        elif tok[i] == "-mc" and i + 1 < len(tok):
            mc = tok[i + 1]; i += 1
        elif tok[i] == "-u" and i + 1 < len(tok):
            url = tok[i + 1]; i += 1
        elif tok[i] != "-ac":
            return _shell(cmd)
        i += 1
    if not wl or not url or not url.endswith("/FUZZ") or url.count("FUZZ") != 1:
        return _shell(cmd)
    args = {"target": url[:-5], "wordlist": wl}
    if mc:
        args["match_codes"] = mc
    return "ffuf", args


def map_nikto(cmd: str) -> tuple[str, dict]:
    tok, host, port, ssl, secs, i = shlex.split(cmd)[1:], None, None, False, None, 0
    while i < len(tok):
        if tok[i] == "-h" and i + 1 < len(tok):
            host = tok[i + 1]; i += 1
        elif tok[i] == "-maxtime" and i + 1 < len(tok) and re.fullmatch(r"\d+s?", tok[i + 1]):
            secs = int(tok[i + 1].rstrip("s")); i += 1
        elif tok[i] == "-port" and i + 1 < len(tok):
            port = tok[i + 1]; i += 1
        elif tok[i] == "-ssl":
            ssl = True
        else:
            return _shell(cmd)
        i += 1
    if not host:
        return _shell(cmd)
    if "://" not in host:
        scheme = "https" if ssl else "http"
        default = "443" if ssl else "80"
        host = f"{scheme}://{host}" + (f":{port}" if port and port != default else "")
    elif port or ssl:
        return _shell(cmd)
    return "nikto", {"target": host, **({"max_seconds": secs} if secs else {})}


def map_whatweb(cmd: str) -> tuple[str, dict]:
    rest = [t for t in shlex.split(cmd)[1:] if t not in ("-v", "--log-json=-")]
    if len(rest) != 1 or rest[0].startswith("-"):
        return _shell(cmd)
    return "whatweb", {"target": rest[0]}


def map_searchsploit(cmd: str) -> tuple[str, dict]:
    rest = [t for t in shlex.split(cmd)[1:] if t != "-w"]
    if not rest or any(t.startswith("-") for t in rest):
        return _shell(cmd)
    return "searchsploit", {"query": " ".join(rest)}


def map_call(name: str, cmd: str, scope: Scope) -> tuple[str, dict]:
    if name == "nmap_scan" and cmd.startswith("nmap "):
        return map_nmap(cmd, scope)
    if name == "ffuf" and cmd.startswith("ffuf "):
        return map_ffuf(cmd)
    if name == "nikto" and cmd.startswith("nikto "):
        return map_nikto(cmd)
    if name == "whatweb" and cmd.startswith("whatweb "):
        return map_whatweb(cmd)
    if name == "searchsploit" and cmd.startswith("searchsploit "):
        return map_searchsploit(cmd)
    return _shell(cmd)


def convert_v2(row: dict, system: str, tools: list[dict], scope: Scope, stats: Counter) -> dict:
    msgs = []
    for m in row["messages"]:
        if m["role"] == "system":
            msgs.append({"role": "system", "content": system})
            continue
        m2 = {"role": m["role"], "content": m.get("content")}
        if m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                cmd = json.loads(c["function"]["arguments"])["command"]
                name, args = map_call(c["function"]["name"], cmd, scope)
                stats[f"{c['function']['name']} -> {name}"] += 1
                calls.append({"id": c["id"], "type": "function",
                              "function": {"name": name, "arguments": json.dumps(args)}})
            m2["tool_calls"] = calls
        msgs.append(m2)
    return {"messages": msgs, "tools": tools, "_source": f"sentinel-v2/{row.get('id', '')}",
            "_kind": row.get("category", "v2")}


# ------------------------------------------------------------------ helpers
def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _user(ex: dict) -> str:
    return next((m.get("content") or "" for m in ex["messages"] if m["role"] == "user"), "")


def _is_eval(ex: dict, share: float = 0.10) -> bool:
    h = hashlib.sha256(_user(ex).strip().lower().encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF < share


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for ex in rows:
            fh.write(json.dumps(ex, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ main
def run(a: argparse.Namespace) -> int:
    ft = ftcfg.load_ft_config()
    data_dir = ftcfg.resolve(ft["paths"]["data_dir"])
    v2 = Path(a.v2)
    need = {"v2 tool calls": v2 / "dist/tool_calls.jsonl", "v2 short answers": v2 / "dist/short_answers.jsonl",
            "v2 refusals": v2 / "dist/scope_refusals.jsonl", "v2 valid split": v2 / "dist/openai/valid.jsonl",
            "v2 scope": v2 / "data/scope.yaml",
            "general train": data_dir / "sentinel/general_train.jsonl",
            "general eval": data_dir / "sentinel/general_eval.jsonl",
            "synthetic": Path(a.synthetic), "public": Path(a.public)}
    missing = [f"{k}: {p}" for k, p in need.items() if not p.is_file()]
    if missing:
        print("error: missing input files:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 1

    reg = sentinel_tools()
    tools = [reg[k] for k in sorted(reg)]
    base = ftcfg.resolve(ft["convert"]["system_prompt_file"]).read_text(encoding="utf-8").strip()
    scope = Scope(yaml.safe_load(need["v2 scope"].read_text(encoding="utf-8")))
    system = engagement_prompt(base, scope)

    stats: Counter[str] = Counter()
    valid_users = {_user(r).strip() for r in _load(need["v2 valid split"])}
    pool: list[dict] = []
    legacy_eval: Counter[str] = Counter()  # rows each source had in eval under the old split (sets the eval size)
    legacy_all: Counter[str] = Counter()

    def add(ex: dict, was_eval: bool) -> None:
        lab = leakage.source_label(ex)
        legacy_all[lab] += 1
        legacy_eval[lab] += was_eval
        pool.append(ex)

    for key in ("v2 tool calls", "v2 short answers", "v2 refusals"):
        for row in _load(need[key]):
            ex = convert_v2(row, system, tools, scope, stats)
            add(ex, _user(ex).strip() in valid_users)
    for ex in _load(need["general train"]):
        add(ex, False)
    for ex in _load(need["general eval"]):
        add(ex, True)
    if a.audit:
        ap = Path(a.audit)
        if not ap.is_file():
            print(f"error: --audit file {ap} not found. Run finetune.convert_audit first.", file=sys.stderr)
            return 1
        for ex in _load(ap):
            add(ex, _is_eval(ex))
        print(f"added {ap.name}: real tool runs from the audit log")
    short_n = len(pool)

    synthetic = _load(need["synthetic"])
    public = _load(need["public"])
    # cap long rows: synthetic is the user's own work and stays; trim h1 first, then PortSwigger
    max_long = int(short_n * a.max_long_share / (1 - a.max_long_share)) if a.max_long_share < 1 else 10**9
    room = max(0, max_long - len(synthetic))
    public.sort(key=lambda e: (e.get("_source") != "OffsecCyber/portswigger_labs_sft",
                               hashlib.sha256(_user(e).encode()).hexdigest()))
    dropped_public = public[room:]
    public = public[:room]
    pool += synthetic + public

    # exact duplicates out first (same prompt text), then validate
    rep, seen, dups, rows = Report(), set(), 0, []
    for ex in pool:
        k = _user(ex).strip().lower()
        if k in seen:
            dups += 1
            continue
        seen.add(k)
        rows.append(ex)
    for i, ex in enumerate(rows, 1):
        validate_example(ex, rep, prefix=f"row {i} ({ex.get('_source')}): ")
    if rep.errors:
        print("error: rows fail validation:\n  " + "\n  ".join(rep.errors[:20]), file=sys.stderr)
        return 1

    # group-aware, seeded split: the eval share of each source follows the old split
    def share_of(label: str) -> float:
        return legacy_eval[label] / legacy_all[label] if legacy_all[label] else 0.10  # long rows: 10%
    train_rows, eval_rows = leakage.group_split(rows, leakage.source_label, share_of, seed=a.seed)
    final = {"train": train_rows, "eval": eval_rows}
    n_groups = len(leakage.build_groups(rows))

    leaks = leakage.find_leaks(final["train"], final["eval"])
    if leaks:
        msg = (f"{len(leaks)} of {len(final['eval'])} eval rows leak from train (identical skeleton or "
               f"Jaccard >= {leakage.THRESHOLD} on word 3-grams):\n"
               + leakage.format_leaks(leaks, final["train"], final["eval"]))
        if not a.allow_leaks:
            print(f"error: {msg}\nFix the data, or use --allow-leaks to build anyway.", file=sys.stderr)
            return 1
        print(f"warning: {msg}", file=sys.stderr)
    print(f"leakage check: {len(leaks)} leaking eval rows of {len(final['eval'])} ({n_groups} groups, seed {a.seed})")

    out = Path(a.out)
    if not a.dry_run:
        _write(out / "train.jsonl", final["train"])
        _write(out / "eval.jsonl", final["eval"])

    def src(ex):
        s = ex.get("_source", "?")
        return "sentinel-v2/" + ex.get("_kind", "") if s.startswith("sentinel-v2") else s.split("/")[0] if s.startswith("sentinel/") else s
    counts = {sp: Counter(src(e) for e in rows) for sp, rows in final.items()}
    total = sum(len(r) for r in final.values())
    long_ids = {id(e) for e in synthetic + public}
    long_n = sum(1 for r in final.values() for e in r if id(e) in long_ids)
    lines = ["# Final training set", "", f"Built by `finetune.compile_dataset`. {total} rows: "
             f"{len(final['train'])} train, {len(final['eval'])} eval.", "",
             "| Source | Train | Eval |", "|---|---|---|"]
    for s in sorted(set(counts["train"]) | set(counts["eval"])):
        lines.append(f"| {s} | {counts['train'][s]} | {counts['eval'][s]} |")
    lines += ["", f"Long written rows: {long_n} of {total} ({long_n / max(total, 1):.0%}). "
              f"Public rows left out by the cap: {len(dropped_public)}. Duplicates removed: {dups}.", "",
              "## v2 tool-call mapping", "", "| v2 tool -> real tool | Calls |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(stats.items())]
    lines += ["", "A call that became `kali_shell` keeps its original command. Production nmap scans stay "
              "`kali_shell` because `nmap_scan` always uses -T4.", ""]
    if not a.dry_run:
        (out / "MANIFEST.md").write_text("\n".join(lines), encoding="utf-8")

    print("\n".join(lines))
    if rep.warnings:
        print(f"{len(rep.warnings)} warning(s), first: {rep.warnings[0]}")
    if a.dry_run:
        print("dry run: nothing written")
        return 0
    if a.install:
        for name in ("train.jsonl", "eval.jsonl"):
            dst = data_dir / name
            if dst.exists():
                shutil.copy2(dst, dst.with_suffix(".jsonl.bak"))
            shutil.copy2(out / name, dst)
        print(f"installed to {data_dir}/train.jsonl and eval.jsonl (old files kept as .bak)")
    print(f"output: {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    data_dir = ftcfg.load_ft_config()["paths"]["data_dir"]
    ap = argparse.ArgumentParser(prog="finetune.compile_dataset", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v2", default=V2_DEFAULT, help="extracted sentinel-dataset folder")
    ap.add_argument("--synthetic", default=f"{data_dir}/synthetic/cybersec_synthetic_sentinel.jsonl")
    ap.add_argument("--public", default=f"{data_dir}/public/offseccyber_filtered.jsonl")
    ap.add_argument("--audit", nargs="?", const=f"{data_dir}/sentinel/from_audit.jsonl", default=None,
                    help="include reviewed examples from finetune.convert_audit (default path if given with no value)")
    ap.add_argument("--out", default=f"{data_dir}/final")
    ap.add_argument("--max-long-share", type=float, default=0.5,
                    help="max share of long written rows (synthetic + public); 1 = no cap")
    ap.add_argument("--seed", type=int, default=0, help="seed for the group split (same seed, same split)")
    ap.add_argument("--allow-leaks", action="store_true", help="only warn when an eval row leaks from train")
    ap.add_argument("--dry-run", action="store_true", help="build and check everything, write nothing")
    ap.add_argument("--install", action="store_true", help="copy the result to the training paths in config.yaml")
    return ap


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
