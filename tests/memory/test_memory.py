import threading

import pytest

from core.interfaces import Tool, ToolResult
from memory.history import History
from memory.rag import NotesIndex, chunk_text
from memory.tools import SearchNotesTool

KERB = """# Kerberoasting

Intro text.

## Attack

Run GetUserSPNs.py to request TGS tickets.

```
# not a heading
hashcat -m 13100 hashes.txt rockyou.txt
```

## Defence

Use gMSA accounts.
"""
OTHER = "# Baking bread\n\nMix flour, water, salt and yeast. Let the dough rise for two hours.\n"


@pytest.fixture(scope="module")
def model_cfg():
    return "BAAI/bge-small-en-v1.5"


@pytest.fixture
def idx(tmp_path, model_cfg):
    notes = tmp_path / "notes"
    (notes / "ad").mkdir(parents=True)
    (notes / "ad" / "kerberoasting.md").write_text(KERB)
    (notes / "bread.md").write_text(OTHER)
    return NotesIndex(cfg={"memory": {"top_k": 3}}, notes_dir=notes, index_dir=tmp_path / "idx", model=model_cfg)


def test_chunking_lines_and_headings():
    ch = chunk_text(KERB)
    heads = [c.heading for c in ch]
    assert "Kerberoasting > Attack" in heads and "Kerberoasting > Defence" in heads
    assert not any("not a heading" in h for h in heads)
    atk = next(c for c in ch if c.heading.endswith("Attack"))
    assert (atk.start, atk.end) == (5, 12)
    assert KERB.splitlines()[atk.start - 1] == "## Attack"


def test_chunking_windows_overlap():
    text = "# T\n" + "\n".join(f"line {i} " + "word " * 20 for i in range(200))
    ch = chunk_text(text, window=200, overlap=30)
    assert len(ch) > 3
    for a, b in zip(ch, ch[1:]):
        assert b.start <= a.end + 1 and b.start > a.start
    assert ch[-1].end == len(text.splitlines())


def test_incremental_reindex(idx):
    s = idx.reindex()
    assert s["added"] == 2 and s["chunks"] >= 3
    s = idx.reindex()
    assert s["unchanged"] == 2 and s["added"] == 0 and s["updated"] == 0
    p = idx.notes_dir / "bread.md"
    p.write_text(OTHER + "\n## Sourdough\n\nFeed the starter daily.\n")
    s = idx.reindex()
    assert s["updated"] == 1 and s["unchanged"] == 1
    assert idx.search("sourdough starter", 1)[0].path == "notes/bread.md"
    p.unlink()
    s = idx.reindex()
    assert s["removed"] == 1
    assert all(h.path != "notes/bread.md" for h in idx.search("bread dough", 5))
    assert idx.reindex(full=True)["added"] == 1


def test_search_and_citation(idx):
    idx.reindex()
    hits = idx.search("what did my notes say about kerberoasting")
    assert hits[0].path == "notes/ad/kerberoasting.md"
    assert hits[0].citation.startswith("notes/ad/kerberoasting.md#Kerberoasting")
    assert "(lines " in hits[0].citation
    h = idx.search("hashcat mode for TGS hashes", 1)[0]
    assert "13100" in h.snippet
    assert h.citation == f"notes/ad/kerberoasting.md#{h.heading} (lines {h.start}-{h.end})"


def test_tool(idx, tmp_path):
    t = SearchNotesTool(index=idx)
    assert isinstance(t, Tool) and t.name == "search_notes" and t.risk == "read"
    f = t.schema["function"]
    assert f["name"] == "search_notes"
    assert f["parameters"]["required"] == ["query"] and "k" in f["parameters"]["properties"]
    r = t.run(query="kerberoasting")  # empty index
    assert isinstance(r, ToolResult) and r.ok and "reindex" in r.output
    idx.reindex()
    r = t.run(query="what did my notes say about kerberoasting", k=2)
    assert r.ok and "kerberoasting.md" in r.output and "(lines" in r.output
    assert r.summary.startswith("I found") and "kerberoasting.md" in r.summary


def test_history_roundtrip(tmp_path):
    h = History(tmp_path / "h.sqlite3")
    sid = h.new_session()
    tc = [{"id": "c1", "type": "function", "function": {"name": "nmap", "arguments": "{}"}}]
    msgs = [
        {"role": "user", "content": "scan the lab server"},
        {"role": "assistant", "content": None, "tool_calls": tc},
        {"role": "tool", "content": "80/tcp open http", "tool_call_id": "c1", "name": "nmap"},
        {"role": "assistant", "content": "Port 80 is open."},
    ]
    for m in msgs:
        h.append(sid, m)
    got = h.load(sid)
    assert got == msgs
    # limit=2 would start with the tool result (its tool_calls are cut): that orphan is dropped
    assert h.load(sid, limit=2) == msgs[3:]
    ls = h.list_sessions()
    assert ls[0]["id"] == sid and ls[0]["n"] == 4 and ls[0]["title"].startswith("scan")
    assert h.search("port open")[0]["session_id"] == sid


