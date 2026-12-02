"""Effort levels (low | medium | high | auto): one setting that trades speed for depth, for every model.

auto: the session uses the medium prompt; classify() picks low / medium / high for each question,
and turn_profile() changes only per-request settings (thinking, reply length, tool rounds, a short
note on this question). The system prompt and tool list stay the same, so the prompt cache holds.

agent.effort.levels.<level> in config.yaml holds the overrides; medium = the normal settings.
  skill_file       replaces the quick-answers skill (and the per-model skills) for this level
  tool_rounds      tool rounds per question before the model must answer (0 = no limit)
  max_steps        agent steps per question
  max_tokens       reply token limit (thinking tokens count too)
  think            true = the model thinks before it answers; false = thinking off
  max_think_chars  thinking guard (0 = no limit)
  tools            {mode: [tool names]}: only these tools (fewer tool descriptions = shorter prompt).
                   Fixed per level, not per question: the tool descriptions are part of the cached
                   prompt, so a per-question tool list would miss the cache every time.
"""
from __future__ import annotations

import copy
from typing import Any

LEVELS = ("auto", "low", "medium", "high")
LABELS = {"auto": "Auto", "low": "Low", "medium": "Medium", "high": "High"}
FIXED = ("low", "medium", "high")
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
    if level == "auto":  # medium prompt and tools; the level changes per question (turn_profile)
        return out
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
    mode = a.get("mode") or ""
    allow = (o.get("tools") or {}).get(mode)
    if allow:
        modes = a.setdefault("modes", {})
        mc = modes.setdefault(mode, {})
        cur = mc.get("tools", "all")
        mc["tools"] = list(allow) if cur == "all" else [t for t in cur if t in set(allow)]
    if "think" in o:
        body = {k: v for k, v in (llm.get("extra_body") or {}).items() if k not in ("think", "reasoning_effort")}
        llm["extra_body"] = {**body, **(THINK_ON if o["think"] else THINK_OFF)}
    return out


# ---------------------------------------------------------------- auto: one level per question
import re  # noqa: E402

_GREETING = re.compile(r"^(hi|hey|hello|yo|thanks?|thank you|ok(ay)?|cool|nice|good (morning|night|evening)|"
                       r"bye|cheers|got it|sure|yes|no)\b[\s!.?]*\w{0,12}[\s!.?]*$", re.I)
_HIGH = re.compile(
    r"\b(probabilit|calculat|compute|solve|prove|derive|equation|percent(age)? of|how many ways|"
    r"step[- ]by[- ]step|in detail|thorough|walk me through|explain why|why (does|do|is|are|did|would)|"
    r"compare|pros and cons|trade-?offs?|plan( out)?|strategy|methodology|attack path|"
    r"write (a |an |me |the )?(\w+ ){0,3}(script|code|program|function|report|exploit|payload|poc|tool|class|parser)|"
    r"debug|fix (this|my|the) (code|script|error|bug)|refactor|analy[sz]e|review (this|my)|design|"
    r"privilege escalation|privesc|pivot|lateral movement|full (pentest|assessment|report))\b", re.I)
_LOW = re.compile(r"^(what|which) (port|tcp port|udp port)\b|^what does \S+ stand for|^(define|spell) \S+$|"
                  r"^what is the (default )?port", re.I)
# "Explain Kerberoasting", "What is SQL injection?": a short question that still needs a real answer
_CONCEPT = re.compile(r"^(explain|describe|what is|what's|what are|how does|how do|how is|why)\b", re.I)
# a short command that makes the assistant call tools ("scan 10.0.0.5", "nmap -sV host")
_COMMAND = re.compile(r"^(please\s+)?(scan|enumerate|run|check|read|write|search|find|list|nmap|ping|probe|test|"
                      r"fetch|open|show|dump|crack|brute|gobuster|ffuf|nikto|sqlmap|whatweb|curl|cat|ls)\b", re.I)
_MATH = re.compile(r"\d\s*[-+*/^x×]\s*\d|\d+\s*(red|blue|balls?|cards?|dice|coins?)\b", re.I)


def classify(text: str) -> str:
    """Pick low / medium / high for one question. Fast rules, no model call (no extra delay).

    high: reasoning, maths, multi-step tasks, code or reports, long or multi-part questions.
    low:  greetings and short single facts (for example "what port does smb use").
    medium: everything else.
    """
    t = " ".join((text or "").split())
    words = len(t.split())
    if not t:
        return "medium"
    if "```" in text or _HIGH.search(t) or _MATH.search(t) or t.count("?") >= 2 or len(t) > 220:
        return "high"
    if _GREETING.match(t) or _LOW.search(t):
        return "low"
    if _CONCEPT.match(t) or _COMMAND.match(t):
        return "medium"
    if words <= 4 and "?" not in t[:-1]:
        return "low"
    return "medium"


NOTES = {
    "low": "(Answer in one short sentence.)",
    "high": "(Think this through step by step before you answer, check the result, and give a complete answer.)",
}


def turn_profile(cfg: dict[str, Any], level: str) -> dict[str, Any]:
    """Per-request settings for one question at `level` (auto mode). Keys: level, think,
    max_tokens, tool_rounds, max_steps, max_think_chars, note. Skill text and tools never change."""
    o = ((cfg.get("agent", {}).get("effort") or {}).get("levels") or {}).get(level) or {}
    p: dict[str, Any] = {"level": level}
    for key in ("think", "max_tokens", "tool_rounds", "max_steps", "max_think_chars"):
        if key in o:
            p[key] = o[key]
    if level in NOTES:
        p["note"] = NOTES[level]
    return p
