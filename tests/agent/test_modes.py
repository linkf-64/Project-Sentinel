"""Agent modes: regular (no Kali, no network tools) and kali (all tools, pentest prompt)."""
import copy
from types import SimpleNamespace

import pytest

import agent.session as session_mod
from agent.prompts import MODES, load_system_prompt, select_tools
from core.config import load_config
from memory.history import History

NETWORK_TOOLS = {"kali_shell", "nmap_scan", "whatweb", "ffuf", "nikto", "searchsploit"}


@pytest.fixture
def cfg(tmp_path):
    c = load_config()
    c["tools"]["audit_log"] = str(tmp_path / "audit.jsonl")
    c["memory"]["history_db"] = str(tmp_path / "h.sqlite3")
    c["memory"]["index_dir"] = str(tmp_path / "index")
    return c


def with_mode(cfg, m):
    c = copy.deepcopy(cfg)
    c["agent"]["mode"] = m
    return c


def test_config_defines_both_modes(cfg):
    assert set(cfg["agent"]["modes"]) == set(MODES)
    assert cfg["agent"]["mode"] in MODES


def test_regular_prompt_has_no_lab_and_kali_prompt_has_lab(cfg):
    reg = load_system_prompt(with_mode(cfg, "regular"))
    kali = load_system_prompt(with_mode(cfg, "kali"))
    assert "172.30.0" not in reg and "regular mode" in reg
    assert "sentinel-kali" in kali and "172.30.0.10" in kali


def test_unknown_mode_falls_back_to_default_prompt(cfg):
    c = with_mode(cfg, "other")
    assert load_system_prompt(c) == load_system_prompt(with_mode(cfg, "kali"))
    tools = [SimpleNamespace(name=n) for n in ("a", "b")]
    assert select_tools(c, tools) == tools


def test_session_tool_sets_per_mode(cfg, monkeypatch):
    monkeypatch.setattr(session_mod, "OpenAICompatLLM", lambda cfg: None)
    names = {}
    for m in MODES:
        s = session_mod.Session(with_mode(cfg, m), SimpleNamespace(confirm=lambda p: False), History(cfg=cfg), None)
        tools = s.agent.tools.values() if isinstance(s.agent.tools, dict) else s.agent.tools
        names[m] = {t.name for t in tools if not getattr(t, "plugin", False)}  # built-in tools only
    assert not (names["regular"] & NETWORK_TOOLS)
    assert names["regular"] == {
        "host_shell",
        "read_file",
        "write_file",
        "edit_file",
        "list_dir",
        "search_notes",
        "reload_tools",
        "web_search",
        "fetch_page",
    }
    assert {"web_search", "fetch_page"} <= names["kali"]
    assert NETWORK_TOOLS <= names["kali"]
