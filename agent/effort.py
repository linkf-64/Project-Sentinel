"""Effort levels (low | medium | high): one setting that trades speed for depth, for every model.

agent.effort.levels.<level> in config.yaml holds the overrides; medium = the normal settings.
  skill_file       replaces the quick-answers skill (and the per-model skills) for this level
  tool_rounds      tool rounds per question before the model must answer (0 = no limit)
  max_steps        agent steps per question
  max_tokens       reply token limit (thinking tokens count too)
  think            true = the model thinks before it answers; false = thinking off
  max_think_chars  thinking guard (0 = no limit)
"""
from __future__ import annotations

import copy
from typing import Any

LEVELS = ("low", "medium", "high")
LABELS = {"low": "Low", "medium": "Medium", "high": "High"}
THINK_ON = {"think": True, "reasoning_effort": "high"}
THINK_OFF = {"think": False, "reasoning_effort": "none"}


def default_effort(cfg: dict[str, Any]) -> str:
    lvl = str((cfg.get("agent", {}).get("effort") or {}).get("default") or "medium")
    return lvl if lvl in LEVELS else "medium"


def apply_effort(cfg: dict[str, Any], level: str | None) -> dict[str, Any]:
    """Return a copy of cfg with the overrides of `level` applied (unknown/None = default level)."""
    level = level if level in LEVELS else default_effort(cfg)
    out = copy.deepcopy(cfg)
    a, llm = out["agent"], out["llm"]
    a["effort_level"] = level
    o = ((a.get("effort") or {}).get("levels") or {}).get(level) or {}
    q = a.setdefault("quick", {})
    if o.get("skill_file"):
        q["enabled"] = True
        q["prompt_file"] = o["skill_file"]
        q["model_prompt_files"] = {}
    for key in ("tool_rounds", "max_think_chars"):
        if key in o:
            q[key] = o[key]
    if "max_steps" in o:
        a["max_steps"] = o["max_steps"]
    if "max_tokens" in o:
        llm["max_tokens"] = o["max_tokens"]
    if "think" in o:
        body = {k: v for k, v in (llm.get("extra_body") or {}).items() if k not in ("think", "reasoning_effort")}
        llm["extra_body"] = {**body, **(THINK_ON if o["think"] else THINK_OFF)}
    return out
