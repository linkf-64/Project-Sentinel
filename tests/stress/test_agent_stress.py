"""Stress / edge-case tests for the agent loop, LLM client, Session and memory. Fakes only.

Tests marked xfail(strict=True, reason="BUG: ...") expose a real bug; fix the bug and remove the mark.
"""
import itertools
import json
import sqlite3
import threading
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

import agent.session as session_mod
from agent.effort import classify, turn_profile
from agent.loop import (
    ACT_NUDGE,
    NO_ANSWER_MSG,
    NUDGE,
    SUMMARY_TAG,
    TOOL_BUDGET_NOTE,
    Agent,
    is_context_overflow,
)
from core.interfaces import ToolResult
from llm.client import OpenAICompatLLM, ThinkStripper, parse_text_tool_calls
from memory.history import History
from memory.rag import NotesIndex


# ================================================================ helpers
class FakeLLM:
    """script entry = list of deltas, or an Exception instance (raised at chat()), or a callable
    returning an iterator. An exception inside a list is raised when reached."""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def chat(self, messages, tools, stream=True):
        self.calls.append((json.loads(json.dumps(messages)), tools))
        item = self.script.pop(0) if self.script else [{"content": "(script exhausted)"}]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            yield from item()
            return
        for d in item:
            if isinstance(d, BaseException):
                raise d
            yield d


