"""Multi-step agent loop. Relays ToolResult truthfully; never confirms or bypasses safety."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

from agent.prompts import load_system_prompt, quick_cfg, with_skills, with_tools
from core.interfaces import LLM, Tool, ToolResult

NUDGE = ("[system note] Summarize the tool results above for the user in two or three "
         "spoken sentences, then suggest the next step.")
NO_ANSWER_MSG = "I have no answer for that."
MAX_STEPS_MSG = "I stopped because I reached the maximum number of steps."
TOOL_BUDGET_NOTE = ("[system note] The tool budget for this question is used up. Do not call more tools. "
                    "Answer the user now from the results above, in two or three spoken sentences.")


class Agent:
    def __init__(self, llm: LLM, tools: list[Tool], cfg: dict[str, Any],
                 history: list[dict] | None = None, system_prompt: str | None = None) -> None:
        self.llm = llm
        self.tools = {t.name: t for t in tools}
        self.cfg = cfg
        self.max_steps = cfg["agent"].get("max_steps", 8)
        self.max_chars = cfg["agent"].get("max_tool_output_chars", 6000)
        self.fallback = cfg["llm"].get("tool_calling", "auto") == "json_fallback"
        self.schemas = [t.schema for t in tools]
        sp = system_prompt if system_prompt is not None else load_system_prompt(cfg)
        sp = with_skills(sp, cfg)
        self.tool_rounds = int(quick_cfg(cfg).get("tool_rounds") or 0)  # 0 = no limit
        if self.fallback and self.schemas:
            sp = with_tools(sp, self.schemas)
        self.system = {"role": "system", "content": sp}
        self.messages: list[dict] = list(history) if history else []
        self._summaries: list[str] = []

    def _payload(self) -> list[dict]:
        msgs = self.messages
        if msgs and msgs[0].get("role") == "system":
            msgs = msgs[1:]
        return [self.system, *msgs]

    # ------------------------------------------------------------ tools
    def _format_result(self, res: ToolResult) -> str:
        out = res.output or ""
        if len(out) > self.max_chars:
            out = out[: self.max_chars] + f"\n...[truncated {len(res.output) - self.max_chars} chars]"
        parts = [f"ok: {res.ok}"]
        if res.blocked:
            parts.append("BLOCKED: the safety/scope layer refused this action. Tell the user; do not work around it.")
        if res.needs_confirmation:
            parts.append("NEEDS_CONFIRMATION: the action is paused until the user confirms. Tell the user.")
        if res.summary:
            parts.append(f"summary: {res.summary}")
        if out:
            parts.append(f"output:\n{out}")
        return "\n".join(parts)

    def _execute(self, call: dict) -> str:
        name, args = call["name"], call.get("arguments", {})
        tool = self.tools.get(name)
        if tool is None:
            return f"ERROR: unknown tool '{name}'. Available tools: {', '.join(self.tools) or 'none'}."
        if not isinstance(args, dict) or "_raw" in args:
            return f"ERROR: arguments for '{name}' were not valid JSON object. Retry with valid arguments."
        params = tool.schema.get("function", {}).get("parameters", {})
        missing = [r for r in params.get("required", []) if r not in args]
        if missing:
            return f"ERROR: missing required argument(s) for '{name}': {', '.join(missing)}."
        try:
            res = tool.run(**args)
        except TypeError as e:
            return f"ERROR: bad arguments for '{name}': {e}"
        except Exception as e:  # tool bug must not crash the agent
            return f"ERROR: tool '{name}' failed: {type(e).__name__}: {e}"
        if not isinstance(res, ToolResult):
            return f"ok: True\noutput:\n{str(res)[: self.max_chars]}"
        if res.summary:
            self._summaries.append(res.summary)
        return self._format_result(res)

    # ------------------------------------------------------------ run
    def run(self, user_text: str, on_text: Callable[[str], None],
            cancel: threading.Event | None = None) -> str:
        cancelled = lambda: cancel is not None and cancel.is_set()  # noqa: E731
        self.messages.append({"role": "user", "content": user_text})
        spoken: list[str] = []
        self._summaries = []
        ran_tools = nudged = capped = False
        rounds = 0

        for _ in range(self.max_steps):
            if cancelled():
                return "".join(spoken)
            text, calls = "", []
            if self.tool_rounds and rounds >= self.tool_rounds and not capped:
                capped = True  # "quick answers" skill: stop the tool loop, make the model answer
                self.messages.append({"role": "user", "content": TOOL_BUDGET_NOTE})
            tools = None if (self.fallback or capped) else (self.schemas or None)
            stream = self.llm.chat(self._payload(), tools, True)
            for delta in stream:
                if cancelled():
                    close = getattr(stream, "close", None)
                    if close:
                        close()
                    if text:
                        self.messages.append({"role": "assistant", "content": text})
                    return "".join(spoken)
                if delta.get("content"):
                    text += delta["content"]
                    spoken.append(delta["content"])
                    on_text(delta["content"])
                if delta.get("tool_calls"):
                    if not calls and text.strip() and not text.endswith("\n"):
                        # End the pre-tool sentence now, so TTS speaks it while the tool runs
                        # (the splitter otherwise waits for the next character after ".").
                        spoken.append("\n")
                        on_text("\n")
                    calls.extend(delta["tool_calls"])

            if calls and capped:
                calls = []  # the model asked for a tool after the budget: ignore it (json_fallback text calls)
            if not calls:
                if text.strip():
                    self.messages.append({"role": "assistant", "content": text})
                    return "".join(spoken)
                if ran_tools and not nudged and not capped:
                    nudged = True
                    self.messages.append({"role": "user", "content": NUDGE})
                    continue
                if ran_tools:
                    text = ("Here is what I found. " + " ".join(self._summaries)) if self._summaries else \
                        "The tools finished, but I have no summary to read out."
                else:
                    text = NO_ANSWER_MSG
                self.messages.append({"role": "assistant", "content": text})
                spoken.append(text)
                on_text(text)
                return "".join(spoken)
            ran_tools = True
            rounds += 1

            self._append_calls(text, calls)
            for i, call in enumerate(calls):
                if cancelled():
                    for rest in calls[i:]:
                        self._append_result(rest, "cancelled by user")
                    return "".join(spoken)
                self._append_result(call, self._execute(call))

        self.messages.append({"role": "assistant", "content": MAX_STEPS_MSG})
        spoken.append(MAX_STEPS_MSG)
        on_text(MAX_STEPS_MSG)
        return "".join(spoken)

    def _append_calls(self, text: str, calls: list[dict]) -> None:
        if self.fallback:
            body = "\n".join(json.dumps({"tool": c["name"], "arguments": c["arguments"]}) for c in calls)
            self.messages.append({"role": "assistant", "content": (text + "\n" + body).strip()})
            return
        self.messages.append({
            "role": "assistant", "content": text or None,
            "tool_calls": [{"id": c["id"], "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                           for c in calls]})

    def _append_result(self, call: dict, content: str) -> None:
        if self.fallback:
            self.messages.append({"role": "user", "content": f"Tool result for {call['name']}:\n{content}"})
        else:
            self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
