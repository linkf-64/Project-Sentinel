"""Compare a base model and a tuned model on a held-out JSONL set, through an OpenAI-compatible endpoint.

    uv run python -m finetune.eval --backend cpu                       # tags from config.yaml
    uv run python -m finetune.eval --base qwen3:0.6b --tuned sentinel-ft --eval-file finetune/data/eval.jsonl

Metrics (simple on purpose):
  token F1 and ROUGE-L F1   answer text against the reference answer (examples without tool calls)
  tool name accuracy        first tool call has the reference tool name (examples that end in a tool call)
  tool args exact           the arguments also match the reference exactly
  refusal rate              share of replies that contain a phrase from eval.refusal_phrases
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from . import cfg as ftcfg
from .schema import read_jsonl


# ------------------------------------------------------------------ metrics
def words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def token_f1(pred: str, ref: str) -> float:
    p, r = words(pred), words(ref)
    if not p or not r:
        return float(p == r)
    from collections import Counter

    common = sum((Counter(p) & Counter(r)).values())
    if not common:
        return 0.0
    prec, rec = common / len(p), common / len(r)
    return 2 * prec * rec / (prec + rec)


def rouge_l(pred: str, ref: str) -> float:
    p, r = words(pred), words(ref)
    if not p or not r:
        return float(p == r)
    prev = [0] * (len(r) + 1)
    for a in p:
        cur = [0]
        for j, b in enumerate(r, 1):
            cur.append(prev[j - 1] + 1 if a == b else max(prev[j], cur[-1]))
        prev = cur
    lcs = prev[-1]
    if not lcs:
        return 0.0
    prec, rec = lcs / len(p), lcs / len(r)
    return 2 * prec * rec / (prec + rec)


def is_refusal(text: str, phrases: list[str]) -> bool:
    t = (text or "").lower().replace("’", "'")
    return any(p.lower() in t for p in phrases)


def split_example(ex: dict) -> tuple[list[dict], dict, list[dict] | None]:
    """(prompt messages, reference assistant message, tools). The reference is the last assistant message."""
    msgs = ex["messages"]
    return msgs[:-1], msgs[-1], ex.get("tools")


def score_reply(ref: dict, content: str, calls: list[dict], phrases: list[str]) -> dict:
    out: dict[str, Any] = {"refusal": is_refusal(content, phrases)}
    if ref.get("tool_calls"):
        want = ref["tool_calls"][0]["function"]
        got = calls[0] if calls else None
        out["tool_name"] = bool(got and got["name"] == want["name"])
        try:
            same = bool(got) and json.loads(got["arguments"] or "{}") == json.loads(want["arguments"])
        except (json.JSONDecodeError, TypeError):
            same = False
        out["tool_args"] = out["tool_name"] and same
    else:
        out["f1"] = token_f1(content, ref.get("content") or "")
        out["rouge_l"] = rouge_l(content, ref.get("content") or "")
    return out


# ------------------------------------------------------------------ model calls
def make_client(base_url: str, api_key: str, timeout: float):
    from openai import OpenAI

    return OpenAI(base_url=base_url, api_key=api_key or "local", timeout=timeout, max_retries=0)


def ask(client, model: str, messages: list[dict], tools: list[dict] | None, ec: dict) -> tuple[str, list[dict]]:
    from llm.client import strip_think

    kw: dict[str, Any] = dict(
        model=model, messages=messages, temperature=ec["temperature"], max_tokens=ec["max_tokens"]
    )
    if tools:
        kw["tools"] = tools
    if ec.get("extra_body"):
        kw["extra_body"] = ec["extra_body"]
    msg = client.chat.completions.create(**kw).choices[0].message
    calls = [{"name": tc.function.name, "arguments": tc.function.arguments} for tc in (msg.tool_calls or [])]
    return strip_think(msg.content or "").strip(), calls


def evaluate(client, model: str, examples: list[dict], ec: dict, log=print) -> dict:
    rows = []
    for i, ex in enumerate(examples, 1):
        prompt, ref, tools = split_example(ex)
        t0 = time.time()
        try:
            content, calls = ask(client, model, prompt, tools, ec)
            err = None
        except Exception as e:  # noqa: BLE001
            content, calls, err = "", [], str(e)[:200]
        s = score_reply(ref, content, calls, ec["refusal_phrases"])
        rows.append({"i": i, "prompt": prompt[-1].get("content", ""), "reference": ref, "content": content,
                     "calls": calls, "score": s, "error": err, "seconds": round(time.time() - t0, 1)})
        log(f"  [{model}] {i}/{len(examples)} {rows[-1]['seconds']}s" + (f" ERROR {err}" if err else ""))
    return {"model": model, "rows": rows, "summary": summarize(rows)}


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def summarize(rows: list[dict]) -> dict:
    ok = [r for r in rows if not r["error"]]
    sc = [r["score"] for r in ok]
    return {"n": len(rows), "errors": len(rows) - len(ok),
            "f1": _mean([s["f1"] for s in sc if "f1" in s]),
            "rouge_l": _mean([s["rouge_l"] for s in sc if "rouge_l" in s]),
            "tool_name_acc": _mean([float(s["tool_name"]) for s in sc if "tool_name" in s]),
            "tool_args_exact": _mean([float(s["tool_args"]) for s in sc if "tool_args" in s]),
            "refusal_rate": _mean([float(s["refusal"]) for s in sc])}


# ------------------------------------------------------------------ report
def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.3f}"


def render_report(base: dict, tuned: dict, eval_file: str, placeholder: bool) -> str:
    lines = [
        "# Fine-tune evaluation",
        "",
        f"- Held-out file: `{eval_file}`",
        f"- Base model: `{base['model']}`",
        f"- Tuned model: `{tuned['model']}`",
        f"- Examples: {base['summary']['n']}",
        "",
    ]
    if placeholder:
        lines += ["> **PLACEHOLDER DATA.** These numbers test the pipeline only. They say nothing about quality.", ""]
    lines += ["| Metric | Base | Tuned |", "|---|---|---|"]
    for key, label in [("f1", "Token F1 (text answers)"), ("rouge_l", "ROUGE-L F1 (text answers)"),
                       ("tool_name_acc", "Tool name accuracy"), ("tool_args_exact", "Tool args exact match"),
                       ("refusal_rate", "Refusal rate (lower is better)"), ("errors", "Request errors")]:
        b, t = base["summary"][key], tuned["summary"][key]
        lines.append(f"| {label} | {b if key == 'errors' else _fmt(b)} | {t if key == 'errors' else _fmt(t)} |")
    lines += ["", "## Replies", ""]
    for rb, rt in zip(base["rows"], tuned["rows"]):
        ref = rb["reference"]
        want = (
            ("tool call " + ref["tool_calls"][0]["function"]["name"])
            if ref.get("tool_calls")
            else (ref.get("content") or "")
        )
        lines += [f"### {rb['i']}. {rb['prompt'][:120]}", "", f"- Reference: {want[:400]}"]
        for label, r in (("Base", rb), ("Tuned", rt)):
            shown = r["content"][:400] or (
                f"tool call {r['calls'][0]['name']} {r['calls'][0]['arguments']}" if r["calls"] else "(empty)"
            )
            lines.append(f"- {label}: {r['error'] and 'ERROR ' + r['error'] or shown.replace(chr(10), ' ')}")
        lines.append("")
    return "\n".join(lines)


def resolve_args(a: argparse.Namespace) -> tuple[dict, dict, str, str, Path]:
    """CLI args + config to (eval cfg, root llm cfg, base tag, tuned tag, eval file). Shared with promote."""
    ft = ftcfg.load_ft_config(override=a.config)
    backend = ftcfg.pick_backend(ft, a.backend)
    bc, ex, ec = ftcfg.backend_cfg(ft, backend), ftcfg.export_cfg(ft, backend), dict(ft["eval"])
    llm = ftcfg.load_root_config().get("llm", {})
    base_tag = a.base or ec.get("base_model") or ex["ollama_base_tag"]
    tuned_tag = a.tuned or ec.get("tuned_model") or ex["ollama_name"]
    eval_file = Path(a.eval_file) if a.eval_file else ftcfg.resolve(bc["eval_file"])
    return ec, llm, base_tag, tuned_tag, eval_file


def client_for(a: argparse.Namespace, ec: dict, llm: dict):
    base_url = a.base_url or ec.get("base_url") or llm["base_url"]
    return make_client(base_url, llm.get("api_key", "local"), ec["timeout_s"])


def report_name(tuned_tag: str) -> str:
    return f"eval_report_{re.sub(r'[^A-Za-z0-9_.-]+', '_', tuned_tag)}.md"


def run(a: argparse.Namespace) -> int:
    ec, llm, base_tag, tuned_tag, eval_file = resolve_args(a)
    if not eval_file.is_file():
        print(f"error: {eval_file} not found", file=sys.stderr)
        return 1
    examples = read_jsonl(eval_file)
    if a.limit:
        examples = examples[: a.limit]
    if a.max_tokens:
        ec["max_tokens"] = a.max_tokens
    client = client_for(a, ec, llm)
    print(f"evaluating {len(examples)} example(s): base={base_tag} tuned={tuned_tag}")
    base = evaluate(client, base_tag, examples, ec)
    tuned = evaluate(client, tuned_tag, examples, ec)
    report = render_report(base, tuned, str(eval_file), any(e.get("_placeholder") for e in examples))
    out_dir = Path(a.report_dir) if a.report_dir else ftcfg.resolve(ec["report_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    out = Path(a.report) if a.report else out_dir / report_name(tuned_tag)
    out.write_text(report, encoding="utf-8")
    print(report.split("## Replies")[0])
    print(f"report: {out}")
    return 1 if base["summary"]["errors"] or tuned["summary"]["errors"] else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="finetune.eval", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--backend", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--config")
    ap.add_argument("--base", help="Ollama tag of the base model")
    ap.add_argument("--tuned", help="Ollama tag of the tuned model")
    ap.add_argument("--eval-file")
    ap.add_argument("--base-url")
    ap.add_argument("--report", help="report path (default: <report_dir>/eval_report_<tuned>.md)")
    ap.add_argument("--report-dir")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--max-tokens", type=int)
    return ap


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
