"""Multi-step agent loop. Relays ToolResult truthfully; never confirms or bypasses safety."""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
from collections.abc import Callable, Iterable
from typing import Any

from agent.prompts import load_system_prompt, quick_cfg, with_skills, with_tools
from core.interfaces import LLM, Tool, ToolResult
from core.text import clean_text

log = logging.getLogger(__name__)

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
ACT_NUDGE = ("[system note] You said that you are doing something, but you called no tool, so nothing "
             "happened. Call the tool now. If you cannot do it, tell the user that in one sentence.")
# A short reply whose last sentence only announces work ("Rewriting the file now.", "I'll fix it.").
# Only work verbs count: "I'm glad I could help.", "I'll keep that in mind." and "During the scan, ..."
# are normal answers, not announcements.
_VERBS = ("run|scan|check|read|write|rewrite|create|fix|edit|update|search|fetch|look|open|save|add|delete|"
          "remove|list|start|try|call|enumerate|test|query|download|install|make|change|modify|append|"
          "generate|launch|execute|grab|pull|build|patch|retry|rerun|re-run|probe|crack|dump|brute-force")
_VERBS_ING = ("running|scanning|checking|reading|writing|rewriting|creating|fixing|editing|updating|searching|"
              "fetching|looking|opening|saving|adding|deleting|removing|listing|starting|trying|calling|"
              "enumerating|testing|querying|downloading|installing|making|changing|modifying|appending|"
              "generating|launching|executing|grabbing|pulling|building|patching|retrying|probing|cracking|"
              "dumping|brute-forcing")
_ANNOUNCE = re.compile(
    rf"^(?:ok(?:ay)?[,.]?\s+|sure[,.!]?\s+|alright[,.]?\s+)?(?:now,?\s+|next,?\s+)?"
    rf"(?:(?:i'll|i will|let me|i'm going to|i am going to)\s+(?:now\s+|first\s+|quickly\s+)?(?:{_VERBS})\b"
    rf"|(?:i'm|i am)\s+(?:now\s+)?(?:{_VERBS_ING})\b"
    # "Rewriting the file now." but not a gerund subject: "Scanning the lab is safe."
    rf"|(?:{_VERBS_ING})\b(?!.*\b(?:is|was|are|were|can|could|will|would|should|may|might|must|helps?|"
    rf"means|takes|needs|requires|works)\b))",
    re.IGNORECASE)
_ANNOUNCE_MAX_CHARS = 240


def announces_action(text: str) -> bool:
    """True for a short reply that says the model is about to act (and has not)."""
    t = text.strip().replace("’", "'")
    if not t or len(t) > _ANNOUNCE_MAX_CHARS or t.endswith("?"):
        return False
    last = re.split(r"(?<=[.!])\s+", t)[-1]
    return bool(_ANNOUNCE.match(last))


def is_context_overflow(e: BaseException) -> bool:
    """The model server refused the request because it is longer than the model's context window."""
    msg = str(e).lower()
    if "deadline" in msg or "cancel" in msg or "timed out" in msg:
        return False  # a Go/Ollama timeout ("context deadline exceeded") or a cancelled request
    if "prompt is too long" in msg or "input is too long" in msg:
        return True
    return "context" in msg and any(w in msg for w in ("exceed", "too long", "maximum context", "context length"))


INTERRUPTED = "interrupted"
_NOT_QUESTION = (SUMMARY_TAG, "Tool result for ", "[system note]")


def _is_question(m: dict) -> bool:
    """A real user question: not a summary, a fallback tool result or a system note."""
    return m.get("role") == "user" and not str(m.get("content") or "").startswith(_NOT_QUESTION)