def test_history_threads(tmp_path):
    h = History(tmp_path / "h.sqlite3")
    sids = [h.new_session() for _ in range(4)]

    def work(s):
        for i in range(50):
            h.append(s, {"role": "user", "content": f"m{i}"})

    ts = [threading.Thread(target=work, args=(s,)) for s in sids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    for s in sids:
        assert [m["content"] for m in h.load(s)] == [f"m{i}" for i in range(50)]


# ---------------------------------------------------------------- fixes (fake embedder, no model download)
import sqlite3  # noqa: E402

import numpy as np  # noqa: E402


def _fake_embed(self, texts):
    out = []
    for t in texts:
        v = np.zeros(8, dtype=np.float32)
        for i, ch in enumerate(t.encode()):
            v[i % 8] += ch
        out.append(v / max(float(np.linalg.norm(v)), 1e-9))
    return np.array(out, dtype=np.float32)


@pytest.fixture
def fidx(tmp_path, monkeypatch):
    monkeypatch.setattr(NotesIndex, "_embed", _fake_embed)
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# A\n\nalpha text\n")
    return NotesIndex(cfg={"memory": {}}, notes_dir=notes, index_dir=tmp_path / "idx", model="m1")


def test_full_reindex_keeps_old_index_if_embedding_fails(fidx, monkeypatch):
    fidx.reindex()
    assert fidx.count() == 1

    def boom(self, texts):
        raise RuntimeError("offline")

    monkeypatch.setattr(NotesIndex, "_embed", boom)
    with pytest.raises(RuntimeError):
        fidx.reindex(full=True)
    assert fidx.count() == 1


def test_empty_file_not_counted_as_added(fidx):
    (fidx.notes_dir / "empty.md").write_text("\n\n")
    s = fidx.reindex()
    assert s["added"] == 1 and s["empty"] == 1
    assert fidx.reindex()["added"] == 0


def test_embedding_model_change_forces_full_reindex(fidx, monkeypatch):
    fidx.reindex()
    other = NotesIndex(cfg={"memory": {}}, notes_dir=fidx.notes_dir, index_dir=fidx.index_dir, model="m2")
    s = other.reindex()
    assert "m1 -> m2" in s["note"] and s["added"] == 1 and other.count() == 1
    assert "note" not in other.reindex()


def test_citation_prefix_from_notes_dir(fidx, tmp_path, monkeypatch):
    import memory.rag as rag

    root = tmp_path / "proj"
    (root / "data" / "notes").mkdir(parents=True)
    monkeypatch.setattr(rag, "ROOT", root)
    ix = NotesIndex(cfg={"memory": {}}, notes_dir=root / "data" / "notes", index_dir=tmp_path / "i2", model="m")
    assert ix._rel(root / "data" / "notes" / "x.md") == "data/notes/x.md"


def _pre_fts_db(path):
    d = sqlite3.connect(path)
    d.executescript(
        """
        CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, created_at REAL NOT NULL);
        CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT, tool_calls TEXT, tool_call_id TEXT, name TEXT,
            created_at REAL NOT NULL);
        INSERT INTO sessions VALUES('s1','t',0);
        INSERT INTO messages(session_id, role, content, created_at) VALUES('s1','user','kerberoast me',0);
        """
    )
    d.commit()
    d.close()


def test_history_pre_fts_db_is_indexed_and_deletable(tmp_path):
    p = tmp_path / "old.sqlite3"
    _pre_fts_db(p)
    h = History(p)
    assert h.fts
    assert len(h.search("kerberoast")) == 1
    assert h.delete_session("s1")  # used to raise "database disk image is malformed"
    assert h.search("kerberoast") == []
    h.close()


def test_history_like_fallback_escapes_wildcards(tmp_path):
    h = History(tmp_path / "h.sqlite3")
    h.fts = False
    s = h.new_session()
    h.append(s, {"role": "user", "content": "100% sure"})
    h.append(s, {"role": "user", "content": "a_b and plain"})
    h.append(s, {"role": "user", "content": "axb"})
    assert [m["content"] for m in h.search("%")] == ["100% sure"]
    assert [m["content"] for m in h.search("a_b")] == ["a_b and plain"]
