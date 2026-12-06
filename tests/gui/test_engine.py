"""Engine tests: pure Python, no Qt, no Ollama, no audio."""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from core.config import load_config
from gui.engine import Engine, EngineBusy, GuiConfirmer
from memory.history import History


class FakeAgent:
    def __init__(self):
        self.tools = {}
        self.messages = []


class FakeSession:
    instances: list = []

    def __init__(self, cfg, confirmer, history, sid):
        self.cfg, self.confirmer, self.history = cfg, confirmer, history
        self.sid = sid or history.new_session()
        self.agent = FakeAgent()
        self.cancel = threading.Event()
        self.stopped = False
        self.release = threading.Event()
        self.release.set()
        FakeSession.instances.append(self)

    def turn(self, text, on_text, keep_cancel=False):
        for c in ("Hel", "lo ", text):
            on_text(c)
        self.release.wait(5)
        return "Hello " + text

    def stop(self):
        self.stopped = True
        self.cancel.set()
        self.release.set()


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def engine(cfg):
    FakeSession.instances.clear()
    return Engine(cfg, history=History(":memory:"), session_factory=FakeSession)


def fill(history, title_text, reply="ok"):
    sid = history.new_session()
    history.append(sid, {"role": "user", "content": title_text})
    history.append(sid, {"role": "assistant", "content": reply})
    time.sleep(0.01)
    return sid


# ---------------------------------------------------------------- confirmer
def run_confirm(c: GuiConfirmer) -> list:
    out: list = []
    t = threading.Thread(target=lambda: out.append(c.confirm("rm -rf /?")))
    t.start()
    return out, t


@pytest.mark.parametrize("answer,expected", [("confirm", True), ("  Confirm \n", True), ("yes", False),
                                             ("confirm now", False), ("", False), (None, False)])
def test_confirmer_exact_word(answer, expected):
    c = GuiConfirmer(timeout_s=5)
    seen = []
    c.set_handler(lambda prompt, reply: (seen.append(prompt), reply(answer)))
    assert c.confirm("danger") is expected
    assert seen == ["danger"]


def test_confirmer_blocks_until_ui_answers():
    c = GuiConfirmer(timeout_s=5)
    replies = []
    c.set_handler(lambda prompt, reply: replies.append(reply))
    out, t = run_confirm(c)
    time.sleep(0.1)
    assert t.is_alive() and not out
    replies[0]("confirm")
    t.join(2)
    assert out == [True]


def test_confirmer_timeout_denies():
    c = GuiConfirmer(timeout_s=0.1)
    c.set_handler(lambda prompt, reply: None)
    assert c.confirm("x") is False


def test_confirmer_no_handler_and_broken_handler_deny():
    assert GuiConfirmer(timeout_s=0.1).confirm("x") is False
    c = GuiConfirmer(timeout_s=0.1)
    c.set_handler(lambda p, r: 1 / 0)
    assert c.confirm("x") is False


def test_confirmer_cancel_pending_denies():
    c = GuiConfirmer(timeout_s=5)
    c.set_handler(lambda prompt, reply: None)
    out, t = run_confirm(c)
    time.sleep(0.1)
    c.cancel_pending()
    t.join(2)
    assert out == [False]


def test_confirmer_late_reply_ignored():
    c = GuiConfirmer(timeout_s=0.1)
    holder = []
    c.set_handler(lambda p, r: holder.append(r))
    assert c.confirm("x") is False
    holder[0]("confirm")  # late: must not raise or matter


# ---------------------------------------------------------------- sessions
def test_search_sessions_groups_and_orders(engine):
    h = engine.history
    a = fill(h, "scan the dvwa host", "nmap found port 80 open")
    b = fill(h, "explain kerberoasting", "kerberoasting abuses SPNs. dvwa unrelated")
    c = fill(h, "write a report", "done")
    # 'dvwa' is in a's title and its content, and in b's reply only
    res = engine.search_sessions("dvwa")
    ids = [r["id"] for r in res]
    assert ids == [b, a]  # newest first, one row per session
    assert c not in ids
    assert all(r["snippet"] is None or isinstance(r["snippet"], str) for r in res)
    # title-only match (no fts term in messages besides title text) still works with empty-ish query
    assert [r["id"] for r in engine.search_sessions("REPORT")] == [c]