def sanitize_history(msgs: list[dict]) -> list[dict]:
    """Make a stored history valid for the model API: answer every assistant tool_call that has no result
    ("interrupted"), drop tool messages that have no matching tool_call, and drop a leading fallback
    "Tool result for" message. Returns a new list."""
    out: list[dict] = []
    i, n = 0, len(msgs)
    while i < n:
        m = msgs[i]
        role = m.get("role")
        if role == "tool":
            i += 1  # orphan: no assistant tool_calls directly before it
            continue
        if role == "user" and not out and str(m.get("content") or "").startswith("Tool result for "):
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


_POLL_S = 0.1


def _cancellable(make: Callable[[], Any], cancelled: Callable[[], bool]):
    """Iterate the LLM stream in a helper thread, so the kill switch works at once, also while the model
    loads or processes the prompt (no delta arrives then). On cancel the iteration simply ends; the
    helper thread closes the HTTP stream when its next chunk arrives."""
    q: queue.Queue = queue.Queue()
    stop = threading.Event()

    def pump() -> None:
        gen = None
        try:
            gen = make()
            for d in gen:
                if stop.is_set():
                    break
                q.put(("delta", d))
        except BaseException as e:  # noqa: BLE001  (re-raised in the agent thread)
            q.put(("error", e))
            return
        finally:
            close = getattr(gen, "close", None)
            if stop.is_set() and close:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
        q.put(("end", None))

    threading.Thread(target=pump, daemon=True, name="sentinel-llm-stream").start()
    try:
        while True:
            try:
                kind, val = q.get(timeout=_POLL_S)
            except queue.Empty:
                if cancelled():
                    return
                continue
            if kind == "delta":
                yield val
            elif kind == "error":
                raise val
            else:
                return
    finally:
        stop.set()


TOOL_BUDGET_NOTE = ("[system note] The tool budget for this question is used up. Do not call more tools. "
                    "Answer the user now from the results above, in two or three spoken sentences.")