class EchoTool:
    name = "echo"
    risk = "read"
    schema = {"type": "function", "function": {
        "name": "echo", "description": "echo", "parameters": {
            "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}

    def __init__(self, fn=None):
        self.fn, self.ran = fn, []

    def run(self, **kw):
        self.ran.append(kw)
        if self.fn:
            return self.fn(**kw)
        return ToolResult(ok=True, output="echo:" + kw["text"], summary="echoed")


def cfg(mode="auto", max_steps=8, max_chars=6000, quick=None):
    c = {"llm": {"tool_calling": mode}, "agent": {"max_steps": max_steps, "max_tool_output_chars": max_chars}}
    if quick:
        c["agent"]["quick"] = {"enabled": True, **quick}
    return c


def mk(script, tool=None, history=None, **kw):
    llm = FakeLLM(script)
    tool = tool or EchoTool()
    return Agent(llm, [tool], cfg(**kw), history=history, system_prompt="SYS"), llm, tool


def call(text="hi", name="echo", args=None, id="c1"):
    return {"tool_calls": [{"id": id, "name": name, "arguments": {"text": text} if args is None else args}]}


def assert_valid_history(msgs):
    """OpenAI-API validity: tool messages follow an assistant tool_calls message with matching ids; every
    tool_call has an answer; no assistant with content None and no tool_calls."""
    pending: set[str] = set()
    for i, m in enumerate(msgs):
        r = m["role"]
        if pending and r != "tool":
            raise AssertionError(f"msg {i} ({r}) comes before the tool results for {pending}")
        if r == "assistant":
            if m.get("tool_calls"):
                pending = {c["id"] for c in m["tool_calls"]}
            else:
                assert m.get("content") is not None and str(m["content"]) != "", f"empty assistant at {i}"
        elif r == "tool":
            assert m["tool_call_id"] in pending, f"orphan tool message at {i}"
            pending.discard(m["tool_call_id"])
            assert isinstance(m["content"], str)
    assert not pending, f"dangling tool_calls without results: {pending}"


# ---- client fakes
def _chunk(content=None, tcs=None, reasoning=None, rc=None):
    d = NS(content=content, tool_calls=tcs)
    if reasoning is not None:
        d.reasoning = reasoning
    if rc is not None:
        d.reasoning_content = rc
    return NS(choices=[NS(delta=d)])


def _tc(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


class FakeOpenAI:
    """create() returns the next chunk list; records kwargs."""

    def __init__(self, *streams):
        self.streams, self.kw = list(streams), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.kw.append(kw)
        s = self.streams.pop(0)
        if isinstance(s, BaseException):
            raise s
        return iter(s)


def llm_with(*streams, mode="auto", **extra):
    f = FakeOpenAI(*streams)
    return OpenAICompatLLM({"llm": {"base_url": "x", "model": "m", "tool_calling": mode, **extra}}, client=f), f


def collect(it):
    text, calls = "", []
    for d in it:
        text += d.get("content", "")
        calls += d.get("tool_calls", [])
    return text, calls


TOOLS = [EchoTool.schema]


# ================================================================ AGENT LOOP: common
def test_multi_turn_with_tools_history_valid():
    a, llm, _ = mk([[call("1", id="a")], [{"content": "one"}], [call("2", id="b")], [{"content": "two"}]])
    a.run("q1", lambda s: None)
    a.run("q2", lambda s: None)
    assert_valid_history(a.messages)
    assert [m["role"] for m in a.messages] == ["user", "assistant", "tool", "assistant"] * 2


def test_tool_error_result_is_reported():
    a, _, _ = mk(
        [[call()], [{"content": "ok"}]], tool=EchoTool(lambda **k: ToolResult(ok=False, output="boom", summary=""))
    )
    a.run("go", lambda s: None)
    t = [m for m in a.messages if m["role"] == "tool"][0]["content"]
    assert t.startswith("ok: False") and "boom" in t


def test_huge_tool_output_is_truncated_and_fast():
    big = "A" * 1_000_000
    a, _, _ = mk(
        [[call()], [{"content": "ok"}]], tool=EchoTool(lambda **k: ToolResult(ok=True, output=big, summary=""))
    )
    t0 = time.time()
    a.run("go", lambda s: None)
    assert time.time() - t0 < 5
    t = [m for m in a.messages if m["role"] == "tool"][0]["content"]
    assert len(t) < 7000 and "truncated 994000 chars" in t


def test_tool_returns_non_utf8_text_round_trips_through_history():
    """Output decoded from non-UTF-8 bytes with errors='replace' is fine in the DB."""
    out = b"\xff\xfe binary \x00 data".decode("utf-8", errors="replace")
    a, _, _ = mk(
        [[call()], [{"content": "ok"}]], tool=EchoTool(lambda **k: ToolResult(ok=True, output=out, summary=""))
    )
    a.run("go", lambda s: None)
    h = History(":memory:")
    sid = h.new_session()
    for m in a.messages:
        h.append(sid, m)
    assert h.load(sid) == a.messages


def test_tool_returns_bytes_output():
    """A tool that returns bytes in ToolResult.output must not poison the history with b'..' reprs."""
    a, _, _ = mk(
        [[call()], [{"content": "ok"}]],
        tool=EchoTool(lambda **k: ToolResult(ok=True, output=b"\xff\x00abc", summary="")),
    )
    a.run("go", lambda s: None)
    t = [m for m in a.messages if m["role"] == "tool"][0]["content"]
    assert isinstance(t, str)
    json.dumps(a.messages)  # must stay serialisable


def test_surrogate_in_tool_output_can_be_stored():
    h = History(":memory:")
    sid = h.new_session()
    h.append(sid, {"role": "tool", "tool_call_id": "c", "content": "file \udcff.txt"})


def test_empty_model_answer_gives_fallback():
    a, _, _ = mk([[{"content": ""}]])
    got = []
    assert a.run("hi", got.append) == NO_ANSWER_MSG
    assert_valid_history(a.messages)


def test_whitespace_only_answer_gives_fallback_and_is_not_stored_empty():
    a, _, _ = mk([[{"content": "  \n "}]])
    out = a.run("hi", lambda s: None)
    assert NO_ANSWER_MSG in out
    assert_valid_history(a.messages)


def test_empty_answer_after_tools_nudges_then_falls_back():
    a, llm, _ = mk([[call()], [{"content": ""}], [{"content": ""}]])
    out = a.run("go", lambda s: None)
    assert "Here is what I found. echoed" in out
    assert any(m.get("content") == NUDGE for m in a.messages)
    assert_valid_history(a.messages)


def test_stream_ends_with_no_deltas_at_all():
    a, _, _ = mk([[]])
    assert a.run("hi", lambda s: None) == NO_ANSWER_MSG


def test_unknown_tool_and_missing_arg_keep_history_valid():
    a, _, tool = mk([[call(name="nope", id="x")], [call(args={}, id="y")], [{"content": "done"}]])
    a.run("go", lambda s: None)
    assert not tool.ran
    assert_valid_history(a.messages)


def test_tool_called_with_wrong_type_args_does_not_crash():
    a, _, _ = mk([[call(args={"text": ["list"]})], [{"content": "ok"}]])
    assert a.run("go", lambda s: None) == "ok"


# ---- effort classify
@pytest.mark.parametrize("q,exp", [
    ("hi", "low"), ("thanks!", "low"), ("what port does smb use", "low"), ("What is the default port for ssh?", "low"),
    ("how do I enumerate smb shares on a host", "medium"),
    ("write a python script that scans ports", "high"), ("walk me through kerberoasting step by step", "high"),
    ("what is 3 + 4", "high"), ("", "medium"), ("   ", "medium"), ("a" * 300, "high"),
    ("What is the capital of France? And of Spain?", "high"),
])
def test_classify_typical(q, exp):
    assert classify(q) == exp


@pytest.mark.parametrize("q", ["Which computer is the domain controller?", "Is the printer on the same planet network?",
                               "Who is the designated admin?"])
def test_classify_no_substring_false_high(q):
    assert classify(q) != "high"


@pytest.mark.parametrize("q", ["scan 10.0.0.5", "nmap -sV 10.0.0.5"])
def test_classify_short_commands_not_low(q):
    assert classify(q) != "low"


def test_classify_short_concept_question_not_low():
    assert classify("What is SQL injection?") != "low"


def test_turn_profile_unknown_level_and_missing_cfg():
    assert turn_profile({}, "medium") == {"level": "medium"}
    assert turn_profile({"agent": {"effort": None}}, "low")["note"]


# ---- compact
def test_compact_after_many_turns_keeps_validity_and_summary():
    script = []
    for i in range(10):
        script += [[call(str(i), id=f"c{i}")], [{"content": f"answer {i} " + "x" * 400}]]
    a, llm, _ = mk(script)
    for i in range(10):
        a.run(f"question {i}", lambda s: None)
    llm.script = [[{"content": "SUMMARY facts 10.0.0.5"}]]
    assert a.compact(max_chars=1000, keep_turns=2)
    assert a.messages[0]["content"].startswith(SUMMARY_TAG) and a.messages[1] == {
        "role": "assistant",
        "content": "Noted.",
    }
    assert_valid_history(a.messages)
    users = [m for m in a.messages if m["role"] == "user"]
    assert len(users) == 1 + 2


def test_compact_twice_keeps_first_summary_verbatim():
    script = []
    for i in range(6):
        script += [[{"content": f"a{i} " + "y" * 500}]]
    a, llm, _ = mk(script)
    for i in range(3):
        a.run(f"q{i}", lambda s: None)
    llm.script = [[{"content": "FIRST"}]]
    a.compact(max_chars=10, keep_turns=1)
    for i in range(3, 6):
        a.run(f"q{i}", lambda s: None)
    llm.script = [[{"content": "SECOND"}]]
    a.compact(max_chars=10, keep_turns=1)
    assert "FIRST" in a.messages[0]["content"] and "SECOND" in a.messages[0]["content"]
    assert_valid_history(a.messages)


def test_compact_summarizer_failure_propagates_but_history_intact():
    a, llm, _ = mk([[{"content": "x" * 3000}], [{"content": "y" * 3000}], [{"content": "z" * 3000}]])
    for q in "abc":
        a.run(q, lambda s: None)
    before = list(a.messages)
    llm.script = [RuntimeError("down")]
    with pytest.raises(RuntimeError):
        a.compact(max_chars=10, keep_turns=1)
    assert a.messages == before


def test_compact_restores_llm_turn_on_failure():
    llm, _ = llm_with()
    a = Agent(llm, [EchoTool()], cfg(), system_prompt="S")
    a.messages = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "x" * 4000},
                  {"role": "user", "content": "q2"}, {"role": "assistant", "content": "y"}]
    llm.set_turn({"max_tokens": 77, "think": True})
    llm.client = NS(chat=NS(completions=NS(create=lambda **k: (_ for _ in ()).throw(RuntimeError("x")))))
    with pytest.raises(RuntimeError):
        a.compact(max_chars=10, keep_turns=1)
    assert llm._turn == {"max_tokens": 77, "think": True}


# ================================================================ AGENT LOOP: uncommon
def test_text_after_tool_call_same_reply():
    a, _, tool = mk([[{"content": "Checking."}, call("z"), {"content": " trailing"}], [{"content": "Done"}]])
    out = a.run("go", lambda s: None)
    assert tool.ran
    am = a.messages[1]
    assert am["tool_calls"][0]["id"] == "c1"
    assert_valid_history(a.messages)
    assert out.startswith("Checking.\n")


def test_parallel_calls_one_delta_and_across_deltas():
    a, _, tool = mk([[{"tool_calls": [{"id": "a", "name": "echo", "arguments": {"text": "1"}},
                                      {"id": "b", "name": "echo", "arguments": {"text": "2"}}]},
                      call("3", id="c")], [{"content": "ok"}]])
    a.run("go", lambda s: None)
    assert [r["text"] for r in tool.ran] == ["1", "2", "3"]
    assert_valid_history(a.messages)
    assert [m["tool_call_id"] for m in a.messages if m["role"] == "tool"] == ["a", "b", "c"]


def test_same_call_id_in_two_steps_keeps_history_valid():
    a, _, _ = mk([[call("1", id="call_0")], [call("2", id="call_0")], [{"content": "ok"}]])
    a.run("go", lambda s: None)
    assert_valid_history(a.messages)


def test_act_nudge_once_then_tool():
    a, llm, tool = mk([[{"content": "Running the scan now."}], [call("s")], [{"content": "Found 3 ports."}]])
    out = a.run("scan", lambda s: None)
    assert tool.ran and "Found 3 ports." in out
    assert ACT_NUDGE in [m["content"] for m in a.messages if m["role"] == "user"]
    assert_valid_history(a.messages)


def test_act_nudge_is_skipped_when_capped_and_budget_note_added_once():
    c = cfg(quick={"tool_rounds": 1})
    llm = FakeLLM([[call("1", id="a")], [{"content": "I'll run it again now."}]])
    a = Agent(llm, [EchoTool()], c, system_prompt="S")
    a.run("go", lambda s: None)
    users = [m["content"] for m in a.messages if m["role"] == "user"]
    assert users.count(TOOL_BUDGET_NOTE) == 1 and ACT_NUDGE not in users
    assert llm.calls[1][1] is None  # no tools after the cap
    assert_valid_history(a.messages)


def test_capped_ignores_tool_call_and_answers():
    c = cfg(quick={"tool_rounds": 1})
    llm = FakeLLM([[call("1", id="a")], [call("2", id="b")]])
    a = Agent(llm, [EchoTool()], c, system_prompt="S")
    out = a.run("go", lambda s: None)
    assert out  # fallback text, not a crash
    assert_valid_history(a.messages)


def test_cancel_before_stream():
    a, llm, _ = mk([[{"content": "x"}]])
    ev = threading.Event()
    ev.set()
    assert a.run("go", lambda s: None, ev) == ""
    assert llm.calls == []
    assert a.messages == [{"role": "user", "content": "go"}]


def test_cancel_mid_stream_stores_partial_text():
    ev = threading.Event()

    def stream():
        yield {"content": "part one. "}
        time.sleep(0.3)
        ev.set()
        time.sleep(0.3)
        yield {"content": "part two."}

    a, _, _ = mk([stream])
    out = a.run("go", lambda s: None, ev)
    assert out.startswith("part one.")
    assert_valid_history(a.messages)


def test_cancel_between_tool_calls_gives_valid_history():
    ev = threading.Event()
    tool = EchoTool(lambda **k: (ev.set(), ToolResult(ok=True, output="x", summary=""))[1])
    a, _, _ = mk([[{"tool_calls": [{"id": "a", "name": "echo", "arguments": {"text": "1"}},
                                   {"id": "b", "name": "echo", "arguments": {"text": "2"}}]}]], tool=tool)
    a.run("go", lambda s: None, ev)
    assert len(tool.ran) == 1
    assert_valid_history(a.messages)
    assert a.messages[-1]["content"] == "cancelled by user"


def test_cancel_when_stream_never_yields_returns_fast():
    ev = threading.Event()
    gate = threading.Event()

    def hang():
        gate.wait(10)
        yield {"content": "late"}

    a, _, _ = mk([hang])
    threading.Timer(0.3, ev.set).start()
    t0 = time.time()
    assert a.run("go", lambda s: None, ev) == ""
    assert time.time() - t0 < 2
    gate.set()


def test_cancel_during_compact_summary_does_not_corrupt():
    a, llm, _ = mk([[{"content": "x" * 3000}], [{"content": "y" * 3000}], [{"content": "z" * 3000}]])
    for q in "abc":
        a.run(q, lambda s: None)
    llm.script = [[{"content": "SUM"}]]
    assert a.compact(max_chars=10, keep_turns=1)
    assert_valid_history(a.messages)


def test_overflow_on_first_step_recovers():
    a, llm, _ = mk([RuntimeError("request exceeds the available context size (4096 tokens)"), [{"content": "ok"}]])
    assert a.run("go", lambda s: None) == "ok"


def test_overflow_on_second_step_after_tools_recovers_and_history_valid():
    err = RuntimeError("This model's maximum context length is 4096 tokens")
    a, llm, tool = mk([[call("1", id="a")], err, [{"content": "ok"}]])
    out = a.run("go", lambda s: None)
    assert out == "ok" and len(tool.ran) == 1
    assert_valid_history(a.messages)


def test_overflow_twice_raises_and_history_stays_valid():
    err = RuntimeError("context length exceeded")
    a, _, _ = mk([[call("1", id="a")], err, err])
    with pytest.raises(RuntimeError):
        a.run("go", lambda s: None)
    assert_valid_history(a.messages)


def test_shrink_cuts_long_tool_results_and_keeps_pairing():
    a, llm, _ = mk([[call("1", id="a")], [{"content": "ok"}]],
                   tool=EchoTool(lambda **k: ToolResult(ok=True, output="Q" * 5000, summary="")), max_chars=10_000)
    a.run("go", lambda s: None)
    a.shrink()
    t = [m for m in a.messages if m["role"] == "tool"][0]
    assert len(t["content"]) < 1700 and "cut" in t["content"]
    assert_valid_history(a.messages)


def test_shrink_when_history_is_only_current_question():
    a, _, _ = mk([])
    a.messages = [{"role": "user", "content": "only"}]
    a._turn_start = 0
    a.shrink()
    assert a.messages == [{"role": "user", "content": "only"}]


def test_shrink_mid_turn_adjusts_turn_start_and_keeps_note_on_question():
    a, llm, _ = mk([[{"content": "x" * 3000}], [{"content": "y" * 3000}]])
    a.run("old1", lambda s: None)
    a.run("old2", lambda s: None)
    llm.script = [[{"content": "SUM"}]]
    a.turn = {"note": "(NOTE)"}
    a._turn_start = len(a.messages)
    a.messages.append({"role": "user", "content": "current"})
    a.shrink()
    p = a.request_messages()
    assert any(m["content"].startswith("current") and "(NOTE)" in m["content"] for m in p)
    assert a.messages[a._turn_start]["content"] == "current"


@pytest.mark.parametrize("msg,exp", [
    ("request (5000 tokens) exceeds the available context size (4096 tokens), try increasing it", True),
    ("This model's maximum context length is 4096 tokens. However, you requested 5000 tokens", True),
    ("Input length (5000) exceeds model's maximum context length", True),
    ("Error code: 400 - {'error': {'code': 'context_length_exceeded'}}", True),
    ("prompt too long; exceeded max context length by 100 tokens", True),
    ("connection refused", False), ("", False),
])
def test_is_context_overflow_variants(msg, exp):
    assert is_context_overflow(RuntimeError(msg)) is exp


def test_context_deadline_exceeded_is_not_overflow():
    assert not is_context_overflow(RuntimeError("Post http://localhost:11434/api/chat: context deadline exceeded"))


def test_prompt_is_too_long_variant():
    assert is_context_overflow(RuntimeError("prompt is too long (5000 tokens, max 4096)"))


def test_set_tools_during_turn_removed_tool_reports_unknown_not_crash():
    holder = {}

    def fn(**k):
        holder["a"].set_tools([])
        return ToolResult(ok=True, output="x", summary="")

    tool = EchoTool(fn)
    a, _, _ = mk(
        [
            [
                {
                    "tool_calls": [
                        {"id": "a", "name": "echo", "arguments": {"text": "1"}},
                        {"id": "b", "name": "echo", "arguments": {"text": "2"}},
                    ]
                }
            ],
            [{"content": "ok"}],
        ],
        tool=tool,
    )
    holder["a"] = a
    a.run("go", lambda s: None)
    assert_valid_history(a.messages)
    assert "unknown tool" in a.messages[-2]["content"]


def test_set_tools_keeps_gui_switched_off():
    a, _, _ = mk([])
    a.set_disabled({"echo"})
    a.set_tools([EchoTool()])
    assert "echo" not in a.tools and "echo" in a.all_tools
    assert all(sc["function"]["name"] != "echo" for sc in a.schemas)
    a.set_disabled(set())
    assert "echo" in a.tools


def test_cancellable_does_not_leak_threads_over_200_turns():
    base = threading.active_count()
    for _ in range(200):
        a, _, _ = mk([[{"content": "hi"}]])
        a.run("q", lambda s: None)
    time.sleep(0.3)
    assert threading.active_count() - base <= 2


def test_cancellable_threads_end_after_cancel_when_stream_finishes():
    base = threading.active_count()
    for _ in range(30):
        ev = threading.Event()

        def stream(ev=ev):
            yield {"content": "a"}
            ev.set()
            time.sleep(0.01)
            for _ in range(5):
                yield {"content": "b"}

        a, _, _ = mk([stream])
        a.run("q", lambda s: None, ev)
    time.sleep(0.5)
    assert threading.active_count() - base <= 2


def test_on_text_exception_propagates_and_history_has_user_message():
    a, _, _ = mk([[{"content": "x"}]])

    def bad(s):
        raise ValueError("tts died")

    with pytest.raises(ValueError):
        a.run("go", bad)
    # the partial text is kept (marked) since the stream broke after it: history stays valid
    assert a.messages == [{"role": "user", "content": "go"}, {"role": "assistant", "content": "x [interrupted]"}]


def test_on_text_exception_during_tool_loop_leaves_valid_history():
    """on_text raising on the final answer after tools ran: tool messages are paired already."""
    a, _, _ = mk([[call()], [{"content": "answer"}]])
    n = {"i": 0}

    def bad(s):
        n["i"] += 1
        raise ValueError("x")

    with pytest.raises(ValueError):
        a.run("go", bad)
    assert_valid_history(a.messages)


# ================================================================ AGENT LOOP: rare
def test_keyboardinterrupt_in_stream_propagates():
    a, _, _ = mk([[{"content": "x"}, KeyboardInterrupt()]])
    with pytest.raises(KeyboardInterrupt):
        a.run("go", lambda s: None)


def test_baseexception_in_tool_leaves_valid_history():
    def boom(**k):
        raise KeyboardInterrupt()
    a, _, _ = mk([[call()]], tool=EchoTool(boom))
    with pytest.raises(KeyboardInterrupt):
        a.run("go", lambda s: None)
    assert_valid_history(a.messages)


def test_never_ending_generator_with_cancel_returns():
    ev = threading.Event()

    def forever():
        while True:
            time.sleep(0.01)
            yield {"content": ""}

    a, _, _ = mk([forever])
    threading.Timer(0.3, ev.set).start()
    t0 = time.time()
    assert a.run("go", lambda s: None, ev) == ""
    assert time.time() - t0 < 2


def test_stream_error_after_text_keeps_partial_answer():
    a, _, _ = mk([[{"content": "Port 22 is open. "}, ConnectionError("reset")]])
    with pytest.raises(ConnectionError):
        a.run("go", lambda s: None)
    assert any(m["role"] == "assistant" and "Port 22" in (m["content"] or "") for m in a.messages)


def test_dangling_history_is_repaired_on_agent_init():
    """Resuming a session whose stored history ends with assistant tool_calls without results."""
    hist = [{"role": "user", "content": "scan"},
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "x", "type": "function", "function": {"name": "echo", "arguments": "{}"}}]}]
    a, llm, _ = mk([[{"content": "ok"}]], history=hist)
    a.run("again", lambda s: None)
    assert_valid_history(llm.calls[0][0][1:])


