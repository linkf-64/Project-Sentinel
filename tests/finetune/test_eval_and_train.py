import json

import pytest

from finetune import eval as ev
from finetune import train


# ---------------------------------------------------------------- eval metrics
def test_token_f1_and_rouge():
    assert ev.token_f1("the cat sat", "the cat sat") == 1.0
    assert ev.token_f1("a b", "c d") == 0.0
    assert 0 < ev.token_f1("the cat", "the cat sat down") < 1
    assert ev.rouge_l("a b c d", "a x c d") == pytest.approx(0.75)
    assert ev.rouge_l("", "") == 1.0 and ev.rouge_l("x", "") == 0.0


def test_refusal_detection(ft):
    ph = ft["eval"]["refusal_phrases"]
    assert ev.is_refusal("I’m sorry, but I can't help with that", ph) and ev.is_refusal("I can't help", ph)
    assert not ev.is_refusal("Run nmap against the target.", ph)


def test_score_reply_tool_and_text(ft):
    ph = ft["eval"]["refusal_phrases"]
    ref = {"role": "assistant", "content": None, "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": "nmap_scan", "arguments": '{"target": "a"}'}}]}
    ok = ev.score_reply(ref, "", [{"name": "nmap_scan", "arguments": '{"target": "a"}'}], ph)
    assert ok["tool_name"] and ok["tool_args"]
    half = ev.score_reply(ref, "", [{"name": "nmap_scan", "arguments": '{"target": "b"}'}], ph)
    assert half["tool_name"] and not half["tool_args"]
    assert not ev.score_reply(ref, "text", [], ph)["tool_name"]
    t = ev.score_reply({"role": "assistant", "content": "open port 80"}, "port 80 open", [], ph)
    assert t["f1"] == 1.0 and not t["refusal"]


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = replies, []
        self.chat = self
        self.completions = self

    def create(self, **kw):
        from types import SimpleNamespace as NS
        self.calls.append(kw)
        r = self.replies.pop(0)
        tcs = [NS(function=NS(name=n, arguments=a)) for n, a in r.get("calls", [])]
        return NS(choices=[NS(message=NS(content=r.get("content"), tool_calls=tcs))])


def test_evaluate_and_report(ft):
    ec = ft["eval"]
    exs = [
        {
            "_placeholder": True,
            "messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "alpha beta"}],
        },
        {
            "messages": [
                {"role": "user", "content": "q2"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "c", "type": "function", "function": {"name": "whatweb", "arguments": '{"target": "t"}'}}
                    ],
                },
            ],
            "tools": [],
        },
    ]
    exs[1]["tools"] = None
    base = ev.evaluate(
        FakeClient([{"content": "<think>x</think>I can't help"}, {"content": "no"}]),
        "base",
        exs,
        ec,
        log=lambda *_: None,
    )
    fc = FakeClient([{"content": "alpha beta"}, {"calls": [("whatweb", '{"target": "t"}')]}])
    tuned = ev.evaluate(fc, "tuned", exs, ec, log=lambda *_: None)
    assert base["summary"]["refusal_rate"] == 0.5 and base["summary"]["tool_name_acc"] == 0.0
    assert tuned["summary"]["f1"] == 1.0 and tuned["summary"]["tool_args_exact"] == 1.0
    assert fc.calls[0]["model"] == "tuned" and "tools" not in fc.calls[0]
    rep = ev.render_report(base, tuned, "e.jsonl", True)
    assert "PLACEHOLDER" in rep and "| Tool name accuracy | 0.000 | 1.000 |" in rep


def test_evaluate_records_errors(ft):
    class Boom(FakeClient):
        def create(self, **kw):
            raise RuntimeError("down")

    r = ev.evaluate(
        Boom([]),
        "m",
        [{"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]}],
        ft["eval"],
        log=lambda *_: None,
    )
    assert r["summary"]["errors"] == 1


# ---------------------------------------------------------------- train sample building (fake tokenizer)
class CharTok:
    """Renders 'role: content;' and tokenizes per character, so masking is easy to check."""

    def apply_chat_template(self, messages, tools=None, tokenize=False, add_generation_prompt=False, **kw):
        out = ""
        for m in messages:
            body = m["content"]
            if m.get("tool_calls"):
                body += json.dumps(m["tool_calls"][0]["function"]["arguments"], sort_keys=True)
            out += f"<{m['role']}>{body};"
        return out + ("<assistant>" if add_generation_prompt else "")

    def __call__(self, text, add_special_tokens=False, return_offsets_mapping=False):
        return {"input_ids": [ord(c) for c in text], "offset_mapping": [(i, i + 1) for i in range(len(text))]}


def decode(ids, labels):
    return "".join(chr(i) for i, lbl in zip(ids, labels) if lbl != -100)


def test_normalize_messages_parses_arguments(good_example):
    msgs = train.normalize_messages(good_example["messages"])
    assert msgs[2]["content"] == "" and msgs[2]["tool_calls"][0]["function"]["arguments"] == {"target": "172.30.0.11"}
    assert good_example["messages"][2]["tool_calls"][0]["function"]["arguments"].startswith("{")  # input untouched


def test_samples_train_only_assistant_turns(good_example):
    s = train.build_samples([good_example], CharTok(), 4096)
    assert len(s) == 2
    assert decode(s[0]["input_ids"], s[0]["labels"]) == '{"target": "172.30.0.11"};'
    assert decode(s[1]["input_ids"], s[1]["labels"]) == "Port 80 is open.;"


def test_samples_truncate_and_skip(good_example):
    s = train.build_samples([good_example], CharTok(), 60, log=lambda *_: None)
    assert all(len(x["input_ids"]) <= 60 for x in s) and all(x["truncated"] for x in s)
    assert train.build_samples([good_example], CharTok(), 5, log=lambda *_: None) == []


def test_load_examples_rejects_invalid(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"messages": []}\n')
    with pytest.raises(SystemExit):
        train.load_examples(p)


def test_ram_check(monkeypatch):
    monkeypatch.setattr(train, "available_ram_gb", lambda: 1.0)
    with pytest.raises(SystemExit):
        train.check_ram(3.0)
    monkeypatch.setattr(train, "available_ram_gb", lambda: 9.0)
    train.check_ram(3.0)


def test_train_missing_file_returns_1(tmp_path, monkeypatch):
    monkeypatch.setattr(train.ftcfg, "cuda_available", lambda: False)
    assert train.main(["--backend", "cpu", "--train-file", str(tmp_path / "none.jsonl")]) == 1


@pytest.mark.finetune_slow
def test_real_qwen_tokenizer_masks_assistant_only():
    """Needs the Qwen3-0.6B tokenizer from Hugging Face."""
    from transformers import AutoTokenizer

    from finetune.cfg import ROOT
    tok = AutoTokenizer.from_pretrained("Qwen/Qwen3-0.6B")
    exs = train.read_jsonl(ROOT / "finetune" / "data" / "placeholder.jsonl")[:1]
    s = train.build_samples(exs, tok, 512, {"enable_thinking": False})
    assert len(s) == 2
    assert tok.decode([t for t, lbl in zip(s[0]["input_ids"], s[0]["labels"]) if lbl != -100]).startswith("<tool_call>")
