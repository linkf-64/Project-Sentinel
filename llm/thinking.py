"""Hidden reasoning: <think>...</think> removal and the request settings that turn thinking on or off."""
from __future__ import annotations

import re
from typing import Any

from core.text import partial_suffix

THINK_OPEN, THINK_CLOSE = "<think>", "</think>"
LEAD_WINDOW = 300  # default chars held back at the start of a reply (when enabled) to spot a pre-filled "<think>" block

THINK_ON = {"think": True, "reasoning_effort": "high"}
NO_THINK_BODY = {"think": False, "reasoning_effort": "none"}
NO_THINK_NOTE = "Answer directly now. Do not reason step by step."


def with_think(body: dict[str, Any] | None, think: bool) -> dict[str, Any]:
    """A copy of an extra_body with thinking switched on or off (THINK_ON / NO_THINK_BODY replace both keys)."""
    out = {k: v for k, v in (body or {}).items() if k not in ("think", "reasoning_effort")}
    return {**out, **(THINK_ON if think else NO_THINK_BODY)}


class ThinkOverflow(Exception):
    """The model thought for longer than agent.quick.max_think_chars before it said anything."""


class ThinkStripper:
    """Streaming filter removing <think>...</think> blocks (tags may split across chunks)."""

    def __init__(self, lead_window: int = 0) -> None:
        self.buf = ""
        self.inside = False
        self.dropped = 0  # characters of thinking text removed so far
        # Some chat templates pre-fill "<think>", so the stream is "reasoning</think>answer".
        # Until we know which case this is, the first lead_window characters are held back.
        self.lead_window = lead_window
        self.started = lead_window <= 0
        self.strip_nl = False  # right after </think>: drop the newlines that arrive in a later chunk

    def feed(self, text: str) -> str:
        self.buf += text
        if self.strip_nl and not self.inside:
            self.buf = self.buf.lstrip("\n")
            if self.buf:
                self.strip_nl = False
        if not self.started:
            close = self.buf.find(THINK_CLOSE)
            opened = self.buf.find(THINK_OPEN)
            if close >= 0 and (opened < 0 or close < opened):
                self.dropped += close  # reasoning whose "<think>" the template already wrote
                self.buf = self.buf[close + len(THINK_CLOSE):].lstrip("\n")
                self.strip_nl = not self.buf
                self.started = True
            elif opened >= 0 or len(self.buf) > self.lead_window:
                self.started = True
            else:
                return ""
        out = []
        while True:
            if self.inside:
                i = self.buf.find(THINK_CLOSE)
                if i < 0:
                    keep = partial_suffix(self.buf, THINK_CLOSE)
                    self.dropped += len(self.buf) - keep
                    self.buf = self.buf[len(self.buf) - keep:] if keep else ""
                    break
                self.dropped += i
                self.buf = self.buf[i + len(THINK_CLOSE):].lstrip("\n")
                self.strip_nl = not self.buf
                self.inside = False
            else:
                i = self.buf.find(THINK_OPEN)
                if i < 0:
                    keep = partial_suffix(self.buf, THINK_OPEN)
                    out.append(self.buf[: len(self.buf) - keep])
                    self.buf = self.buf[len(self.buf) - keep:]
                    break
                out.append(self.buf[:i])
                self.buf = self.buf[i + len(THINK_OPEN):]
                self.inside = True
        return "".join(out)

    def flush(self) -> str:
        self.started = True
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


def strip_think(text: str) -> str:
    """Remove closed <think> blocks (and a leading "reasoning</think>") from a complete reply.

    Not ThinkStripper on the whole text: an unclosed "<think>" stays here, and all whitespace after
    "</think>" goes (eval and GUI callers depend on this)."""
    text = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.S)
    return re.sub(r"^.*?</think>\s*", "", text, flags=re.S) if "</think>" in text else text
