# memory

- `history.py`: SQLite conversation store (`History`): `new_session`, `append`, `load`, `list_sessions`, `search` (FTS5).
- `rag.py`: `NotesIndex`, with heading-aware chunking, fastembed (ONNX) embeddings, LanceDB; incremental `reindex`, `search`.
- `tools.py`: `SearchNotesTool` (`search_notes`, risk `read`).
- `cli.py`: `uv run python -m memory.cli reindex [--full] | search "q" | stats | history list`.

Config keys (`memory:`): `history_db`, `notes_dir`, `index_dir`, `embedding_model`, `top_k`.
Example notes live in `data/notes/examples/`. Citations look like
`notes/ad/kerberoasting.md#Attack (lines 12-30)` (path relative to `notes_dir`, prefixed `notes/`).
