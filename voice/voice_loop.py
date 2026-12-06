"""Voice loop: Listener (PTT/VAD + STT) -> Agent -> streaming TTS, with barge-in and kill switch.

Threads:
  listener thread  : reads the mic forever, transcribes, queues user texts; fires barge-in / kill.
  main thread      : takes texts from the queue, runs one agent turn, speaks the reply.
  turn worker      : runs the agent so the main thread can drive TTS playback.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from typing import Any

from rich.markup import escape
from rich.panel import Panel

log = logging.getLogger(__name__)
LISTEN_FAILED: Any = ("", -1.0)  # sentinel queue item; compared by identity


class SpokenConfirmer:
    """Speaks the request inside the current reply stream and waits for the next utterance.

    Only the single word 'confirm' approves. Silence or anything else cancels.
    """

    def __init__(self, texts: "queue.Queue[tuple[str, float]]", console, state: dict, timeout_s: float = 20.0):
        self.texts, self.console, self.state, self.timeout_s = texts, console, state, timeout_s
        self.say = lambda s: None  # set per turn to the TTS text bridge

    def confirm(self, prompt: str) -> bool:
        self.console.print(Panel(prompt, title="[bold red]Confirmation required", border_style="red"))
        while not self.texts.empty():  # never treat speech from before the prompt as an answer
            self.texts.get_nowait()
        self.state["confirming"] = True
        try:
            self.say(" This action needs confirmation. The details are on the screen. Say confirm to proceed. ")
            try:
                heard, _ = self.texts.get(timeout=self.timeout_s)
            except queue.Empty:
                heard = ""
        finally:
            self.state["confirming"] = False
        word = re.sub(r"[^a-z ]", "", heard.lower()).strip()
        self.console.print(f"[dim]confirmation heard: {heard!r}[/dim]")
        return word == "confirm"


def listen_loop(listener, texts: "queue.Queue", console) -> None:
    """Listener thread body. On any error: print it and queue LISTEN_FAILED so the main loop exits.

    No retry: Listener.utterances() closes the mic and the PTT socket when it dies,
    so a restart needs a new Listener.
    """
    try:
        for _ in listener.utterances():
            if listener.last_text and listener.last_text.strip():
                texts.put((listener.last_text.strip(), time.monotonic()))
    except Exception as e:  # noqa: BLE001 - never let this thread die silently
        log.exception("listener thread failed")
        console.print(f"[bold red]Listener error:[/] {escape(str(e))}")
        texts.put(LISTEN_FAILED)


def run_voice_loop(cfg: dict[str, Any], session_id: str | None, Session, console) -> None:
    from main import text_bridge
    from memory.history import History
    from voice.listener import Listener
    from voice.stt import WhisperSTT
    from voice.tts import make_tts

    console.print("[dim]Loading speech models...[/dim]")
    stt = WhisperSTT(cfg)
    tts = make_tts(cfg)
    tts.warmup()

    texts: queue.Queue[tuple[str, float]] = queue.Queue()
    state = {"confirming": False}
    confirmer = SpokenConfirmer(texts, console, state)
    sess = Session(cfg, confirmer, History(cfg=cfg), session_id)
    barge_in = cfg["voice"].get("tts", {}).get("barge_in", True)

    def on_kill() -> None:  # "Sentinel, stop" or the PTT socket 'kill' command
        console.print("\n[bold yellow]kill switch[/]")
        tts.stop()
        sess.stop()

    def on_speech_start() -> None:
        if state["confirming"] or not barge_in:
            return
        if tts.is_speaking:
            tts.stop()
            sess.cancel.set()  # stop generating; a running tool finishes, then the loop stops

    listener = Listener(cfg, stt=stt, on_kill=on_kill, on_speech_start=on_speech_start)

    threading.Thread(target=listen_loop, args=(listener, texts, console), name="listener", daemon=True).start()
    mode = cfg["voice"].get("activation")
    console.print(f"[bold green]Sentinel[/] (voice, {mode}) model={cfg['llm']['model']} session={sess.sid}")
    if listener.ptt:
        console.print("[dim]Push-to-talk: `uv run python -m voice.ptt toggle` (bind it to a KDE shortcut).[/dim]")
    console.print("[dim]Say 'Sentinel, stop' to abort. Ctrl+C quits.[/dim]")

    try:
        while True:
            item = texts.get()
            if item is LISTEN_FAILED:
                console.print("[bold red]Voice input stopped: the listener failed (see the error above). "
                              "Fix the microphone or speech model and start again.[/]")
                break
            text, t_heard = item
            console.print(f"[bold cyan]you> [/]{text}")
            console.print("[bold green]sentinel> [/]", end="")
            put, close, chunks = text_bridge()
            confirmer.say = put

            def worker() -> None:
                try:
                    sess.turn(text, lambda c: (console.print(c, end="", markup=False, highlight=False), put(c)))
                finally:
                    close()

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            tts.speak_stream(chunks, ack=True)
            t.join()
            lt = tts.last_timing
            def since(t: float | None) -> str:
                return f"{t - t_heard:.2f}s" if t else "n/a"

            console.print(f"\n[dim]after transcription: first sound {since(lt.get('first_audio'))}, "
                          f"answer {since(lt.get('first_answer_audio'))}[/dim]")
    except KeyboardInterrupt:
        console.print("\n[dim]bye[/dim]")
    finally:
        listener.close()
        tts.stop()