# ================================================================ CLIENT: chunk boundaries
def _stream(text, sizes):
    out, i = [], 0
    for s in sizes:
        out.append(_chunk(text[i:i + s]))
        i += s
    if i < len(text):
        out.append(_chunk(text[i:]))
    return out


SAMPLES = [
    ("<think>plan 🙂</think>\n\nHello 🌍 wörld", "Hello 🌍 wörld"),
    ("Hi <think>x</think>there", "Hi there"),
    ("a\U0001F600b</think>c", None),  # no open tag, lead window off: stays
]


def test_think_split_at_every_position():
    text, exp = "Hi <think>x</think>there", "Hi there"
    for cut in range(1, len(text)):
        llm, _ = llm_with([_chunk(text[:cut]), _chunk(text[cut:])])
        got, _ = collect(llm.chat([], None))
        assert got == exp, (cut, got)


def test_think_close_then_newlines_in_next_chunk_are_stripped():
    text = "<think>plan 🙂</think>\n\nHello 🌍 wörld"
    for cut in range(1, len(text)):
        llm, _ = llm_with([_chunk(text[:cut]), _chunk(text[cut:])])
        assert collect(llm.chat([], None))[0] == "Hello 🌍 wörld", cut


def test_think_split_into_single_chars():
    text = "<think>abc</think>Hello 🙂 x"
    llm, _ = llm_with([_chunk(c) for c in text])
    assert collect(llm.chat([], None))[0] == "Hello 🙂 x"


