"""Shared voice glue for every front end (text CLI with --speak, voice CLI, GUI).

text_bridge   : turn the agent's on_text callback into an iterator that TTS can speak.
speak_turn    : run one agent turn in a worker thread while TTS speaks what it streams.
make_barge_in : the barge-in rule (user speech stops playback and the reply).
"""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Iterator
from typing import Any


def text_bridge() -> tuple[Callable[[str], None], Callable[[], None], Iterator[str]]:
    """Returns (put, close, chunks): put(text) adds a chunk, close() ends the `chunks` iterator."""
    q: queue.Queue[str | None] = queue.Queue()

    def it() -> Iterator[str]:
        while (item := q.get()) is not None:
            yield item

    return q.put, lambda: q.put(None), it()


def speak_turn[T](tts: Any, turn: Callable[[Callable[[str], None]], T], ack: bool = False,
               on_start: Callable[[], None] | None = None) -> T | None:
    """Run turn(say) in a worker thread and speak everything it passes to say() as it arrives.

    Returns when playback ends and the turn is done. The result is turn's return value, or None if the
    turn raised (the thread's default excepthook reports the error). on_start runs after the worker starts,
    before playback."""
    put, close, chunks = text_bridge()
    box: list[T] = []

    def worker() -> None:
        try:
            box.append(turn(put))
        finally:
            close()

    t = threading.Thread(target=worker, daemon=True, name="sentinel-speak-turn")
    t.start()
    if on_start is not None:
        on_start()
    try:
        tts.speak_stream(chunks, ack=ack)
    finally:
        t.join()
    return box[0] if box else None


def make_barge_in(cfg: dict, tts: Callable[[], Any], confirming: Callable[[], bool],
                  cancel: Callable[[], None]) -> Callable[[], None]:
    """Listener on_speech_start callback: when the user starts to speak while a reply plays, stop the
    playback and cancel the reply (a running tool finishes first). Off when voice.tts.barge_in is false,
    and while a spoken confirmation waits for its answer."""
    enabled = (cfg.get("voice") or {}).get("tts", {}).get("barge_in", True)

    def on_speech_start() -> None:
        if not enabled or confirming():
            return
        player = tts()
        if player is not None and player.is_speaking:
            player.stop()
            cancel()

    return on_speech_start
