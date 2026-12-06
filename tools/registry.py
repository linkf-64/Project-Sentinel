"""Tool registry: build_tools(cfg, confirmer) and the kill switch."""
from __future__ import annotations

from core.interfaces import Confirmer, Tool

from .audit import AuditLog
from .base import abort  # noqa: F401  (re-exported kill switch)
from .exploitdb import SearchExploit
from .files import EditFile, ListDir, ReadFile, WriteFile
from .internet import FetchPage, WebSearch
from .nmap import NmapScan
from .plugins import host_hints, load_plugins
from .scope import Scope, load_scope
from .shell import HostShell, KaliShell
from .web import Ffuf, Nikto, Whatweb

# Built-in tool classes, in the order the model sees them. Plug-ins are added by build_tools.
BUILTIN_TOOLS: tuple[type, ...] = (
    KaliShell,
    HostShell,
    ReadFile,
    WriteFile,
    EditFile,
    ListDir,
    NmapScan,
    Whatweb,
    Ffuf,
    Nikto,
    SearchExploit,
    WebSearch,
    FetchPage,
)


def builtin_schemas() -> dict[str, dict]:
    """name -> function-calling schema of every built-in tool (read from the classes; nothing is built)."""
    return {c.schema["function"]["name"]: c.schema for c in BUILTIN_TOOLS}


def build_tools(
    cfg: dict, confirmer: Confirmer, scope: Scope | None = None, audit: AuditLog | None = None
) -> list[Tool]:
    scope = scope or load_scope(cfg)
    audit = audit or AuditLog(cfg["tools"]["audit_log"])
    tools = [c(cfg, confirmer, scope, audit) for c in BUILTIN_TOOLS]
    plugins = load_plugins(cfg, confirmer, scope, audit, taken={t.name for t in tools} | {"search_notes"})
    hints = host_hints(plugins)
    for t in tools:
        if isinstance(t, HostShell):
            t.hints = hints
    return tools + plugins
