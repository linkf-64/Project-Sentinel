"""SQLite conversation store (thread-safe). Messages are OpenAI-format dicts."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from core.config import load_config, resolve


def clean_text(s: Any) -> Any:
    """Make a string storable: lone surrogates (os.fsdecode output) become '?'. Non-strings pass through."""
    if isinstance(s, str):
        return s.encode("utf-8", errors="replace").decode("utf-8")
    return s


class History:
    def __init__(self, db_path: str | Path | None = None, cfg: dict | None = None):
        if db_path is None:
            cfg = cfg or load_config()
            db_path = resolve(cfg["memory"]["history_db"])
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._init_schema()

    def _init_schema(self) -> None:
        d = self._db
        d.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, title TEXT, created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(id),
                role TEXT NOT NULL, content TEXT, tool_calls TEXT,
                tool_call_id TEXT, name TEXT, created_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, id);
            """
        )
        try:
            had_fts = d.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone() is not None
            d.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                    USING fts5(content, content='messages', content_rowid='id');
                CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
                END;
                CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
                END;
                """
            )
            if not had_fts and d.execute("SELECT 1 FROM messages LIMIT 1").fetchone():
                # FTS added to a DB that already has messages: index the old rows once, or a later
                # delete trigger would fail with "database disk image is malformed".
                d.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        d.commit()

    def new_session(self, title: str | None = None) -> str:
        sid = uuid.uuid4().hex[:12]
        with self._lock:
            self._db.execute(
                "INSERT INTO sessions(id, title, created_at) VALUES (?,?,?)",
                (sid, title, time.time()),
            )
            self._db.commit()
        return sid

    def append(self, session_id: str, message: dict[str, Any]) -> None:
        tc = message.get("tool_calls")
        content = clean_text(message.get("content"))
        with self._lock:
            self._db.execute(
                "INSERT INTO messages(session_id, role, content, tool_calls, tool_call_id,"
                " name, created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    session_id,
                    message["role"],
                    content,
                    clean_text(json.dumps(tc)) if tc else None,
                    clean_text(message.get("tool_call_id")),
                    clean_text(message.get("name")),
                    time.time(),
                ),
            )
            if message["role"] == "user":
                self._db.execute(
                    "UPDATE sessions SET title=? WHERE id=? AND title IS NULL",
                    ((content or "")[:60], session_id),
                )
            self._db.commit()

    @staticmethod
    def _to_msg(r: sqlite3.Row) -> dict[str, Any]:
        m: dict[str, Any] = {"role": r["role"], "content": r["content"]}
        if r["tool_calls"]:
            m["tool_calls"] = json.loads(r["tool_calls"])
        if r["tool_call_id"]:
            m["tool_call_id"] = r["tool_call_id"]
        if r["name"]:
            m["name"] = r["name"]
        return m

    def load(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Messages in chronological order; with limit, the most recent `limit`."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages WHERE session_id=? ORDER BY id DESC"
                + (" LIMIT ?" if limit else ""),
                (session_id, limit) if limit else (session_id,),
            ).fetchall()
        msgs = [self._to_msg(r) for r in reversed(rows)]
        if limit:
            # the cut may fall inside a tool group: drop tool results whose assistant tool_calls were cut off
            while msgs and msgs[0]["role"] == "tool":
                msgs.pop(0)
        return msgs

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT s.id, s.title, s.created_at, COUNT(m.id) AS n FROM sessions s"
                " LEFT JOIN messages m ON m.session_id=s.id GROUP BY s.id"
                " ORDER BY s.created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Search past message content (FTS5 if available, else LIKE)."""
        with self._lock:
            if self.fts:
                terms = re.findall(r"\w+", query)
                if not terms:
                    return []
                match = " ".join(f'"{t}"' for t in terms)
                rows = self._db.execute(
                    "SELECT m.* FROM messages_fts f JOIN messages m ON m.id=f.rowid"
                    " WHERE messages_fts MATCH ? ORDER BY rank LIMIT ?",
                    (match, limit),
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM messages WHERE content LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
                    ("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit),
                ).fetchall()
        return [{"session_id": r["session_id"], **self._to_msg(r)} for r in rows]

    def rename_session(self, session_id: str, title: str) -> bool:
        """Set a chat's title. True if the session exists."""
        with self._lock:
            n = self._db.execute("UPDATE sessions SET title=? WHERE id=?", (title, session_id)).rowcount
            self._db.commit()
        return n > 0

    def delete_session(self, session_id: str) -> bool:
        """Delete a session and all its messages (also from the search index). True if it existed."""
        with self._lock:
            self._db.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            n = self._db.execute("DELETE FROM sessions WHERE id=?", (session_id,)).rowcount
            self._db.commit()
        return n > 0

    def is_empty(self, session_id: str) -> bool:
        """True if the session has no messages (also True if it does not exist)."""
        with self._lock:
            r = self._db.execute("SELECT 1 FROM messages WHERE session_id=? LIMIT 1", (session_id,)).fetchone()
        return r is None

    def prune_empty(self, keep: str | None = None) -> int:
        """Delete sessions that have no messages, except `keep`. Returns the number deleted."""
        with self._lock:
            n = self._db.execute(
                "DELETE FROM sessions WHERE id IS NOT ? AND NOT EXISTS"
                " (SELECT 1 FROM messages m WHERE m.session_id=sessions.id)",
                (keep,),
            ).rowcount
            self._db.commit()
        return n

    def close(self) -> None:
        with self._lock:
            self._db.close()
