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
SUMMARY_TAG = "[Summary of the earlier conversation]"
SUMMARY_PROMPT = (
    "Summarize this conversation between a user and the assistant Sentinel for Sentinel's own memory. "
    "Keep every fact that may matter later: targets, IP addresses, ports, findings, file names, commands "
    "that ran and their results, decisions, and what the user wants next. Use short plain sentences, "
    "at most 150 words. No greeting and no commentary.")
SUMMARY_SHORTEN_PROMPT = (
    "Shorten these notes to at most 150 words. Keep every fact: targets, IP addresses, ports, names, "
    "findings, commands and results, decisions, and what the user wants next. Drop only repetition.")
SUMMARY_MAX_CHARS = 1500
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
        self._base_prompt = sp
        self.tool_rounds = int(quick_cfg(cfg).get("tool_rounds") or 0)  # 0 = no limit
        if self.fallback and self.schemas:
            sp = with_tools(sp, self.schemas)
        self.system = {"role": "system", "content": sp}
        self.messages: list[dict] = list(history) if history else []
        self._summaries: list[str] = []
        self.turn: dict[str, Any] = {}   # per-question overrides (auto effort); see set_turn

    def set_tools(self, tools: list[Tool]) -> None:
        """Replace the tool set (reload_tools). Tools that the app switched off stay off."""
        off: set[str] = set()
        full = getattr(self, "_gui_all_tools", None)
        if full is not None:
            off = set(full[0]) - set(self.tools)
            self._gui_all_tools = ({t.name: t for t in tools}, [t.schema for t in tools])
        keep = [t for t in tools if t.name not in off]
        self.tools = {t.name: t for t in keep}
        self.schemas = [t.schema for t in keep]
        sp = self._base_prompt
        if self.fallback and self.schemas:
            sp = with_tools(sp, self.schemas)
        self.system = {"role": "system", "content": sp}

    def set_turn(self, profile: dict[str, Any] | None) -> None:
        """Per-question settings from agent.effort.turn_profile: tool_rounds, max_steps, note (added to
        this question in the requests only, never stored), plus think / max_tokens for the LLM client."""
        self.turn = dict(profile or {})
        set_llm = getattr(self.llm, "set_turn", None)
        if set_llm:
            set_llm(self.turn)

    def _payload(self) -> list[dict]:
        msgs = self.messages
        if msgs and msgs[0].get("role") == "system":
            msgs = msgs[1:]
        note = self.turn.get("note")
        if note and self._turn_start is not None and self._turn_start < len(self.messages):
            i = self._turn_start - (len(self.messages) - len(msgs))
            if 0 <= i < len(msgs) and msgs[i].get("role") == "user":
                msgs = list(msgs)
                msgs[i] = {**msgs[i], "content": f"{msgs[i].get('content') or ''}\n\n{note}"}
        return [self.system, *msgs]

    _turn_start: int | None = None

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

    # ------------------------------------------------------------ long chats
    def history_chars(self) -> int:
        n = 0
        for m in self.messages:
            n += len(str(m.get("content") or ""))
            if m.get("tool_calls"):
                n += len(json.dumps(m["tool_calls"]))
        return n

    def compact(self, max_chars: int = 6000, keep_turns: int = 2) -> bool:
        """If the history is longer than max_chars, replace all but the last keep_turns questions (with
        their answers and tool calls) by a short summary. The system prompt stays first, so its cache
        stays valid. Returns True if it compacted."""
        if self.history_chars() <= max_chars:
            return False
        starts = [i for i, m in enumerate(self.messages) if m.get("role") == "user"
                  and not str(m.get("content") or "").startswith(SUMMARY_TAG)
                  and not str(m.get("content") or "").startswith(("Tool result for ", "[system note]"))]
        if len(starts) <= keep_turns:
            return False
        cut = starts[-keep_turns]
        prev, old = "", self.messages[:cut]
        if old and str(old[0].get("content") or "").startswith(SUMMARY_TAG):
            # keep the earlier summary word for word; summarize only the turns cut now (a re-summary
            # of a summary drops facts: measured, the target IP and client name were lost)
            prev = str(old[0]["content"])[len(SUMMARY_TAG):].strip()
            old = old[2:] if len(old) > 1 and old[1].get("role") == "assistant" else old[1:]
        new = self._summarize(old) if old else ""
        if not new and not prev:
            return False
        summary = "\n".join(x for x in (prev, new) if x)
        if len(summary) > SUMMARY_MAX_CHARS:
            shorter = self._summarize([{"role": "user", "content": summary}], keep_all=True)
            summary = shorter or summary[-SUMMARY_MAX_CHARS:]
        self.messages = [{"role": "user", "content": f"{SUMMARY_TAG}\n{summary}"},
                         {"role": "assistant", "content": "Noted."}, *self.messages[cut:]]
        return True

    def _summarize(self, msgs: list[dict], keep_all: bool = False) -> str:
        lines = []
        for m in msgs:
            role, content = m.get("role"), str(m.get("content") or "")
            if role == "tool":
                lines.append(f"tool result: {content[:600]}")
            elif m.get("tool_calls"):
                calls = ", ".join(f"{c['function']['name']}({c['function'].get('arguments', '')})"
                                  for c in m["tool_calls"])
                lines.append(f"assistant: {content} [called {calls}]".replace(" ]", "]"))
            elif content:
                lines.append(f"{role}: {content[:1500]}")
        prompt = SUMMARY_SHORTEN_PROMPT if keep_all else SUMMARY_PROMPT
        req = [{"role": "system", "content": prompt}, {"role": "user", "content": "\n".join(lines)}]
        prev = dict(getattr(self.llm, "_turn", {}) or {})
        set_llm = getattr(self.llm, "set_turn", None)
        if set_llm:
            set_llm({"max_tokens": 400, "think": False})
        try:
            text = "".join(d.get("content", "") for d in self.llm.chat(req, None, True))
        finally:
            if set_llm:
                set_llm(prev)
        return " ".join(text.split()).strip()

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
        self._turn_start = len(self.messages)
        self.messages.append({"role": "user", "content": user_text})
        spoken: list[str] = []
        self._summaries = []
        ran_tools = nudged = capped = False
        rounds = 0
        tool_rounds = int(self.turn.get("tool_rounds", self.tool_rounds) or 0)
        max_steps = int(self.turn.get("max_steps", self.max_steps) or self.max_steps)

        for _ in range(max_steps):
            if cancelled():
                return "".join(spoken)
            text, calls = "", []
            if tool_rounds and rounds >= tool_rounds and not capped:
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
