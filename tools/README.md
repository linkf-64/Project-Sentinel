# tools/

Tool layer. Every tool implements `core.interfaces.Tool`; confirmation happens here via an injected `Confirmer`.

- `registry.build_tools(cfg, confirmer)` -> built-in tools (`registry.BUILTIN_TOOLS`) + plug-ins; `registry.builtin_schemas()` -> name -> schema without building tools; `registry.abort()` kills all running subprocesses (process groups).
- `scope.py` — loads scope.yaml; `Scope.check_target()` handles IP, CIDR, range, hostname, URL. `excluded` is a hard block (never confirmable). Resolution failure = out of scope.
- `base.py` — `BaseTool.run()` gate: scope check -> destructive / out_of_scope / exploit confirmation -> execute -> audit. Also `run_process`, `abort`, destructive/exploit pattern detection, target extraction from shell commands.
- `shell.py` — `kali_shell` (docker exec) and `host_shell` (allowlist, no metacharacters, shell=False).
- `files.py` — `read_file`/`write_file`/`list_dir`, realpath containment.
- `nmap.py`, `web.py` (whatweb, ffuf, nikto), `exploitdb.py` (searchsploit) — run in the Kali container, parsed summaries.
- `audit.py` — JSONL audit log (`tools.audit_log`), thread-safe, output truncated to 64 KiB (`MAX_OUT`) + sha256 of the full output. Also the readers (`load_entries`, `filter_entries`, `status`, ...) that `scripts/audit_view.py` and the GUI audit window use.

Optional config keys: `tools.files.max_read_bytes` (default 100000).
Tests: `uv run pytest tests/tools` (no Docker needed).
