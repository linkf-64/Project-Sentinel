"""System prompt loading and json_fallback tool description."""
from __future__ import annotations

import json
from typing import Any

from core.config import resolve

FALLBACK_HEADER = """
You can call tools. To call a tool, reply with ONLY a JSON object on its own, no other text:
{"tool": "<tool_name>", "arguments": {<arguments>}}
You will then receive the tool result and may call another tool or answer the user.
When you do not need a tool, answer normally in plain spoken sentences.

Available tools:
"""


def load_system_prompt(cfg: dict[str, Any]) -> str:
    return resolve(cfg["agent"]["system_prompt_file"]).read_text().strip()


def tool_block(tool_schemas: list[dict]) -> str:
    lines = []
    for s in tool_schemas:
        fn = s.get("function", s)
        lines.append(f"- {fn['name']}: {fn.get('description', '')}\n"
                     f"  parameters (JSON schema): {json.dumps(fn.get('parameters', {}))}")
    return FALLBACK_HEADER + "\n".join(lines)


def with_tools(system_prompt: str, tool_schemas: list[dict]) -> str:
    return system_prompt + "\n" + tool_block(tool_schemas)
