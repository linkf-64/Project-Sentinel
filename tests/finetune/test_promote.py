"""Tests for finetune.promote: the 'worse' rule and the config.yaml edit. No network."""
from finetune import cfg as ftcfg
from finetune.promote import get_llm_model, is_worse, set_llm_model

BASE = {"n": 10, "errors": 0, "f1": 0.40, "rouge_l": 0.35, "tool_name_acc": 0.80, "tool_args_exact": 0.50,
        "refusal_rate": 0.0}


def tuned(**kw):
    return {**BASE, **kw}


def test_equal_is_not_worse():
    assert is_worse(BASE, tuned()) == []


def test_better_is_not_worse():
    assert is_worse(BASE, tuned(f1=0.5, tool_name_acc=0.9, tool_args_exact=0.7)) == []


def test_each_rule_trips():
    assert is_worse(BASE, tuned(tool_name_acc=0.7))
    assert is_worse(BASE, tuned(tool_args_exact=0.4))
    assert is_worse(BASE, tuned(refusal_rate=0.1))
    assert is_worse(BASE, tuned(errors=1))
    assert is_worse(BASE, tuned(f1=0.37))


def test_small_f1_drop_is_tolerated():
    assert is_worse(BASE, tuned(f1=0.385)) == []


def test_missing_metrics_are_skipped():
    assert is_worse({**BASE, "tool_name_acc": None}, tuned(tool_name_acc=None)) == []


def test_edit_real_config_keeps_everything_else():
    text = (ftcfg.ROOT / "config.yaml").read_text(encoding="utf-8")
    old = get_llm_model(text)
    new = set_llm_model(text, "roundtrip-test-model")
    assert get_llm_model(new) == "roundtrip-test-model"
    assert set_llm_model(new, old) == text  # round trip is byte-identical
    # nothing outside the llm.model line changed
    diff = [(a, b) for a, b in zip(text.splitlines(), new.splitlines()) if a != b]
    assert len(diff) == 1 and diff[0][0].lstrip().startswith("model:")


def test_only_llm_section_is_touched():
    text = 'llm:\n  model: "a"  # note\n  temperature: 0.4\nother:\n  model: "b"\n'
    out = set_llm_model(text, "c")
    assert out == 'llm:\n  model: "c"  # note\n  temperature: 0.4\nother:\n  model: "b"\n'
