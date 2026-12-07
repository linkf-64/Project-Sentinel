"""Text helpers shared by the agent loop and the history store."""
from __future__ import annotations

from typing import Any


def clean_text(s: Any) -> Any:
    """Make a string storable: lone surrogates (os.fsdecode output) become '?'. Non-strings pass through."""
    if isinstance(s, str):
        return s.encode("utf-8", errors="replace").decode("utf-8")
    return s


def partial_suffix(s: str, token: str) -> int:
    """Length of the longest suffix of s that is a proper prefix of token (a marker split across chunks)."""
    for n in range(min(len(token) - 1, len(s)), 0, -1):
        if s.endswith(token[:n]):
            return n
    return 0
