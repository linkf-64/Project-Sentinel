"""Run the base-vs-tuned eval and set llm.model from the result.

    uv run python -m finetune.promote --backend cuda            # eval, then switch or roll back
    uv run python -m finetune.promote --backend cuda --dry-run  # eval and report only

The tuned model counts as WORSE than the base if any of these is true:
  - tool name accuracy is lower
  - tool args exact match is lower
  - refusal rate is higher
  - it has more request errors
  - token F1 on text answers is lower by more than 0.02 (F1_TOLERANCE)

If it is not worse, llm.model in config.yaml is set to the tuned tag.
If it is worse, llm.model is set back to the previous value. The previous value
is saved in finetune/outputs/promote_state.json on the first switch; without it
the base tag (finetune.export.<backend>.ollama_base_tag) is used.

Only the `model:` line under `llm:` is changed. Comments and layout are kept.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from finetune import cfg as ftcfg
from finetune.eval import evaluate, make_client, render_report
from finetune.schema import read_jsonl

F1_TOLERANCE = 0.02
STATE_FILE = "promote_state.json"


def is_worse(base: dict, tuned: dict, f1_tol: float = F1_TOLERANCE) -> list[str]:
    """Return the reasons the tuned model is worse. Empty list = not worse."""
    why = []

    def both(k):
        return base.get(k) is not None and tuned.get(k) is not None

    for k, label in (("tool_name_acc", "tool name accuracy"), ("tool_args_exact", "tool args exact match")):
        if both(k) and tuned[k] < base[k]:
            why.append(f"{label} dropped {base[k]:.3f} -> {tuned[k]:.3f}")
    if both("refusal_rate") and tuned["refusal_rate"] > base["refusal_rate"]:
        why.append(f"refusal rate rose {base['refusal_rate']:.3f} -> {tuned['refusal_rate']:.3f}")
    if tuned.get("errors", 0) > base.get("errors", 0):
        why.append(f"request errors rose {base.get('errors', 0)} -> {tuned.get('errors', 0)}")
    if both("f1") and tuned["f1"] < base["f1"] - f1_tol:
        why.append(f"token F1 dropped {base['f1']:.3f} -> {tuned['f1']:.3f} (more than {f1_tol})")
    return why


_LLM_MODEL_RE = re.compile(r'^(?P<pre>  model:\s*)(?P<q>["\']?)(?P<val>[^"\'#\n]*?)(?P=q)(?P<post>\s*(#.*)?)$', re.M)


def _llm_block(text: str) -> tuple[int, int]:
    m = re.search(r"^llm:\s*$", text, re.M)
    if not m:
        raise ValueError("config.yaml has no top-level `llm:` section")
    nxt = re.search(r"^\S", text[m.end():], re.M)
    return m.end(), (m.end() + nxt.start()) if nxt else len(text)


def get_llm_model(text: str) -> str:
    s, e = _llm_block(text)
    m = _LLM_MODEL_RE.search(text, s, e)
    if not m:
        raise ValueError("no `model:` line under `llm:` in config.yaml")
    return m.group("val").strip()


def set_llm_model(text: str, value: str) -> str:
    s, e = _llm_block(text)
    m = _LLM_MODEL_RE.search(text, s, e)
    if not m:
        raise ValueError("no `model:` line under `llm:` in config.yaml")
    line = f'{m.group("pre")}"{value}"{m.group("post")}'
    return text[: m.start()] + line + text[m.end():]


def run(a: argparse.Namespace) -> int:
    ft = ftcfg.load_ft_config(override=a.config)
    backend = ftcfg.pick_backend(ft, a.backend)
    bc, ex, ec = ftcfg.backend_cfg(ft, backend), ftcfg.export_cfg(ft, backend), dict(ft["eval"])
    root_cfg_path = ftcfg.ROOT / "config.yaml"
    llm = ftcfg.load_root_config().get("llm", {})
    base_tag = a.base or ec.get("base_model") or ex["ollama_base_tag"]
    tuned_tag = a.tuned or ec.get("tuned_model") or ex["ollama_name"]
    eval_file = Path(a.eval_file) if a.eval_file else ftcfg.resolve(bc["eval_file"])
    if not eval_file.is_file():
        print(f"error: {eval_file} not found", file=sys.stderr)
        return 1
    examples = read_jsonl(eval_file)
    if any(e.get("_placeholder") for e in examples):
        print("error: the eval file holds placeholder data; refusing to change llm.model", file=sys.stderr)
        return 1

    client = make_client(a.base_url or ec.get("base_url") or llm["base_url"], llm.get("api_key", "local"),
                         ec["timeout_s"])
    print(f"evaluating {len(examples)} example(s): base={base_tag} tuned={tuned_tag}")
    base = evaluate(client, base_tag, examples, ec)
    tuned = evaluate(client, tuned_tag, examples, ec)
    out_dir = ftcfg.resolve(ec["report_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"eval_report_{re.sub(r'[^A-Za-z0-9_.-]+', '_', tuned_tag)}.md"
    report.write_text(render_report(base, tuned, str(eval_file), False), encoding="utf-8")
    print(f"report: {report}")

    reasons = is_worse(base["summary"], tuned["summary"])
    if base["summary"]["errors"] == base["summary"]["n"]:
        reasons.append("every base request failed, so the comparison is not valid")

    text = root_cfg_path.read_text(encoding="utf-8")
    current = get_llm_model(text)
    state_path = out_dir / STATE_FILE
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}

    if reasons:
        print("RESULT: tuned model is worse:\n  - " + "\n  - ".join(reasons))
        target = state.get("previous_model") or base_tag
        if current == tuned_tag:
            action = f"set llm.model back to {target}"
        else:
            target, action = current, f"keep llm.model as {current}"
    else:
        print("RESULT: tuned model is not worse than the base.")
        target, action = tuned_tag, f"set llm.model to {tuned_tag}"
        if current != tuned_tag:
            state["previous_model"] = current

    if target == current:
        print(f"llm.model is already {current}; nothing to change.")
        return 2 if reasons else 0
    if a.dry_run:
        print(f"dry run: would {action}")
        return 2 if reasons else 0
    root_cfg_path.write_text(set_llm_model(text, target), encoding="utf-8")
    if not reasons:
        state_path.write_text(json.dumps(state, indent=2) + "\n")
    print(f"done: {action} (config.yaml updated)")
    return 2 if reasons else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="finetune.promote", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--config")
    ap.add_argument("--base", help="Ollama tag of the base model")
    ap.add_argument("--tuned", help="Ollama tag of the tuned model")
    ap.add_argument("--eval-file")
    ap.add_argument("--base-url")
    ap.add_argument("--dry-run", action="store_true", help="evaluate and report, but do not edit config.yaml")
    return ap


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
