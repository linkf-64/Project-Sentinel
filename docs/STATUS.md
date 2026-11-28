# Sentinel status (updated 2026-11-20)

This file tells the next session where to continue.

## Milestones

| # | Milestone | Status |
|---|---|---|
| 0 | Hardware report and model choice | Done. Model: Qwen3.5 9B abliterated (Ollama). |
| 1 | Text chat CLI | Done. |
| 2 | Voice loop (first sound < 2.5 s, answer < 5 s; revised 2026-11-26) | See `docs/HANDOVER.md` section 7 for the 2026-11-26 state. Older notes: First measurement failed (150-420 s to first audio). Two causes found: (1) low free RAM; (2) the model "thought" before every reply, because Ollama `/v1` ignores `think: false`. Cause 2 is fixed (see below). After the fix: first text 16 s on a cold prompt, 1.9 s with a warm prompt cache. Do `scripts/latency.py` again, with Firefox, Discord and the Claude desktop app closed. |
| 3 | Tools | Done. Live test passed: DVWA scan ran in Kali; `8.8.8.8` was blocked (`blocked:out_of_scope`). |
| 4 | Lab | Done for recon (nmap, whatweb, ffuf, nikto on DVWA). DVWA login and authenticated testing not tested. |
| 5 | Memory / RAG | Done (code and tests). |
| 6 | Fine-tune pipeline | **Done (dry run).** Real training waits for the user's dataset and a cloud GPU. |
| 7 | Polish | Done: `README.md`, `scripts/setup.sh`, `scripts/audit_view.py`. |

## Milestone 6: dry run result (2026-11-20)

All steps passed on the laptop with `Qwen/Qwen3-0.6B` and the 5 placeholder examples:

| Step | Result |
|---|---|
| Convert + validate | Placeholders valid. Fixture notes: 11 examples, 3 fake secrets found and scrubbed. |
| Train (CPU, LoRA, 5 steps) | 18.7 s. Adapter in `finetune/outputs/cpu/adapter`. |
| Export | Q8_0 GGUF, 640 MB, plus Modelfile. `ollama create sentinel-dryrun` passed, and the model answered through `/v1/chat/completions`. |
| Eval | Report in `finetune/outputs/eval_report_sentinel-dryrun.md`. Numbers are not meaningful (placeholder data). |
| Tests | 225 passed, 1 deselected. |

The test models `sentinel-dryrun` and `qwen3:0.6b` were removed from Ollama after the test. `finetune/outputs/` (gitignored) still has the adapter, GGUF and report.

Fixes made during the review and the dry run:
- `export.py`: every llama.cpp download is checked against a sha256 pinned in `config.yaml` (`finetune.export.llama_cpp`). A mismatch deletes the file and stops. The `llama-quantize` binary is only downloaded when the quant needs it (not for Q8_0/f16/bf16/f32). An unverified binary from the first subagent run was deleted. New tests: `tests/finetune/test_export_fetch.py`.
- `config.yaml` `finetune.backends.cpu.dtype`: `float32`, not `bfloat16`. This CPU has no native bf16, so one step took 852 s in bf16 and 4 s in float32. `min_free_ram_gb` is now 4.0.
- `config.yaml` `llm.extra_body` and `finetune.eval.extra_body`: added `reasoning_effort: "none"`. Ollama `/v1` ignores `think: false` alone. Without the fix, the 9B model used all 300 test tokens for hidden reasoning and gave an empty answer.

## Next steps for milestone 6 (user actions)

1. The user adds their own notes and CTF writeups to `data/raw/` (Markdown). No passwords, keys or client data.
2. Convert and check: `uv run python -m finetune.convert convert`, then `validate`.
3. Rent a 24 GB NVIDIA GPU and follow `finetune/cloud/README.md` (`run_cloud.sh`).
4. Copy the GGUF back, `ollama create`, and set `llm.model` in `config.yaml`.

## Other changes

- `agent/system_prompt.txt`: two fixes. A blocked tool did not run; target files are on the target, not on the laptop. Not tested live yet.
- `scripts/latency.py`: voice latency measurement (STT -> agent -> Piper first audio).

## Open items

- Lab containers do not start automatically after a reboot (`restart: "no"`). Start them with `cd docker && docker compose --profile all up -d`.
- The new system prompt rules and the thinking fix have not had a full live tool test yet.
