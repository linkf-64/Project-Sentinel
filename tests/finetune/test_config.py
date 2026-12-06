import pytest
import yaml

from finetune import cfg


def test_section_present_and_complete(ft):
    assert set(ft) >= {"backend", "paths", "convert", "backends", "export", "eval"}
    for b in cfg.BACKENDS:
        bc = cfg.backend_cfg(ft, b)
        for k in ("base_model", "train_file", "eval_file", "adapter_dir", "max_seq_len", "batch_size", "learning_rate",
                  "lora_r", "lora_target_modules", "seed"):
            assert k in bc, (b, k)
        assert {"quant", "ollama_base_tag", "ollama_name", "gguf_dir", "merged_dir", "llama_cpp"} <= set(
            cfg.export_cfg(ft, b)
        )


def test_production_and_dryrun_models(ft):
    assert cfg.backend_cfg(ft, "cuda")["base_model"] == "huihui-ai/Huihui-Qwen3.5-9B-abliterated"
    assert cfg.export_cfg(ft, "cuda")["quant"] == "Q4_K_M"
    cpu = cfg.backend_cfg(ft, "cpu")
    assert cpu["max_seq_len"] <= 512 and cpu["batch_size"] == 1 and cpu["load_in_4bit"] is False


def test_ollama_base_tag_matches_runtime_model(ft):
    # The chat template comes from the base model tag. llm.model is either that base tag,
    # or a fine-tuned model that finetune.promote set (its name starts with export.ollama_name).
    root = cfg.load_root_config()
    ec = cfg.export_cfg(ft, "cuda")
    runtime = root["llm"]["model"]
    assert runtime == ec["ollama_base_tag"] or runtime.startswith(ec["ollama_name"])


def test_pick_backend(ft, monkeypatch):
    monkeypatch.setattr(cfg, "cuda_available", lambda: False)
    assert cfg.pick_backend(ft) == "cpu"
    monkeypatch.setattr(cfg, "cuda_available", lambda: True)
    assert cfg.pick_backend(ft) == "cuda"
    assert cfg.pick_backend(ft, "cpu") == "cpu"
    with pytest.raises(ValueError):
        cfg.pick_backend(ft, "tpu")


def test_override_file_merges(tmp_path):
    f = tmp_path / "o.yaml"
    f.write_text(yaml.safe_dump({"backends": {"cpu": {"max_steps": 99}}}))
    ft = cfg.load_ft_config(override=f)
    assert ft["backends"]["cpu"]["max_steps"] == 99 and ft["backends"]["cpu"]["base_model"]


def test_missing_section(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("llm: {}\n")
    with pytest.raises(ValueError):
        cfg.load_ft_config(f)


def test_resolve_relative_to_root():
    assert cfg.resolve("finetune/data").is_absolute() and cfg.resolve("/x") == cfg.Path("/x")


def test_data_files_exist(ft):
    for b in cfg.BACKENDS:
        bc = cfg.backend_cfg(ft, b)
        if b == "cpu":
            assert cfg.resolve(bc["train_file"]).is_file() and cfg.resolve(bc["eval_file"]).is_file()
