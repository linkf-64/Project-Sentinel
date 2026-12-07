"""Ollama helpers and the llm.choices rules. Plain functions: no UI and no session state.

The chat itself goes through the OpenAI-compatible client (llm/client.py). These helpers use Ollama's own
API to list, load and unload models. HTTP calls take `get` / `post` (httpx-like) so tests can fake them.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.config import MODES


def norm_model(name: str) -> str:
    """Ollama lists "sentinel-ft:latest"; config and users write "sentinel-ft". Same model."""
    return name.removesuffix(":latest")


def ollama_root(cfg: dict) -> str:
    """Ollama's base URL (llm.base_url without the OpenAI "/v1" suffix)."""
    return str(cfg["llm"]["base_url"]).rstrip("/").removesuffix("/v1")


# ------------------------------------------------------------------ llm.choices
def _works_in(choice: dict, mode: str) -> bool:
    """A model choice without "modes" works in every mode."""
    return mode in (choice.get("modes") or MODES)


def allowed_models(cfg: dict, mode: str) -> list[str] | None:
    """Model names from llm.choices that work in `mode`, or None when the config has no choices (all allowed)."""
    choices = cfg["llm"].get("choices") or []
    if not choices:
        return None
    return [c["name"] for c in choices if _works_in(c, mode)]


def model_choices(cfg: dict, mode: str, installed: list[str] | None = None) -> list[dict]:
    """The app's model list: [{label, name, allowed (in `mode`), installed}].

    Without llm.choices in the config, every installed Ollama model is a choice."""
    ch = cfg["llm"].get("choices") or []
    if not ch:
        names = installed if installed is not None else [cfg["llm"]["model"]]
        return [{"label": n, "name": n, "allowed": True, "installed": True} for n in names]
    have = None if installed is None else {norm_model(n) for n in installed}
    return [{"label": c.get("label") or c["name"], "name": c["name"],
             "allowed": _works_in(c, mode),
             "installed": have is None or norm_model(c["name"]) in have} for c in ch]


def model_label(cfg: dict, name: str) -> str:
    for c in cfg["llm"].get("choices") or []:
        if c["name"] == name:
            return c.get("label") or name
    return name


def prefill_filler_words(cfg: dict) -> int:
    """Words in the warm-up placeholder message. llm.choices[].prefill_filler_words wins over the llm value."""
    n = cfg["llm"].get("prefill_filler_words", 1000)
    for ch in cfg["llm"].get("choices") or []:
        if norm_model(ch.get("name", "")) == norm_model(cfg["llm"]["model"]) and "prefill_filler_words" in ch:
            n = ch["prefill_filler_words"]
    return int(n or 0)


# ------------------------------------------------------------------ HTTP
def list_models(get: Callable[..., Any], cfg: dict) -> tuple[list[str], bool]:
    """(model names, Ollama reachable). Falls back to [current model] when Ollama is down.
    The current model is always in the list."""
    current = cfg["llm"]["model"]
    try:
        r = get(ollama_root(cfg) + "/api/tags", timeout=3.0)
        r.raise_for_status()
        names = sorted({m["name"] for m in r.json().get("models", []) if m.get("name")})
    except Exception:  # noqa: BLE001
        return [current], False
    if norm_model(current) not in {norm_model(n) for n in names}:
        names.insert(0, current)
    return names, True


def warm(post: Callable[..., Any], cfg: dict, unload: str | None = None, prefill: dict | None = None) -> None:
    """Load cfg's model and keep it for llm.keep_alive. `unload`: a model to drop from memory first.
    `prefill`: a chat request to send after the load, so Ollama caches that prompt. Raises on HTTP errors."""
    root = ollama_root(cfg)
    keep = str(cfg["llm"].get("keep_alive") or "60m")
    if unload:
        post(root + "/api/generate", json={"model": unload, "keep_alive": 0}, timeout=30.0)
    post(root + "/api/generate", json={"model": cfg["llm"]["model"], "keep_alive": keep}, timeout=300.0)
    if prefill:
        post(str(cfg["llm"]["base_url"]).rstrip("/") + "/chat/completions", json=prefill, timeout=300.0)
