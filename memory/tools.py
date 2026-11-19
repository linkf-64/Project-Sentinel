"""search_notes tool for the agent."""
from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath
from typing import Any

from core.interfaces import ToolResult

from .rag import NotesIndex

SNIPPET_CHARS = 900


class SearchNotesTool:
    name = "search_notes"
    risk = "read"
    schema = {
        "type": "function",
        "function": {
            "name": "search_notes",
            "description": "Semantic search over the user's personal pentest notes. "
            "Returns cited snippets (file, heading, line range).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for in the notes."},
                    "k": {"type": "integer", "description": "Max results (default from config)."},
                },
                "required": ["query"],
            },
        },
    }

    def __init__(self, index: NotesIndex | None = None, cfg: dict | None = None):
        self.index = index or NotesIndex(cfg)

    def run(self, **kwargs: Any) -> ToolResult:
        query = str(kwargs.get("query", "")).strip()
        if not query:
            return ToolResult(ok=False, output="No query given.", summary="I need something to search for.")
        try:
            k = int(kwargs["k"]) if kwargs.get("k") else None
            if self.index.count() == 0:
                msg = ("The notes index is empty. Add notes under the notes directory and run "
                       "`uv run python -m memory.cli reindex`.")
                return ToolResult(ok=True, output=msg, summary="Your notes index is empty. "
                                  "Run the reindex command first.", data={"hits": []})
            hits = self.index.search(query, k)
        except Exception as e:  # noqa: BLE001
            return ToolResult(ok=False, output=f"Notes search failed: {e}",
                              summary="The notes search failed.")
        if not hits:
            return ToolResult(ok=True, output="No matching notes.", summary="I found no matching notes.",
                              data={"hits": []})
        out = []
        for i, h in enumerate(hits, 1):
            snip = h.snippet.strip()
            if len(snip) > SNIPPET_CHARS:
                snip = snip[:SNIPPET_CHARS] + " ..."
            out.append(f"[{i}] {h.citation} (score {h.score:.2f})\n{snip}")
        files = Counter(PurePosixPath(h.path).name for h in hits)
        n = len(files)
        top = files.most_common(1)[0][0]
        summary = f"I found {n} note{'s' if n != 1 else ''}, mainly {top}."
        data = {"hits": [{"citation": h.citation, "score": h.score, "path": h.path} for h in hits]}
        return ToolResult(ok=True, output="\n\n".join(out), summary=summary, data=data)
