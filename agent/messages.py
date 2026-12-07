"""How the agent writes tool calls and results into the chat history, and how it reads a history back.

Two formats, picked once from llm.tool_calling:
  NativeTools  OpenAI tool_calls on the assistant message, results as role "tool" messages.
  TextTools    json_fallback: tool descriptions in the system prompt, calls as JSON text, results as
               user messages that start with TEXT_RESULT_PREFIX.
A stored history can hold either format (the setting may have changed), so the readers below
recognise both.
"""
from __future__ import annotations

import json
from typing import Any

from agent.prompts import with_tools

INTERRUPTED = "interrupted"
SUMMARY_TAG = "[Summary of the earlier conversation]"
SYSTEM_NOTE = "[system note]"
TEXT_RESULT_PREFIX = "Tool result for "


class NativeTools:
    """Tool calls through the model server's tools API."""

    def system_prompt(self, base: str, schemas: list[dict]) -> str:
        return base

    def calls_message(self, text: str, calls: list[dict]) -> dict:
        return {"role": "assistant", "content": text or None,
                "tool_calls": [{"id": c["id"], "type": "function",
                                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                               for c in calls]}

    def result_message(self, call: dict, content: str) -> dict:
        return {"role": "tool", "tool_call_id": call["id"], "content": content}


class TextTools:
    """json_fallback: the model reads the tools in its prompt and writes calls as JSON text."""

    def system_prompt(self, base: str, schemas: list[dict]) -> str:
        return with_tools(base, schemas) if schemas else base

    def calls_message(self, text: str, calls: list[dict]) -> dict:
        body = "\n".join(json.dumps({"tool": c["name"], "arguments": c["arguments"]}) for c in calls)
        return {"role": "assistant", "content": (text + "\n" + body).strip()}

    def result_message(self, call: dict, content: str) -> dict:
        return {"role": "user", "content": f"{TEXT_RESULT_PREFIX}{call['name']}:\n{content}"}


ToolFormat = NativeTools | TextTools


def tool_format(cfg: dict[str, Any]) -> ToolFormat:
    return TextTools() if cfg["llm"].get("tool_calling", "auto") == "json_fallback" else NativeTools()


def is_text_result(content: Any) -> bool:
    """Message content that is a json_fallback tool result."""
    return str(content or "").startswith(TEXT_RESULT_PREFIX)


def is_question(m: dict) -> bool:
    """A real user question: not a summary, a fallback tool result or a system note."""
    c = m.get("content")
    return m.get("role") == "user" and not is_text_result(c) and not str(c or "").startswith((SUMMARY_TAG, SYSTEM_NOTE))


def sanitize_history(msgs: list[dict]) -> list[dict]:
    """Make a stored history valid for the model API: answer every assistant tool_call that has no result
    ("interrupted"), drop tool messages that have no matching tool_call, and drop a leading fallback
    tool-result message. Returns a new list."""
    out: list[dict] = []
    i, n = 0, len(msgs)
    while i < n:
        m = msgs[i]
        role = m.get("role")
        if role == "tool":
            i += 1  # orphan: no assistant tool_calls directly before it
            continue
        if role == "user" and not out and is_text_result(m.get("content")):
            i += 1
            continue
        out.append(m)
        i += 1
        if role == "assistant" and m.get("tool_calls"):
            ids = [c.get("id") for c in m["tool_calls"]]
            seen: set = set()
            while i < n and msgs[i].get("role") == "tool":
                t = msgs[i]
                if t.get("tool_call_id") in ids and t.get("tool_call_id") not in seen:
                    seen.add(t["tool_call_id"])
                    out.append(t)
                i += 1
            for cid in ids:
                if cid not in seen:
                    out.append({"role": "tool", "tool_call_id": cid, "content": INTERRUPTED})
    return out
