"""Sentinel entry point.

  uv run python main.py --text            # typed chat, streamed text replies
  uv run python main.py --text --speak    # typed chat, spoken replies (Piper)
  uv run python main.py --voice           # push-to-talk / VAD voice loop
  uv run python main.py --model NAME      # override llm.model for this run
  uv run python main.py --effort low      # low | medium | high (speed vs depth)
"""
from __future__ import annotations

import argparse
import signal
import sys
from collections.abc import Callable

from rich.console import Console
from rich.panel import Panel

from agent.effort import apply_effort
from agent.prompts import MODES
from agent.session import Session, mode_tools
from core.config import load_config
from memory.history import History
from voice.turns import speak_turn

console = Console()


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
                speak_turn(tts, lambda say, line=line: sess.turn(
                    line, lambda c: (console.print(c, end="", markup=False, highlight=False), say(c))))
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
    tools = mode_tools(cfg, None)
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
    ap.add_argument(
        "--effort", choices=["auto", "low", "medium", "high"], help="effort level (default: agent.effort.default)"
    )
    ap.add_argument("--session", help="resume a session id")
    ap.add_argument("--config", help="path to config.yaml")
    ap.add_argument("--list-tools", action="store_true", help="print the tools of the mode (with plugins) and exit")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    if a.model:
        cfg["llm"]["model"] = a.model
    if a.mode:
        cfg["agent"]["mode"] = a.mode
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
