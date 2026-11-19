"""Markdown/text notes -> LanceDB vector index (fastembed, ONNX, no torch)."""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core.config import load_config, resolve

EXTS = {".md", ".markdown", ".txt"}
TABLE = "chunks"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
WINDOW_TOKENS = 500
OVERLAP_TOKENS = 60


@dataclass
class Chunk:
    heading: str
    start: int  # 1-based inclusive line numbers
    end: int
    text: str


@dataclass
class Hit:
    score: float
    snippet: str
    path: str
    heading: str
    start: int
    end: int

    @property
    def citation(self) -> str:
        h = f"#{self.heading}" if self.heading else ""
        return f"{self.path}{h} (lines {self.start}-{self.end})"


def est_tokens(s: str) -> int:
    return max(1, len(s) // 4) if s.strip() else 0


def chunk_text(text: str, window: int = WINDOW_TOKENS, overlap: int = OVERLAP_TOKENS) -> list[Chunk]:
    """Split by markdown headings, then into ~window-token windows with overlap."""
    lines = text.splitlines()
    sections: list[tuple[str, int, int]] = []  # heading path, first idx, last idx (0-based)
    stack: list[tuple[int, str]] = []
    cur_head, cur_start, in_code = "", 0, False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        m = None if in_code else re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", ln)
        if m:
            if i > cur_start:
                sections.append((cur_head, cur_start, i - 1))
            lvl = len(m.group(1))
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            stack.append((lvl, m.group(2)))
            cur_head = " > ".join(t for _, t in stack)
            cur_start = i
    if lines and len(lines) > cur_start:
        sections.append((cur_head, cur_start, len(lines) - 1))

    chunks: list[Chunk] = []
    for head, a, b in sections:
        i = a
        while i <= b:
            j, tok = i, 0
            while j <= b and (tok + est_tokens(lines[j]) <= window or j == i):
                tok += est_tokens(lines[j]) + 1
                j += 1
            e = j
            while e > i + 1 and not lines[e - 1].strip():
                e -= 1
            body = "\n".join(lines[i:e])
            if body.strip() and not all(x.startswith("#") for x in body.splitlines() if x.strip()):
                chunks.append(Chunk(head, i + 1, e, body))
            if j > b:
                break
            # step back for overlap, but always make progress
            k, back = j, 0
            while k - 1 > i and back + est_tokens(lines[k - 1]) <= overlap:
                k -= 1
                back += est_tokens(lines[k]) + 1
            i = max(k, i + 1)
    return chunks


class NotesIndex:
    def __init__(self, cfg: dict | None = None, notes_dir=None, index_dir=None, model=None):
        self.cfg = cfg or load_config()
        m = self.cfg["memory"]
        self.notes_dir = Path(notes_dir) if notes_dir else resolve(m["notes_dir"])
        self.index_dir = Path(index_dir) if index_dir else resolve(m["index_dir"])
        self.model_name = model or m["embedding_model"]
        self.top_k = int(m.get("top_k", 5))
        self._embedder = None
        self._lock = threading.RLock()
        self._db = None

    # -- internals
    def _embed(self, texts: list[str]) -> np.ndarray:
        if self._embedder is None:
            from fastembed import TextEmbedding

            self._embedder = TextEmbedding(model_name=self.model_name)
        v = np.array(list(self._embedder.embed(texts)), dtype=np.float32)
        return v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-9, None)

    def _conn(self):
        if self._db is None:
            import lancedb

            self.index_dir.mkdir(parents=True, exist_ok=True)
            self._db = lancedb.connect(str(self.index_dir))
        return self._db

    def _table(self):
        db = self._conn()
        names = db.list_tables() if hasattr(db, "list_tables") else db.table_names()
        names = getattr(names, "tables", names)
        return db.open_table(TABLE) if TABLE in names else None

    def _rel(self, p: Path) -> str:
        return "notes/" + p.relative_to(self.notes_dir).as_posix()

    def _scan(self) -> dict[str, Path]:
        if not self.notes_dir.exists():
            return {}
        return {
            self._rel(p): p
            for p in sorted(self.notes_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in EXTS
        }

    def _indexed(self) -> dict[str, str]:
        t = self._table()
        if t is None:
            return {}
        rows = t.search().select(["path", "hash"]).limit(10_000_000).to_list()
        return {r["path"]: r["hash"] for r in rows}

    # -- public
    def reindex(self, full: bool = False) -> dict[str, int]:
        with self._lock:
            files = self._scan()
            known = {} if full else self._indexed()
            stats = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0, "chunks": 0}
            rows: list[dict] = []
            to_delete: list[str] = []
            if full and self._table() is not None:
                self._conn().drop_table(TABLE)
            for rel, p in files.items():
                data = p.read_bytes()
                h = hashlib.sha256(data).hexdigest()
                if known.get(rel) == h:
                    stats["unchanged"] += 1
                    continue
                if rel in known:
                    to_delete.append(rel)
                    stats["updated"] += 1
                else:
                    stats["added"] += 1
                chunks = chunk_text(data.decode("utf-8", errors="replace"))
                if not chunks:
                    continue
                vecs = self._embed([(c.heading + "\n" if c.heading else "") + c.text for c in chunks])
                mtime = p.stat().st_mtime
                for c, v in zip(chunks, vecs):
                    rows.append(dict(vector=v.tolist(), path=rel, heading=c.heading, start=c.start,
                                     end=c.end, text=c.text, mtime=mtime, hash=h))
            gone = [r for r in known if r not in files]
            stats["removed"] = len(gone)
            to_delete += gone
            t = self._table()
            if t is not None and to_delete:
                quoted = ",".join("'" + r.replace("'", "''") + "'" for r in to_delete)
                t.delete(f"path IN ({quoted})")
            if rows:
                if t is None:
                    self._conn().create_table(TABLE, data=rows)
                else:
                    t.add(rows)
            stats["chunks"] = self.count()
            return stats

    def count(self) -> int:
        t = self._table()
        return 0 if t is None else t.count_rows()

    def stats(self) -> dict:
        t = self._table()
        files = len(self._indexed()) if t is not None else 0
        return {"files": files, "chunks": self.count(), "notes_dir": str(self.notes_dir),
                "index_dir": str(self.index_dir), "model": self.model_name}

    def search(self, query: str, k: int | None = None) -> list[Hit]:
        with self._lock:
            t = self._table()
            if t is None or t.count_rows() == 0 or not query.strip():
                return []
            q = self._embed([QUERY_PREFIX + query])[0]
            rows = t.search(q.tolist()).metric("cosine").limit(k or self.top_k).to_list()
        return [Hit(score=1.0 - float(r["_distance"]), snippet=r["text"], path=r["path"],
                    heading=r["heading"], start=int(r["start"]), end=int(r["end"])) for r in rows]
