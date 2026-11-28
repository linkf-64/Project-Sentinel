from agent.effort import LEVELS, apply_effort, default_effort
from agent.prompts import skill_file
from core.config import load_config


def test_levels_from_real_config():
    c = load_config()
    c["llm"]["model"] = "qwen3.5:9b"
    low, med, high = (apply_effort(c, lv) for lv in LEVELS)
    assert skill_file(low) == "agent/skills/effort_low.txt"
    assert skill_file(med) == skill_file(c)                      # medium = normal settings
    assert skill_file(high) == "agent/skills/effort_high.txt"
    assert low["llm"]["extra_body"]["think"] is False and high["llm"]["extra_body"]["think"] is True
    assert high["llm"]["extra_body"]["reasoning_effort"] == "high"
    assert med["llm"]["extra_body"] == c["llm"]["extra_body"]
    assert low["llm"]["max_tokens"] < med["llm"]["max_tokens"] < high["llm"]["max_tokens"]
    assert low["agent"]["quick"]["tool_rounds"] < med["agent"]["quick"]["tool_rounds"] < high["agent"]["quick"]["tool_rounds"]
    assert high["agent"]["quick"]["max_think_chars"] == 0         # no thinking guard on high
    assert all(apply_effort(c, lv)["agent"]["effort_level"] == lv for lv in LEVELS)


def test_apply_effort_does_not_change_input_and_unknown_is_default():
    c = load_config()
    before = repr(c)
    out = apply_effort(c, "nonsense")
    assert repr(c) == before and out["agent"]["effort_level"] == default_effort(c) == "medium"


def test_no_effort_section_is_harmless():
    c = {"llm": {"model": "m", "extra_body": {"x": 1}}, "agent": {}}
    out = apply_effort(c, "high")
    assert out["llm"]["extra_body"] == {"x": 1} and out["agent"]["effort_level"] == "high"
