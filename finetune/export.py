"""Merge a LoRA adapter into its base model, convert to GGUF, quantize, and write an Ollama Modelfile.

    uv run --group finetune python -m finetune.export --backend cpu --fetch-llama-cpp --ollama-create
    python -m finetune.export --backend cuda --fetch-llama-cpp          # on the cloud box

Steps: 1 merge (transformers + peft, full precision)  2 convert_hf_to_gguf.py (pinned llama.cpp tag)
       3 llama-quantize (only for Q4_K_M etc.)         4 Modelfile from `ollama show --modelfile <base tag>`
Ollama is optional. Without it the Modelfile uses a built-in ChatML template; re-run with --modelfile-only
on the machine that has Ollama to get the exact template of the base model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from . import cfg as ftcfg

DIRECT_OUTTYPES = {"f32", "f16", "bf16", "q8_0"}   # written by convert_hf_to_gguf.py itself
KEEP_DIRECTIVES = {"TEMPLATE", "SYSTEM", "PARAMETER", "MESSAGE", "RENDERER", "PARSER"}

# Used only when `ollama show --modelfile` is not available. ChatML with Qwen-style tool calls.
FALLBACK_TEMPLATE = '''{{- if or .System .Tools }}<|im_start|>system
{{- if .System }}
{{ .System }}
{{- end }}
{{- if .Tools }}

# Tools

You may call one or more functions to assist with the user query.

You are provided with function signatures within <tools></tools> XML tags:
<tools>
{{- range .Tools }}
{"type": "function", "function": {{ .Function }}}
{{- end }}
</tools>

For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
<tool_call>
{"name": <function-name>, "arguments": <args-json-object>}
</tool_call>
{{- end }}<|im_end|>
{{ end }}
{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
{{- if eq .Role "user" }}<|im_start|>user
{{ .Content }}<|im_end|>
{{ else if eq .Role "assistant" }}<|im_start|>assistant
{{ if .Content }}{{ .Content }}
{{- else if .ToolCalls }}<tool_call>
{{ range .ToolCalls }}{"name": "{{ .Function.Name }}", "arguments": {{ .Function.Arguments }}}
{{ end }}</tool_call>
{{- end }}{{ if not $last }}<|im_end|>
{{ end }}
{{- else if eq .Role "tool" }}<|im_start|>user
<tool_response>
{{ .Content }}
</tool_response><|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") $last }}<|im_start|>assistant
{{ end }}
{{- end }}'''
FALLBACK_STOPS = ["<|im_start|>", "<|im_end|>"]


# ------------------------------------------------------------------ Modelfile
def parse_modelfile(text: str) -> list[tuple[str, str]]:
    """Split a Modelfile into (DIRECTIVE, raw value) pairs; triple-quoted blocks stay in one piece."""
    out: list[tuple[str, str]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        i += 1
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 1)
        directive, rest = parts[0].upper(), (parts[1] if len(parts) > 1 else "")
        if rest.startswith('"""') and not (len(rest) >= 6 and rest.endswith('"""')):
            block = [rest[3:]]
            while i < len(lines):
                ln = lines[i]
                i += 1
                if ln.rstrip().endswith('"""'):
                    block.append(ln.rstrip()[:-3])
                    break
                block.append(ln)
            rest = '"""' + "\n".join(block) + '"""'
        out.append((directive, rest))
    return out


def build_modelfile(gguf: str, base_modelfile: str | None, parameters: dict | None = None,
                    system: str | None = None) -> str:
    """Modelfile for the tuned GGUF. Template, stop tokens and renderer come from the base model's Modelfile."""
    parameters = parameters or {}
    kept: list[tuple[str, str]] = []
    if base_modelfile:
        kept = [(d, v) for d, v in parse_modelfile(base_modelfile) if d in KEEP_DIRECTIVES]
    if not any(d == "TEMPLATE" for d, _ in kept):
        kept = (
            [("TEMPLATE", f'"""{FALLBACK_TEMPLATE}"""')]
            + [("PARAMETER", f"stop {json.dumps(s)}") for s in FALLBACK_STOPS]
            + [(d, v) for d, v in kept if d != "TEMPLATE"]
        )
    names = {k for k in parameters}
    lines = [f"FROM {gguf}"]
    for d, v in kept:
        if d == "PARAMETER" and v.split(None, 1)[0] in names:
            continue                      # config overrides the base value
        if d == "SYSTEM" and system is not None:
            continue
        lines.append(f"{d} {v}")
    if system is not None:
        lines.append(f'SYSTEM """{system}"""')
    for k, v in parameters.items():
        lines.append(f"PARAMETER {k} {v}")
    return "\n".join(lines) + "\n"


def ollama_base_modelfile(tag: str, log=print) -> str | None:
    if not shutil.which("ollama"):
        log("note: ollama not found; using the built-in ChatML template")
        return None
    r = subprocess.run(["ollama", "show", "--modelfile", tag], capture_output=True, text=True)
    if r.returncode != 0:
        log(
            f"note: `ollama show --modelfile {tag}` failed ({r.stderr.strip()[:120]}); "
            "using the built-in ChatML template. "
            f"Pull the base first: ollama pull {tag}"
        )
        return None
    return r.stdout


