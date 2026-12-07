"""System prompt loading and json_fallback tool description."""
from __future__ import annotations

import json
from typing import Any

from core.config import MODES, resolve

FALLBACK_HEADER = """
You can call tools. To call a tool, reply with ONLY a JSON object on its own, no other text:
{"tool": "<tool_name>", "arguments": {<arguments>}}
You will then receive the tool result and may call another tool or answer the user.
When you do not need a tool, answer normally in plain spoken sentences.

Available tools:
"""

__all__ = ["MODES", "load_system_prompt", "mode_cfg", "quick_cfg", "select_tools", "skill_file", "tool_block",
           "with_skills", "with_tools"]


def mode_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    """Settings of the current agent mode (agent.mode in agent.modes), or {} when modes are not set."""
    a = cfg["agent"]
    return (a.get("modes") or {}).get(a.get("mode") or "", {})


def load_system_prompt(cfg: dict[str, Any]) -> str:
    f = mode_cfg(cfg).get("system_prompt_file") or cfg["agent"]["system_prompt_file"]
    return resolve(f).read_text().strip()


def quick_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    """agent.quick ("quick answers" skill) when it is enabled, else {}. Applies to every model and mode."""
    q = cfg.get("agent", {}).get("quick") or {}
    return q if q.get("enabled") else {}


def skill_file(cfg: dict[str, Any]) -> str | None:
    """Skill file for the current model: agent.quick.model_prompt_files[model] if set and present,
    else agent.quick.prompt_file. Model names match with or without ":latest"."""
    q = quick_cfg(cfg)
    model = str(cfg.get("llm", {}).get("model") or "").removesuffix(":latest")
    per_model = {str(k).removesuffix(":latest"): v for k, v in (q.get("model_prompt_files") or {}).items()}
    f = per_model.get(model)
    if f and resolve(f).is_file():
        return f
    return q.get("prompt_file")


def with_skills(system_prompt: str, cfg: dict[str, Any]) -> str:
    """Add the enabled skill text (see skill_file) to the end of the system prompt."""
    f = skill_file(cfg)
    if not f:
        return system_prompt
    text = resolve(f).read_text().strip()
    return f"{system_prompt}\n\n{text}" if text and text not in system_prompt else system_prompt


def select_tools(cfg: dict[str, Any], tools: list) -> list:
    """Keep only the tools that the current mode allows ("all" or missing = every tool).
    Plugin tools follow their own `modes` list (default: every mode), not the mode's tool list.
    At the fixed Low effort level only plugins with low_effort: true stay (short prompt)."""
    allowed = mode_cfg(cfg).get("tools", "all")
    mode = (cfg.get("agent") or {}).get("mode") or ""

    def ok(t) -> bool:
        if getattr(t, "plugin", False):
            if (cfg.get("agent") or {}).get("effort_level") == "low" and not getattr(t, "low_effort", False):
                return False
            modes = getattr(t, "modes", None)
            return not modes or mode in modes
        return allowed == "all" or t.name in set(allowed)
    return [t for t in tools if ok(t)]


def tool_block(tool_schemas: list[dict]) -> str:
    lines = []
    for s in tool_schemas:
        fn = s.get("function", s)
        lines.append(f"- {fn['name']}: {fn.get('description', '')}\n"
                     f"  parameters (JSON schema): {json.dumps(fn.get('parameters', {}))}")
    return FALLBACK_HEADER + "\n".join(lines)


def with_tools(system_prompt: str, tool_schemas: list[dict]) -> str:
    return system_prompt + "\n" + tool_block(tool_schemas)
