"""OpenAI-compatible streaming LLM client (Ollama, llama-server, vLLM, cloud).

Yields normalized deltas: {"content": str} ... then optionally
{"tool_calls": [{"id", "name", "arguments": dict}]}.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Iterator
from typing import Any

THINK_OPEN, THINK_CLOSE = "<think>", "</think>"
_MARKERS = ("<tool_call>", "```", "{")
LEAD_WINDOW = 300  # default chars held back at the start of a reply (when enabled) to spot a pre-filled "<think>" block


class ThinkStripper:
    """Streaming filter removing <think>...</think> blocks (tags may split across chunks)."""

    def __init__(self, lead_window: int = 0) -> None:
        self.buf = ""
        self.inside = False
        self.dropped = 0  # characters of thinking text removed so far
        # Some chat templates pre-fill "<think>", so the stream is "reasoning</think>answer".
        # Until we know which case this is, the first lead_window characters are held back.
        self.lead_window = lead_window
        self.started = lead_window <= 0
        self.strip_nl = False  # right after </think>: drop the newlines that arrive in a later chunk

    def feed(self, text: str) -> str:
        self.buf += text
        if self.strip_nl and not self.inside:
            self.buf = self.buf.lstrip("\n")
            if self.buf:
                self.strip_nl = False
        if not self.started:
            close = self.buf.find(THINK_CLOSE)
            opened = self.buf.find(THINK_OPEN)
            if close >= 0 and (opened < 0 or close < opened):
                self.dropped += close  # reasoning whose "<think>" the template already wrote
                self.buf = self.buf[close + len(THINK_CLOSE):].lstrip("\n")
                self.strip_nl = not self.buf
                self.started = True
            elif opened >= 0 or len(self.buf) > self.lead_window:
                self.started = True
            else:
                return ""
        out = []
        while True:
            if self.inside:
                i = self.buf.find(THINK_CLOSE)
                if i < 0:
                    keep = _partial_suffix(self.buf, THINK_CLOSE)
                    self.dropped += len(self.buf) - keep
                    self.buf = self.buf[len(self.buf) - keep:] if keep else ""
                    break
                self.dropped += i
                self.buf = self.buf[i + len(THINK_CLOSE):].lstrip("\n")
                self.strip_nl = not self.buf
                self.inside = False
            else:
                i = self.buf.find(THINK_OPEN)
                if i < 0:
                    keep = _partial_suffix(self.buf, THINK_OPEN)
                    out.append(self.buf[: len(self.buf) - keep])
                    self.buf = self.buf[len(self.buf) - keep:]
                    break
                out.append(self.buf[:i])
                self.buf = self.buf[i + len(THINK_OPEN):]
                self.inside = True
        return "".join(out)

    def flush(self) -> str:
        self.started = True
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


class ThinkOverflow(Exception):
    """The model thought for longer than agent.quick.max_think_chars before it said anything."""


THINK_ON = {"think": True, "reasoning_effort": "high"}
NO_THINK_BODY = {"think": False, "reasoning_effort": "none"}
NO_THINK_NOTE = "Answer directly now. Do not reason step by step."


def _partial_suffix(s: str, token: str) -> int:
    """Length of longest suffix of s that is a proper prefix of token."""
    for n in range(min(len(token) - 1, len(s)), 0, -1):
        if s.endswith(token[:n]):
            return n
    return 0


def strip_think(text: str) -> str:
    text = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.S)
    return re.sub(r"^.*?</think>\s*", "", text, flags=re.S) if "</think>" in text else text


# ---------------------------------------------------------------- JSON fallback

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
            return {"id": _cid(), "name": name, "arguments": {"_raw": args}}
    if args is None:
        args = {}
    if not isinstance(args, dict):
        args = {"_raw": args}
    return {"id": _cid(), "name": name, "arguments": args}


def _cid() -> str:
    return "call_" + uuid.uuid4().hex[:12]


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


class _Holdback:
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
            if any(lead.startswith(m) for m in _MARKERS):
                self.held = lead
                return ""
            if any(m.startswith(lead) for m in _MARKERS):  # partial marker
                self.pending = s
                return ""
            self.started = True
        markers = _MARKERS if self.strict else ("<tool_call>",)
        idx = [i for i in (s.find(m) for m in markers) if i >= 0]
        if idx:
            i = min(idx)
            self.held = s[i:]
            return s[:i]
        keep = max((_partial_suffix(s, m) for m in markers), default=0)
        self.pending = s[len(s) - keep:] if keep else ""
        return s[: len(s) - keep]

    def rest(self) -> str:
        return self.held + self.pending


# ---------------------------------------------------------------- client

def _complete_json(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


def _merge_tool_delta(acc: dict, by_idx: dict, by_id: dict, last: list, tc: Any) -> None:
    """Merge one streamed tool_call fragment into `acc`.

    Slots use an internal counter, because some servers send every parallel call with
    index=0, or no index at all.  A fragment continues a slot when it has the same id or
    index; a new id (or, without index, a new name) starts a new slot.
    """
    idx = getattr(tc, "index", None)
    tid = getattr(tc, "id", None) or None
    fn = getattr(tc, "function", None)
    name = getattr(fn, "name", None) or "" if fn is not None else ""
    args = getattr(fn, "arguments", None) or "" if fn is not None else ""
    key: int | None
    if tid and tid in by_id:
        key = by_id[tid]
        if idx is not None and name and acc[key]["name"] and by_idx.get(idx) != key:
            key = None  # the same id reused for another parallel call (another index)
    elif idx is not None:
        key = by_idx.get(idx)
        if key is not None and tid and acc[key]["id"] and acc[key]["id"] != tid and acc[key]["name"]:
            key = None  # same index, different call id: a new parallel call
        elif key is not None and not tid and name and acc[key]["name"] and _complete_json(acc[key]["args"]):
            key = None  # a full new name after a finished call at the same index: a new call
    else:
        key = None if (tid or name) else last[0]  # bare fragment continues the last call
    if key is None:
        key = len(acc)
        acc[key] = {"id": None, "name": "", "args": ""}
    slot = acc[key]
    if idx is not None:
        by_idx[idx] = key
    last[0] = key
    if tid:
        slot["id"] = tid
        by_id[tid] = key
    if name:
        slot["name"] += name
    if args:
        slot["args"] += args


class OpenAICompatLLM:
    def __init__(self, cfg: dict[str, Any], client: Any | None = None) -> None:
        c = cfg["llm"]
        self.cfg = c
        self.model = c["model"]
        self.temperature = c.get("temperature", 0.4)
        self.max_tokens = c.get("max_tokens", 1024)
        self.mode = c.get("tool_calling", "auto")
        self.extra_body = c.get("extra_body") or None
        # Hold back this many leading characters to catch "reasoning</think>answer" streams
        # (templates that pre-fill <think>). 0 = off: replies stream with no delay.
        self.think_lead_window = int(c.get("think_lead_window", 0) or 0)
        quick = (cfg.get("agent") or {}).get("quick") or {}
        # "quick answers" skill: limit hidden thinking (0/None = no limit)
        self.think_budget = int(quick.get("max_think_chars") or 0) if quick.get("enabled") else 0
        self.think_restarts = 0  # how many replies restarted because of too much thinking
        self._turn: dict[str, Any] = {}
        key = c.get("api_key", "local")
        if c.get("api_key_env"):
            key = os.environ.get(c["api_key_env"], key)
        if client is None:
            from openai import OpenAI

            client = OpenAI(base_url=c["base_url"], api_key=key or "local",
                            timeout=c.get("timeout_s", 120), max_retries=0)
        self.client = client

    def set_turn(self, profile: dict[str, Any] | None) -> None:
        """Per-question overrides (auto effort): think (bool), max_tokens, max_think_chars."""
        self._turn = dict(profile or {})

    @property
    def turn(self) -> dict[str, Any]:
        """The current per-question overrides (a copy)."""
        return dict(self._turn)

    def _lead_window(self) -> int:
        """Lead buffer for ThinkStripper: configured, or LEAD_WINDOW when thinking was asked for."""
        if self.think_lead_window:
            return self.think_lead_window
        body = self.extra_body or {}
        if self._turn.get("think") or (self._turn.get("think") is None and body.get("think") is True):
            return LEAD_WINDOW
        return 0

    def _kwargs(self, messages, tools, stream, extra_body=None):
        kw: dict[str, Any] = dict(model=self.model, messages=messages, stream=stream,
                                  temperature=self.temperature,
                                  max_tokens=int(self._turn.get("max_tokens") or self.max_tokens))
        if tools and self.mode != "json_fallback":
            kw["tools"] = tools
        body = extra_body if extra_body is not None else self.extra_body
        if extra_body is None and "think" in self._turn:
            body = {k: v for k, v in (body or {}).items() if k not in ("think", "reasoning_effort")}
            body.update(THINK_ON if self._turn["think"] else NO_THINK_BODY)
        if body:
            kw["extra_body"] = body
        return kw

    def chat(self, messages: list[dict], tools: list[dict] | None,
             stream: bool = True) -> Iterator[dict]:
        budget = int(self._turn.get("max_think_chars", self.think_budget) or 0)
        if self._turn.get("think"):
            budget = 0  # thinking was asked for: no guard
        if not budget:
            yield from self._chat_once(messages, tools, stream)
            return
        try:
            yield from self._chat_once(messages, tools, stream, budget=budget)
        except ThinkOverflow:
            # The model started to overthink before it said anything: restart once with thinking forced off.
            self.think_restarts += 1
            msgs = [dict(m) for m in messages]
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = f"{msgs[0].get('content') or ''}\n\n{NO_THINK_NOTE}"
            else:
                msgs.insert(0, {"role": "system", "content": NO_THINK_NOTE})
            yield from self._chat_once(msgs, tools, stream, extra_body={**(self.extra_body or {}), **NO_THINK_BODY})

    def _chat_once(self, messages: list[dict], tools: list[dict] | None, stream: bool = True,
                   extra_body: dict | None = None, budget: int = 0) -> Iterator[dict]:
        kw = self._kwargs(messages, tools, stream, extra_body)
        resp = self.client.chat.completions.create(**kw)
        try:
            yield from self._consume(resp, tools, stream, budget)
        finally:  # also runs on generator.close() (agent cancel) and on errors mid-stream
            close = getattr(resp, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def _consume(self, resp: Any, tools: list[dict] | None, stream: bool, budget: int) -> Iterator[dict]:
        fallback = self.mode in ("json_fallback", "auto") and bool(tools)
        think = ThinkStripper(self._lead_window())
        hold = _Holdback(self.mode == "json_fallback") if fallback else None
        acc: dict[int, dict] = {}   # internal slot key -> partial call (not the server's index)
        by_idx: dict[Any, int] = {}  # server index -> slot key
        by_id: dict[str, int] = {}
        last: list[int | None] = [None]
        full_text = ""
        reasoning = 0   # characters in a separate reasoning field (Ollama "reasoning", vLLM "reasoning_content")
        said = False    # True after the first visible text or tool call

        def process(text: str) -> str:
            nonlocal full_text
            out = think.feed(text)
            full_text += out
            return hold.feed(out) if hold else out

        chunks = [resp] if not stream else resp
        for ch in chunks:
            if not getattr(ch, "choices", None):
                continue
            choice = ch.choices[0]
            d = getattr(choice, "delta", None) if stream else getattr(choice, "message", None)
            if d is None:
                continue
            r = getattr(d, "reasoning", None) or getattr(d, "reasoning_content", None)
            if isinstance(r, str):
                reasoning += len(r)
            text = getattr(d, "content", None)
            if text:
                out = process(text)
                if out:
                    said = True
                    yield {"content": out}
            for tc in getattr(d, "tool_calls", None) or []:
                _merge_tool_delta(acc, by_idx, by_id, last, tc)
            # A tool call in progress is never cut off (its arguments would be lost).
            if budget and not acc and think.dropped + reasoning > budget:
                if not said:
                    raise ThinkOverflow
                break  # thinking after the answer started: keep what was said, stop here

        tail = think.flush()
        if tail:
            full_text += tail
            out = hold.feed(tail) if hold else tail
            if out:
                yield {"content": out}

        calls = []
        for _, s in sorted(acc.items()):
            if not s["name"]:
                continue
            try:
                args = json.loads(s["args"]) if s["args"].strip() else {}
                if isinstance(args, str):  # double-encoded: a JSON string that holds the JSON object
                    args = json.loads(args)
            except json.JSONDecodeError:
                args = {"_raw": s["args"]}
            if not isinstance(args, dict):
                args = {"_raw": args}
            calls.append({"id": s["id"] or _cid(), "name": s["name"], "arguments": args})

        if hold is not None and not calls:  # native calls win: held JSON-ish text is dropped then
            leftover = hold.rest()
            prose, parsed = parse_text_tool_calls(leftover, tool_names(tools))
            if parsed:
                calls = parsed
                if prose.strip():
                    yield {"content": prose}
            elif leftover:
                yield {"content": leftover}
        if calls:
            yield {"tool_calls": calls}