# ------------------------------------------------------------------ llama.cpp
def _download(url: str, dest: Path) -> str:
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=120) as r, dest.open("wb") as f:   # noqa: S310 (https, pinned tag)
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
    return h.hexdigest()


class ChecksumError(RuntimeError):
    pass


def _download_verified(url: str, dest: Path, expected: str | None, what: str, log=print) -> None:
    """Download url to dest and check its sha256 against the pinned value. On mismatch, delete it and raise."""
    if not expected:
        raise ChecksumError(
            f"no pinned sha256 for {what} in finetune.export.llama_cpp; refusing to use an unverified download"
        )
    got = _download(url, dest)
    if got.lower() != expected.lower():
        dest.unlink(missing_ok=True)
        raise ChecksumError(f"sha256 mismatch for {what}: expected {expected}, got {got}. The download was deleted.")
    log(f"  sha256 ok ({what})")


def needs_quantize(quant: str) -> bool:
    return quant.lower() not in DIRECT_OUTTYPES


def fetch_llama_cpp(lc: dict, need_quantize: bool = True, log=print) -> Path:
    """Download the pinned llama.cpp converter (source) and, only if needed, the prebuilt llama-quantize.

    Every download is checked against the sha256 pinned in config.yaml before it is extracted or executed.
    """
    d = ftcfg.resolve(lc["dir"])
    tag = lc["tag"]
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "convert_hf_to_gguf.py").is_file():
        src = d / f"src-{tag}.tar.gz"
        log(f"downloading llama.cpp {tag} converter ...")
        _download_verified(
            lc["source_url"].format(tag=tag), src, lc.get("source_sha256"), f"llama.cpp {tag} source", log
        )
        with tarfile.open(src) as t:
            want = []
            for m in t.getmembers():
                rel = m.name.split("/", 1)[1] if "/" in m.name else ""
                if "/tests/" in "/" + rel:          # llama.cpp test packages would clash with ours under pytest
                    continue
                if rel == "convert_hf_to_gguf.py" or rel.startswith(("conversion/", "gguf-py/")):
                    m.name = rel
                    want.append(m)
            t.extractall(d, members=want, filter="data")
        src.unlink()
    if need_quantize and not list(d.rglob("llama-quantize")):
        asset = lc["bin_asset"].format(tag=tag)
        binp = d / asset
        log(f"downloading {asset} (llama-quantize) ...")
        _download_verified(lc["release_url"].format(tag=tag, asset=asset), binp, lc.get("bin_sha256"), asset, log)
        with tarfile.open(binp) as t:
            t.extractall(d / "bin", filter="data")
        binp.unlink()
    return d


def find_quantize(lc_dir: Path | None) -> Path | None:
    if lc_dir:
        hits = sorted(lc_dir.rglob("llama-quantize"))
        if hits:
            return hits[0]
    w = shutil.which("llama-quantize")
    return Path(w) if w else None


def run_cmd(cmd: list[str], env: dict | None = None, log=print) -> None:
    log("$ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, env=env)


# ------------------------------------------------------------------ merge
def merge_adapter(
    adapter_dir: Path, base: str, merged_dir: Path, dtype: str, auto_class: str, device: str, log=print
) -> None:
    import torch
    import transformers
    from peft import PeftModel

    cls = (
        transformers.AutoModelForImageTextToText
        if auto_class == "image_text_to_text"
        else transformers.AutoModelForCausalLM
    )
    log(f"merging {adapter_dir} into {base} ({cls.__name__}, {dtype}) ...")
    model = cls.from_pretrained(base, dtype=getattr(torch, dtype), device_map=device if device != "cpu" else None)
    model = PeftModel.from_pretrained(model, str(adapter_dir))
    model = model.merge_and_unload()
    merged_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(merged_dir), safe_serialization=True)
    transformers.AutoTokenizer.from_pretrained(str(adapter_dir)).save_pretrained(str(merged_dir))


