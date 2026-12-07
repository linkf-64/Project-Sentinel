"""Dataset schema validation (see finetune/schema.md for the rules)."""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .secrets import find_secrets

ROLES = ("system", "user", "assistant", "tool")
TOP_KEYS = {"messages", "tools"}
MAX_MESSAGE_CHARS = 60_000
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


@lru_cache(maxsize=1)
def sentinel_tools() -> dict[str, dict]:
    """Schemas of every built-in tool Sentinel uses (tools.registry plus search_notes); no plug-ins."""
    from memory.tools import SearchNotesTool
    from tools.registry import builtin_schemas

    return {**builtin_schemas(), SearchNotesTool.schema["function"]["name"]: SearchNotesTool.schema}


def tool_list() -> list[dict]:
    """Every tool schema from `sentinel_tools`, sorted by name."""
    reg = sentinel_tools()
    return [reg[k] for k in sorted(reg)]


def role_text(ex: dict, role: str) -> str:
    """Contents of every `role` message in an example, joined by newlines."""
    return "\n".join(m.get("content") or "" for m in ex.get("messages", []) if m.get("role") == role)


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def error_lines(self, limit: int = 10) -> str:
        """First `limit` errors, one per indented line (for CLI error messages)."""
        return "\n  " + "\n  ".join(self.errors[:limit])


def _check_tool_def(t: Any, where: str, rep: Report) -> str | None:
    if not isinstance(t, dict) or t.get("type") != "function" or not isinstance(t.get("function"), dict):
        rep.errors.append(f"{where}: must be {{'type': 'function', 'function': {{...}}}}")
        return None
    fn = t["function"]
    name = fn.get("name")
    if not isinstance(name, str) or not name:
        rep.errors.append(f"{where}: function.name must be a non-empty string")
        return None
    params = fn.get("parameters")
    if (
        not isinstance(params, dict)
        or params.get("type") != "object"
        or not isinstance(params.get("properties", {}), dict)
    ):
        rep.errors.append(f"{where}: function.parameters must be a JSON-schema object with 'properties'")
        return None
    known = sentinel_tools().get(name)
    if known is not None and known["function"]["parameters"] != params:
        rep.warnings.append(f"{where}: schema of tool '{name}' differs from the one Sentinel uses")
    return name


def _check_args(name: str, args: dict, params: dict, where: str, rep: Report) -> None:
    props = params.get("properties", {})
    for req in params.get("required", []):
        if req not in args:
            rep.errors.append(f"{where}: tool '{name}' is missing required argument '{req}'")
    for k, v in args.items():
        spec = props.get(k)
        if spec is None:
            rep.errors.append(f"{where}: tool '{name}' has no argument '{k}'")
            continue
        typ = spec.get("type")
        py = _TYPES.get(typ)
        if py is not None and (not isinstance(v, py) or (typ in ("integer", "number") and isinstance(v, bool))):
            rep.errors.append(f"{where}: argument '{k}' of '{name}' must be {typ}")
        elif "enum" in spec and v not in spec["enum"]:
            rep.errors.append(f"{where}: argument '{k}' of '{name}' must be one of {spec['enum']}")


