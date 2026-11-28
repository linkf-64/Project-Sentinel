# Sentinel dataset (final, 2026-11-23)

| File | Rows | Use |
|---|---|---|
| `train.jsonl` | 672 | Training |
| `eval.jsonl` | 82 | Test (the model does not train on these) |
| `all.jsonl` | 754 | Both files in one file, for reading only |
| `MANIFEST.md` | | Sources and row counts |

Format: one JSON object per line, OpenAI chat format with tool calls. See `finetune/schema.md`.

**CAUTION:** This folder is a copy. The training uses `finetune/data/train.jsonl` and `finetune/data/eval.jsonl`. If you change a file here, the training does not see the change. To change the data, edit the source files and run `uv run python -m finetune.compile_dataset --audit --install`.

**CAUTION:** Do not train on `all.jsonl`. It includes the test rows, so the test result becomes false.
