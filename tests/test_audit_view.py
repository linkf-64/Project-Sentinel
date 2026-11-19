import json

from scripts import audit_view as av


def _write(path, entries, junk=False):
    with path.open("w") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")
        if junk:
            fh.write("{not json\n\n")


ENTRIES = [
    {"timestamp": "2026-11-18T10:00:00+00:00", "tool": "nmap_scan", "args": {"target": "172.30.0.11"},
     "risk": "network_active", "scope_decision": "in_scope", "confirmed": None,
     "command": "nmap -T4 -F 172.30.0.11", "exit_code": 0, "duration_s": 3.2, "output": "80/tcp open"},
    {"timestamp": "2026-11-19T10:00:00+00:00", "tool": "nmap_scan", "args": {"target": "8.8.8.8"},
     "risk": "network_active", "scope_decision": "blocked:out_of_scope", "confirmed": False,
     "command": "nmap -T4 -F 8.8.8.8", "exit_code": None, "duration_s": 0.0, "output": "not in scope"},
    {"timestamp": "2026-11-19T11:00:00+00:00", "tool": "read_file", "args": {"path": "data/notes/a.md"},
     "risk": "read", "scope_decision": None, "confirmed": None,
     "command": None, "exit_code": 1, "duration_s": 0.01, "output": "x|y"},
]


def test_load_skips_bad_lines(tmp_path):
    p = tmp_path / "audit.jsonl"
    _write(p, ENTRIES, junk=True)
    entries, bad = av.load_entries(p)
    assert [e["_n"] for e in entries] == [1, 2, 3]
    assert bad == 1


def test_missing_file_is_empty(tmp_path):
    assert av.load_entries(tmp_path / "nope.jsonl") == ([], 0)


def test_filters(tmp_path):
    p = tmp_path / "a.jsonl"
    _write(p, ENTRIES)
    entries, _ = av.load_entries(p)
    assert [e["_n"] for e in av.filter_entries(entries, tool="nmap_scan")] == [1, 2]
    assert [e["_n"] for e in av.filter_entries(entries, blocked=True)] == [2]
    assert [e["_n"] for e in av.filter_entries(entries, since="2026-11-19")] == [2, 3]
    assert [e["_n"] for e in av.filter_entries(entries, until="2026-11-18T23:59")] == [1]
    assert [e["_n"] for e in av.filter_entries(entries, target="172.30")] == [1]
    assert [e["_n"] for e in av.filter_entries(entries, risk="read")] == [3]


def test_status():
    assert av.status(ENTRIES[0]) == "ok"
    assert av.status(ENTRIES[1]) == "BLOCKED"
    assert av.status(ENTRIES[2]) == "exit 1"


def test_markdown_escapes_pipes(tmp_path):
    p = tmp_path / "a.jsonl"
    _write(p, [dict(ENTRIES[2], args={"path": "a|b"})])
    entries, _ = av.load_entries(p)
    md = av.to_markdown(entries)
    assert "a\\|b" in md
    assert md.count("\n| 1 |") == 1


def test_cli_modes(tmp_path, capsys):
    p = tmp_path / "a.jsonl"
    _write(p, ENTRIES)
    assert av.main(["--log", str(p), "--stats"]) == 0
    out = capsys.readouterr().out
    assert "entries: 3" in out and "nmap_scan=2" in out
    assert av.main(["--log", str(p), "--json", "--blocked"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["args"]["target"] == "8.8.8.8"
    assert av.main(["--log", str(p), "--show", "1"]) == 0
    assert "80/tcp open" in capsys.readouterr().out
    assert av.main(["--log", str(p), "--show", "9"]) == 1
    assert av.main(["--log", str(p), "-n", "2"]) == 0
    assert av.main(["--log", str(p), "--tool", "nope"]) == 0
    assert "no matching entries" in capsys.readouterr().out
