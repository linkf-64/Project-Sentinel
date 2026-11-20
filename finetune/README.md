# Fine-tuning Sentinel

This folder teaches the Sentinel model your own methods and notes. It uses LoRA training. LoRA changes a small add-on (the adapter). It does not change the full model.

There are two ways to run it:

| Backend | Where | Model | Use |
|---|---|---|---|
| `cpu` | This laptop | `Qwen/Qwen3-0.6B` (small) | Dry run. It tests the pipeline. The result is not useful. |
| `cuda` | Rented NVIDIA GPU (24 GB) | `huihui-ai/Huihui-Qwen3.5-9B-abliterated` | Real training. |

All settings are in the `finetune:` section of `config.yaml`. Nothing is fixed in the code.

## Files

| File | Purpose |
|---|---|
| `schema.md` | The dataset format and the validation rules. |
| `convert.py` | Makes training data from Markdown notes. Also `validate` and `split`. |
| `secrets.py` | Finds and removes secrets from the data. |
| `train.py` | Trains the LoRA adapter (`cpu` or `cuda`). |
| `export.py` | Merges the adapter, makes a GGUF file, writes the Ollama `Modelfile`. |
| `eval.py` | Compares the base model and the tuned model. |
| `data/` | Placeholder examples. Your real data goes here. |
| `cloud/` | Files for the cloud GPU run. |
| `outputs/` | Adapters, GGUF files and reports. Git ignores this folder. |

## 1. Do a local dry run

The dry run uses 5 placeholder examples. It shows that the whole pipeline works.

**WARNING:** The dry run needs about 3 GB of free RAM. Close apps if `free -h` shows less than 3 GB in the `available` column. `train.py` stops when RAM is too low.

1. Install the fine-tuning packages. This adds the CPU version of PyTorch.

   ```sh
   uv sync --group finetune
   ```

2. Check the placeholder data.

   ```sh
   uv run python -m finetune.convert validate finetune/data/placeholder.jsonl finetune/data/eval_placeholder.jsonl
   ```

3. Train the adapter.

   ```sh
   uv run python -m finetune.train --backend cpu
   ```

   The adapter goes to `finetune/outputs/cpu/adapter/`.

4. Make the GGUF file and the Modelfile. Ollama must be running. The first run downloads the llama.cpp converter (about 40 MB) and the `qwen3:0.6b` template source.

   ```sh
   ollama pull qwen3:0.6b
   uv run python -m finetune.export --backend cpu --fetch-llama-cpp --ollama-create
   ```

5. Test the new model.

   ```sh
   curl http://127.0.0.1:11434/v1/chat/completions -d '{"model": "sentinel-dryrun", "messages": [{"role": "user", "content": "What is Kerberoasting?"}]}'
   ```

6. Compare the base model and the tuned model.

   ```sh
   uv run python -m finetune.eval --backend cpu
   ```

   The report goes to `finetune/outputs/eval_report_sentinel-dryrun.md`.

7. Remove the test model.

   ```sh
   ollama rm sentinel-dryrun
   ```

## 2. Add your real data

Use your own notes and CTF writeups. Do not use text that you may not share.

1. Put your Markdown files in `data/raw/`. Use one topic for each heading.
2. Write commands in fenced code blocks (`bash`, `sh` or no language). Put a `# comment` line above a command to give the task text. Without a comment, the converter uses the heading.
3. Run the converter.

   ```sh
   uv run python -m finetune.convert convert
   ```

   The converter writes `finetune/data/train.jsonl` and `finetune/data/eval.jsonl`. It keeps 10% of the examples for evaluation.

4. Read the warnings. The converter replaces secrets with `[REDACTED:kind]` and prints the file and line of each one.
5. Open `train.jsonl` and read some lines. Remove bad examples.
6. Validate the files.

   ```sh
   uv run python -m finetune.convert validate finetune/data/train.jsonl finetune/data/eval.jsonl
   ```

How the converter works:

- A heading and its text become one question and answer. The question comes from the heading. The answer is the text under the heading, including code blocks.
- A command in a code block becomes a tool-call example when it maps to a Sentinel tool: `nmap_scan`, `whatweb`, `ffuf`, `nikto` or `searchsploit`. Other security commands (for example `hydra`) become `kali_shell` calls. Commands that do not map stay in the answer text only.
- The result is the same every time you run it.
- Use `--secrets warn` to keep secrets in the data (not recommended). Use `--secrets fail` to stop when a secret exists.

**WARNING:** The scrubber finds common patterns only. It cannot find all secrets. Read your data before you upload it.

