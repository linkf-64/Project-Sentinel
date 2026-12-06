"""LoRA / QLoRA training on a JSONL dataset (finetune/schema.md).

    uv run --group finetune python -m finetune.train --backend cpu     # local dry run on the placeholder data
    python -m finetune.train --backend cuda                            # cloud GPU (Unsloth QLoRA)

Backends (finetune.backends.* in config.yaml):
  cuda  Unsloth QLoRA (4-bit). With use_unsloth=false: transformers + peft + bitsandbytes.
  cpu   transformers + peft LoRA in bf16/fp32. No bitsandbytes. For a tiny model only.
One training loop serves both. Only assistant turns are trained (system, user and tool text are masked).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

from . import cfg as ftcfg
from .schema import Report, read_jsonl, validate_example


# ------------------------------------------------------------------ data -> token samples (torch-free)
def normalize_messages(messages: list[dict]) -> list[dict]:
    """Chat templates want tool-call arguments as dicts and plain string content."""
    out = []
    for m in messages:
        m = {k: v for k, v in m.items()}
        if m.get("content") is None:
            m["content"] = ""
        if m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = dict(c["function"])
                if isinstance(fn.get("arguments"), str):
                    fn["arguments"] = json.loads(fn["arguments"])
                calls.append({**c, "function": fn})
            m["tool_calls"] = calls
        out.append(m)
    return out


def _common_prefix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def build_samples(examples: list[dict], tokenizer: Any, max_len: int, template_kwargs: dict | None = None,
                  log=print) -> list[dict]:
    """One sample per assistant turn: the loss covers only that turn (text after the generation prompt).

    `tokenizer` needs apply_chat_template(messages, tools=, tokenize=False, add_generation_prompt=, **kw)
    and __call__(text, add_special_tokens=False, return_offsets_mapping=True).
    """
    kw = template_kwargs or {}
    samples: list[dict] = []
    skipped = 0
    for ex_i, ex in enumerate(examples):
        msgs = normalize_messages(ex["messages"])
        tools = ex.get("tools") or None
        for i, m in enumerate(msgs):
            if m["role"] != "assistant":
                continue
            full = tokenizer.apply_chat_template(msgs[: i + 1], tools=tools, tokenize=False, **kw)
            prefix = tokenizer.apply_chat_template(
                msgs[:i], tools=tools, tokenize=False, add_generation_prompt=True, **kw
            )
            start = len(prefix) if full.startswith(prefix) else _common_prefix_len(full, prefix)
            enc = tokenizer(full, add_special_tokens=False, return_offsets_mapping=True)
            ids = list(enc["input_ids"])[:max_len]
            offs = list(enc["offset_mapping"])[:max_len]
            labels = [tid if o[0] >= start and o[1] > o[0] else -100 for tid, o in zip(ids, offs)]
            if not any(lbl != -100 for lbl in labels):
                skipped += 1
                continue
            samples.append({"input_ids": ids, "labels": labels, "example": ex_i, "turn": i,
                            "truncated": len(enc["input_ids"]) > max_len})
    if skipped:
        log(f"WARNING: {skipped} assistant turn(s) skipped: no trainable tokens within max_seq_len={max_len}")
    return samples


def load_examples(path: Path) -> list[dict]:
    exs = read_jsonl(path)
    rep = Report()
    for i, ex in enumerate(exs, 1):
        validate_example(ex, rep, prefix=f"example {i}: ")
    if rep.errors:
        raise SystemExit(f"error: {path} is not valid:\n  " + "\n  ".join(rep.errors[:10])
                         + "\nRun: uv run python -m finetune.convert validate " + str(path))
    if any(ex.get("_placeholder") for ex in exs):
        print(f"NOTE: {path} contains PLACEHOLDER examples. The result is only a pipeline test.")
    return exs


# ------------------------------------------------------------------ resources
def available_ram_gb() -> float:
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 / 1024
    return float("inf")


def check_ram(min_gb: float) -> None:
    free = available_ram_gb()
    if free < min_gb:
        raise SystemExit(f"error: only {free:.1f} GB RAM available, need {min_gb:.1f} GB. "
                         "Close apps, then try again. Training would swap the machine.")


# ------------------------------------------------------------------ model loading
def _lora_cfg(bc: dict):
    from peft import LoraConfig

    return LoraConfig(r=bc["lora_r"], lora_alpha=bc["lora_alpha"], lora_dropout=bc["lora_dropout"],
                      target_modules=bc["lora_target_modules"], bias="none", task_type="CAUSAL_LM")


def _torch_dtype(name: str):
    import torch

    return {"bfloat16": torch.bfloat16, "float16": torch.float16, "float32": torch.float32}[name]


def load_cpu(base: str, bc: dict):
    import torch
    from peft import get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.set_num_threads(int(bc.get("threads", 4)))
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForCausalLM.from_pretrained(base, dtype=_torch_dtype(bc["dtype"]))
    model.config.use_cache = False
    return get_peft_model(model, _lora_cfg(bc)), tok


def load_cuda_unsloth(base: str, bc: dict):
    from unsloth import FastLanguageModel  # must be imported before transformers / peft

    model, tok = FastLanguageModel.from_pretrained(model_name=base, max_seq_length=bc["max_seq_len"],
                                                   load_in_4bit=bc["load_in_4bit"], dtype=None)
    tok = getattr(tok, "tokenizer", tok)   # multimodal models return a processor
    model = FastLanguageModel.get_peft_model(
        model, r=bc["lora_r"], target_modules=bc["lora_target_modules"], lora_alpha=bc["lora_alpha"],
        lora_dropout=bc["lora_dropout"], bias="none", random_state=bc["seed"],
        use_gradient_checkpointing="unsloth" if bc["gradient_checkpointing"] else False)
    return model, tok


def load_cuda_plain(base: str, bc: dict):
    import torch
    from peft import get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    q = None
    if bc["load_in_4bit"]:
        q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                               bnb_4bit_compute_dtype=_torch_dtype(bc["dtype"]))
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForCausalLM.from_pretrained(base, quantization_config=q, dtype=_torch_dtype(bc["dtype"]),
                                                 device_map={"": torch.cuda.current_device()})
    model.config.use_cache = False
    if q is not None:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=bc["gradient_checkpointing"])
    elif bc["gradient_checkpointing"]:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    return get_peft_model(model, _lora_cfg(bc)), tok


def load_model(backend: str, base: str, bc: dict):
    if backend == "cpu":
        return load_cpu(base, bc)
    if bc.get("use_unsloth", True):
        try:
            return load_cuda_unsloth(base, bc)
        except ImportError as e:
            print(f"WARNING: Unsloth is not installed ({e}); using transformers + peft + bitsandbytes")
    return load_cuda_plain(base, bc)


# ------------------------------------------------------------------ loop
def train_loop(model, tok, samples: list[dict], bc: dict, device: str, log=print) -> list[float]:
    import torch
    from transformers import get_scheduler

    rng = random.Random(bc["seed"])
    bs, accum = int(bc["batch_size"]), int(bc["grad_accum"])
    per_epoch = math.ceil(len(samples) / (bs * accum))
    total = int(bc["max_steps"]) if int(bc["max_steps"]) > 0 else per_epoch * int(bc["epochs"])
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=float(bc["learning_rate"]), weight_decay=float(bc["weight_decay"]))
    sched = get_scheduler(bc["lr_scheduler"], opt, num_warmup_steps=int(total * float(bc["warmup_ratio"])),
                          num_training_steps=total)
    pad = tok.pad_token_id if tok.pad_token_id is not None else (tok.eos_token_id or 0)

    def collate(batch):
        n = max(len(s["input_ids"]) for s in batch)
        ids = torch.full((len(batch), n), pad, dtype=torch.long)
        lab = torch.full((len(batch), n), -100, dtype=torch.long)
        att = torch.zeros((len(batch), n), dtype=torch.long)
        for i, s in enumerate(batch):
            k = len(s["input_ids"])
            ids[i, :k], lab[i, :k], att[i, :k] = (torch.tensor(s["input_ids"]), torch.tensor(s["labels"]), 1)
        return ids.to(device), lab.to(device), att.to(device)

    model.train()
    losses: list[float] = []
    step, t0 = 0, time.time()
    order: list[int] = []
    while step < total:
        window = []
        for _ in range(accum):
            if len(order) < bs:   # new epoch (or leftover): reshuffle deterministically
                order = order + rng.sample(range(len(samples)), len(samples))
            idx, order = order[:bs], order[bs:]
            window.append(collate([samples[i] for i in idx]))
        n_tok = sum(int((lab[:, 1:] != -100).sum()) for _, lab, _ in window) or 1
        loss_sum = 0.0
        for ids, lab, att in window:
            out = model(input_ids=ids, attention_mask=att, labels=lab)
            n = int((lab[:, 1:] != -100).sum())
            loss = out.loss * n / max(n_tok, 1)    # token-weighted mean over the accumulation window
            loss.backward()
            loss_sum += float(loss)
        torch.nn.utils.clip_grad_norm_(params, float(bc["max_grad_norm"]))
        opt.step()
        sched.step()
        opt.zero_grad(set_to_none=True)
        step += 1
        losses.append(loss_sum)
        if step % int(bc["logging_steps"]) == 0 or step == total:
            log(f"step {step}/{total}  loss {loss_sum:.4f}  lr {sched.get_last_lr()[0]:.2e}  {time.time() - t0:.0f}s")
    return losses


def run(a: argparse.Namespace) -> int:
    ft = ftcfg.load_ft_config(override=a.config)
    backend = ftcfg.pick_backend(ft, a.backend)
    bc = ftcfg.backend_cfg(ft, backend)
    for k in ("max_steps", "epochs", "max_seq_len", "learning_rate"):
        if getattr(a, k, None) is not None:
            bc[k] = getattr(a, k)
    base = a.base_model or bc["base_model"]
    train_file = Path(a.train_file) if a.train_file else ftcfg.resolve(bc["train_file"])
    adapter_dir = Path(a.output_dir) if a.output_dir else ftcfg.resolve(bc["adapter_dir"])
    print(f"backend: {backend}  base: {base}  train file: {train_file}")
    if not train_file.is_file():
        print(f"error: {train_file} not found. Run: uv run python -m finetune.convert convert", file=sys.stderr)
        return 1
    if backend == "cpu" and not a.skip_ram_check and not a.tokenize_only:
        check_ram(float(bc.get("min_free_ram_gb", 3.0)))
    if backend == "cuda":
        import torch
        if not torch.cuda.is_available():
            print("error: backend cuda needs an NVIDIA GPU (torch.cuda.is_available() is False)", file=sys.stderr)
            return 1
    examples = load_examples(train_file)
    random.seed(bc["seed"])
    try:
        import torch
        torch.manual_seed(bc["seed"])
    except ImportError:
        print("error: torch is missing. Run: uv sync --group finetune", file=sys.stderr)
        return 1
    t0 = time.time()
    if a.tokenize_only:
        from transformers import AutoTokenizer
        tok = AutoTokenizer.from_pretrained(base)
        model = None
    else:
        model, tok = load_model(backend, base, bc)
        print(f"model loaded in {time.time() - t0:.0f}s")
    samples = build_samples(examples, tok, int(bc["max_seq_len"]), bc.get("chat_template_kwargs"))
    n_lab = sum(sum(1 for x in s["labels"] if x != -100) for s in samples)
    print(f"{len(examples)} example(s) -> {len(samples)} sample(s), {n_lab} trainable token(s), "
          f"{sum(s['truncated'] for s in samples)} truncated")
    if not samples:
        print("error: no trainable samples", file=sys.stderr)
        return 1
    if a.tokenize_only:
        return 0
    device = "cuda" if backend == "cuda" else "cpu"
    if backend == "cpu":
        model.to(device)
    t1 = time.time()
    losses = train_loop(model, tok, samples, bc, device)
    adapter_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(adapter_dir))
    tok.save_pretrained(str(adapter_dir))
    try:
        model_class = type(model.get_base_model()).__name__
    except Exception:  # noqa: BLE001
        model_class = type(model).__name__
    meta = {
        "backend": backend,
        "base_model": base,
        "model_class": model_class,
        "train_file": str(train_file),
        "examples": len(examples),
        "samples": len(samples),
        "steps": len(losses),
        "losses": losses,
        "train_seconds": round(time.time() - t1, 1),
        "hyperparameters": {k: v for k, v in bc.items() if k not in ("train_file", "eval_file")},
    }
    (adapter_dir / "training_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"adapter saved to {adapter_dir}  (train {meta['train_seconds']}s, final loss {losses[-1]:.4f})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="finetune.train", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--backend", choices=["auto", "cuda", "cpu"], help="default: finetune.backend in config.yaml")
    ap.add_argument("--config", help="extra YAML file merged over the finetune: section")
    ap.add_argument("--base-model", help="Hugging Face repo id or local path (overrides config)")
    ap.add_argument("--train-file")
    ap.add_argument("--output-dir", help="adapter output folder (overrides config)")
    ap.add_argument("--max-steps", type=int, dest="max_steps")
    ap.add_argument("--epochs", type=int)
    ap.add_argument("--max-seq-len", type=int, dest="max_seq_len")
    ap.add_argument("--learning-rate", type=float, dest="learning_rate")
    ap.add_argument(
        "--tokenize-only", action="store_true", help="load the tokenizer, build samples, print counts, stop"
    )
    ap.add_argument("--skip-ram-check", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