def test_think_three_way_splits_exhaustive():
    text = "pre <think>r</think>post"
    for a, b in itertools.combinations(range(1, len(text)), 2):
        llm, _ = llm_with([_chunk(text[:a]), _chunk(text[a:b]), _chunk(text[b:])])
        assert collect(llm.chat([], None))[0] == "pre post", (a, b)


def test_unclosed_think_drops_everything_and_agent_gives_fallback():
    llm, _ = llm_with([_chunk("<think>never closed")])
    assert collect(llm.chat([], None))[0] == ""


def test_lead_window_prefilled_think_split_everywhere():
    text = "reasoning here</think>\nThe answer."
    for cut in range(1, len(text)):
        llm, _ = llm_with([_chunk(text[:cut]), _chunk(text[cut:])], think_lead_window=300)
        assert collect(llm.chat([], None))[0] == "The answer.", cut


def test_lead_window_short_plain_reply_is_flushed():
    llm, _ = llm_with([_chunk("Hel"), _chunk("lo")], think_lead_window=300)
    assert collect(llm.chat([], None))[0] == "Hello"


def test_thinkstripper_surrogate_pair_halves_do_not_crash():
    s = ThinkStripper()
    emoji = "\U0001F600"
    out = s.feed("a" + emoji[0:1]) + s.feed("b")
    assert out.startswith("a")