# ------------------------------------------------------------------ main
def run(a: argparse.Namespace) -> int:
    ft = ftcfg.load_ft_config(override=a.config)
    backend = ftcfg.pick_backend(ft, a.backend)
    bc = ftcfg.backend_cfg(ft, backend)
    ec = ftcfg.export_cfg(ft, backend)
    quant = a.quant or ec["quant"]
    name = a.name or ec["ollama_name"]
    adapter_dir = Path(a.adapter_dir) if a.adapter_dir else ftcfg.resolve(bc["adapter_dir"])
    merged_dir = Path(a.merged_dir) if a.merged_dir else ftcfg.resolve(ec["merged_dir"])
    gguf_dir = Path(a.gguf_dir) if a.gguf_dir else ftcfg.resolve(ec["gguf_dir"])
    gguf_dir.mkdir(parents=True, exist_ok=True)
    final = Path(a.gguf) if a.gguf else gguf_dir / f"{name}-{quant}.gguf"
    base_tag = a.ollama_base_tag or ec["ollama_base_tag"]

    if not a.modelfile_only:
        meta_f = adapter_dir / "training_meta.json"
        meta = json.loads(meta_f.read_text()) if meta_f.is_file() else {}
        if not (adapter_dir / "adapter_config.json").is_file():
            print(f"error: no adapter in {adapter_dir}. Run train first.", file=sys.stderr)
            return 1
        base = a.base_model or meta.get("base_model") or bc["base_model"]
        auto_class = a.merge_class or (
            "image_text_to_text" if "ConditionalGeneration" in meta.get("model_class", "") else "causal_lm"
        )
        if not a.skip_merge:
            merge_adapter(adapter_dir, base, merged_dir, a.merge_dtype or ec.get("merge_dtype", "bfloat16"), auto_class,
                          a.merge_device or ec.get("merge_device", "cpu"))
        if not (merged_dir / "config.json").is_file():
            print(f"error: no merged model in {merged_dir}", file=sys.stderr)
            return 1
        if a.fetch_llama_cpp:
            try:
                lc_dir = fetch_llama_cpp(ec["llama_cpp"], need_quantize=needs_quantize(quant))
            except ChecksumError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
        else:
            lc_dir = ftcfg.resolve(a.llama_cpp_dir or ec["llama_cpp"]["dir"])
        conv = lc_dir / "convert_hf_to_gguf.py"
        if not conv.is_file():
            print(f"error: {conv} not found. Add --fetch-llama-cpp or --llama-cpp-dir.", file=sys.stderr)
            return 1
        env = {**os.environ, "PYTHONPATH": str(lc_dir / "gguf-py") + os.pathsep + os.environ.get("PYTHONPATH", "")}
        q = quant.lower()
        if q in DIRECT_OUTTYPES:
            run_cmd([sys.executable, conv, merged_dir, "--outfile", final, "--outtype", q], env)
        else:
            quantize = find_quantize(lc_dir)
            if not quantize:
                print("error: llama-quantize not found. Add --fetch-llama-cpp or install llama.cpp.", file=sys.stderr)
                return 1
            f16 = gguf_dir / f"{name}-f16.gguf"
            run_cmd([sys.executable, conv, merged_dir, "--outfile", f16, "--outtype", "f16"], env)
            qenv = {
                **os.environ,
                "LD_LIBRARY_PATH": str(quantize.parent) + os.pathsep + os.environ.get("LD_LIBRARY_PATH", ""),
            }
            run_cmd([quantize, f16, final, quant], qenv)
            if not a.keep_f16:
                f16.unlink(missing_ok=True)
        print(f"GGUF: {final}  ({final.stat().st_size / 1e6:.0f} MB)")

    modelfile = build_modelfile(f"./{final.name}" if final.parent == gguf_dir else str(final),
                                ollama_base_modelfile(base_tag), ec.get("parameters"))
    mf_path = Path(a.modelfile) if a.modelfile else gguf_dir / "Modelfile"
    mf_path.write_text(modelfile, encoding="utf-8")
    print(f"Modelfile: {mf_path}")
    if a.ollama_create:
        run_cmd(["ollama", "create", name, "-f", mf_path])
        print(f"created Ollama model '{name}'. Test: ollama run {name}   Remove: ollama rm {name}")
    else:
        print(f"Next: ollama create {name} -f {mf_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="finetune.export", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--backend", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--config")
    ap.add_argument("--adapter-dir")
    ap.add_argument("--base-model", help="override the base recorded in the adapter's training_meta.json")
    ap.add_argument("--merged-dir")
    ap.add_argument("--gguf-dir")
    ap.add_argument("--gguf", help="final GGUF path (default: <gguf_dir>/<name>-<quant>.gguf)")
    ap.add_argument("--quant", help="f32 | f16 | bf16 | Q8_0 | Q4_K_M | ... (default: export.<backend>.quant)")
    ap.add_argument("--name", help="Ollama model name")
    ap.add_argument("--ollama-base-tag", help="Ollama tag whose Modelfile supplies the chat template")
    ap.add_argument("--modelfile", help="Modelfile output path")
    ap.add_argument("--merge-dtype", choices=["bfloat16", "float16", "float32"])
    ap.add_argument("--merge-device", help="cpu | auto (auto = use the GPU)")
    ap.add_argument("--merge-class", choices=["causal_lm", "image_text_to_text"])
    ap.add_argument("--skip-merge", action="store_true", help="reuse files already in merged_dir")
    ap.add_argument("--modelfile-only", action="store_true", help="only write the Modelfile for an existing --gguf")
    ap.add_argument(
        "--fetch-llama-cpp", action="store_true", help="download the pinned llama.cpp converter and llama-quantize"
    )
    ap.add_argument("--llama-cpp-dir")
    ap.add_argument("--keep-f16", action="store_true")
    ap.add_argument("--ollama-create", action="store_true", help="run `ollama create` when done")
    return ap


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
