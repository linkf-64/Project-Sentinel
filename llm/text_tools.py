"""Tool calls written as text (json_fallback, and models that ignore the native tools API).

parse_text_tool_calls finds the calls in a finished reply; Holdback keeps a possible call out of the
spoken stream until the reply ends.
"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from typing import Any

from core.text import partial_suffix

MARKERS = ("<tool_call>", "```", "{")


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


def tool_names(tools: list[dict] | None) -> set[str] | None:
    """Names of the tools in OpenAI function schemas (None when no tools were given)."""
    if not tools:
        return None
    names = set()
    for t in tools:
        fn = (t.get("function") or t) if isinstance(t, dict) else None
        n = fn.get("name") if isinstance(fn, dict) else None
        if isinstance(n, str) and n:
            names.add(n)
    return names


def _coerce_call(obj: Any, known: set[str] | None = None, need_args: bool = False) -> dict | None:
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("function"), dict):  # OpenAI-ish nesting
        obj = obj["function"]
    name = obj.get("tool")
    if not name:
        name = obj.get("name") or obj.get("tool_name")
        if need_args and name and not any(k in obj for k in ("arguments", "parameters")):
            return None  # {"name": "Alice", "age": 3} is data, not a call
    if not isinstance(name, str) or not name:
        return None
    if known is not None and name not in known:
        return None
    args = obj.get("arguments", obj.get("parameters", obj.get("args", {})))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return {"id": new_call_id(), "name": name, "arguments": {"_raw": args}}
    if args is None:
        args = {}
    if not isinstance(args, dict):
        args = {"_raw": args}
    return {"id": new_call_id(), "name": name, "arguments": args}


def _json_objects(text: str) -> Iterator[tuple[Any, int, int]]:
    """Every JSON value that starts at a "{" in text, as (value, start, end)."""
    dec = json.JSONDecoder()
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        yield obj, i, end
        i = end


def parse_text_tool_calls(text: str, known: set[str] | None = None) -> tuple[str, list[dict]]:
    """Extract tool calls from text. Returns (remaining_text, calls).

    Handles <tool_call>{...}</tool_call>, ```json fenced blocks and bare
    {"tool": ..., "arguments": {...}} objects. With `known` (tool names), only
    calls to those tools are accepted; the {"name": ...} form (outside
    <tool_call> tags) also needs an "arguments"/"parameters" key.
    """
    calls: list[dict] = []
    spans: list[tuple[int, int]] = []

    for m in re.finditer(r"<tool_call>(.*?)(?:</tool_call>|$)", text, re.S):
        found = False
        for obj, _, _ in _json_objects(m.group(1)):
            c = _coerce_call(obj, known)
            if c:
                calls.append(c)
                found = True
        if found:
            spans.append(m.span())
    for m in re.finditer(r"```(?:json|tool_call)?\s*\n?(.*?)```", text, re.S):
        if any(s <= m.start() < e for s, e in spans):
            continue
        found = False
        for obj, _, _ in _json_objects(m.group(1)):
            c = _coerce_call(obj, known, need_args=True)
            if c:
                calls.append(c)
                found = True
        if found:
            spans.append(m.span())
    if not calls:
        for obj, start, end in _json_objects(text):
            c = (
                _coerce_call(obj, known, need_args=True)
                if isinstance(obj, dict) and ("tool" in obj or "name" in obj)
                else None
            )
            if c:
                calls.append(c)
                spans.append((start, end))
    rest = text
    for s, e in sorted(spans, reverse=True):
        rest = rest[:s] + rest[e:]
    return rest.strip(), calls


class Holdback:
    """Emits text until a possible tool-call marker; holds the rest for parsing.

    strict (json_fallback): hold from any marker.
    lenient (auto): hold only if the reply STARTS with a marker, or a
    <tool_call> tag appears anywhere; later braces/fences stream through.
    """

    def __init__(self, strict: bool) -> None:
        self.strict = strict
        self.started = strict  # lenient mode: has non-whitespace prose begun?
        self.held = ""
        self.pending = ""

    def feed(self, text: str) -> str:
        if self.held:
            self.held += text
            return ""
        s = self.pending + text
        self.pending = ""
        if not self.started:
            lead = s.lstrip()
            if not lead:
                self.pending = s
                return ""
            if any(lead.startswith(m) for m in MARKERS):
                self.held = lead
                return ""
            if any(m.startswith(lead) for m in MARKERS):  # partial marker
                self.pending = s
                return ""
            self.started = True
        markers = MARKERS if self.strict else ("<tool_call>",)
        idx = [i for i in (s.find(m) for m in markers) if i >= 0]
        if idx:
            i = min(idx)
            self.held = s[i:]
            return s[:i]
        keep = max((partial_suffix(s, m) for m in markers), default=0)
        self.pending = s[len(s) - keep:] if keep else ""
        return s[: len(s) - keep]

    def rest(self) -> str:
        return self.held + self.pending
