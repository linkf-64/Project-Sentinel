"""Config loading for the fine-tuning pipeline. All settings come from the `finetune:` section of config.yaml."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
BACKENDS = ("cuda", "cpu")


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_root_config(path: str | Path | None = None) -> dict[str, Any]:
    """Whole config.yaml (project root by default)."""
    p = Path(path) if path else ROOT / "config.yaml"
    with p.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_ft_config(path: str | Path | None = None, override: str | Path | None = None) -> dict[str, Any]:
    """The `finetune:` section. `override` is an optional YAML file (same shape) merged on top."""
    cfg = load_root_config(path).get("finetune")
    if not isinstance(cfg, dict):
        raise ValueError("config.yaml has no `finetune:` section")
    if override:
        with Path(override).open(encoding="utf-8") as f:
            cfg = deep_merge(cfg, yaml.safe_load(f) or {})
    return cfg


def resolve(path: str | Path | None) -> Path | None:
    """Project-relative path to absolute."""
    if path is None:
        return None
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def cuda_available() -> bool:
    try:
        import torch
    except ImportError:
        return False
    return bool(torch.cuda.is_available())


def pick_backend(ft: dict[str, Any], requested: str | None = None) -> str:
    """requested (CLI) > ft['backend'] > auto-detect."""
    want = requested or ft.get("backend", "auto")
    if want == "auto":
        return "cuda" if cuda_available() else "cpu"
    if want not in BACKENDS:
        raise ValueError(f"unknown backend {want!r}; use one of {BACKENDS} or auto")
    return want


def backend_cfg(ft: dict[str, Any], backend: str) -> dict[str, Any]:
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}")
    try:
        return copy.deepcopy(ft["backends"][backend])
    except KeyError as e:
        raise ValueError(f"finetune.backends.{backend} is missing in config.yaml") from e


def export_cfg(ft: dict[str, Any], backend: str) -> dict[str, Any]:
    ex = ft["export"]
    out = copy.deepcopy(ex[backend])
    out["llama_cpp"] = copy.deepcopy(ex["llama_cpp"])
    out["parameters"] = copy.deepcopy(ex.get("parameters", {}))
    return out