def test_search_empty_query_lists_all_and_hides_empty_sessions(engine):
    fill(engine.history, "one")
    fill(engine.history, "two")
    empty = engine.history.new_session()
    ids = [r["id"] for r in engine.search_sessions("")]
    assert empty not in ids and len(ids) == 3  # two chats + the current (empty) session
    assert engine.session_id in ids
    assert engine.search_sessions("nomatchzzz") == []


def test_open_session_loads_history_and_load_messages(engine):
    h = engine.history
    sid = h.new_session()
    h.append(sid, {"role": "user", "content": "scan 10.0.0.1"})
    h.append(
        sid,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "1",
                    "type": "function",
                    "function": {"name": "nmap_scan", "arguments": json.dumps({"target": "10.0.0.1"})},
                }
            ],
        },
    )
    h.append(sid, {"role": "tool", "tool_call_id": "1", "content": "ok: True"})
    h.append(sid, {"role": "user", "content": "[system note] Summarize"})
    h.append(sid, {"role": "assistant", "content": "Port 22 open."})
    msgs = engine.load_messages(sid)
    assert [m["role"] for m in msgs] == ["user", "tool", "assistant"]
    assert msgs[1]["text"] == "nmap_scan(target=10.0.0.1)"
    assert engine.open_session(sid) == sid
    assert FakeSession.instances[-1].sid == sid


def test_new_session_changes_id(engine):
    first = engine.session_id
    assert engine.new_session() != first


def test_set_model_keeps_session_id(engine):
    sid = engine.session_id
    old = engine.session
    assert engine.set_model("sentinel-ft-heretic") == "sentinel-ft-heretic"
    assert engine.session is not old
    assert engine.session_id == sid
    assert engine.model == "sentinel-ft-heretic"
    assert engine.session.cfg["llm"]["model"] == "sentinel-ft-heretic"


# ---------------------------------------------------------------- turns
def test_send_streams_and_calls_done(engine):
    chunks, done = [], threading.Event()
    result = []
    engine.send("hi", chunks.append, lambda r: (result.append(r), done.set()))
    assert done.wait(3)
    assert "".join(chunks) == "Hello hi" and result == ["Hello hi"]
    assert not engine.busy


def test_send_while_busy_and_stop(engine):
    engine.session.release.clear()
    done = threading.Event()
    engine.send("one", lambda c: None, lambda r: done.set())
    assert engine.busy
    with pytest.raises(EngineBusy):
        engine.send("two", lambda c: None, lambda r: None)
    with pytest.raises(EngineBusy):
        engine.set_model("x")
    engine.stop()
    assert engine.session.stopped
    assert done.wait(3) and not engine.busy


def test_send_reports_crash_via_on_done(engine):
    def boom(text, on_text, **kw):
        raise RuntimeError("kaput")
    engine.session.turn = boom
    chunks, done, res = [], threading.Event(), []
    engine.send("x", chunks.append, lambda r: (res.append(r), done.set()))
    assert done.wait(3)
    assert res == [None] and "kaput" in "".join(chunks)


# ---------------------------------------------------------------- audit / scope / models / notes
def test_audit_and_scope_helpers(cfg, tmp_path):
    log = tmp_path / "audit.jsonl"
    log.write_text("\n".join([
        json.dumps({"timestamp": "2026-11-20T10:00:00+00:00", "tool": "nmap_scan", "args": {"target": "172.30.0.10"},
                    "risk": "network_active", "scope_decision": "in_scope", "confirmed": None, "exit_code": 0}),
        "not json",
        json.dumps({"timestamp": "2026-11-20T10:05:00+00:00", "tool": "nmap_scan", "args": {"target": "8.8.8.8"},
                    "risk": "network_active", "scope_decision": "blocked: out of scope", "exit_code": None}),
    ]) + "\n")
    scope = tmp_path / "scope.yaml"
    scope.write_text("engagement: test\n")
    c = json.loads(json.dumps(cfg))
    c["tools"]["audit_log"] = str(log)
    c["tools"]["scope_file"] = str(scope)
    e = Engine(c, history=History(":memory:"), session_factory=FakeSession)
    rows = e.audit_entries()
    assert [r["status"] for r in rows] == ["ok", "BLOCKED"]
    assert rows[0]["tool"] == "nmap_scan" and "172.30.0.10" in rows[0]["target"]
    assert e.scope_text() == "engagement: test\n"
    scope.unlink()
    assert "Cannot read" in e.scope_text()


