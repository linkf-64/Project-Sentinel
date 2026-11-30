"""Small GUI-only state kept between runs: pinned chats, the mode/model each chat used, tools switched off.

Stored as JSON next to the chat history database (data/gui_state.json). With an in-memory history (tests),
nothing is written. Qt-free.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path


class GuiState:
    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path else None
        self.data: dict = {"pinned": [], "chats": {}, "tools_off": []}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k in self.data:
                        if isinstance(loaded.get(k), type(self.data[k])):
                            self.data[k] = loaded[k]
            except (OSError, ValueError):
                pass  # a broken file must never stop the app; it is rewritten on the next change

    @classmethod
    def for_history(cls, history) -> "GuiState":
        """Beside the history database file; in memory when the history is in memory."""
        try:
            row = history._db.execute("PRAGMA database_list").fetchone()
            f = row[2] if row else ""
        except Exception:  # noqa: BLE001
            f = ""
        return cls(Path(f).with_name("gui_state.json") if f else None)

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    # ---- pinned chats
    def is_pinned(self, sid: str) -> bool:
        return sid in self.data["pinned"]

    def toggle_pin(self, sid: str) -> bool:
        p = self.data["pinned"]
        if sid in p:
            p.remove(sid)
        else:
            p.insert(0, sid)
        self._save()
        return sid in p

    def forget(self, sids) -> None:
        for sid in sids:
            if sid in self.data["pinned"]:
                self.data["pinned"].remove(sid)
            self.data["chats"].pop(sid, None)
        self._save()

    # ---- which mode and model a chat used
    def note_chat(self, sid: str, mode: str, model: str) -> None:
        if self.data["chats"].get(sid) != {"mode": mode, "model": model}:
            self.data["chats"][sid] = {"mode": mode, "model": model}
            self._save()

    def chat_info(self, sid: str) -> dict:
        return self.data["chats"].get(sid) or {}

    # ---- tools switched off in the Tools menu
    @property
    def tools_off(self) -> set[str]:
        return set(self.data["tools_off"])

    def set_tool(self, name: str, on: bool) -> None:
        off = [n for n in self.data["tools_off"] if n != name]
        if not on:
            off.append(name)
        self.data["tools_off"] = off
        self._save()


def date_group(ts: float | None, today: date | None = None) -> str:
    """Today | Yesterday | Previous 7 days | Older, for a chat's creation time."""
    if not ts:
        return "Older"
    today = today or date.today()
    days = (today - datetime.fromtimestamp(ts).date()).days
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    if days <= 7:
        return "Previous 7 days"
    return "Older"
