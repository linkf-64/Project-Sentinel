"""Config loading. All modules get settings from here, never hard-coded."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _merge(base: dict, over: dict) -> dict:
    """Deep merge: dicts merge key by key; everything else in `over` replaces `base`."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """config.yaml, plus config.local.yaml (machine-only settings, git-ignored) merged over it if present.

    An explicit `path` is loaded as-is, with no local file."""
    p = Path(path) if path else ROOT / "config.yaml"
    with p.open() as f:
        cfg = yaml.safe_load(f)
    local = ROOT / "config.local.yaml"
    if path is None and local.exists():
        with local.open() as f:
            cfg = _merge(cfg, yaml.safe_load(f) or {})
    return cfg


def load_scope(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    with (ROOT / cfg["tools"]["scope_file"]).open() as f:
        return yaml.safe_load(f)


def resolve(path: str | Path) -> Path:
    """Resolve a config path relative to the project root."""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p
