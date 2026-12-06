"""One chat session: the agent, its tools, the history store and the kill switch.

Used by every front end (text CLI in main.py, the voice loop, the GUI engine). It has no UI code:
the caller passes a Confirmer and an on_text callback.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable

from agent.effort import classify, turn_profile
from agent.loop import Agent, is_context_overflow
from agent.prompts import select_tools
from core.interfaces import Confirmer, Tool
from llm.client import OpenAICompatLLM
from memory.history import History
from memory.tools import SearchNotesTool
from tools import registry

log = logging.getLogger(__name__)


def mode_tools(cfg: dict, confirmer: Confirmer | None, extra: Iterable[Tool] = ()) -> list[Tool]:
    """Every tool of the configured mode: built-ins and plug-ins (tools.registry), search_notes, and `extra`."""
    return select_tools(cfg, [*registry.build_tools(cfg, confirmer), SearchNotesTool(cfg=cfg), *extra])


class Session:
    last_level: str | None = None  # auto effort: the level picked for the last question

    def __init__(self, cfg: dict, confirmer: Confirmer | None, history: History, session_id: str | None) -> None:
        self.cfg = cfg
        self.history = history
        self.sid = session_id or history.new_session()
        prior = history.load(self.sid) if session_id else []
        self.confirmer = confirmer
        self.agent = Agent(OpenAICompatLLM(cfg), self._build_tools(), cfg, history=prior)
        self.cancel = threading.Event()

    def _build_tools(self) -> list:
        from tools.reload import ReloadTools
        return mode_tools(self.cfg, self.confirmer, [ReloadTools(self.reload_tools)])

    def reload_tools(self) -> tuple[list[str], list[str], list[str]]:
        """Rebuild the tools (new plugins). Returns (added, removed, plugin errors)."""
        from tools.plugins import plugin_errors
        before = set(self.agent.all_tools)
        tools = self._build_tools()
        self.agent.set_tools(tools)
        after = {t.name for t in tools}
        return sorted(after - before), sorted(before - after), list(plugin_errors())

    def turn(self, text: str, on_text: Callable[[str], None], keep_cancel: bool = False) -> str:
        """One question. keep_cancel=True: the caller already cleared `cancel` when the user sent the
        question, so a Stop pressed since then still counts (the app waits for a summary first)."""
        if not keep_cancel:
            self.cancel.clear()
        start = len(self.agent.messages)
        auto = self.cfg["agent"].get("effort_level") == "auto"
        if auto:
            self.last_level = classify(text)
            self.agent.set_turn(turn_profile(self.cfg, self.last_level))
        try:
            return self.agent.run(text, on_text, self.cancel)
        except Exception as e:  # noqa: BLE001  LLM server down, timeout, bad response: report, keep the session alive
            if is_context_overflow(e):
                if self.agent.cut_current:
                    n = (self.cfg.get("llm") or {}).get("num_ctx") or 8192
                    msg = (f" Sorry, this message is too long for the model's context window (about {n} "
                           "tokens max). Shorten it or attach less text.")
                else:
                    msg = (" Sorry, the language model failed: this chat is too long for the model's context "
                           "window. Start a new chat.")
            else:
                msg = f" Sorry, the language model failed: {type(e).__name__}. Check that the model server is running."
            on_text(msg)
            log.error("%s: %s", type(e).__name__, e)
            return msg
        finally:
            if auto:
                self.agent.set_turn(None)
            # the agent may have summarized older turns mid-question (context too long): its turn_start
            # still points at this question, `start` may not
            ts = self.agent.turn_start
            for m in self.agent.messages[ts if ts is not None else start:]:
                try:  # one bad message (locked DB, bad text) must not lose the rest or the answer
                    self.history.append(self.sid, m)
                except Exception as e:  # noqa: BLE001
                    log.warning("history: could not store a %s message: %s: %s", m.get("role"), type(e).__name__, e)

    def stop(self) -> None:
        """Kill switch: stop generation and any running tool."""
        self.cancel.set()
        registry.abort()
