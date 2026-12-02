"""Sentinel entry point.

  uv run python main.py --text            # typed chat, streamed text replies
  uv run python main.py --text --speak    # typed chat, spoken replies (Piper)
  uv run python main.py --voice           # push-to-talk / VAD voice loop
  uv run python main.py --model NAME      # override llm.model for this run
  uv run python main.py --effort low      # low | medium | high (speed vs depth)
"""
from __future__ import annotations

import argparse
import logging
import queue
import signal
import sys
import threading
from collections.abc import Callable, Iterator

from rich.console import Console
from rich.panel import Panel

from agent.loop import Agent
from agent.prompts import MODES, select_tools
from core.config import load_config
from llm.client import OpenAICompatLLM
from memory.history import History
from memory.tools import SearchNotesTool
from tools import registry

console = Console()
log = logging.getLogger(__name__)


# ------------------------------------------------------------------ confirmers
class TypedConfirmer:
    """Shows the risky action on screen; only the exact word 'confirm' approves it."""

    def __init__(self, ask: Callable[[str], str] | None = None) -> None:
        self.ask = ask or (lambda p: console.input(p))

    def confirm(self, prompt: str) -> bool:
        console.print(Panel(prompt, title="[bold red]Confirmation required", border_style="red"))
        try:
            ans = self.ask("[red]Type 'confirm' to proceed, anything else cancels: [/red]")
        except (EOFError, KeyboardInterrupt):
            return False
        return ans.strip().lower() == "confirm"


# ------------------------------------------------------------------ helpers
def text_bridge() -> tuple[Callable[[str], None], Callable[[], None], Iterator[str]]:
    """Turn the agent's on_text callback into an iterator for TTS.speak_stream."""
    q: queue.Queue[str | None] = queue.Queue()

    def it() -> Iterator[str]:
        while (item := q.get()) is not None:
            yield item

    return q.put, lambda: q.put(None), it()


class Session:
    def __init__(self, cfg: dict, confirmer, history: History, session_id: str | None) -> None:
        self.cfg = cfg
        self.history = history
        self.sid = session_id or history.new_session()
        prior = history.load(self.sid) if session_id else []
        self.confirmer = confirmer
        self.agent = Agent(OpenAICompatLLM(cfg), self._build_tools(), cfg, history=prior)
        self.cancel = threading.Event()

    def _build_tools(self) -> list:
        from tools.reload import ReloadTools
        return select_tools(self.cfg, registry.build_tools(self.cfg, self.confirmer)
                            + [SearchNotesTool(cfg=self.cfg), ReloadTools(self.reload_tools)])

    def reload_tools(self) -> tuple[list[str], list[str], list[str]]:
        """Rebuild the tools (new plugins). Returns (added, removed, plugin errors)."""
        from tools.plugins import plugin_errors
        before = set(getattr(self.agent, "_gui_all_tools", (self.agent.tools,))[0])
        tools = self._build_tools()
        self.agent.set_tools(tools)
        after = {t.name for t in tools}
        return sorted(after - before), sorted(before - after), list(plugin_errors())

    last_level: str | None = None  # auto effort: the level picked for the last question

    def turn(self, text: str, on_text: Callable[[str], None], keep_cancel: bool = False) -> str:
        """One question. keep_cancel=True: the caller already cleared `cancel` when the user sent the
        question, so a Stop pressed since then still counts (the app waits for a summary first)."""
        if not keep_cancel:
            self.cancel.clear()
        start = len(self.agent.messages)
        auto = self.cfg["agent"].get("effort_level") == "auto"
        if auto:
            from agent.effort import classify, turn_profile
            self.last_level = classify(text)
            self.agent.set_turn(turn_profile(self.cfg, self.last_level))
        try:
            return self.agent.run(text, on_text, self.cancel)
        except Exception as e:  # LLM server down, timeout, bad response: report, keep the session alive
            from agent.loop import is_context_overflow
            if is_context_overflow(e):
                if getattr(self.agent, "cut_current", False):
                    n = (self.cfg.get("llm") or {}).get("num_ctx") or 8192
                    msg = (f" Sorry, this message is too long for the model's context window (about {n} "
                           "tokens max). Shorten it or attach less text.")
                else:
                    msg = (" Sorry, the language model failed: this chat is too long for the model's context "
                           "window. Start a new chat.")
            else:
                msg = f" Sorry, the language model failed: {type(e).__name__}. Check that the model server is running."
            on_text(msg)
            console.print(f"\n[red]{type(e).__name__}: {e}[/red]")
            return msg
        finally:
            if auto:
                self.agent.set_turn(None)
            # the agent may have summarized older turns mid-question (context too long): its _turn_start
            # still points at this question, `start` may not
            ts = getattr(self.agent, "_turn_start", None)
            for m in self.agent.messages[ts if isinstance(ts, int) else start:]:
                try:  # one bad message (locked DB, bad text) must not lose the rest or the answer
                    self.history.append(self.sid, m)
                except Exception as e:  # noqa: BLE001
                    log.warning("history: could not store a %s message: %s: %s", m.get("role"), type(e).__name__, e)

    def stop(self) -> None:
        """Kill switch: stop generation and any running tool."""
        self.cancel.set()
        registry.abort()