class Agent:
    def __init__(self, llm: LLM, tools: list[Tool], cfg: dict[str, Any],
                 history: list[dict] | None = None, system_prompt: str | None = None) -> None:
        self.llm = llm
        self.cfg = cfg
        self.max_steps = cfg["agent"].get("max_steps", 8)
        self.max_chars = cfg["agent"].get("max_tool_output_chars", 6000)
        self.fallback = cfg["llm"].get("tool_calling", "auto") == "json_fallback"
        self._base_prompt = with_skills(system_prompt if system_prompt is not None else load_system_prompt(cfg), cfg)
        self.tool_rounds = int(quick_cfg(cfg).get("tool_rounds") or 0)  # 0 = no limit
        # Tools: _all_tools is every loaded tool; `tools` / `schemas` are the enabled ones the model sees.
        self._all_tools: dict[str, Tool] = {t.name: t for t in tools}
        self._disabled: frozenset[str] = frozenset()
        # on_tool(phase, name, args): phase is "start" before a tool runs and "end" after it (UI status).
        self.on_tool: Callable[[str, str, dict], None] | None = None
        self._apply_tools()
        self.messages: list[dict] = sanitize_history(history) if history else []
        self.cut_current = False  # the current user message was cut to fit the context window
        self._turn_start: int | None = None  # index of the current question in self.messages
        self._summaries: list[str] = []
        self.turn: dict[str, Any] = {}   # per-question overrides (auto effort); see set_turn

    # ------------------------------------------------------------ tool set
    @property
    def all_tools(self) -> dict[str, Tool]:
        """Every loaded tool, enabled or not (a copy)."""
        return dict(self._all_tools)

    def set_tools(self, tools: list[Tool]) -> None:
        """Replace the tool set (reload_tools). Disabled tool names stay disabled."""
        self._all_tools = {t.name: t for t in tools}
        self._apply_tools()

    @property
    def disabled(self) -> frozenset[str]:
        """Tool names hidden from the model (set with set_disabled)."""
        return self._disabled

    def set_disabled(self, names: Iterable[str]) -> None:
        """Hide these tools from the model from the next request on. Unknown names are kept, so a
        disabled plug-in stays off after a reload."""
        self._disabled = frozenset(names)
        self._apply_tools()

    def _apply_tools(self) -> None:
        keep = [t for n, t in self._all_tools.items() if n not in self._disabled]
        self.tools = {t.name: t for t in keep}
        self.schemas = [t.schema for t in keep]
        self._update_system()

    @property
    def turn_start(self) -> int | None:
        """Index of the current (or last) question in self.messages; None before the first question."""
        return self._turn_start

    def _tool_event(self, phase: str, name: str, args: dict) -> None:
        if self.on_tool is None:
            return
        try:
            self.on_tool(phase, name, args)
        except Exception:  # a broken observer must not change the tool result
            log.debug("on_tool observer failed", exc_info=True)

    def _update_system(self) -> None:
        """Build the system message; json_fallback adds the tool descriptions to it."""
        sp = with_tools(self._base_prompt, self.schemas) if self.fallback and self.schemas else self._base_prompt
        self.system = {"role": "system", "content": sp}

    def set_turn(self, profile: dict[str, Any] | None) -> None:
        """Per-question settings from agent.effort.turn_profile: tool_rounds, max_steps, note (added to
        this question in the requests only, never stored), plus think / max_tokens for the LLM client."""
        self.turn = dict(profile or {})
        set_llm = getattr(self.llm, "set_turn", None)
        if set_llm:
            set_llm(self.turn)

    def request_messages(self) -> list[dict]:
        """The messages of the next LLM request: system prompt, history, and the per-question note."""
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

    # ------------------------------------------------------------ tools
    def _format_result(self, res: ToolResult) -> str:
        out = clean_text(res.output or "")
        if len(out) > self.max_chars:
            out = out[: self.max_chars] + f"\n...[truncated {len(res.output) - self.max_chars} chars]"
        parts = [f"ok: {res.ok}"]
        if res.blocked:
            parts.append("BLOCKED: the safety/scope layer refused this action. Tell the user; do not work around it.")
        if res.needs_confirmation:
            parts.append("NEEDS_CONFIRMATION: the action is paused until the user confirms. Tell the user.")
        if res.summary:
            parts.append(f"summary: {clean_text(res.summary)}")
        if out:
            parts.append(f"output:\n{out}")
        return "\n".join(parts)

    # ------------------------------------------------------------ long chats
    def history_chars(self) -> int:
        return sum(len(str(m.get("content") or "")) + (len(json.dumps(m["tool_calls"])) if m.get("tool_calls") else 0)
                   for m in self.messages)

    def compact(self, max_chars: int = 6000, keep_turns: int = 2) -> bool:
        """If the history is longer than max_chars, replace all but the last keep_turns questions (with
        their answers and tool calls) by a short summary. The system prompt stays first, so its cache
        stays valid. Returns True if it compacted."""
        if self.history_chars() <= max_chars:
            return False
        starts = [i for i, m in enumerate(self.messages) if _is_question(m)]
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
        if self._turn_start is not None:
            # keep pointing at the current question (shrink runs mid-turn), so the turn note stays on it
            self._turn_start = self._turn_start - cut + 2 if self._turn_start >= cut else None
        return True

    SHRINK_TOOL_CHARS = 1500

    def shrink(self) -> None:
        """Make the history fit a small context window: summarize all but the current question, then
        cut long tool results that are still in the history."""
        try:
            self.compact(max_chars=0, keep_turns=1)
        except Exception:  # noqa: BLE001  (a failed summary still lets the cut below run)
            pass
        n = self.SHRINK_TOOL_CHARS
        for i, m in enumerate(self.messages):
            c = m.get("content")
            is_result = m.get("role") == "tool" or str(c or "").startswith("Tool result for ")
            if is_result and isinstance(c, str) and len(c) > n:
                self.messages[i] = {**m, "content": c[:n] + f"\n...[cut {len(c) - n} chars to fit the context]"}

    CUT_HEAD, CUT_TAIL = 6000, 2000

    def _cut_current(self) -> bool:
        """Cut the current user message to head + tail (the stored message too, so later turns fit).
        Returns True if it cut something."""
        i = self._turn_start
        if not isinstance(i, int) or not (0 <= i < len(self.messages)) or self.messages[i].get("role") != "user":
            i = next((k for k in range(len(self.messages) - 1, -1, -1) if _is_question(self.messages[k])), None)
        if i is None:
            return False
        c = self.messages[i].get("content")
        if not isinstance(c, str) or len(c) <= self.CUT_HEAD + self.CUT_TAIL + 200:
            return False
        n = len(c) - self.CUT_HEAD - self.CUT_TAIL
        self.messages[i] = {**self.messages[i], "content": (
            c[: self.CUT_HEAD] + f"\n[... {n} chars cut to fit the model's context ...]\n" + c[-self.CUT_TAIL:])}
        self.cut_current = True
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
        prev = dict(getattr(self.llm, "turn", None) or {})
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
        self._tool_event("start", name, args)
        try:
            res = tool.run(**args)
        except TypeError as e:
            return f"ERROR: bad arguments for '{name}': {e}"
        except Exception as e:  # tool bug must not crash the agent
            return f"ERROR: tool '{name}' failed: {type(e).__name__}: {e}"
        finally:
            self._tool_event("end", name, args)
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
        self.cut_current = False
        self.messages.append({"role": "user", "content": user_text})
        spoken: list[str] = []
        self._summaries = []
        ran_tools = nudged = capped = act_nudged = shrunk = cut = False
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
            # json_fallback: the client sends no schemas to the server, but needs them to parse text calls
            tools = None if capped else (self.schemas or None)
            try:
                payload = self.request_messages()
                stream = _cancellable(lambda p=payload, t=tools: self.llm.chat(p, t, True), cancelled)
                for delta in stream:
                    if cancelled():
                        stream.close()
                        break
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
                if cancelled():  # stopped during the stream, or while the model was still loading (no delta yet)
                    if text:
                        self.messages.append({"role": "assistant", "content": text})
                    return "".join(spoken)
            except Exception as e:
                # The request no longer fits the model's context: shorten the history once and retry.
                # If the history is already small, the current message itself is too long: cut it once.
                if text or calls or not is_context_overflow(e):
                    if text.strip():  # the user saw this text: keep it, marked, so the model knows it said it
                        self.messages.append({"role": "assistant", "content": f"{text} [interrupted]"})
                    raise
                if not shrunk:
                    shrunk = True
                    self.shrink()
                    continue
                if not cut and self._cut_current():
                    cut = True
                    note = "Your message was too long for the model, so I read only the start and the end of it.\n"
                    spoken.append(note)
                    on_text(note)
                    continue
                raise

            if calls and capped:
                calls = []  # the model asked for a tool after the budget: ignore it (json_fallback text calls)
            if not calls:
                if text.strip():
                    self.messages.append({"role": "assistant", "content": text})
                    if self.schemas and not capped and not act_nudged and announces_action(text):
                        # "Rewriting the file now." with no tool call: nothing ran. Ask once for the call.
                        act_nudged = True
                        self.messages.append({"role": "user", "content": ACT_NUDGE})
                        spoken.append("\n")
                        on_text("\n")
                        continue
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
            answered = 0
            try:
                for i, call in enumerate(calls):
                    if cancelled():
                        for rest in calls[i:]:
                            self._append_result(rest, "cancelled by user")
                        answered = len(calls)
                        return "".join(spoken)
                    self._append_result(call, self._execute(call))
                    answered = i + 1
            finally:
                # KeyboardInterrupt / SystemExit inside a tool: every call still gets an answer
                for rest in calls[answered:]:
                    self._append_result(rest, INTERRUPTED)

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
        content = clean_text(content)
        if self.fallback:
            self.messages.append({"role": "user", "content": f"Tool result for {call['name']}:\n{content}"})
        else:
            self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
