import json
import threading
from types import SimpleNamespace as NS

import pytest

from agent.loop import Agent, MAX_STEPS_MSG
from core.interfaces import ToolResult
from llm.client import OpenAICompatLLM, ThinkStripper, parse_text_tool_calls


# ---------------------------------------------------------------- helpers
class FakeLLM:
    """Scripted: each script entry is a list of deltas for one chat() call."""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def chat(self, messages, tools, stream=True):
        self.calls.append((json.loads(json.dumps(messages)), tools))
        for d in self.script.pop(0):
            yield d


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
    assert llm.calls[0][1] is None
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