class FakeResp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def test_list_models_ok_and_fallback(cfg):
    seen = {}

    def get(url, timeout):
        seen["url"] = url
        return FakeResp({"models": [{"name": "b:1"}, {"name": "a:1"}]})

    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_get=get)
    names, ok = e.list_models()
    assert ok and seen["url"] == "http://127.0.0.1:11434/api/tags"
    assert e.model in names and "a:1" in names

    def down(url, timeout):
        raise ConnectionError("no")

    e2 = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_get=down)
    assert e2.list_models() == ([e2.model], False)


def test_search_notes_uses_index(engine):
    class H:
        citation, score, snippet, path = "a.md#x (lines 1-2)", 0.9, " body ", "a.md"

    class Idx:
        def count(self): return 3
        def search(self, q, k=None): return [H()]
        def reindex(self, full=False): return {"added": 1}

    engine._index = Idx()
    assert engine.search_notes("kerb")[0]["snippet"] == "body"
    assert engine.search_notes("  ") == []
    assert engine.reindex_notes() == {"added": 1}


def test_tool_events_and_state(engine):
    class T:
        name = "echo"
        schema = {}
        risk = "read"
        def run(self, **kw): return "r"

    from agent.loop import Agent

    events, states = [], []
    engine.on_tool = lambda ph, n, a: events.append((ph, n))
    engine.on_state = states.append
    agent = Agent(None, [T()], engine.cfg, system_prompt="SYS")
    engine._factory = lambda *a: SimpleNamespace(sid=engine.session_id, agent=agent, cancel=threading.Event())
    engine._build_session(engine.session_id)
    assert agent.on_tool is not None  # the engine observes the new session's agent
    assert agent._execute({"name": "echo", "arguments": {"a": 1}}).endswith("r")
    assert events == [("start", "echo"), ("end", "echo")]
    assert states == ["tool", "thinking"]


# ---- voice mode (fake listener, no audio)
class FakeListener:
    instances: list = []

    def __init__(self, cfg, **kw):
        import queue as _q
        self.use_ptt = True
        self.last_text = None
        self.q = _q.Queue()
        FakeListener.instances.append(self)

    def utterances(self):
        while True:
            txt = self.q.get()
            if txt is None:
                return
            self.last_text = txt
            yield txt

    def close(self):
        self.q.put(None)

    def ptt_start(self): ...
    def ptt_stop(self): ...


@pytest.fixture
def voice_engine(engine, monkeypatch):
    import voice.listener
    FakeListener.instances.clear()
    monkeypatch.setattr(voice.listener, "Listener", FakeListener)
    engine._stt = object()  # skip the Whisper load
    monkeypatch.setattr(engine, "set_speak", lambda on: None)
    return engine