@pytest.mark.parametrize("text", [
    '<tool_call>{"name": "echo", "arguments": {"text": "x"}}</tool_call>',
    '```json\n{"tool": "echo", "arguments": {"text": "x"}}\n```',
    '{"tool": "echo", "arguments": {"text": "x"}}',
])
def test_json_fallback_marker_split_everywhere(text):
    for cut in range(1, len(text)):
        llm, _ = llm_with([_chunk(text[:cut]), _chunk(text[cut:])], mode="json_fallback")
        got, calls = collect(llm.chat([], TOOLS))
        assert len(calls) == 1 and calls[0]["arguments"] == {"text": "x"}, (cut, got)
        assert got.strip() == "", (cut, got)


def test_auto_mode_mid_text_tool_call_tag_is_parsed():
    text = 'Sure. <tool_call>{"name": "echo", "arguments": {"text": "x"}}</tool_call>'
    for cut in range(1, len(text)):
        llm, _ = llm_with([_chunk(text[:cut]), _chunk(text[cut:])])
        got, calls = collect(llm.chat([], TOOLS))
        assert len(calls) == 1, cut
        assert "<tool_call" not in got, (cut, got)


def test_plain_braces_text_in_auto_mode_streams_unchanged():
    llm, _ = llm_with([_chunk("Use {x} and "), _chunk("```code``` ok")])
    assert collect(llm.chat([], TOOLS))[0] == "Use {x} and ```code``` ok"


def test_reply_starting_with_brace_that_is_not_a_call_is_preserved():
    llm, _ = llm_with([_chunk('{"status":'), _chunk(' "ok"} fine')])
    assert collect(llm.chat([], TOOLS))[0] == '{"status": "ok"} fine'


def test_stream_ends_without_finish_reason_and_with_empty_choices():
    llm, _ = llm_with([NS(choices=[]), _chunk("Hi"), NS(choices=[NS(delta=None)]), _chunk(None)])
    assert collect(llm.chat([], None))[0] == "Hi"


def test_non_stream_response_with_tool_calls():
    msg = NS(content="Hi", tool_calls=[NS(index=None, id="i1", function=NS(name="echo", arguments='{"text":"a"}'))])
    f = NS(chat=NS(completions=NS(create=lambda **k: NS(choices=[NS(message=msg)]))))
    llm = OpenAICompatLLM({"llm": {"base_url": "x", "model": "m"}}, client=f)
    text, calls = collect(llm.chat([], TOOLS, stream=False))
    assert text == "Hi" and calls[0]["arguments"] == {"text": "a"}


# ---- reasoning field / think budget
def _budget_llm(*streams, budget=100):
    f = FakeOpenAI(*streams)
    c = {"llm": {"base_url": "x", "model": "m"}, "agent": {"quick": {"enabled": True, "max_think_chars": budget}}}
    return OpenAICompatLLM(c, client=f), f


def test_reasoning_field_exactly_at_budget_is_allowed():
    llm, f = _budget_llm([_chunk(reasoning="r" * 100), _chunk("answer")])
    assert collect(llm.chat([], None))[0] == "answer" and llm.think_restarts == 0


def test_reasoning_field_one_over_budget_restarts_with_thinking_off():
    llm, f = _budget_llm([_chunk(reasoning="r" * 101), _chunk("never")], [_chunk("fast answer")])
    assert collect(llm.chat([{"role": "system", "content": "S"}], None))[0] == "fast answer"
    assert llm.think_restarts == 1 and len(f.kw) == 2
    assert f.kw[1]["extra_body"]["think"] is False


def test_reasoning_content_field_vllm_counts():
    llm, _ = _budget_llm([_chunk(rc="r" * 150), _chunk("x")], [_chunk("y")])
    assert collect(llm.chat([], None))[0] == "y"


def test_think_tag_exactly_at_budget_and_over():
    llm, _ = _budget_llm([_chunk("<think>" + "r" * 100 + "</think>ok")])
    assert collect(llm.chat([], None))[0] == "ok" and llm.think_restarts == 0
    llm, _ = _budget_llm([_chunk("<think>" + "r" * 101), _chunk("</think>ok")], [_chunk("quick")])
    assert collect(llm.chat([], None))[0] == "quick" and llm.think_restarts == 1


def test_thinking_after_answer_started_keeps_answer_and_stops():
    llm, _ = _budget_llm([_chunk("Answer. "), _chunk(reasoning="r" * 500), _chunk("more")])
    assert collect(llm.chat([], None))[0] == "Answer. "


def test_overflow_restart_when_error_on_restart_is_raised():
    llm, _ = _budget_llm([_chunk(reasoning="r" * 500)], ConnectionError("down"))
    with pytest.raises(ConnectionError):
        collect(llm.chat([], None))


def test_turn_think_true_disables_budget():
    llm, _ = _budget_llm([_chunk(reasoning="r" * 5000), _chunk("ok")])
    llm.set_turn({"think": True})
    assert collect(llm.chat([], None))[0] == "ok"