def validate_example(ex: Any, rep: Report | None = None, prefix: str = "") -> Report:
    """Validate one parsed JSONL object. Errors make the file invalid; warnings do not."""
    rep = rep or Report()
    p = prefix

    def err(msg: str) -> None:
        rep.errors.append(f"{p}{msg}")

    if not isinstance(ex, dict):
        err("example must be a JSON object")
        return rep
    for k in ex:
        if k not in TOP_KEYS and not k.startswith("_"):
            err(f"unknown top-level key '{k}' (only 'messages', 'tools' and keys starting with '_' are allowed)")
    if ex.get("_placeholder"):
        rep.warnings.append(f"{p}placeholder example (not real training data)")

    # ---- tools
    tool_defs: dict[str, dict] = {}
    tools = ex.get("tools")
    if tools is not None:
        if not isinstance(tools, list) or not tools:
            err("'tools' must be a non-empty list when present")
        else:
            for i, t in enumerate(tools):
                n = _check_tool_def(t, f"{p}tools[{i}]", rep)
                if n:
                    if n in tool_defs:
                        err(f"tools[{i}]: duplicate tool '{n}'")
                    tool_defs[n] = t["function"]["parameters"]

    # ---- messages
    msgs = ex.get("messages")
    if not isinstance(msgs, list) or not msgs:
        err("'messages' must be a non-empty list")
        return rep
    pending: dict[str, str] = {}       # tool_call id -> tool name, not yet answered
    seen_ids: set[str] = set()
    seen_user = False
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            err(f"messages[{i}] must be an object")
            continue
        role = m.get("role")
        if role not in ROLES:
            err(f"messages[{i}].role must be one of {ROLES}")
            continue
        content = m.get("content")
        if content is not None and not isinstance(content, str):
            err(f"messages[{i}].content must be a string" + (" or null" if role == "assistant" else ""))
            continue
        if isinstance(content, str) and len(content) > MAX_MESSAGE_CHARS:
            err(f"messages[{i}].content is longer than {MAX_MESSAGE_CHARS} characters")
        if pending and role != "tool":
            err(f"messages[{i}]: tool call(s) {sorted(pending)} got no 'tool' reply before this {role} message")
            pending.clear()
        if role == "system":
            if i != 0:
                err(f"messages[{i}]: a system message is only allowed first")
            if not content or not content.strip():
                err(f"messages[{i}].content must not be empty")
        elif role == "user":
            seen_user = True
            if not content or not content.strip():
                err(f"messages[{i}].content must not be empty")
        elif role == "assistant":
            if not seen_user:
                err(f"messages[{i}]: an assistant message needs a user message before it")
            calls = m.get("tool_calls")
            if calls is None:
                if not content or not content.strip():
                    err(f"messages[{i}]: assistant needs non-empty content or tool_calls")
            else:
                if not isinstance(calls, list) or not calls:
                    err(f"messages[{i}].tool_calls must be a non-empty list")
                    continue
                for j, c in enumerate(calls):
                    cw = f"messages[{i}].tool_calls[{j}]"
                    if (
                        not isinstance(c, dict)
                        or c.get("type") != "function"
                        or not isinstance(c.get("function"), dict)
                    ):
                        err(f"{cw} must be {{'id', 'type': 'function', 'function': {{'name', 'arguments'}}}}")
                        continue
                    cid = c.get("id")
                    if not isinstance(cid, str) or not cid:
                        err(f"{cw}.id must be a non-empty string")
                        continue
                    if cid in seen_ids:
                        err(f"{cw}.id '{cid}' is used twice")
                    seen_ids.add(cid)
                    name = c["function"].get("name")
                    raw = c["function"].get("arguments")
                    if not isinstance(raw, str):
                        err(f"{cw}.function.arguments must be a JSON string (not an object)")
                        continue
                    try:
                        args = json.loads(raw)
                    except json.JSONDecodeError as e:
                        err(f"{cw}.function.arguments is not valid JSON ({e.msg})")
                        continue
                    if not isinstance(args, dict):
                        err(f"{cw}.function.arguments must decode to a JSON object")
                        continue
                    params = None
                    if tool_defs:
                        params = tool_defs.get(name)
                        if params is None:
                            err(f"{cw}: tool '{name}' is not listed in this example's 'tools'")
                    else:
                        spec = sentinel_tools().get(name)
                        if spec is None:
                            err(f"{cw}: unknown tool '{name}' (known: {', '.join(sorted(sentinel_tools()))})")
                        else:
                            params = spec["function"]["parameters"]
                    if params is not None:
                        _check_args(name, args, params, cw, rep)
                    pending[cid] = str(name)
        elif role == "tool":
            cid = m.get("tool_call_id")
            if cid not in pending:
                err(f"messages[{i}].tool_call_id {cid!r} does not match an open tool call")
            else:
                del pending[cid]
            if not content or not content.strip():
                err(f"messages[{i}].content must not be empty")
        # secrets
        if isinstance(content, str):
            for f in find_secrets(content):
                err(f"messages[{i}]: possible {f.kind} at line {f.line} (scrub it before training or sharing)")
    if msgs and isinstance(msgs[-1], dict):
        last = msgs[-1]
        if last.get("role") != "assistant":
            err("the last message must have role 'assistant'")
    if pending:
        # allowed only when the final message is the assistant call itself
        if not (isinstance(msgs[-1], dict) and msgs[-1].get("role") == "assistant"):
            err(f"tool call(s) {sorted(pending)} got no 'tool' reply")
    return rep


def iter_jsonl(path: Path) -> Iterable[tuple[int, Any, str | None]]:
    """Yield (line_number, parsed_or_None, parse_error_or_None) for each non-blank line."""
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                yield n, json.loads(line), None
            except json.JSONDecodeError as e:
                yield n, None, f"invalid JSON ({e.msg})"


def read_jsonl(path: Path) -> list[dict]:
    """Read all non-blank lines of a JSONL file."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    """Write rows as UTF-8 JSONL with LF line ends. Create parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def validate_rows(rows: Iterable[dict], label: str = "row") -> Report:
    """Validate examples in memory; error prefixes are '<label> <n>: '."""
    rep = Report()
    for i, ex in enumerate(rows, 1):
        validate_example(ex, rep, prefix=f"{label} {i}: ")
    return rep


def validate_file(path: Path) -> tuple[Report, int]:
    """Validate a whole JSONL file. Returns (report, example_count)."""
    rep = Report()
    count = 0
    for n, obj, perr in iter_jsonl(path):
        count += 1
        if perr:
            rep.errors.append(f"line {n}: {perr}")
            continue
        validate_example(obj, rep, prefix=f"line {n}: ")
    if count == 0:
        rep.errors.append("file has no examples")
    return rep, count
