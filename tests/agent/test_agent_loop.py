import json
import threading
from types import SimpleNamespace as NS

import pytest

from agent.loop import MAX_STEPS_MSG, Agent
from core.interfaces import ToolResult
from llm.client import OpenAICompatLLM, ThinkStripper, parse_text_tool_calls


# ---------------------------------------------------------------- helpers
class FakeLLM:
    """Scripted: each script entry is a list of deltas for one chat() call."""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def chat(self, messages, tools, stream=True):
        self.calls.append((json.loads(json.dumps(messages)), tools))
        yield from self.script.pop(0)


class EchoTool:
    name = "echo"
    risk = "read"
    schema = {"type": "function", "function": {
        "name": "echo", "description": "echo", "parameters": {
            "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}

    def __init__(self, result=None):
        self.result, self.ran = result, []

    def run(self, **kw):
        self.ran.append(kw)
        return self.result or ToolResult(ok=True, output="echo:" + kw["text"], summary="echoed")


def cfg(mode="auto", max_steps=8, max_chars=6000):
    return {"llm": {"tool_calling": mode},
            "agent": {"max_steps": max_steps, "max_tool_output_chars": max_chars}}


def mk(script, tool=None, **kw):
    llm = FakeLLM(script)
    tool = tool or EchoTool()
    return Agent(llm, [tool], cfg(**kw), system_prompt="SYS"), llm, tool


def call(text="hi", name="echo", args=None, id="c1"):
    return {"tool_calls": [{"id": id, "name": name, "arguments": {"text": text} if args is None else args}]}


# ---------------------------------------------------------------- agent loop
def test_plain_answer_streams():
    a, _, _ = mk([[{"content": "Hello "}, {"content": "there."}]])
    got = []
    assert a.run("hi", got.append) == "Hello there."
    assert got == ["Hello ", "there."]
    assert a.messages[-1] == {"role": "assistant", "content": "Hello there."}


def test_single_tool_call():
    a, llm, tool = mk([[call("x")], [{"content": "Done."}]])
    assert a.run("go", lambda s: None) == "Done."
    assert tool.ran == [{"text": "x"}]
    tool_msg = [m for m in a.messages if m["role"] == "tool"][0]
    assert "echo:x" in tool_msg["content"] and "summary: echoed" in tool_msg["content"]
    assert tool_msg["tool_call_id"] == "c1"
    assert llm.calls[0][1] is not None


def test_multi_step():
    a, llm, tool = mk([[call("1", id="a")], [call("2", id="b")], [{"content": "ok"}]])
    a.run("go", lambda s: None)
    assert [r["text"] for r in tool.ran] == ["1", "2"]
    assert len(llm.calls) == 3


def test_history_persists_across_turns():
    a, llm, _ = mk([[{"content": "one"}], [{"content": "two"}]])
    a.run("a", lambda s: None)
    a.run("b", lambda s: None)
    roles = [m["role"] for m in llm.calls[1][0]]
    assert roles == ["system", "user", "assistant", "user"]


def test_max_steps_stops():
    a, llm, tool = mk([[call(id=str(i))] for i in range(10)], max_steps=3)
    got = []
    out = a.run("go", got.append)
    assert len(tool.ran) == 3 and len(llm.calls) == 3
    assert MAX_STEPS_MSG in out and got[-1] == MAX_STEPS_MSG


def test_unknown_tool():
    a, _, tool = mk([[call(name="nope")], [{"content": "sorry"}]])
    assert a.run("go", lambda s: None) == "sorry"
    assert not tool.ran
    assert "unknown tool" in [m for m in a.messages if m["role"] == "tool"][0]["content"]


@pytest.mark.parametrize("args", [{}, {"_raw": "{bad"}, {"text": 1, "extra": 2}])
def test_bad_args(args):
    a, _, _ = mk([[call(args=args)], [{"content": "recovered"}]])
    assert a.run("go", lambda s: None) == "recovered"
    assert "ERROR" in [m for m in a.messages if m["role"] == "tool"][0]["content"]


def test_tool_exception_does_not_crash():
    class Boom(EchoTool):
        def run(self, **kw):
            raise RuntimeError("kaput")
    a, _, _ = mk([[call()], [{"content": "x"}]], tool=Boom())
    a.run("go", lambda s: None)
    assert "kaput" in [m for m in a.messages if m["role"] == "tool"][0]["content"]


def test_output_truncated():
    t = EchoTool(ToolResult(ok=True, output="A" * 500))
    a, _, _ = mk([[call()], [{"content": "x"}]], tool=t, max_chars=100)
    a.run("go", lambda s: None)
    c = [m for m in a.messages if m["role"] == "tool"][0]["content"]
    assert "A" * 100 in c and "A" * 101 not in c and "truncated" in c


def test_blocked_result_relayed():
    t = EchoTool(ToolResult(ok=False, blocked=True, summary="Target out of scope."))
    a, llm, _ = mk([[call()], [{"content": "That target is blocked."}]], tool=t)
    a.run("scan", lambda s: None)
    c = llm.calls[1][0][-1]["content"]
    assert "BLOCKED" in c and "out of scope" in c and "ok: False" in c
    t2 = EchoTool(ToolResult(ok=False, needs_confirmation=True))
    a, llm, _ = mk([[call()], [{"content": "need confirm"}]], tool=t2)
    a.run("scan", lambda s: None)
    assert "NEEDS_CONFIRMATION" in llm.calls[1][0][-1]["content"]


def test_cancel_mid_stream():
    cancel = threading.Event()
    a, _, tool = mk([[{"content": "one "}, {"content": "two "}, {"content": "three"}]])
    got = []

    def on_text(s):
        got.append(s)
        cancel.set()
    out = a.run("go", on_text, cancel)
    assert got == ["one "] and out == "one "


def test_cancel_before_tools_keeps_history_valid():
    cancel = threading.Event()
    cancel.set()
    a, _, tool = mk([[]])
    assert a.run("go", lambda s: None, cancel) == ""
    a2, _, tool2 = mk([[call("1"), call("2", id="c2")]])
    cancel2 = threading.Event()
    orig = tool2.run
    tool2.run = lambda **kw: (cancel2.set(), orig(**kw))[1]
    a2.run("go", lambda s: None, cancel2)
    assert len(tool2.ran) == 1
    tool_msgs = [m for m in a2.messages if m["role"] == "tool"]
    assert len(tool_msgs) == 2 and "cancelled" in tool_msgs[1]["content"]


def test_json_fallback_mode_prompt_and_roundtrip():
    llm = FakeLLM([[call("z")], [{"content": "fin"}]])
    a = Agent(llm, [EchoTool()], cfg("json_fallback"), system_prompt="SYS")
    a.run("go", lambda s: None)
    assert llm.calls[0][1] == [EchoTool.schema]  # for the text-call parser; the client sends none to the server
    assert "echo" in llm.calls[0][0][0]["content"] and "SYS" in llm.calls[0][0][0]["content"]
    assert llm.calls[1][0][-1]["role"] == "user"


# ---------------------------------------------------------------- parsing
def test_parse_bare_json():
    rest, calls = parse_text_tool_calls('{"tool": "nmap_scan", "arguments": {"target": "1.2.3.4"}}')
    assert rest == "" and calls[0]["name"] == "nmap_scan" and calls[0]["arguments"] == {"target": "1.2.3.4"}


def test_parse_fenced():
    rest, calls = parse_text_tool_calls('Sure.\n```json\n{"tool": "a", "arguments": {"x": 1}}\n```')
    assert rest == "Sure." and calls[0]["arguments"] == {"x": 1}


def test_parse_qwen_tool_call():
    _, calls = parse_text_tool_calls('<tool_call>\n{"name": "a", "arguments": {"x": 1}}\n</tool_call>')
    assert calls[0]["name"] == "a"


def test_parse_non_call_json_ignored():
    _, calls = parse_text_tool_calls('Example: {"foo": 1}')
    assert calls == []


# ---------------------------------------------------------------- client
def _chunk(content=None, tcs=None):
    return NS(choices=[NS(delta=NS(content=content, tool_calls=tcs))])


def _tc(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


class FakeOpenAI:
    def __init__(self, chunks):
        self.kwargs = None
        self.chat = NS(completions=NS(create=self._create))
        self._chunks = chunks

    def _create(self, **kw):
        self.kwargs = kw
        return iter(self._chunks)


def llm_with(chunks, mode="auto", **extra):
    c = {"llm": {"base_url": "x", "model": "m", "tool_calling": mode, **extra}}
    f = FakeOpenAI(chunks)
    return OpenAICompatLLM(c, client=f), f


TOOLS = [EchoTool.schema]


def collect(it):
    text, calls = "", []
    for d in it:
        text += d.get("content", "")
        calls += d.get("tool_calls", [])
    return text, calls


def test_native_tool_call_accumulation_and_extra_body():
    chunks = [_chunk("Hi"), _chunk(tcs=[_tc(0, "id1", "echo", '{"te')]),
              _chunk(tcs=[_tc(0, None, None, 'xt": "a"}')])]
    llm, f = llm_with(chunks, extra_body={"think": False})
    text, calls = collect(llm.chat([], TOOLS))
    assert text == "Hi" and calls == [{"id": "id1", "name": "echo", "arguments": {"text": "a"}}]
    assert f.kwargs["extra_body"] == {"think": False} and f.kwargs["tools"] == TOOLS


def test_think_stripping_across_chunks():
    chunks = [_chunk("<thi"), _chunk("nk>secret"), _chunk(" more</th"), _chunk("ink>\nAnswer.")]
    text, _ = collect(llm_with(chunks)[0].chat([], None))
    assert text == "Answer."
    s = ThinkStripper()
    assert s.feed("a<think>b</think>c") + s.flush() == "ac"


def test_fallback_in_stream_not_spoken():
    chunks = [_chunk("Checking. "), _chunk('{"tool": "echo", '), _chunk('"arguments": {"text": "q"}}')]
    llm, f = llm_with(chunks, "json_fallback")
    text, calls = collect(llm.chat([], TOOLS))
    assert text == "Checking. " and calls[0]["name"] == "echo" and calls[0]["arguments"] == {"text": "q"}


def test_json_fallback_mode_sends_no_tools():
    chunks = [_chunk("<tool_call>"), _chunk('{"name": "echo", "arguments": {"text": "q"}}</tool_call>')]
    llm, f = llm_with(chunks, "json_fallback")
    text, calls = collect(llm.chat([], TOOLS))
    assert "tools" not in f.kwargs and text == "" and calls[0]["name"] == "echo"


def test_held_non_call_text_is_spoken():
    chunks = [_chunk("Use {braces} like so.")]
    text, calls = collect(llm_with(chunks)[0].chat([], TOOLS))
    assert text == "Use {braces} like so." and calls == []


def test_native_mode_does_not_parse_text():
    chunks = [_chunk('{"tool": "echo", "arguments": {"text": "q"}}')]
    text, calls = collect(llm_with(chunks, "native")[0].chat([], TOOLS))
    assert calls == [] and "tool" in text


# ---------------------------------------------------------------- holdback modes
def _incremental(chunks, mode):
    """Return list of (content, chunks_consumed_so_far) to prove streaming."""
    consumed = [0]

    def gen():
        for c in chunks:
            consumed[0] += 1
            yield c

    llm, f = llm_with([], mode)
    f._chunks = gen()
    seen = []
    for d in llm.chat([], TOOLS):
        if "content" in d:
            seen.append((d["content"], consumed[0]))
    return seen


def test_auto_prose_then_fence_streams_immediately():
    chunks = [_chunk("Try this payload: "), _chunk("then run:\n"), _chunk("```bash\n"),
              _chunk("nmap -sV x\n"), _chunk("```"), _chunk(" done.")]
    seen = _incremental(chunks, "auto")
    assert "".join(c for c, _ in seen) == "Try this payload: then run:\n```bash\nnmap -sV x\n``` done."
    # the fence chunk (3rd) content was yielded before the stream ended (6 chunks)
    assert any("```" in c and n < 6 for c, n in seen)
    assert seen[0][1] == 1


def test_auto_leading_json_is_call_not_spoken():
    chunks = [_chunk('  {"tool": "echo", '), _chunk('"arguments": {"text": "q"}}')]
    text, calls = collect(llm_with(chunks, "auto")[0].chat([], TOOLS))
    assert text == "" and calls[0]["arguments"] == {"text": "q"}


def test_auto_prose_then_tool_call_tag():
    chunks = [_chunk("Checking now. <tool"), _chunk('_call>{"name": "echo", "arguments": {"text": "q"}}</tool_call>')]
    text, calls = collect(llm_with(chunks, "auto")[0].chat([], TOOLS))
    assert text == "Checking now. " and calls[0]["name"] == "echo"


def test_json_fallback_still_holds_mid_text_fence():
    chunks = [_chunk("Prose "), _chunk("```json\n"), _chunk('{"tool": "echo", "arguments": {"text": "q"}}\n```')]
    seen = _incremental(chunks, "json_fallback")
    assert [c for c, _ in seen] == ["Prose "]
    text, calls = collect(llm_with(chunks, "json_fallback")[0].chat([], TOOLS))
    assert text == "Prose " and calls[0]["name"] == "echo"


# ---------------------------------------------------------------- empty-reply handling
def test_empty_final_triggers_nudge_then_answer():
    a, llm, _ = mk([[call("x")], [{"content": "  "}], [{"content": "Found it. Next, fuzz."}]])
    got = []
    assert a.run("go", got.append).strip() == "Found it. Next, fuzz."
    last_user = llm.calls[2][0][-1]
    assert last_user["role"] == "user" and last_user["content"].startswith("[system note]")


def test_empty_after_nudge_speaks_summary_fallback():
    t = EchoTool(ToolResult(ok=True, output="o", summary="1 open port, 80 http."))
    a, llm, _ = mk([[call("x")], [], []], tool=t)
    got = []
    out = a.run("go", got.append)
    assert len(llm.calls) == 3
    assert out == "Here is what I found. 1 open port, 80 http." and got == [out]
    assert a.messages[-1]["role"] == "assistant"


def test_empty_reply_without_tools():
    a, llm, _ = mk([[{"content": ""}]])
    got = []
    assert a.run("hi", got.append) == "I have no answer for that."
    assert got == ["I have no answer for that."] and len(llm.calls) == 1


def test_pre_tool_sentence_is_ended_for_tts():
    from voice.text_clean import SentenceSplitter
    a, _, _ = mk([[{"content": "Searching my notes."}, call("x")], [{"content": "Your notes say yes."}]])
    sp, spoken = SentenceSplitter(), []
    a.run("go", lambda c: spoken.extend(sp.feed(c)))
    assert spoken[0] == "Searching my notes."   # released before the tool runs, not merged with the answer
    stored = [m for m in a.messages if m["role"] == "assistant"][0]
    assert "\n" not in (stored.get("content") or "")   # the break is for TTS only, not in history


def test_no_extra_break_without_pre_tool_text():
    a, _, _ = mk([[call("x")], [{"content": "Done."}]])
    got = []
    a.run("go", got.append)
    assert got == ["Done."]


# ---------------------------------------------------------------- "quick answers" skill (agent.quick)
from agent.loop import TOOL_BUDGET_NOTE  # noqa: E402
from agent.prompts import with_skills  # noqa: E402
from core.config import load_config  # noqa: E402


def qcfg(tool_rounds=0, max_think_chars=0, enabled=True, prompt_file=None):
    c = cfg()
    c["agent"]["quick"] = {"enabled": enabled, "prompt_file": prompt_file,
                           "tool_rounds": tool_rounds, "max_think_chars": max_think_chars}
    return c


def test_quick_skill_text_added_to_system_prompt(tmp_path):
    f = tmp_path / "q.txt"
    f.write_text("Answer at once.\n")
    a = Agent(FakeLLM([[{"content": "ok"}]]), [EchoTool()], qcfg(prompt_file=str(f)), system_prompt="SYS")
    assert a.system["content"] == "SYS\n\nAnswer at once."
    assert with_skills("SYS", qcfg(prompt_file=str(f), enabled=False)) == "SYS"


def test_quick_skill_on_for_every_model_and_mode():
    c = load_config()
    q = c["agent"]["quick"]
    assert q["enabled"] and q["tool_rounds"] > 0 and q["max_think_chars"] > 0
    for mode in ("regular", "kali"):
        c["agent"]["mode"] = mode
        a = Agent(FakeLLM([]), [EchoTool()], c)
        assert "quick answers" in a.system["content"]


def test_tool_budget_forces_answer():
    script = [[call("1", id="a")], [call("2", id="b")], [{"content": "Done."}]]
    llm = FakeLLM(script)
    tool = EchoTool()
    a = Agent(llm, [tool], qcfg(tool_rounds=2), system_prompt="SYS")
    assert a.run("go", lambda _: None) == "Done."
    assert len(tool.ran) == 2
    assert [t is None for _, t in llm.calls] == [False, False, True]  # last call: no tools offered
    assert llm.calls[-1][0][-1] == {"role": "user", "content": TOOL_BUDGET_NOTE}


def test_tool_budget_ignores_late_tool_call():
    script = [[call("1", id="a")], [call("2", id="b")]]
    tool = EchoTool()
    a = Agent(FakeLLM(script), [tool], qcfg(tool_rounds=1), system_prompt="SYS")
    out = a.run("go", lambda _: None)
    assert len(tool.ran) == 1 and "echoed" in out


def test_no_tool_budget_by_default():
    script = [[call(str(i), id=f"c{i}")] for i in range(4)] + [[{"content": "end"}]]
    tool = EchoTool()
    a = Agent(FakeLLM(script), [tool], cfg(), system_prompt="SYS")
    assert a.run("go", lambda _: None) == "end" and len(tool.ran) == 4


class SeqOpenAI:
    """Each create() call returns the next chunk list."""

    def __init__(self, *runs):
        self.runs, self.kwargs = list(runs), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.kwargs.append(kw)
        return iter(self.runs.pop(0))


def quick_llm(*runs, budget=20):
    c = {"llm": {"base_url": "x", "model": "m", "extra_body": {"temperature_x": 1}},
         "agent": {"quick": {"enabled": True, "max_think_chars": budget}}}
    f = SeqOpenAI(*runs)
    return OpenAICompatLLM(c, client=f), f


def test_overthinking_restarts_with_thinking_off():
    long_think = [_chunk("<think>"), _chunk("x" * 15), _chunk("y" * 15), _chunk("never shown")]
    llm, f = quick_llm(long_think, [_chunk("Short answer.")])
    msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "q"}]
    text, _ = collect(llm.chat(msgs, None))
    assert text == "Short answer." and llm.think_restarts == 1
    retry = f.kwargs[1]
    assert retry["extra_body"] == {"temperature_x": 1, "think": False, "reasoning_effort": "none"}
    assert retry["messages"][0]["content"].startswith("SYS") and "Do not reason" in retry["messages"][0]["content"]
    assert msgs[0]["content"] == "SYS"  # the caller's messages are not changed


def test_reasoning_field_counts_as_thinking():
    run = [NS(choices=[NS(delta=NS(content=None, tool_calls=None, reasoning="r" * 30))])]
    llm, f = quick_llm(run, [_chunk("Hi.")])
    assert collect(llm.chat([{"role": "user", "content": "q"}], None))[0] == "Hi."
    assert f.kwargs[1]["messages"][0]["role"] == "system"


def test_short_thinking_is_allowed():
    llm, f = quick_llm([_chunk("<think>ok</think>"), _chunk("Answer.")])
    assert collect(llm.chat([], None))[0] == "Answer." and len(f.kwargs) == 1


def test_thinking_after_answer_stops_stream():
    llm, f = quick_llm([_chunk("Yes. "), _chunk("<think>" + "z" * 40), _chunk("more")])
    assert collect(llm.chat([], None))[0] == "Yes. " and len(f.kwargs) == 1


def test_per_model_skill_file(tmp_path):
    from agent.prompts import skill_file
    base, own = tmp_path / "base.txt", tmp_path / "own.txt"
    base.write_text("BASE")
    own.write_text("OWN")
    c = qcfg(prompt_file=str(base))
    c["agent"]["quick"]["model_prompt_files"] = {
        "sentinel-ft:latest": str(own),
        "qwen3.5:9b": str(tmp_path / "gone.txt"),
    }
    c["llm"]["model"] = "sentinel-ft"
    assert skill_file(c) == str(own)
    c["llm"]["model"] = "qwen3.5:9b"            # file missing: fall back to the shared skill
    assert skill_file(c) == str(base)
    c["llm"]["model"] = "sentinel-ft-heretic"   # no entry: shared skill
    assert with_skills("SYS", c) == "SYS\n\nBASE"


# ---------------------------------------------------------------- per-question profile (auto effort)
def test_turn_note_only_in_request_and_tool_rounds():
    script = [[call("1", id="a")], [{"content": "Done."}]]
    llm = FakeLLM(script)
    tool = EchoTool()
    a = Agent(llm, [tool], cfg(), system_prompt="SYS")
    a.set_turn({"note": "(Answer in one short sentence.)", "tool_rounds": 1})
    assert a.run("go", lambda _: None) == "Done."
    sent = llm.calls[0][0]
    assert sent[-1] == {"role": "user", "content": "go\n\n(Answer in one short sentence.)"}
    assert a.messages[0] == {"role": "user", "content": "go"}           # stored without the note
    assert llm.calls[1][1] is None                                       # tool budget of 1 used up
    a.set_turn(None)
    assert a.request_messages()[1] == {"role": "user", "content": "go"}


def test_client_turn_overrides_think_and_max_tokens():
    llm, f = llm_with([_chunk("ok")], extra_body={"think": False, "reasoning_effort": "none", "x": 1})
    llm.set_turn({"think": True, "max_tokens": 6000})
    collect(llm.chat([], None))
    assert f.kwargs["extra_body"] == {"x": 1, "think": True, "reasoning_effort": "high"}
    assert f.kwargs["max_tokens"] == 6000
    llm.set_turn(None)
    f._chunks = [_chunk("ok")]
    collect(llm.chat([], None))
    assert f.kwargs["extra_body"]["think"] is False and f.kwargs["max_tokens"] == llm.max_tokens


# ---------------------------------------------------------------- long chats (agent.compact)
from agent.loop import SUMMARY_TAG  # noqa: E402


def _long_chat(a, turns=4, size=900):
    for i in range(turns):
        a.messages += [{"role": "user", "content": f"question {i} " + "x" * size},
                       {"role": "assistant", "content": f"answer {i} " + "y" * size}]


def test_compact_keeps_last_turns_and_summary_first():
    llm = FakeLLM([[{"content": "User scanned dvwa; port 80 open."}]])
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="SYS")
    _long_chat(a)
    assert a.compact(max_chars=3000, keep_turns=2)
    assert a.messages[0]["content"].startswith(SUMMARY_TAG) and "port 80 open" in a.messages[0]["content"]
    assert a.messages[1] == {"role": "assistant", "content": "Noted."}
    assert [m["content"].split()[0] + m["content"].split()[1] for m in a.messages[2:]] == \
        ["question2", "answer2", "question3", "answer3"]
    req = llm.calls[0][0]
    assert req[0]["role"] == "system" and "question 0" in req[1]["content"] and "question 2" not in req[1]["content"]
    assert a.request_messages()[0]["content"] == "SYS"          # system prompt stays first (cache)


def test_compact_does_nothing_when_short_or_few_turns_or_empty_summary():
    a = Agent(FakeLLM([]), [EchoTool()], cfg(), system_prompt="SYS")
    _long_chat(a, turns=1, size=10)
    assert not a.compact(max_chars=3000)
    _long_chat(a, turns=1, size=5000)                    # long, but only 2 questions: keep both
    assert not a.compact(max_chars=3000, keep_turns=2)
    b = Agent(FakeLLM([[{"content": "  "}]]), [EchoTool()], cfg(), system_prompt="SYS")
    _long_chat(b)
    before = list(b.messages)
    assert not b.compact(max_chars=3000) and b.messages == before


def test_compact_rolls_old_summary_and_keeps_tool_pairs():
    llm = FakeLLM([[{"content": "S1"}], [{"content": "S2"}]])
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="SYS")
    _long_chat(a, turns=3)
    a.messages += [{"role": "user", "content": "scan it"},
                   {"role": "assistant", "content": None, "tool_calls": [
                       {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": "{}"}}]},
                   {"role": "tool", "tool_call_id": "c1", "content": "port 80 open"},
                   {"role": "assistant", "content": "Port 80 is open."}]
    assert a.compact(max_chars=1000, keep_turns=1)
    assert a.messages[2]["content"] == "scan it" and a.messages[4]["role"] == "tool"
    _long_chat(a, turns=2)
    assert a.compact(max_chars=1000, keep_turns=1)
    assert a.messages[0]["content"].endswith("S1\nS2")   # earlier summary kept, new part added


def test_compact_keeps_earlier_summary_word_for_word():
    llm = FakeLLM([[{"content": "Target 10.20.30.40, client Northwind."}], [{"content": "Asked about shells."}]])
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="SYS")
    _long_chat(a, turns=3)
    assert a.compact(max_chars=1000, keep_turns=1)
    _long_chat(a, turns=2)
    assert a.compact(max_chars=1000, keep_turns=1)
    s = a.messages[0]["content"]
    assert "Target 10.20.30.40, client Northwind." in s and "Asked about shells." in s
    assert "Northwind" not in llm.calls[1][0][1]["content"]    # the old summary is not re-summarized


# ---------------------------------------------------------------- announced work, context overflow
def test_announces_action():
    from agent.loop import announces_action
    for t in ("Rewriting the file with spaces everywhere.", "I'm fixing the YAML now.",
              "The file has tabs. I'll rewrite it.", "Let me check the file."):
        assert announces_action(t), t
    for t in ("The scan found port 80 open.", "Should I rewrite it?", "Done. The file is fixed.",
              "Nothing to do.", "I'm " + "very " * 80 + "sure."):
        assert not announces_action(t), t


def test_announce_without_tool_call_is_nudged_once():
    a, llm, tool = mk([[{"content": "Rewriting the file now."}], [call("x")], [{"content": "Done."}]])
    out = a.run("fix it", lambda s: None)
    assert tool.ran == [{"text": "x"}] and out.endswith("Done.")
    assert "called no tool" in llm.calls[1][0][-1]["content"]
    # a second announce in the same turn is the answer (no endless loop)
    b, llm2, _ = mk([[{"content": "Rewriting the file now."}], [{"content": "Rewriting the file now."}]])
    b.run("fix it", lambda s: None)
    assert len(llm2.calls) == 2


class OverflowLLM(FakeLLM):
    """First real request fails like Ollama does when the prompt is longer than num_ctx."""

    def __init__(self, script):
        super().__init__(script)
        self.failed = False

    def chat(self, messages, tools, stream=True):
        if not self.failed and tools is not None:
            self.failed = True
            raise RuntimeError("Error code: 400 - request (4096 tokens) exceeds the available context size "
                               "(4096 tokens), try increasing it")
        yield from super().chat(messages, tools, stream)


def test_context_overflow_shrinks_and_retries():
    llm = OverflowLLM([[{"content": "short summary"}], [{"content": "Answer."}]])
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="SYS")
    a.messages = [{"role": "user", "content": "old q"}, {"role": "assistant", "content": None, "tool_calls": [
        {"id": "t", "type": "function", "function": {"name": "echo", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t", "content": "x" * 5000}, {"role": "assistant", "content": "old a"}]
    assert a.run("new q", lambda s: None) == "Answer."
    assert a.messages[0]["content"].startswith("[Summary") and "short summary" in a.messages[0]["content"]
    assert all(len(str(m.get("content") or "")) < 2000 for m in a.messages)


def test_other_errors_still_raise():
    class Boom(FakeLLM):
        def chat(self, *a, **k):
            raise RuntimeError("connection refused")
            yield  # noqa
    a = Agent(Boom([]), [EchoTool()], cfg(), system_prompt="SYS")
    with pytest.raises(RuntimeError):
        a.run("q", lambda s: None)


def test_announces_action_ignores_normal_replies():
    from agent.loop import announces_action
    for t in ("I'm glad I could help.", "I'm not sure about that.", "Thanks! I'm Sentinel.",
              "During the scan, port 80 was open.", "Using a VPN is a good idea.", "I'll keep that in mind.",
              "Scanning the lab network is safe.", "Let me know if you need more."):
        assert not announces_action(t), t
    for t in ("Port 22 is open. Running the scan now.", "Okay, I'll run nmap against it.",
              "I’m checking the file.", "I am going to scan the host."):
        assert announces_action(t), t


def test_announce_nudge_also_in_json_fallback_mode():
    a, llm, tool = mk([[{"content": "Rewriting the file now."}],
                       [{"tool_calls": [{"id": "c1", "name": "echo", "arguments": {"text": "x"}}]}],
                       [{"content": "Done."}]], mode="json_fallback")
    a.run("fix it", lambda s: None)
    assert tool.ran == [{"text": "x"}]


def test_turn_note_survives_context_shrink():
    llm = OverflowLLM([[{"content": "summary"}], [{"content": "Answer."}]])
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="SYS")
    a.messages = [m for i in range(4) for m in ({"role": "user", "content": f"q{i} " + "x" * 400},
                                                 {"role": "assistant", "content": "a"})]
    a.set_turn({"note": "TURN-NOTE"})
    assert a.run("new q", lambda s: None) == "Answer."
    last = llm.calls[-1][0]
    q = [m for m in last if m["role"] == "user" and m["content"].startswith("new q")]
    assert q and "TURN-NOTE" in q[0]["content"]
    assert a.messages[a._turn_start]["content"] == "new q"


def test_stop_works_before_the_first_delta():
    import time
    release = threading.Event()

    class Slow(FakeLLM):
        def chat(self, messages, tools, stream=True):
            release.wait(5)  # the model is still loading: no delta yet
            yield {"content": "late"}

    a = Agent(Slow([]), [EchoTool()], cfg(), system_prompt="SYS")
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    t0 = time.monotonic()
    out = a.run("q", lambda s: None, cancel)
    release.set()
    assert out == "" and time.monotonic() - t0 < 2


# ---------------------------------------------------------------- client fixes (L1-L6)
def test_parallel_calls_all_index_zero_stay_separate():
    chunks = [_chunk(tcs=[_tc(0, "c1", "get_a", "{}")]), _chunk(tcs=[_tc(0, "c2", "get_b", "{}")])]
    _, calls = collect(llm_with(chunks)[0].chat([], TOOLS))
    assert [(c["id"], c["name"], c["arguments"]) for c in calls] == [("c1", "get_a", {}), ("c2", "get_b", {})]


def test_no_index_fragments_continue_last_call():
    chunks = [_chunk(tcs=[_tc(None, "c1", "f", '{"a":')]), _chunk(tcs=[_tc(None, None, None, "1}")]),
              _chunk(tcs=[_tc(None, "c2", "g", "{}")])]
    _, calls = collect(llm_with(chunks)[0].chat([], TOOLS))
    assert [(c["name"], c["arguments"]) for c in calls] == [("f", {"a": 1}), ("g", {})]


def test_think_budget_does_not_drop_tool_call_in_overflow_chunk():
    chunks = [_chunk("Hi. "), NS(choices=[NS(delta=NS(content=None, tool_calls=[_tc(0, "c1", "echo", '{"text": "q"}')],
                                                      reasoning="x" * 50))])]
    llm, _ = llm_with(chunks, "native")
    llm._turn = {"max_think_chars": 10}
    text, calls = collect(llm.chat([], TOOLS))
    assert text == "Hi. " and calls[0]["name"] == "echo" and calls[0]["arguments"] == {"text": "q"}


def test_response_closed_on_generator_close_and_on_error():
    closed = []

    class Resp:
        def __init__(self, items):
            self.items = items

        def __iter__(self):
            for i in self.items:
                if isinstance(i, Exception):
                    raise i
                yield i

        def close(self):
            closed.append(1)

    for items, close_early in (([_chunk("a"), _chunk("b")], True), ([_chunk("a"), RuntimeError("net")], False)):
        llm, f = llm_with([])
        f._create = lambda items=items, **kw: Resp(items)
        f.chat = NS(completions=NS(create=f._create))
        g = llm.chat([], None)
        next(g)
        if close_early:
            g.close()
        else:
            with pytest.raises(RuntimeError):
                list(g)
    assert len(closed) == 2


def test_parse_requires_known_tool_and_arguments():
    known = {"nmap_scan", "echo"}
    assert parse_text_tool_calls('{"name": "Alice", "age": 3}', known)[1] == []
    assert parse_text_tool_calls('```json\n{"name": "x"}\n```', known)[1] == []
    assert parse_text_tool_calls('{"tool":"echo","arguments":{"name":"bob"}', known)[1] == []
    assert parse_text_tool_calls('{"name": "echo"}', known)[1] == []  # bare name form needs arguments
    _, calls = parse_text_tool_calls('{"name": "echo", "arguments": {"text": "q"}}', known)
    assert calls[0]["name"] == "echo"
    assert parse_text_tool_calls('{"tool": "nope", "arguments": {}}', known)[1] == []
    assert parse_text_tool_calls('<tool_call>{"name": "echo"}</tool_call>', known)[1][0]["name"] == "echo"


def test_client_passes_known_tool_names_to_parser():
    chunks = [_chunk('{"name": "Alice", "arguments": {"age": 3}}')]
    text, calls = collect(llm_with(chunks)[0].chat([], TOOLS))
    assert calls == [] and "Alice" in text


def test_think_stripper_prefilled_think():
    s = ThinkStripper(lead_window=100)
    out = s.feed("reasoning here") + s.feed(" more</thi") + s.feed("nk>\nThe answer.") + s.flush()
    assert out == "The answer."
    s = ThinkStripper(lead_window=20)  # no </think> inside the window: text is released
    out = s.feed("A normal reply that is long enough.") + s.feed(" More.") + s.flush()
    assert out == "A normal reply that is long enough. More."
    s = ThinkStripper(lead_window=100)
    assert s.feed("Short.") == "" and s.flush() == "Short."
    s = ThinkStripper(lead_window=100)  # explicit <think> first still works
    assert s.feed("<think>x</think>Hi") + s.flush() == "Hi"


def test_client_prefilled_think_window_enabled_by_config():
    chunks = [_chunk("hmm let me think"), _chunk("</think>Answer.")]
    text, _ = collect(llm_with(chunks, think_lead_window=300)[0].chat([], None))
    assert text == "Answer."


def test_json_fallback_end_to_end_with_real_client():
    # The agent must give the client the schemas in json_fallback mode, or text calls are never parsed.
    chunks = [[_c('{"tool": "echo", "arguments": {"text": "x"}}')], [_c("Done.")]]
    script = list(chunks)

    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    assert "tools" not in kw  # still nothing sent to the server
                    return iter(script.pop(0))

    llm = OpenAICompatLLM({"llm": {"base_url": "x", "model": "m", "tool_calling": "json_fallback"}, "agent": {}},
                          client=Client())
    tool = EchoTool()
    a = Agent(llm, [tool], cfg("json_fallback"), system_prompt="SYS")
    assert a.run("q", lambda s: None) == "Done."
    assert tool.ran == [{"text": "x"}]


def _c(text):
    return NS(choices=[NS(delta=NS(content=text, tool_calls=None, reasoning=None, reasoning_content=None),
                          finish_reason=None)])