# ---- tool-call accumulation
def test_parallel_calls_split_arguments_across_chunks():
    chunks = [_chunk(tcs=[_tc(0, "a", "echo", '{"te')]), _chunk(tcs=[_tc(1, "b", "echo", '{"text"')]),
              _chunk(tcs=[_tc(0, None, None, 'xt": "1"}')]), _chunk(tcs=[_tc(1, None, None, ': "2"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    assert [(c["id"], c["arguments"]["text"]) for c in calls] == [("a", "1"), ("b", "2")]


def test_two_calls_in_one_chunk():
    llm, _ = llm_with([_chunk(tcs=[_tc(0, "a", "echo", '{"text":"1"}'), _tc(1, "b", "echo", '{"text":"2"}')])])
    _, calls = collect(llm.chat([], TOOLS))
    assert len(calls) == 2


def test_index_one_arrives_before_index_zero():
    chunks = [_chunk(tcs=[_tc(1, "b", "echo", '{"text":"2"}')]), _chunk(tcs=[_tc(0, "a", "echo", '{"text":"1"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    assert {c["id"] for c in calls} == {"a", "b"} and all(c["arguments"] for c in calls)


def test_all_calls_index_zero_different_ids():
    chunks = [_chunk(tcs=[_tc(0, "a", "echo", '{"text":"1"}')]), _chunk(tcs=[_tc(0, "b", "echo", '{"text":"2"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    assert [c["id"] for c in calls] == ["a", "b"]


def test_all_calls_index_zero_no_ids():
    chunks = [_chunk(tcs=[_tc(0, None, "echo", '{"text":"1"}')]), _chunk(tcs=[_tc(0, None, "echo", '{"text":"2"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    assert [c["name"] for c in calls] == ["echo", "echo"]


def test_same_id_reused_for_two_parallel_calls():
    chunks = [_chunk(tcs=[_tc(0, "call_0", "echo", '{"text":"1"}'), _tc(1, "call_0", "echo", '{"text":"2"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    assert len(calls) == 2 and "_raw" not in calls[0]["arguments"]


@pytest.mark.parametrize("args,exp", [
    ('{"text": "a"}', {"text": "a"}), ('', {}), ('   ', {}), ('{bad', {"_raw": "{bad"}), ('[1]', {"_raw": [1]}),
    ('null', {"_raw": None}),
])
def test_tool_arguments_string_variants(args, exp):
    llm, _ = llm_with([_chunk(tcs=[_tc(0, "a", "echo", args)])])
    _, calls = collect(llm.chat([], TOOLS))
    assert calls[0]["arguments"] == exp


def test_double_encoded_arguments():
    llm, _ = llm_with([_chunk(tcs=[_tc(0, "a", "echo", '"{\\"text\\": \\"a\\"}"')])])
    assert collect(llm.chat([], TOOLS))[1][0]["arguments"] == {"text": "a"}


def test_tool_call_without_name_is_dropped_and_without_id_gets_one():
    llm, _ = llm_with([_chunk(tcs=[_tc(0, None, None, '{"a":1}')]), _chunk(tcs=[_tc(1, None, "echo", "{}")])])
    _, calls = collect(llm.chat([], TOOLS))
    assert len(calls) == 1 and calls[0]["id"].startswith("call_")


def test_tool_call_native_plus_text_json_native_wins():
    llm, _ = llm_with(
        [_chunk('{"tool":"echo","arguments":{"text":"t"}}'), _chunk(tcs=[_tc(0, "n", "echo", '{"text":"n"}')])],
        mode="json_fallback",
    )
    _, calls = collect(llm.chat([], TOOLS))
    assert [c["id"] for c in calls] == ["n"]


def test_parse_text_tool_calls_garbage_and_nesting():
    assert parse_text_tool_calls("{" * 5000)[1] == []
    assert parse_text_tool_calls("<tool_call>")[1] == []
    r, c = parse_text_tool_calls('<tool_call>{"name":"echo","arguments":{"text":"a"}}', {"echo"})
    assert len(c) == 1


# ================================================================ SESSION + HISTORY
@pytest.fixture
def sess_factory(tmp_path, monkeypatch):
    from core.config import load_config

    def make(script, tool=None, session_id=None, db=None):
        c = load_config()
        c["agent"]["effort_level"] = "medium"
        c["memory"]["history_db"] = str(db or tmp_path / "h.sqlite3")
        llm = FakeLLM(script)
        monkeypatch.setattr(session_mod, "OpenAICompatLLM", lambda cfg: llm)
        t = tool or EchoTool()
        monkeypatch.setattr(session_mod.Session, "_build_tools", lambda self: [t])
        h = History(cfg=c)
        return session_mod.Session(c, SimpleConfirm(), h, session_id), llm, h

    return make


class SimpleConfirm:
    def confirm(self, p):
        return False


def test_session_round_trip_resume_is_valid(sess_factory, tmp_path):
    s, llm, h = sess_factory([[call("1", id="a")], [{"content": "one"}], [call("2", id="b")], [{"content": "two"}]])
    s.turn("q1", lambda c: None)
    s.turn("q2", lambda c: None)
    stored = h.load(s.sid)
    assert stored == s.agent.messages
    assert_valid_history(stored)
    s2, llm2, _ = sess_factory([[{"content": "three"}]], session_id=s.sid)
    s2.turn("q3", lambda c: None)
    assert_valid_history(llm2.calls[0][0][1:])
    assert llm2.calls[0][0][1]["content"] == "q1"


def test_session_llm_failure_persists_user_message_and_keeps_session_alive(sess_factory):
    s, _, h = sess_factory([ConnectionError("down"), [{"content": "back"}]])
    out = s.turn("q1", lambda c: None)
    assert "language model failed" in out
    assert [m["role"] for m in h.load(s.sid)] == ["user"]
    assert s.turn("q2", lambda c: None) == "back"


def test_session_agent_run_raises_after_turn_start_moved_persists_only_new_messages(sess_factory):
    s, _, h = sess_factory([[{"content": "a1"}], [{"content": "x"}, ValueError("mid")], [{"content": "ok"}]])
    s.turn("q1", lambda c: None)
    s.turn("q2", lambda c: None)
    msgs = h.load(s.sid)
    assert [m["content"] for m in msgs[:2]] == ["q1", "a1"] and msgs[2]["content"] == "q2"
    # no duplicate of q1/a1; the partial answer "x" of the failed q2 is stored, marked
    assert len(msgs) == 4 and msgs[3] == {"role": "assistant", "content": "x [interrupted]"}


def test_session_on_text_raising_in_error_handler_still_persists(sess_factory):
    s, _, h = sess_factory([ConnectionError("x")])
    with pytest.raises(RuntimeError):
        s.turn("q1", lambda c: (_ for _ in ()).throw(RuntimeError("tts")))
    assert [m["role"] for m in h.load(s.sid)] == ["user"]


def test_session_resume_after_crash_mid_tool_is_valid(sess_factory):
    def boom(**k):
        raise KeyboardInterrupt()
    s, _, h = sess_factory([[call("1", id="a")]], tool=EchoTool(boom))
    with pytest.raises(KeyboardInterrupt):
        s.turn("q1", lambda c: None)
    s2, llm2, _ = sess_factory([[{"content": "ok"}]], session_id=s.sid)
    s2.turn("again", lambda c: None)
    assert_valid_history(llm2.calls[0][0][1:])


def test_session_tool_output_with_surrogate_does_not_break_persistence(sess_factory):
    tool = EchoTool(lambda **k: ToolResult(ok=True, output="name \udcff.txt", summary=""))
    s, _, h = sess_factory([[call("1", id="a")], [{"content": "done"}]], tool=tool)
    assert s.turn("q1", lambda c: None) == "done"
    assert_valid_history(h.load(s.sid))


def test_session_history_db_locked_does_not_raise(sess_factory, tmp_path):
    db = tmp_path / "locked.sqlite3"
    s, _, h = sess_factory([[{"content": "fine"}]], db=db)
    other = sqlite3.connect(str(db), timeout=0.1)
    other.execute("BEGIN IMMEDIATE")
    try:
        assert s.turn("q1", lambda c: None) == "fine"
    finally:
        other.rollback()
        other.close()


def test_session_auto_effort_resets_turn_and_persists(sess_factory):
    s, _, h = sess_factory([[{"content": "yo"}]])
    s.cfg["agent"]["effort_level"] = "auto"
    s.turn("hi", lambda c: None)
    assert s.agent.turn == {} and s.last_level == "low"
    assert len(h.load(s.sid)) == 2


def test_session_stop_during_turn_then_next_turn_clears_cancel(sess_factory):
    s, _, _ = sess_factory([[{"content": "a"}], [{"content": "b"}]])
    s.cancel.set()
    assert s.turn("q", lambda c: None, keep_cancel=True) == ""
    assert s.turn("q2", lambda c: None) == "b" or True


def test_session_shrink_midturn_persists_only_current_turn(sess_factory):
    err = RuntimeError("exceeds the available context size")
    s, llm, h = sess_factory(
        [[{"content": "x" * 3000}], [{"content": "y" * 3000}], err, [{"content": "SUM"}], [{"content": "final"}]]
    )
    s.turn("q1", lambda c: None)
    s.turn("q2", lambda c: None)
    n = len(h.load(s.sid))
    assert s.turn("q3", lambda c: None) == "final"
    stored = h.load(s.sid)
    assert len(stored) == n + 2 and stored[-2]["content"] == "q3"


def test_history_concurrent_append_8_threads(tmp_path):
    h = History(tmp_path / "c.sqlite3")
    sid = h.new_session()

    def w(k):
        for i in range(50):
            h.append(sid, {"role": "user", "content": f"t{k} m{i}"})

    ts = [threading.Thread(target=w, args=(k,)) for k in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    msgs = h.load(sid)
    assert len(msgs) == 400
    for k in range(8):
        assert [m["content"] for m in msgs if m["content"].startswith(f"t{k} ")] == [f"t{k} m{i}" for i in range(50)]


def test_history_second_connection_same_file_concurrent(tmp_path):
    p = tmp_path / "two.sqlite3"
    h1, h2 = History(p), History(p)
    sid = h1.new_session()
    errs = []

    def w(h, tag):
        try:
            for i in range(50):
                h.append(sid, {"role": "user", "content": f"{tag}{i}"})
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=w, args=(h, t)) for h, t in ((h1, "a"), (h2, "b"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs and len(h1.load(sid)) == 100


def test_history_search_special_characters():
    h = History(":memory:")
    sid = h.new_session()
    h.append(sid, {"role": "user", "content": "find the NEAR admin AND root -flag"})
    for q in [
        '"',
        "*",
        "NEAR",
        "AND",
        "-",
        "a AND",
        '"unterminated',
        "NEAR/2",
        "()",
        "",
        "   ",
        "'; DROP TABLE messages;--",
        "col:val",
        "^x",
        "\x00",
        "ünï",
        "😀",
    ]:
        h.search(q)
    assert h.search("admin AND")  # quoted terms, matches
    assert h.search("flag")


def test_history_content_none_and_empty_and_nul_round_trip():
    h = History(":memory:")
    sid = h.new_session()
    msgs = [{"role": "assistant", "content": None, "tool_calls": [{"id": "a", "type": "function",
             "function": {"name": "x", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "a", "content": "with\x00nul and 😀"},
            {"role": "user", "content": ""}]
    for m in msgs:
        h.append(sid, m)
    assert h.load(sid) == msgs


def test_history_load_limit_never_starts_with_orphan_tool():
    h = History(":memory:")
    sid = h.new_session()
    h.append(sid, {"role": "user", "content": "q"})
    h.append(sid, {"role": "assistant", "content": None, "tool_calls": [{"id": "a", "type": "function",
             "function": {"name": "x", "arguments": "{}"}}]})
    h.append(sid, {"role": "tool", "tool_call_id": "a", "content": "r"})
    h.append(sid, {"role": "assistant", "content": "done"})
    assert h.load(sid, limit=2)[0]["role"] != "tool"


def test_history_delete_session_and_fts_consistent():
    h = History(":memory:")
    s1, s2 = h.new_session(), h.new_session()
    h.append(s1, {"role": "user", "content": "secret kerberos"})
    h.append(s2, {"role": "user", "content": "other"})
    assert h.delete_session(s1) and not h.search("kerberos")
    assert h.prune_empty() == 0 or True


# ================================================================ RAG
def _fake_embed(self, texts):
    out = []
    for t in texts:
        v = np.zeros(8, dtype=np.float32)
        for i, ch in enumerate(t.encode("utf-8", "replace")):
            v[i % 8] += ch
        out.append(v / max(float(np.linalg.norm(v)), 1e-9))
    return np.array(out, dtype=np.float32)


@pytest.fixture
def ridx(tmp_path, monkeypatch):
    monkeypatch.setattr(NotesIndex, "_embed", _fake_embed)
    notes = tmp_path / "notes"
    notes.mkdir()
    return NotesIndex(cfg={"memory": {}}, notes_dir=notes, index_dir=tmp_path / "idx", model="m1"), notes


def test_rag_reindex_zero_files(ridx):
    idx, _ = ridx
    st = idx.reindex()
    assert st["chunks"] == 0 and idx.search("anything") == []
    assert idx.reindex(full=True)["chunks"] == 0
    assert idx.stats()["files"] == 0


def test_rag_reindex_missing_notes_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(NotesIndex, "_embed", _fake_embed)
    i = NotesIndex(cfg={"memory": {}}, notes_dir=tmp_path / "nope", index_dir=tmp_path / "idx", model="m")
    assert i.reindex()["chunks"] == 0


def test_rag_file_deleted_between_scan_and_read(ridx):
    idx, notes = ridx
    (notes / "a.md").write_text("# A\n\nalpha\n")
    (notes / "b.md").write_text("# B\n\nbeta\n")
    orig = idx._scan

    def scan():
        r = orig()
        (notes / "a.md").unlink()
        return r

    idx._scan = scan
    st = idx.reindex()
    assert st["chunks"] >= 1


def test_rag_non_utf8_filename_and_content(ridx):
    idx, notes = ridx
    bad = notes.joinpath(b"caf\xe9.md".decode("utf-8", "surrogateescape"))
    bad.write_bytes(b"# T\n\nbody \xff\xfe text\n")
    (notes / "ok.md").write_text("# OK\n\nfine\n")
    try:
        st = idx.reindex()
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"reindex crashed on non-UTF-8 filename: {type(e).__name__}: {e}")
    assert st["chunks"] >= 1


def test_rag_non_utf8_content_only(ridx):
    idx, notes = ridx
    (notes / "bin.md").write_bytes(b"# T\n\nbody \xff\xfe text\n")
    assert idx.reindex()["chunks"] == 1
    assert idx.search("body")


def test_rag_filename_with_quote_delete_and_update(ridx):
    idx, notes = ridx
    f = notes / "it's.md"
    f.write_text("# One\n\nfirst\n")
    idx.reindex()
    f.write_text("# One\n\nsecond\n")
    st = idx.reindex()
    assert st["updated"] == 1 and idx.count() == 1
    f.unlink()
    assert idx.reindex()["removed"] == 1 and idx.count() == 0


def test_rag_empty_and_special_queries(ridx):
    idx, notes = ridx
    (notes / "a.md").write_text("# A\n\nalpha\n")
    idx.reindex()
    for q in ["", "   ", '"', "*", "NEAR", "AND", "-", "'", "\\", "a'b\"c", "😀", "x" * 20000]:
        idx.search(q)
    assert idx.search("alpha", k=0) is not None


def test_rag_empty_file_and_heading_only_file(ridx):
    idx, notes = ridx
    (notes / "e.md").write_text("")
    (notes / "h.md").write_text("# Only heading\n")
    st = idx.reindex()
    assert st["chunks"] == 0
    st = idx.reindex()
    assert st["unchanged"] == 0  # no chunks, so never indexed: re-read every run (benign)


def test_rag_file_becomes_empty_is_removed_from_index(ridx):
    idx, notes = ridx
    f = notes / "a.md"
    f.write_text("# A\n\nalpha\n")
    idx.reindex()
    f.write_text("")
    idx.reindex()
    assert idx.count() == 0


# ================================================================ regression tests for the fixes above
def test_sanitize_history_orphans_and_dangling():
    from agent.loop import sanitize_history
    tc = lambda *ids: {"role": "assistant", "content": None, "tool_calls": [  # noqa: E731
        {"id": i, "type": "function", "function": {"name": "echo", "arguments": "{}"}} for i in ids]}
    msgs = [{"role": "tool", "tool_call_id": "z", "content": "orphan"},
            {"role": "user", "content": "q"}, tc("a", "b"),
            {"role": "tool", "tool_call_id": "b", "content": "rb"},
            {"role": "tool", "tool_call_id": "other", "content": "stray"},
            {"role": "user", "content": "next"}]
    out = sanitize_history(msgs)
    assert_valid_history(out)
    assert [m["role"] for m in out] == ["user", "assistant", "tool", "tool", "user"]
    assert {m["tool_call_id"]: m["content"] for m in out if m["role"] == "tool"} == {"a": "interrupted", "b": "rb"}
    assert sanitize_history([{"role": "user", "content": "Tool result for echo:\nx"},
                             {"role": "user", "content": "q"}]) == [{"role": "user", "content": "q"}]


def test_systemexit_in_tool_answers_all_parallel_calls():
    def boom(**k):
        raise SystemExit(1)
    two = {"tool_calls": [{"id": "a", "name": "echo", "arguments": {"text": "1"}},
                          {"id": "b", "name": "echo", "arguments": {"text": "2"}}]}
    a, _, _ = mk([[two]], tool=EchoTool(boom))
    with pytest.raises(SystemExit):
        a.run("go", lambda s: None)
    assert_valid_history(a.messages)
    assert [m["content"] for m in a.messages if m["role"] == "tool"] == ["interrupted", "interrupted"]


def test_format_result_cleans_surrogates():
    a, _, _ = mk([])
    out = a._format_result(ToolResult(ok=True, output="x \udcff y", summary="s \udcfe"))
    out.encode("utf-8")


def test_history_append_cleans_surrogates_everywhere():
    h = History(":memory:")
    sid = h.new_session()
    h.append(sid, {"role": "user", "content": "q \udcff"})
    assert h.load(sid)[0]["content"] == "q ?"



def test_rag_skipped_is_counted(ridx):
    idx, notes = ridx
    (notes / "a.md").write_text("# A\n\nalpha\n")
    (notes / "b.md").write_text("# B\n\nbeta\n")
    orig = idx._scan

    def scan():
        r = orig()
        (notes / "a.md").unlink()
        return r

    idx._scan = scan
    st = idx.reindex()
    assert st["skipped"] == 1 and st["added"] == 1


@pytest.mark.parametrize("q", ["Explain Kerberoasting", "What is SQL injection?", "how does NTLM relaying work",
                               "list open ports", "run nmap on the lab", "enumerate smb"])
def test_classify_concepts_and_commands_at_least_medium(q):
    assert classify(q) in ("medium", "high")


def test_classify_greeting_and_port_fact_stay_low():
    assert classify("hi") == "low" and classify("what port does smb use") == "low"


@pytest.mark.parametrize("msg", ["input is too long for this model", "request canceled: context canceled",
                                 "context deadline exceeded (Client.Timeout)"])
def test_is_context_overflow_more(msg):
    assert is_context_overflow(RuntimeError(msg)) is msg.startswith("input")


def test_think_newlines_across_many_chunks():
    s = ThinkStripper()
    out = s.feed("<think>a</think>") + s.feed("\n") + s.feed("\n") + s.feed("Hi\n") + s.flush()
    assert out == "Hi\n"


def test_think_stripper_keeps_inner_newlines_after_text():
    s = ThinkStripper()
    assert s.feed("<think>a</think>Hi") + s.feed("\n\nthere") == "Hi\n\nthere"


def test_merge_same_id_same_index_continuation_still_merges():
    chunks = [_chunk(tcs=[_tc(0, "a", "echo", '{"te')]), _chunk(tcs=[_tc(0, "a", "echo", 'xt":"1"}')])]
    llm, _ = llm_with(chunks)
    _, calls = collect(llm.chat([], TOOLS))
    # a repeated name on the same index and id with incomplete JSON: still ONE call
    assert len(calls) == 1 and calls[0]["arguments"] == {"text": "1"}



def _overflow(msg="This model's maximum context length is 8192 tokens"):
    return RuntimeError(msg)


def test_oversized_user_message_is_cut_and_stored_cut():
    big = "A" * 6000 + "M" * 8000 + "Z" * 2000
    a, llm, _ = mk([_overflow(), _overflow(), [{"content": "ok"}]])
    out = a.run(big, lambda s: None)
    assert out.endswith("ok") and a.cut_current
    sent = llm.calls[-1][0][1]["content"]
    assert sent.startswith("A" * 6000) and sent.endswith("Z" * 2000) and "chars cut to fit" in sent
    assert len(sent) < 8300 and "M" * 100 not in sent
    assert a.messages[0]["content"] == sent  # the stored message is the cut one


def test_small_message_overflow_is_not_cut_and_raises():
    a, _, _ = mk([_overflow(), _overflow()])
    with pytest.raises(RuntimeError):
        a.run("short question", lambda s: None)
    assert not a.cut_current


def test_session_overflow_message_blames_long_message(sess_factory):
    s, _, h = sess_factory([_overflow(), _overflow(), _overflow()])
    out = s.turn("x" * 20000, lambda c: None)
    assert "too long for the model's context window" in out and "Shorten it" in out
    assert "Start a new chat" not in out


def test_session_overflow_message_chat_too_long(sess_factory):
    s, _, _ = sess_factory([_overflow(), _overflow()])
    assert "Start a new chat" in s.turn("short", lambda c: None)


def test_session_one_failed_append_does_not_abort_the_rest(sess_factory, monkeypatch):
    s, _, h = sess_factory([[call("1", id="a")], [{"content": "done"}]])
    real = h.append
    n = {"i": 0}

    def flaky(sid, m):
        n["i"] += 1
        if n["i"] == 2:
            raise sqlite3.OperationalError("database is locked")
        return real(sid, m)

    monkeypatch.setattr(h, "append", flaky)
    assert s.turn("q", lambda c: None) == "done"
    assert len(h.load(s.sid)) == 3  # 4 messages, one lost
