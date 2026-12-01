"""reload_tools: a plugin written during a chat becomes a tool at once. Plugin files need confirm."""
from types import SimpleNamespace

import pytest

import main
from core.config import load_config
from memory.history import History
from tools.files import WriteFile
from tools.reload import ReloadTools

GOOD = """name: say_hello
description: Print a greeting.
run_on: host
risk: read
command: ["echo", "hello", "{who}"]
params:
  who: {description: "Name.", pattern: "[A-Za-z]+"}
"""


@pytest.fixture
def cfg(tmp_path):
    c = load_config()
    c["tools"]["kali"]["backend"] = "docker"
    c["tools"]["audit_log"] = str(tmp_path / "audit.jsonl")
    c["memory"]["history_db"] = str(tmp_path / "h.sqlite3")
    c["memory"]["index_dir"] = str(tmp_path / "index")
    c["tools"]["plugins"] = {"enabled": True, "dir": str(tmp_path / "plugins"), "allow_python": True}
    (tmp_path / "plugins").mkdir()
    c["agent"]["mode"] = "regular"
    return c


def session(cfg, monkeypatch, answer=False):
    monkeypatch.setattr(main, "OpenAICompatLLM", lambda cfg: None)
    asked = []
    conf = SimpleNamespace(confirm=lambda p: asked.append(p) or answer)
    return main.Session(cfg, conf, History(cfg=cfg), None), asked


def test_reload_adds_new_plugin_and_keeps_history(cfg, tmp_path, monkeypatch):
    s, _ = session(cfg, monkeypatch)
    s.agent.messages.append({"role": "user", "content": "keep me"})
    assert "say_hello" not in s.agent.tools and "reload_tools" in s.agent.tools
    (tmp_path / "plugins" / "hello.yaml").write_text(GOOD)
    res = s.agent.tools["reload_tools"].run()
    assert res.ok and "say_hello" in res.output
    assert "say_hello" in s.agent.tools and any(sc["function"]["name"] == "say_hello" for sc in s.agent.schemas)
    assert s.agent.messages[-1]["content"] == "keep me"


def test_reload_reports_plugin_errors(cfg, tmp_path, monkeypatch):
    s, _ = session(cfg, monkeypatch)
    (tmp_path / "plugins" / "bad.yaml").write_text("name: Bad Name\ncommand: []\n")
    res = s.agent.tools["reload_tools"].run()
    assert not res.ok and "bad.yaml" in res.output and "fix them" in res.output


def test_reload_keeps_switched_off_tools_off(cfg, tmp_path, monkeypatch):
    s, _ = session(cfg, monkeypatch)
    a = s.agent
    a._gui_all_tools = (dict(a.tools), list(a.schemas))
    a.tools.pop("web_search")  # the app switched web_search off
    (tmp_path / "plugins" / "hello.yaml").write_text(GOOD)
    a.tools["reload_tools"].run()
    assert "say_hello" in a.tools and "web_search" not in a.tools and "web_search" in a._gui_all_tools[0]


def test_plugin_write_shows_full_file_and_warning(cfg, tmp_path, monkeypatch):
    from tools.audit import AuditLog
    from tools.scope import load_scope
    cfg["tools"]["files"] = {"read_dirs": [str(tmp_path)], "write_dirs": [str(tmp_path / "notes")],
                             "confirm_write_dirs": [str(tmp_path)], "deny": []}
    asked = []
    conf = SimpleNamespace(confirm=lambda p: asked.append(p) or False)
    w = WriteFile(cfg, conf, load_scope(cfg), AuditLog(cfg["tools"]["audit_log"]))
    code = "\n".join(f"line_{i} = {i}" for i in range(40))
    r = w.run(path=str(tmp_path / "plugins" / "x.py"), content=code)
    assert r.blocked and not (tmp_path / "plugins" / "x.py").exists()
    assert "Python plugin" in asked[-1] and "full user rights" in asked[-1] and "line_39 = 39" in asked[-1]
    w.run(path=str(tmp_path / "plugins" / "y.yaml"), content=GOOD)
    assert "YAML plugin" in asked[-1]


def test_reload_tools_without_session():
    assert not ReloadTools().run().ok