def _wait(cond, t=5.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_voice_restart_keeps_new_dispatcher(voice_engine):
    eng = voice_engine
    got: list[str] = []
    eng.start_voice(got.append)
    assert _wait(lambda: eng.voice_ready)
    eng.stop_voice()
    eng.start_voice(got.append)  # old thread ends after this; it must not end the new dispatcher
    assert _wait(lambda: len(FakeListener.instances) == 2 and eng.voice_ready)
    time.sleep(0.2)
    FakeListener.instances[1].q.put("scan the lab")
    assert _wait(lambda: got == ["scan the lab"])
    eng.stop_voice()


def test_voice_ready_false_until_listener_runs(voice_engine):
    assert not voice_engine.voice_ready
    voice_engine.start_voice(lambda t: None)
    assert _wait(lambda: voice_engine.voice_ready)
    voice_engine.stop_voice()
    assert not voice_engine.voice_ready


def test_set_mode_keeps_session_and_validates(engine):
    sid = engine.session_id
    assert engine.set_mode("kali") == "kali" and engine.mode == "kali"
    assert engine.session_id == sid
    with pytest.raises(ValueError):
        engine.set_mode("nope")
    assert engine.set_mode("regular") == "regular" and engine.session_id == sid


def test_delete_session_removes_messages_and_search_hits(engine):
    other = fill(engine.history, "kerberoast secret words")
    assert engine.history.search("kerberoast")
    cur = engine.session_id
    assert engine.delete_session(other) == cur  # deleting another chat keeps the open one
    assert engine.history.load(other) == [] and not engine.history.search("kerberoast")
    assert all(r["id"] != other for r in engine.search_sessions(""))


def test_delete_open_session_opens_new_one(engine):
    cur = engine.session_id
    new = engine.delete_session(cur)
    assert new != cur and engine.session_id == new


def test_empty_sessions_are_pruned_at_start(cfg):
    h = History(":memory:")
    old_empty = h.new_session()
    kept = h.new_session()
    h.append(kept, {"role": "user", "content": "hi"})
    e = Engine(cfg, history=h, session_factory=FakeSession)
    ids = {s["id"] for s in h.list_sessions()}
    assert old_empty not in ids and kept in ids and e.session_id in ids


def test_leaving_an_empty_chat_deletes_it(engine):
    first = engine.session_id
    second = engine.new_session()
    ids = {s["id"] for s in engine.history.list_sessions()}
    assert first not in ids and second in ids
    engine.history.append(second, {"role": "user", "content": "keep me"})
    third = engine.new_session()
    ids = {s["id"] for s in engine.history.list_sessions()}
    assert second in ids and third in ids


def test_model_switch_keeps_empty_open_chat(engine):
    sid = engine.session_id
    engine.set_model("sentinel-ft-heretic")
    assert engine.session_id == sid
    assert sid in {s["id"] for s in engine.history.list_sessions()}


class RecTTS:
    def __init__(self):
        self.acks: list[bool] = []

    def speak_stream(self, chunks, ack=False):
        self.acks.append(ack)
        for _ in chunks:
            pass

    def stop(self):
        pass


def test_spoken_question_gets_ack_typed_does_not(voice_engine):
    eng = voice_engine
    tts = RecTTS()
    eng._tts, eng.speak_replies = tts, True
    done: list = []
    eng.send("typed question", lambda c: None, done.append)        # typed: no ack
    assert _wait(lambda: len(done) == 1)
    eng.start_voice(lambda t: eng.send(t, lambda c: None, done.append))
    assert _wait(lambda: eng.voice_ready)
    FakeListener.instances[-1].q.put("spoken question")
    assert _wait(lambda: len(done) == 2)
    eng.send("typed again", lambda c: None, done.append)           # the flag does not stay on
    assert _wait(lambda: len(done) == 3)
    assert tts.acks == [False, True, False]
    eng.stop_voice()


def test_kali_mode_refuses_other_models(engine):
    engine.set_mode("regular")
    engine.set_model("sentinel-ft")
    engine.set_mode("kali")
    assert engine.model == "sentinel-ft-heretic"
    with pytest.raises(ValueError):
        engine.set_model("sentinel-ft")
    assert engine.allowed_models() == ["sentinel-ft-heretic"]
    engine.set_mode("regular")
    assert engine.set_model("qwen3.5:9b") == "qwen3.5:9b"
    assert engine.model_label() == "Qwen 3.5 9B"


class _CfgEngine(dict):
    """Stands in for Engine in create_engine tests: is the cfg itself; records keep-warm."""
    def __init__(self, cfg, session_id=None):
        super().__init__(cfg)
        self.warm = False

    def start_keep_warm(self):
        self.warm = True


def test_create_engine_fits_model_to_mode(monkeypatch):
    import gui.engine as ge
    monkeypatch.setattr(ge, "Engine", _CfgEngine)
    cfg = ge.create_engine(model="sentinel-ft", mode="kali")
    assert cfg["llm"]["model"] == "sentinel-ft-heretic"
    cfg = ge.create_engine(model="sentinel-ft", mode="regular")
    assert cfg["llm"]["model"] == "sentinel-ft"


def test_lock_mode_keeps_kali(monkeypatch):
    import gui.engine as ge
    monkeypatch.setattr(ge, "Engine", _CfgEngine)
    real = ge.load_config

    def locked(path=None):
        c = real(path)
        c["agent"]["lock_mode"] = "kali"
        return c
    monkeypatch.setattr(ge, "load_config", locked)
    cfg = ge.create_engine(model="qwen3.5:9b", mode="regular")
    assert cfg["agent"]["mode"] == "kali" and cfg["llm"]["model"] == "sentinel-ft-heretic"


def test_locked_engine_refuses_regular(cfg):
    cfg["agent"]["lock_mode"] = "kali"
    cfg["agent"]["mode"] = "kali"
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession)
    with pytest.raises(ValueError):
        e.set_mode("regular")
    assert e.set_mode("kali") == "kali"


