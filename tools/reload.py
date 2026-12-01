"""reload_tools: load new or changed plugins (plugins/*.yaml, *.py) during a chat.

The model writes a plugin file with write_file (the user must confirm, and sees the full file),
then calls reload_tools. The session rebuilds its tool list; the chat and its history stay.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.interfaces import ToolResult

EXAMPLE = (
    'name: disk_usage\n'
    'description: Show disk use of a folder.\n'
    'run_on: host\n'
    'risk: read\n'
    'command: ["df", "-h", "{path}"]\n'
    'params:\n'
    '  path: {description: "Folder path."}\n')


class ReloadTools:
    name = "reload_tools"
    risk = "read"
    schema = {
        "type": "function",
        "function": {
            "name": "reload_tools",
            "description": "Load new or changed plugin tools from the plugins/ folder now. Call it after you "
                           "write a YAML plugin file with write_file. Example file plugins/disk_usage.yaml: "
                           + EXAMPLE.replace("\n", " | ") + " Every {name} in command must be in quotes and "
                           "defined under params. Returns the new tool names and any plugin errors; fix the "
                           "file and call reload_tools again until there are no errors.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }

    def __init__(self, reloader: Callable[[], tuple[list[str], list[str], list[str]]] | None = None):
        self.reloader = reloader  # -> (added, removed, errors); set by the Session

    def run(self, **kwargs: Any) -> ToolResult:
        if self.reloader is None:
            return ToolResult(False, "reload_tools is not connected to a session.", "Reload is not available.")
        try:
            added, removed, errors = self.reloader()
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, f"reload failed: {type(e).__name__}: {e}", "The tool reload failed.")
        lines = [f"New tools: {', '.join(added) or 'none'}.", f"Removed tools: {', '.join(removed) or 'none'}."]
        if errors:
            lines.append("Plugin errors (these files were skipped; fix them and reload):")
            lines += [f"- {e}" for e in errors]
            lines.append("The tool does NOT work yet. A correct example:\n" + EXAMPLE)
        ok = not errors
        summary = (f"Loaded {len(added)} new tool{'s' if len(added) != 1 else ''}." if ok
                   else f"{len(errors)} plugin file{'s' if len(errors) != 1 else ''} had errors.")
        return ToolResult(ok, "\n".join(lines), summary, {"added": added, "removed": removed, "errors": errors})
