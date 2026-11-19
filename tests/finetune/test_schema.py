import copy
import json

from finetune.schema import sentinel_tools, validate_example, validate_file


def errs(ex):
    return validate_example(ex).errors


def test_good_example_is_valid(good_example):
    assert errs(good_example) == []


def test_registry_has_real_tools():
    names = set(sentinel_tools())
    assert {"nmap_scan", "whatweb", "ffuf", "nikto", "searchsploit", "kali_shell", "read_file", "search_notes"} <= names


def test_unknown_top_level_key(good_example):
    good_example["foo"] = 1
    assert any("unknown top-level key" in e for e in errs(good_example))


def test_underscore_keys_allowed_and_placeholder_warns(good_example):
    good_example["_placeholder"] = True
    rep = validate_example(good_example)
    assert rep.ok and any("placeholder" in w for w in rep.warnings)


def test_bad_role_and_empty_messages():
    assert errs({"messages": []})
    assert errs({"messages": [{"role": "robot", "content": "x"}]})


def test_must_end_with_assistant(good_example):
    good_example["messages"].append({"role": "user", "content": "thanks"})
    assert any("last message" in e for e in errs(good_example))


def test_tool_call_only_example_may_end_with_call(good_example):
    good_example["messages"] = good_example["messages"][:3]
    assert errs(good_example) == []


def test_arguments_must_be_json_string(good_example):
    good_example["messages"][2]["tool_calls"][0]["function"]["arguments"] = {"target": "x"}
    assert any("JSON string" in e for e in errs(good_example))


def test_arguments_invalid_json(good_example):
    good_example["messages"][2]["tool_calls"][0]["function"]["arguments"] = "{target:"
    assert any("not valid JSON" in e for e in errs(good_example))


def test_unknown_tool(good_example):
    good_example["messages"][2]["tool_calls"][0]["function"]["name"] = "rm_rf"
    assert any("unknown tool" in e for e in errs(good_example))


def test_missing_required_and_extra_args(good_example):
    fn = good_example["messages"][2]["tool_calls"][0]["function"]
    fn["arguments"] = "{}"
    assert any("missing required" in e for e in errs(good_example))
    fn["arguments"] = json.dumps({"target": "a", "bogus": 1})
    assert any("no argument 'bogus'" in e for e in errs(good_example))


def test_enum_and_type_checks(good_example):
    fn = good_example["messages"][2]["tool_calls"][0]["function"]
    fn["arguments"] = json.dumps({"target": "a", "profile": "nuclear"})
    assert any("one of" in e for e in errs(good_example))
    fn["arguments"] = json.dumps({"target": 5})
    assert any("must be string" in e for e in errs(good_example))


def test_tool_reply_must_match_call(good_example):
    good_example["messages"][3]["tool_call_id"] = "call_9"
    assert any("does not match" in e for e in errs(good_example))


def test_unanswered_call_before_next_message(good_example):
    del good_example["messages"][3]
    assert any("no 'tool' reply" in e for e in errs(good_example))


def test_duplicate_call_ids():
    ex = {"messages": [
        {"role": "user", "content": "x"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "searchsploit", "arguments": '{"query": "x"}'}},
            {"id": "a", "type": "function", "function": {"name": "searchsploit", "arguments": '{"query": "y"}'}}]}]}
    assert any("used twice" in e for e in errs(ex))


def test_system_only_first_and_assistant_needs_content():
    assert any("only allowed first" in e for e in errs({"messages": [
        {"role": "user", "content": "a"}, {"role": "system", "content": "s"}, {"role": "assistant", "content": "b"}]}))
    assert any("non-empty content" in e for e in errs({"messages": [
        {"role": "user", "content": "a"}, {"role": "assistant", "content": ""}]}))


def test_example_tools_override_registry(good_example):
    custom = {"type": "function", "function": {"name": "mytool", "parameters": {
        "type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}}}
    ex = copy.deepcopy(good_example)
    ex["tools"] = [custom]
    assert any("not listed" in e for e in errs(ex))
    ex["messages"][2]["tool_calls"][0]["function"] = {"name": "mytool", "arguments": '{"x": "1"}'}
    assert errs(ex) == []


def test_secret_in_content_is_an_error(good_example):
    good_example["messages"][1]["content"] = "use key AKIAIOSFODNN7EXAMPLE"
    assert any("aws-access-key" in e for e in errs(good_example))


def test_validate_file(tmp_path, good_example):
    p = tmp_path / "d.jsonl"
    p.write_text(json.dumps(good_example) + "\n\nnot json\n")
    rep, n = validate_file(p)
    assert n == 2 and any("line 3" in e and "invalid JSON" in e for e in rep.errors)
    p.write_text("")
    assert not validate_file(p)[0].ok


def test_shipped_placeholders_are_valid():
    from finetune.cfg import ROOT
    for name, min_calls in (("placeholder.jsonl", 2), ("eval_placeholder.jsonl", 0)):
        f = ROOT / "finetune" / "data" / name
        rep, n = validate_file(f)
        assert rep.ok, rep.errors
        rows = [json.loads(line) for line in f.read_text().splitlines()]
        assert all(r["_placeholder"] is True for r in rows)
        assert sum(any(m.get("tool_calls") for m in r["messages"]) for r in rows) >= min_calls
        if name == "placeholder.jsonl":
            assert n == 5
