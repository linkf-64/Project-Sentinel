"""End-to-end: real Agent + real tool layer + real scope, scripted LLM, mocked docker."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import agent.session as session_mod  # noqa: E402
import main  # noqa: E402
from core.config import load_config  # noqa: E402
from memory.history import History  # noqa: E402
from voice.turns import text_bridge  # noqa: E402


class ScriptedLLM:
    """Replays one scripted response per chat() call."""

    def __init__(self, script):
        self.script = list(script)
        self.seen: list[list[dict]] = []

    def chat(self, messages, tools, stream=True):
        self.seen.append(messages)
        yield from self.script.pop(0)


def call(name, **args):
    return {"tool_calls": [{"id": f"c-{name}", "name": name, "arguments": args}]}


@pytest.fixture
def cfg(tmp_path):
    c = load_config()
    c["agent"]["mode"] = "kali"  # these tests drive the scan tools
    c["tools"]["kali"]["backend"] = "docker"
    c["tools"]["audit_log"] = str(tmp_path / "audit.jsonl")
    c["memory"]["history_db"] = str(tmp_path / "h.sqlite3")
    c["memory"]["index_dir"] = str(tmp_path / "index")
    return c


def make_session(cfg, script, answers, monkeypatch):
    llm = ScriptedLLM(script)
    monkeypatch.setattr(session_mod, "OpenAICompatLLM", lambda cfg: llm)
    asked: list[str] = []
    conf = main.TypedConfirmer(ask=lambda p: (asked.append(p), answers.pop(0))[1])
    sess = session_mod.Session(cfg, conf, History(cfg=cfg), None)
    return sess, llm, asked


def audit_lines(cfg):
    p = Path(cfg["tools"]["audit_log"])
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_out_of_scope_scan_is_blocked_and_audited(cfg, monkeypatch):
    ran = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: ran.append(a) or pytest.fail("must not run"))
    sess, llm, asked = make_session(
        cfg,
        [
            [call("nmap_scan", target="10.10.10.10")],
            [{"content": "That target is out of scope, so I did not scan it."}],
        ],
        answers=["no"],
        monkeypatch=monkeypatch,
    )
    out = []
    sess.turn("scan 10.10.10.10", out.append)

    assert asked, "confirmer must be asked for an out-of-scope target"
    assert not ran
    tool_msg = [m for m in llm.seen[1] if m["role"] == "tool"][0]["content"]
    assert "BLOCKED" in tool_msg
    lines = audit_lines(cfg)
    assert lines and lines[-1]["tool"] == "nmap_scan"
    assert "out of scope" in "".join(out)


def test_excluded_gateway_never_reaches_confirmer(cfg, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("must not run"))
    sess, llm, asked = make_session(
        cfg, [[call("nmap_scan", target="172.30.0.1")], [{"content": "Blocked."}]],
        answers=["confirm"], monkeypatch=monkeypatch)
    sess.turn("scan the gateway", lambda c: None)
    assert not asked, "excluded targets are a hard block, never a confirmation"
    assert "BLOCKED" in [m for m in llm.seen[1] if m["role"] == "tool"][0]["content"]


def test_history_persisted_and_resumable(cfg, monkeypatch):
    sess, _, _ = make_session(cfg, [[{"content": "Hello."}]], answers=[], monkeypatch=monkeypatch)
    sess.turn("hi", lambda c: None)
    msgs = History(cfg=cfg).load(sess.sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_text_bridge_streams_in_order():
    put, close, it = text_bridge()
    for c in ["a", "b", "c"]:
        put(c)
    close()
    assert list(it) == ["a", "b", "c"]