# ------------------------------------------------------------------ modes
def run_text(cfg: dict, speak: bool, session_id: str | None) -> None:
    tts = None
    if speak:
        from voice.tts import make_tts
        tts = make_tts(cfg)
        tts.warmup()
    sess = Session(cfg, TypedConfirmer(), History(cfg=cfg), session_id)
    console.print(f"[bold green]Sentinel[/] (text, {cfg['agent'].get('mode', 'kali')} mode) "
                  f"model={cfg['llm']['model']} session={sess.sid}")
    console.print("[dim]Ctrl+C stops the current reply/tool. Ctrl+D or 'exit' quits.[/dim]")

    while True:
        try:
            line = console.input("[bold cyan]you> [/]").strip()
        except EOFError:
            break
        except KeyboardInterrupt:
            console.print()
            continue
        if not line:
            continue
        if line.lower() in {"exit", "quit"}:
            break
        console.print("[bold green]sentinel> [/]", end="")
        prev = signal.signal(signal.SIGINT, lambda *_: sess.stop())
        try:
            if tts is None:
                sess.turn(line, lambda c: console.print(c, end="", markup=False, highlight=False))
            else:
                put, close, chunks = text_bridge()

                def worker() -> None:
                    try:
                        sess.turn(line, lambda c: (console.print(c, end="", markup=False, highlight=False), put(c)))
                    finally:
                        close()

                t = threading.Thread(target=worker, daemon=True)
                t.start()
                tts.speak_stream(chunks)
                t.join()
        finally:
            signal.signal(signal.SIGINT, prev)
            if sess.cancel.is_set():
                if tts:
                    tts.stop()
                console.print("\n[yellow]stopped[/]")
        console.print()


def run_voice(cfg: dict, session_id: str | None) -> None:
    from voice.voice_loop import run_voice_loop
    run_voice_loop(cfg, session_id, Session, console)


def list_tools(cfg: dict) -> None:
    from tools.plugins import plugin_errors
    tools = select_tools(cfg, registry.build_tools(cfg, None) + [SearchNotesTool(cfg=cfg)])
    console.print(f"Tools in {cfg['agent'].get('mode')} mode:")
    for t in tools:
        fn = t.schema.get("function", t.schema)
        tag = " [plugin]" if getattr(t, "plugin", False) else ""
        console.print(f"  {t.name}{tag} ({t.risk}): {fn.get('description', '')}", markup=False)
    for e in plugin_errors():
        console.print(f"  Plugin skipped: {e}", markup=False)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Sentinel local security assistant")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="typed chat (default)")
    mode.add_argument("--voice", action="store_true", help="voice loop")
    ap.add_argument("--speak", action="store_true", help="with --text: speak replies")
    ap.add_argument("--model", help="override llm.model")
    ap.add_argument("--mode", choices=MODES, help="override agent.mode (regular | kali)")
    ap.add_argument("--effort", choices=["auto", "low", "medium", "high"], help="effort level (default: agent.effort.default)")
    ap.add_argument("--session", help="resume a session id")
    ap.add_argument("--config", help="path to config.yaml")
    ap.add_argument("--list-tools", action="store_true", help="print the tools of the mode (with plugins) and exit")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    if a.model:
        cfg["llm"]["model"] = a.model
    if a.mode:
        cfg["agent"]["mode"] = a.mode
    from agent.effort import apply_effort
    cfg = apply_effort(cfg, a.effort)
    if a.list_tools:
        list_tools(cfg)
        return
    if a.voice:
        run_voice(cfg, a.session)
    else:
        run_text(cfg, a.speak, a.session)


if __name__ == "__main__":
    sys.exit(main())
