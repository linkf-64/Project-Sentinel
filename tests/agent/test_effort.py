from agent.effort import FIXED, LEVELS, apply_effort, classify, default_effort, turn_profile
from agent.prompts import skill_file
from core.config import load_config


def test_levels_from_real_config():
    c = load_config()
    c["llm"]["model"] = "qwen3.5:9b"
    low, med, high = (apply_effort(c, lv) for lv in FIXED)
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
    assert repr(c) == before and out["agent"]["effort_level"] == default_effort(c) == c["agent"]["effort"]["default"]


def test_no_effort_section_is_harmless():
    c = {"llm": {"model": "m", "extra_body": {"x": 1}}, "agent": {}}
    out = apply_effort(c, "high")
    assert out["llm"]["extra_body"] == {"x": 1} and out["agent"]["effort_level"] == "high"


# ---------------------------------------------------------------- auto
def test_auto_keeps_medium_prompt_and_tools():
    from agent.prompts import select_tools
    c = load_config()
    c["llm"]["model"] = "sentinel-ft"
    auto, med = apply_effort(c, "auto"), apply_effort(c, "medium")
    assert auto["agent"]["effort_level"] == "auto" and skill_file(auto) == skill_file(med)
    assert auto["llm"] == med["llm"] and auto["agent"]["quick"] == med["agent"]["quick"]
    assert LEVELS[0] == "auto"


def test_classify_examples():
    for q in ["hi", "thanks!", "what port does smb use", "ok"]:
        assert classify(q) == "low", q
    for q in ["what is a reverse shell", "whats my ip on this laptop", "scan dvwa for open ports"]:
        assert classify(q) == "medium", q
    for q in ["A box has 3 red and 5 blue balls. What is the probability both are red?",
              "write a python script to parse nmap xml", "how do I do privesc on linux",
              "explain why tcp is reliable", "what is 17*23", "compare lora and qlora", "a? b?"]:
        assert classify(q) == "high", q


def test_turn_profile_uses_level_settings():
    c = load_config()
    hi, lo, med = turn_profile(c, "high"), turn_profile(c, "low"), turn_profile(c, "medium")
    assert hi["think"] is True and hi["max_tokens"] > med.get("max_tokens", 0) and "step by step" in hi["note"]
    assert lo["think"] is False and lo["tool_rounds"] == 1 and "one short sentence" in lo["note"]
    assert med == {"level": "medium"}
    assert "skill_file" not in hi and "tools" not in lo      # never changes the cached prompt
