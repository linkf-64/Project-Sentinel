import core.config as cc


def test_local_file_merges_over_config(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("llm:\n  model: a\n  base_url: x\ntools:\n  kali:\n    backend: vm\n")
    (tmp_path / "config.local.yaml").write_text("tools:\n  kali:\n    backend: local\n")
    monkeypatch.setattr(cc, "ROOT", tmp_path)
    cfg = cc.load_config()
    assert cfg["tools"]["kali"]["backend"] == "local" and cfg["llm"] == {"model": "a", "base_url": "x"}
    assert cc.load_config(tmp_path / "config.yaml")["tools"]["kali"]["backend"] == "vm"  # explicit path: no merge


def test_no_local_file(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("a: 1\n")
    monkeypatch.setattr(cc, "ROOT", tmp_path)
    assert cc.load_config() == {"a": 1}
