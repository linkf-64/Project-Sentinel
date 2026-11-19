# Sentinel status (paused 2026-11-20)

Work stopped for a computer shutdown. This file tells the next session where to continue.

## Milestones

| # | Milestone | Status |
|---|---|---|
| 0 | Hardware report and model choice | Done. Model: Qwen3.5 9B abliterated (Ollama). |
| 1 | Text chat CLI | Done. |
| 2 | Voice loop (< 2.5 s) | **Paused by the user. Do this last.** First measurement failed: 150-420 s to first audio, because the laptop had no free RAM (2.4 GB free, 5.4 GB swap, model 15% on CPU). Do `scripts/latency.py` again with Firefox, Discord and the Claude desktop app closed. |
| 3 | Tools | Done. Live test passed: DVWA scan ran in Kali; `8.8.8.8` was blocked (`blocked:out_of_scope`). |
| 4 | Lab | Done for recon (nmap, whatweb, ffuf, nikto on DVWA). DVWA login and authenticated testing not tested. |
| 5 | Memory / RAG | Done (code and tests). |
| 6 | Fine-tune pipeline | **In progress. Not reviewed.** See below. |
| 7 | Polish | Done: `README.md`, `scripts/setup.sh`, `scripts/audit_view.py`. |

## Milestone 6: where to continue

A Sonnet subagent wrote the pipeline files, then stopped before the end:

- Written: `finetune/` (schema, convert, train, eval, export, cloud package, README), `tests/finetune/`, the `finetune:` section in `config.yaml`, the `finetune` dependency group in `pyproject.toml`.
- Tests: the full suite passed (218 passed, 1 deselected) after the stop.
- **Not done:** the dry run. The CPU training, GGUF export, `ollama create sentinel-dryrun` and eval did not run. `finetune/outputs/` only has a partial `llama.cpp` download.
- **Not done:** orchestrator review of the subagent code.

Plan agreed with the user:
1. Dry run on the laptop: tiny model (`Qwen/Qwen3-0.6B`) on the CPU.
2. Real training of the 9B model on a rented cloud GPU (24 GB NVIDIA), with `finetune/cloud/run_cloud.sh`. The user's own PC (GTX 1660, 6 GB) is too small.
3. The user adds the real dataset (own CTF writeups and notes) to `data/raw/` after the dry run.

## Other changes this session

- `agent/system_prompt.txt`: two fixes. A blocked tool did not run; target files are on the target, not on the laptop. Not tested live yet.
- `scripts/latency.py`: voice latency measurement (STT -> agent -> Piper first audio).

## Open items

- The user must log out and log in again so the session gets the `docker` group. Until then, Docker needs `sudo`.
- Lab containers do not start automatically after a reboot (`restart: "no"`). Start them with `cd docker && docker compose --profile all up -d`.
