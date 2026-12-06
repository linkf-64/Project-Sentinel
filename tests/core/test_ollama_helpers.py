"""llm.ollama: model-name rules and the warm-up requests."""
from llm import ollama


def cfg(**llm):
    return {"llm": {"base_url": "http://localhost:11434/v1/", "model": "m1", **llm}}


def test_norm_and_root():
    assert ollama.norm_model("sentinel-ft:latest") == "sentinel-ft" and ollama.norm_model("a:7b") == "a:7b"
    assert ollama.ollama_root(cfg()) == "http://localhost:11434"


def test_choices_rules():
    c = cfg(choices=[{"name": "m1", "label": "One", "modes": ["kali"]}, {"name": "m2"}], prefill_filler_words=5)
    assert ollama.allowed_models(c, "regular") == ["m2"] and ollama.allowed_models(cfg(), "kali") is None
    rows = ollama.model_choices(c, "regular", installed=["m2:latest"])
    assert [(r["label"], r["allowed"], r["installed"]) for r in rows] == [("One", False, False), ("m2", True, True)]
    assert ollama.model_label(c, "m1") == "One" and ollama.model_label(c, "zz") == "zz"
    assert ollama.prefill_filler_words(c) == 5
    c["llm"]["choices"][0]["prefill_filler_words"] = 0
    assert ollama.prefill_filler_words(c) == 0


def test_warm_order_and_list_models():
    calls = []
    ollama.warm(lambda url, json, timeout: calls.append((url, json)), cfg(keep_alive="5m"), unload="old",
                prefill={"p": 1})
    assert calls == [("http://localhost:11434/api/generate", {"model": "old", "keep_alive": 0}),
                     ("http://localhost:11434/api/generate", {"model": "m1", "keep_alive": "5m"}),
                     ("http://localhost:11434/v1/chat/completions", {"p": 1})]

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": "b"}, {"name": "a"}]}

    assert ollama.list_models(lambda url, timeout: R(), cfg()) == (["m1", "a", "b"], True)
    assert ollama.list_models(lambda url, timeout: (_ for _ in ()).throw(OSError()), cfg()) == (["m1"], False)
