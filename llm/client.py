"""OpenAI-compatible streaming LLM client (Ollama, llama-server, vLLM, cloud).

Yields normalized deltas: {"content": str} ... then optionally
{"tool_calls": [{"id", "name", "arguments": dict}]}.

Think-tag removal lives in llm/thinking.py, text tool-call parsing in llm/text_tools.py; their public
names are re-exported here for existing callers.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

from llm.text_tools import Holdback, new_call_id, parse_text_tool_calls, tool_names
from llm.thinking import (
    LEAD_WINDOW,
    NO_THINK_BODY,
    NO_THINK_NOTE,
    THINK_ON,
    ThinkOverflow,
    ThinkStripper,
    strip_think,
    with_think,
)

__all__ = ["NO_THINK_BODY", "THINK_ON", "OpenAICompatLLM", "ThinkOverflow", "ThinkStripper",
           "parse_text_tool_calls", "strip_think", "tool_names"]


# ---------------------------------------------------------------- client

def _complete_json(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


class _ToolCallSlots:
    """Native tool calls assembled from streamed fragments.

    Slots use an internal counter, because some servers send every parallel call with
    index=0, or no index at all.  A fragment continues a slot when it has the same id or
    index; a new id (or, without index, a new name) starts a new slot.
    """

    def __init__(self) -> None:
        self.slots: dict[int, dict] = {}   # internal slot key -> partial call (not the server's index)
        self.by_idx: dict[Any, int] = {}   # server index -> slot key
        self.by_id: dict[str, int] = {}
        self.last: int | None = None

    def __bool__(self) -> bool:
        return bool(self.slots)

    def add(self, tc: Any) -> None:
        """Merge one streamed tool_call fragment."""
        acc, by_idx, by_id = self.slots, self.by_idx, self.by_id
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
            key = None if (tid or name) else self.last  # bare fragment continues the last call
        if key is None:
            key = len(acc)
            acc[key] = {"id": None, "name": "", "args": ""}
        slot = acc[key]
        if idx is not None:
            by_idx[idx] = key
        self.last = key
        if tid:
            slot["id"] = tid
            by_id[tid] = key
        if name:
            slot["name"] += name
        if args:
            slot["args"] += args

    def calls(self) -> list[dict]:
        """The finished calls, in slot order; arguments decoded (or {"_raw": ...} when they are not JSON)."""
        calls = []
        for _, s in sorted(self.slots.items()):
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
            calls.append({"id": s["id"] or new_call_id(), "name": s["name"], "arguments": args})
        return calls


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
            body = with_think(body, self._turn["think"])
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
        hold = Holdback(self.mode == "json_fallback") if fallback else None
        native = _ToolCallSlots()
        reasoning = 0   # characters in a separate reasoning field (Ollama "reasoning", vLLM "reasoning_content")
        said = False    # True after the first visible text

        def process(text: str) -> str:
            out = think.feed(text)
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
                native.add(tc)
            # A tool call in progress is never cut off (its arguments would be lost).
            if budget and not native and think.dropped + reasoning > budget:
                if not said:
                    raise ThinkOverflow
                break  # thinking after the answer started: keep what was said, stop here

        tail = think.flush()
        if tail:
            out = hold.feed(tail) if hold else tail
            if out:
                yield {"content": out}

        calls = native.calls()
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
