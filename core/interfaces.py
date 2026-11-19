"""Shared interface contracts. Every module implements against these.

Owned by the orchestrator — subagents must not change this file without
asking. If a contract needs to change, propose it in the task report.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

import numpy as np

Risk = Literal["read", "write", "network_active", "destructive"]


@dataclass
class ToolResult:
    """What every tool returns.

    ok:       False if the tool failed or was blocked.
    output:   Full output for the model (may be truncated by the agent loop).
    summary:  Short, speakable one-to-two sentence summary for TTS.
    data:     Structured/parsed output (e.g. parsed nmap hosts/ports).
    blocked:  True if the scope/safety layer refused to run it.
    needs_confirmation: True if the action is paused awaiting user "confirm".
    """

    ok: bool
    output: str = ""
    summary: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    blocked: bool = False
    needs_confirmation: bool = False


@runtime_checkable
class STT(Protocol):
    def transcribe(self, audio: np.ndarray, sr: int) -> str: ...


@runtime_checkable
class TTS(Protocol):
    def speak_stream(self, text_chunks: Iterator[str]) -> None: ...
    def stop(self) -> None: ...  # barge-in / kill switch


@runtime_checkable
class LLM(Protocol):
    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        stream: bool = True,
    ) -> Iterator[dict]: ...  # OpenAI-style chunk deltas: {"content": str} / {"tool_calls": [...]}


@runtime_checkable
class Tool(Protocol):
    name: str
    schema: dict  # OpenAI function-calling schema: {"type":"function","function":{...}}
    risk: Risk

    def run(self, **kwargs: Any) -> ToolResult: ...


class Confirmer(Protocol):
    """Asks the user to approve a risky action. Voice or typed.

    Returns True only on an explicit 'confirm'.
    """

    def confirm(self, prompt: str) -> bool: ...
