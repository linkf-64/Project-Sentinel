#!/usr/bin/env bash
# One command on the cloud box: convert -> validate -> train (cuda) -> export.
#   bash finetune/cloud/run_cloud.sh
# Settings come from the finetune: section of config.yaml. Optional environment variables:
#   SKIP_INSTALL=1       dependencies are already installed
#   SKIP_CONVERT=1       use finetune/data/train.jsonl and eval.jsonl as they are
#   BASE_MODEL=<repo>    override finetune.backends.cuda.base_model (for example Qwen/Qwen3.5-9B)
#   TORCH_INDEX_URL=...  for example https://download.pytorch.org/whl/cu128 when the default torch wheel does not match the driver
#   QUANT=Q4_K_M         override finetune.export.cuda.quant
#   TRAIN_CONFIG=<yaml>  extra settings merged over finetune: (for example finetune/cloud/lora-48gb.yaml = LoRA bf16)
# No account, key or token is needed: the base model repos are public.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ROOT="$PWD"
VENV="${VENV:-$ROOT/.venv-cloud}"
PY="$VENV/bin/python"

say() { printf '\n==> %s\n' "$*"; }

if ! command -v nvidia-smi >/dev/null 2>&1 || ! nvidia-smi -L >/dev/null 2>&1; then
  echo "error: no NVIDIA GPU found (nvidia-smi failed). Use a GPU instance." >&2
  exit 1
fi
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
if [ -n "${TRAIN_CONFIG:-}" ]; then
  [ -f "$TRAIN_CONFIG" ] || { echo "error: TRAIN_CONFIG file $TRAIN_CONFIG not found" >&2; exit 1; }
  if grep -Eq '^[[:space:]]*load_in_4bit:[[:space:]]*false' "$TRAIN_CONFIG"; then
    VRAM_MIB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | tr -d ' ')
    if [ "${VRAM_MIB:-0}" -lt 40000 ]; then
      echo "error: $TRAIN_CONFIG is LoRA in bf16 and needs a 48 GB GPU; this GPU has ${VRAM_MIB} MiB." >&2
      echo "       Stop the pod now, or run without TRAIN_CONFIG for QLoRA." >&2
      exit 1
    fi
  fi
fi

if [ "${SKIP_INSTALL:-0}" != "1" ]; then
  say "1/5 install dependencies"
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 "$VENV"
    PIP=(uv pip install --python "$PY")
  else
    python3 -m venv "$VENV"
    "$PY" -m pip install --upgrade pip
    PIP=("$PY" -m pip install)
  fi
  if [ -n "${TORCH_INDEX_URL:-}" ]; then
    "${PIP[@]}" --index-url "$TORCH_INDEX_URL" torch==2.14.1 torchvision==0.29.2
  fi
  "${PIP[@]}" -r finetune/cloud/requirements-cloud.txt
fi

export HF_HUB_ENABLE_HF_TRANSFER=0
export TOKENIZERS_PARALLELISM=false

if [ "${SKIP_CONVERT:-0}" != "1" ] && find data/raw -type f \( -name '*.md' -o -name '*.markdown' \) 2>/dev/null | grep -q .; then
  say "2/5 convert data/raw -> finetune/data/train.jsonl and eval.jsonl (secrets are scrubbed)"
  "$PY" -m finetune.convert convert --secrets scrub
else
  say "2/5 convert skipped (no Markdown in data/raw, or SKIP_CONVERT=1)"
fi

say "3/5 validate"
for f in finetune/data/train.jsonl finetune/data/eval.jsonl; do
  [ -f "$f" ] || { echo "error: $f is missing" >&2; exit 1; }
done
"$PY" -m finetune.convert validate finetune/data/train.jsonl finetune/data/eval.jsonl

say "4/5 train (cuda)"
TRAIN_ARGS=(--backend cuda)
[ -n "${TRAIN_CONFIG:-}" ] && TRAIN_ARGS+=(--config "$TRAIN_CONFIG")
[ -n "${BASE_MODEL:-}" ] && TRAIN_ARGS+=(--base-model "$BASE_MODEL")
"$PY" -m finetune.train "${TRAIN_ARGS[@]}"

say "5/5 export (merge, GGUF, quantize, Modelfile)"
EXPORT_ARGS=(--backend cuda --fetch-llama-cpp)
[ -n "${TRAIN_CONFIG:-}" ] && EXPORT_ARGS+=(--config "$TRAIN_CONFIG")
[ -n "${QUANT:-}" ] && EXPORT_ARGS+=(--quant "$QUANT")
"$PY" -m finetune.export "${EXPORT_ARGS[@]}"

say "done. Download this folder (GGUF + Modelfile):"
ls -lh finetune/outputs/cuda/gguf/