def test_rename_session(engine):
    sid = engine.session_id
    engine.history.append(sid, {"role": "user", "content": "first question"})
    assert engine.rename_session(sid, "  My   recon  notes ") == "My recon notes"
    assert {s["id"]: s["title"] for s in engine.history.list_sessions()}[sid] == "My recon notes"
    with pytest.raises(ValueError):
        engine.rename_session(sid, "   ")
    with pytest.raises(ValueError):
        engine.rename_session("nope", "x")


def test_delete_several_sessions(engine):
    h = engine.history
    keep, a, b = h.new_session(), h.new_session(), h.new_session()
    for s in (keep, a, b):
        h.append(s, {"role": "user", "content": "hi " + s})
    cur = engine.session_id
    h.append(cur, {"role": "user", "content": "open chat"})
    new = engine.delete_sessions([a, b, cur])
    ids = {s["id"] for s in h.list_sessions()}
    assert keep in ids and not ({a, b, cur} & ids)
    assert new != cur and engine.session_id == new


# ---------------------------------------------------------------- keep the model loaded
class _Post:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, url, json=None, timeout=None):
        self.calls.append((url, json))
        if self.fail:
            raise OSError("ollama down")


def test_warm_llm_loads_model_with_keep_alive(cfg):
    post = _Post()
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=post)
    e.warm_llm(wait=True)
    url, body = post.calls[-1]
    assert url.endswith("/api/generate") and "/v1" not in url
    assert body == {"model": e.model, "keep_alive": cfg["llm"].get("keep_alive") or "60m"}
    Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=_Post(fail=True)).warm_llm(
        wait=True
    )


def test_model_switch_unloads_old_and_warms_new(cfg):
    post = _Post()
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=post)
    e._keep_warm = True
    old = e.model
    new = next(c["name"] for c in cfg["llm"]["choices"] if c["name"] != old and "regular" in c["modes"])
    e.set_model(new)
    for _ in range(100):
        if len(post.calls) >= 2:
            break
        time.sleep(0.02)
    assert post.calls[0][1] == {"model": old, "keep_alive": 0}
    assert post.calls[1][1]["model"] == new


def test_no_warm_without_keep_warm(cfg):
    post = _Post()
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=post)
    new = next(c["name"] for c in cfg["llm"]["choices"] if c["name"] != e.model and "regular" in c["modes"])
    e.set_model(new)
    time.sleep(0.05)
    assert post.calls == []


def test_create_engine_starts_keep_warm(monkeypatch):
    import gui.engine as ge
    monkeypatch.setattr(ge, "Engine", _CfgEngine)
    assert ge.create_engine(model="sentinel-ft", mode="regular").warm is True


# ---------------------------------------------------------------- effort levels
def test_effort_per_model_and_session_rebuild(cfg):
    seen = []

    def factory(c, confirmer, history, sid):
        seen.append(c["agent"].get("effort_level"))
        return FakeSession(c, confirmer, history, sid)

    e = Engine(cfg, history=History(":memory:"), session_factory=factory)
    start = cfg["agent"]["effort"]["default"]
    assert e.effort == start and seen[-1] == start
    sid = e.session_id
    e.set_effort("low")
    assert e.effort == "low" and seen[-1] == "low" and e.session_id == sid
    first = e.model
    other = next(c["name"] for c in cfg["llm"]["choices"] if c["name"] != first and "regular" in c["modes"])
    e.set_model(other)
    assert e.effort == start                       # each model keeps its own level
    e.set_effort("high")
    e.set_model(first)
    assert e.effort == "low" and seen[-1] == "low"
    with pytest.raises(ValueError):
        e.set_effort("max")


