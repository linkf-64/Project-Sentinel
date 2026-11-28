# Start here: train Sentinel

This folder is a full copy of the Sentinel project (2026-11-23). It contains the training data and all the scripts.

## What is in this folder

| Item | What it is |
|---|---|
| `sentinel-train.tgz` | **The upload file for the cloud GPU.** It holds the code, the config and the training data (about 460 KB). |
| `finetune/data/train.jsonl`, `eval.jsonl` | The final training data: 672 train rows, 82 eval rows. Valid. |
| `finetune/data/final/MANIFEST.md` | The list of sources and row counts. |
| `finetune/cloud/README.md` | The full cloud guide (RunPod, Vast.ai, Colab). |
| All other folders | The full Sentinel project: voice, agent, tools, lab, notes search. |

Not in this folder (you can make them again):
- `.venv`: the Python packages. Run `uv sync` to install them.
- `finetune/outputs`: the raw public downloads (3.4 GB) and the dry-run model.

## Train on a cloud GPU

To do these steps with Claude Code, use `CLOUD-TRAINING-PROMPT.md`.

Method: LoRA in bf16. Time: 2-3.5 hours. Cost: about 1-2 USD (48 GB GPU: RTX A6000 or A40, Runpod Community Cloud).

**CAUTION:** Add only 10 USD of credit, and set auto-pay to off on the Billing page. Then your card is not charged more than 10 USD.

**WARNING:** Your data leaves this computer when you upload it. Read the data first.

1. Rent an NVIDIA GPU with 48 GB VRAM (RTX A6000 or A40), 32 GB RAM and 100 GB disk. Add your SSH key (`~/.ssh/id_ed25519.pub`) on the Runpod Settings page first.
2. Upload `sentinel-train.tgz` to the cloud box.
3. Extract it.

   ```sh
   tar xzf sentinel-train.tgz
   ```

**CAUTION:** Use `SKIP_CONVERT=1`. Without it, the script can write over the training data.

4. Start the training.

   ```sh
   TRAIN_CONFIG=finetune/cloud/lora-48gb.yaml SKIP_CONVERT=1 bash finetune/cloud/run_cloud.sh
   ```

5. Download the folder `finetune/outputs/cuda/gguf/`.
6. Click **Stop**, then **Terminate** on the pod. If you do not terminate it, the provider continues to charge you.

## Use the result

1. Copy the GGUF file and the `Modelfile` to `finetune/outputs/cuda/gguf/` in the project.
2. Create the Ollama model.

   ```sh
   ollama create sentinel-ft -f finetune/outputs/cuda/gguf/Modelfile
   ```

3. Compare it with the base model. The script sets `llm.model` only if the tuned model is not worse.

   ```sh
   uv run python -m finetune.promote --backend cuda
   ```

## Change the data

1. Change a source file (for example `finetune/data/synthetic/`).
2. Compile again.

   ```sh
   uv run python -m finetune.compile_dataset --install
   ```

3. Make the upload file again (command in `finetune/cloud/README.md`, "Before you upload").