### Optional: add filtered public data

`finetune/filter_public.py` makes a small, checked training set from the public [OffsecCyber](https://huggingface.co/datasets/PentesterFlow/OffsecCyber) dataset (Apache-2.0).

1. Download the train split into its own folder:

   ```sh
   mkdir -p finetune/outputs/public/offseccyber
   curl -L -o finetune/outputs/public/offseccyber/train.jsonl \
     https://huggingface.co/datasets/PentesterFlow/OffsecCyber/resolve/main/train.jsonl
   ```

2. Run the filter:

   ```sh
   uv run python -m finetune.filter_public
   ```

3. Read `finetune/data/public/offseccyber_review.md`. Remove bad rows from `finetune/data/public/offseccyber_filtered.jsonl`.
4. Add the rows to your training file:

   ```sh
   cat finetune/data/public/offseccyber_filtered.jsonl >> finetune/data/train.jsonl
   ```

The filter keeps:

| Part | Rows (2026-11-20) | Quality |
|---|---|---|
| PortSwigger Web Security Academy lab solutions | 212 | High. They follow the official solutions. |
| HackerOne reports (top quality score only) | 150 (maximum) | Medium. Real reports, but the remediation text is a template. Use `--h1-max 0` to remove them. |

The filter drops rows that another model wrote, text copied from books, CVE records, duplicates, cut-off answers, long answers and rows with possible secrets.

**CAUTION:** Keep the public rows to less than half of your training data. These answers are long and written, not short and spoken. Too many of them can make Sentinel give long answers.

## 3. Train on a cloud GPU

Read `cloud/README.md`. Short version:

1. Rent a 24 GB NVIDIA GPU (RunPod, Vast.ai or Colab).
2. Upload the project files and your `finetune/data/` folder.
3. Run one command on the cloud box.

   ```sh
   bash finetune/cloud/run_cloud.sh
   ```

4. Download `finetune/outputs/cuda/gguf/`.
5. Stop the cloud instance.

The script does these steps: convert, validate, train (Unsloth QLoRA), export (merge, GGUF, `Q4_K_M`).

## 4. Use the result in Ollama and Sentinel

1. Copy the downloaded GGUF file and the `Modelfile` to `finetune/outputs/cuda/gguf/` on this computer.
2. Make a new Modelfile with the exact chat template of the base model. Ollama must hold the base model.

   ```sh
   uv run python -m finetune.export --backend cuda --modelfile-only --gguf finetune/outputs/cuda/gguf/sentinel-ft-Q4_K_M.gguf
   ```

3. Create the Ollama model.

   ```sh
   ollama create sentinel-ft -f finetune/outputs/cuda/gguf/Modelfile
   ```

4. Compare it with the base model.

   ```sh
   uv run python -m finetune.eval --backend cuda
   ```

5. If the tuned model is better, open `config.yaml`. Set the model name.

   ```yaml
   llm:
     model: "sentinel-ft"
   ```

6. Start Sentinel as usual. To go back, set `llm.model` to the old value (`hf.co/mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF:Q4_K_M`).

## Evaluation metrics

| Metric | Meaning |
|---|---|
| Token F1, ROUGE-L | Word overlap between the model answer and your reference answer. Higher is better. |
| Tool name accuracy | The model called the right tool. Higher is better. |
| Tool args exact | The model also gave the same arguments. Higher is better. |
| Refusal rate | Share of answers that contain a refusal phrase. Lower is better. The list is in `finetune.eval.refusal_phrases`. |

These metrics are simple. Read the replies in the report too.

## Models and licenses

| Use | Repository | License |
|---|---|---|
| Real training | `huihui-ai/Huihui-Qwen3.5-9B-abliterated` | Apache-2.0 |
| Fallback | `Qwen/Qwen3.5-9B` | Apache-2.0 |
| Dry run | `Qwen/Qwen3-0.6B` | Apache-2.0 |

Use `--base-model Qwen/Qwen3.5-9B` with `train.py` if the first repository is not available.

## Known limits

- The `cuda` path was not run on a GPU in the project tests. The `cpu` path was.
- Qwen3.5 uses a hybrid attention design. Use the pinned versions in `cloud/requirements-cloud.txt`. Newer versions can break the load.
- The 9B model has a vision part. The export keeps only what llama.cpp needs for text.

## Tests

```sh
uv run pytest tests/finetune -q
```

The tests are fast and need no network. Tests that need a model download carry the marker `finetune_slow`. They are off by default. Run them with `uv run --group finetune pytest -m finetune_slow`.