def test_create_engine_effort_default(monkeypatch):
    import gui.engine as ge
    monkeypatch.setattr(ge, "Engine", _CfgEngine)
    assert ge.create_engine(model="sentinel-ft", mode="regular", effort="high")["agent"]["effort"]["default"] == "high"


def test_warm_llm_prefills_real_prompt(cfg):
    post = _Post()
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=post)

    class A:  # what the real Agent exposes
        schemas = [{"type": "function", "function": {"name": "echo"}}]
        fallback = False
        cfg = e.cfg

        def request_messages(self):
            return [{"role": "system", "content": "SYS"}]
    e.session.agent = A()
    e.warm_llm(wait=True)
    url, body = post.calls[-1]
    assert url == cfg["llm"]["base_url"].rstrip("/") + "/chat/completions"
    assert body["messages"][0] == {"role": "system", "content": "SYS"} and body["max_tokens"] == 1
    want = next((c.get("prefill_filler_words") for c in cfg["llm"]["choices"]
                 if c["name"] == e.model and "prefill_filler_words" in c), cfg["llm"].get("prefill_filler_words", 1000))
    assert len(body["messages"][-1]["content"].split()) == (want or 1)   # 0 -> "hi"
    assert body["tools"] == A.schemas and body["model"] == e.model
    for k, v in (cfg["llm"].get("extra_body") or {}).items():
        assert body[k] == v
    cfg2 = dict(cfg, llm=dict(cfg["llm"], prefill=False))
    post2 = _Post()
    e2 = Engine(cfg2, history=History(":memory:"), session_factory=FakeSession, http_post=post2)
    e2.session.agent = A()
    e2.warm_llm(wait=True)
    assert all(not u.endswith("/chat/completions") for u, _ in post2.calls)


def test_keep_warm_refresh_does_not_prefill(cfg, monkeypatch):
    calls = []
    cfg = dict(cfg, llm=dict(cfg["llm"], keep_warm_every_s=0.01))
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=_Post())
    monkeypatch.setattr(e, "warm_llm", lambda **kw: calls.append(kw.get("prefill", True)))
    e.start_keep_warm()
    for _ in range(100):
        if len(calls) >= 3:
            break
        time.sleep(0.01)
    e.stop_keep_warm()
    assert calls[0] is True and all(p is False for p in calls[1:3])


def test_warm_events(cfg):
    seen = []
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=_Post())
    e.on_warm = seen.append
    e.warm_llm(wait=True, prefill=False)          # refresh: no status flash
    assert seen == [] and e.warm_state == "cold"
    e.warm_llm(wait=True, unload="other")         # load (with unload): reported
    assert seen == ["warming", "ready"] and e.warm_state == "ready"
    e2 = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=_Post(fail=True))
    e2.on_warm = seen.append
    e2.warm_llm(wait=True, unload="x")
    assert seen[-2:] == ["warming", "failed"]


def test_engine_compacts_long_chat_after_reply(cfg):
    done = threading.Event()
    e = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_post=_Post())

    class A:
        def __init__(self):
            self.calls = []

        def history_chars(self):
            return 10_000

        def compact(self, limit, keep):
            self.calls.append((limit, keep))
            done.set()
            return True
    e.session.agent = A()
    e._compact_later(e.session)
    assert done.wait(2) and e.session.agent.calls == [(cfg["agent"]["compact"]["max_history_chars"],
                                                        cfg["agent"]["compact"]["keep_turns"])]
    assert e._compact_idle.wait(2)
    e.cfg["agent"]["compact"]["enabled"] = False
    e._compact_later(e.session)
    assert len(e.session.agent.calls) == 1


def test_stop_during_summary_wait_skips_the_question(engine):
    # A Stop pressed while the last turns are still being summarized must not be lost.
    ran = []
    engine.session.turn = lambda text, on_text, **kw: ran.append(text) or "x"
    engine._compact_idle.clear()
    done, res = threading.Event(), []
    engine.send("q", lambda c: None, lambda r: (res.append(r), done.set()))
    engine.stop()
    engine._compact_idle.set()
    assert done.wait(3) and ran == [] and res == [""] and not engine.busy
