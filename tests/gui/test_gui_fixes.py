"""Regression tests for the GUI review fixes (turn-end race, plain-text tool cards, confirm dialogs, state file,
stop ordering, tool switches after reload_tools)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer  # noqa: E402

from core.config import load_config  # noqa: E402
from gui.engine import Engine, GuiConfirmer  # noqa: E402
from gui.state import GuiState  # noqa: E402
from gui.widgets import ToolCard  # noqa: E402
from memory.history import History  # noqa: E402
from tests.gui.test_app_smoke import FakeSession as AppFakeSession, app, pump, win  # noqa: E402,F401


# ---------------------------------------------------------------- G4 state file
def test_corrupt_state_is_backed_up_and_warned(tmp_path, caplog):
    f = tmp_path / "gui_state.json"
    f.write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="gui.state"):
        st = GuiState(f)
    baks = list(tmp_path.glob("gui_state.json.*.bak"))
    assert len(baks) == 1 and baks[0].read_text(encoding="utf-8") == "{not json"
    assert any("unreadable" in r.message for r in caplog.records)
    st.toggle_pin("a")  # the next save overwrites the corrupt file; the backup stays
    assert json.loads(f.read_text(encoding="utf-8"))["pinned"] == ["a"]
    assert baks[0].read_text(encoding="utf-8") == "{not json"


def test_malformed_chats_are_dropped(tmp_path):
    f = tmp_path / "gui_state.json"
    f.write_text(json.dumps({"pinned": ["x"], "chats": {"ok": {"mode": "kali", "model": "m"}, "bad": "str",
                                                         "worse": None, "list": [1]}}), encoding="utf-8")
    st = GuiState(f)
    assert st.data["chats"] == {"ok": {"mode": "kali", "model": "m"}}
    assert st.chat_info("bad") == {} and st.chat_info("ok")["mode"] == "kali"
    assert st.is_pinned("x")


def test_state_save_is_atomic_and_leaves_no_temp_files(tmp_path, monkeypatch):
    f = tmp_path / "gui_state.json"
    st = GuiState(f)
    calls = []
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append((a, b)), real_replace(a, b))[1])
    synced = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real_fsync(fd))[1])
    st.set_tool("nmap_scan", False)
    st.set_tool("nikto", False)
    assert len(calls) == 2 and len(synced) == 2
    assert all(b == f and a != f and a.parent == tmp_path for a, b in map(lambda p: (type(f)(p[0]), type(f)(p[1])), calls))
    assert json.loads(f.read_text(encoding="utf-8"))["tools_off"] == ["nmap_scan", "nikto"]
    assert [p.name for p in tmp_path.iterdir()] == ["gui_state.json"]


def test_state_save_error_is_logged_and_temp_removed(tmp_path, monkeypatch, caplog):
    st = GuiState(tmp_path / "gui_state.json")

    def boom(a, b):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with caplog.at_level(logging.WARNING, logger="gui.state"):
        st.toggle_pin("a")
    assert any("could not save" in r.message for r in caplog.records)
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------- G2 plain text tool cards
def test_tool_card_args_are_plain_text(app):
    evil = '<span style="font-size:1px">rm -rf /</span>'
    card = ToolCard("host_shell", evil, "#fff")
    from PySide6.QtCore import Qt
    assert card.args.textFormat() == Qt.PlainText
    tip = card.args.toolTip()
    assert tip.startswith("<qt>") and "<span" not in tip and "&lt;span" in tip
    card.resize(600, 40)
    card.show()
    app.processEvents()
    assert "<span" in card.args.text()  # shown literally


# ---------------------------------------------------------------- G1 turn end ordering
class _Sess:
    def __init__(self, cfg, confirmer, history, sid):
        self.sid = sid or history.new_session()
        self.agent = None
        self.cancel = threading.Event()

    def turn(self, text, on_text, keep_cancel=False):
        on_text("x")
        return "reply"

    def stop(self):
        self.cancel.set()


def test_on_done_runs_before_engine_goes_idle():
    eng = Engine(load_config(), history=History(":memory:"), session_factory=_Sess)
    seen = {}
    done = threading.Event()

    def on_done(reply):
        seen["busy"], seen["idle"] = eng.busy, eng._idle.is_set()
        done.set()

    eng.send("hi", lambda c: None, on_done)
    assert done.wait(5)
    assert seen == {"busy": True, "idle": False}
    assert eng._idle.wait(5) and not eng.busy


def test_stale_turn_events_are_ignored(app, win):
    """Turn 1's late on_done must not touch turn 2's bubble or the Send/Stop buttons."""
    AppFakeSession.gate.set()
    win.send_text("one")
    t1 = win._turn_id
    assert pump(app, lambda: not win.engine.busy and not win.stop_btn.isEnabled())
    win.send_text("two")  # turn 2 starts while a late event of turn 1 arrives
    t2 = win._turn_id
    assert t2 == t1 + 1
    AppFakeSession.gate.clear()
    win.stop_btn.setEnabled(True)
    bubble = win._assistant
    win._turn_text_signal(t1, "STALE")
    win._turn_done_signal(t1, "late reply")
    assert win._assistant is bubble and "STALE" not in win._turn_text
    assert win.stop_btn.isEnabled() and not win.send_btn.isEnabled()
    AppFakeSession.gate.set()
    assert pump(app, lambda: not win.engine.busy and not win.stop_btn.isEnabled())


# ---------------------------------------------------------------- G3 confirm dialogs
def test_confirmer_timeout_and_cancel_call_on_abort():
    c = GuiConfirmer(timeout_s=0.1)
    got = []
    c.on_abort = lambda reply, reason: got.append(reason)
    c.set_handler(lambda prompt, reply: None)
    assert c.confirm("x") is False
    assert got == ["timeout"]

    c2 = GuiConfirmer(timeout_s=5)
    got2 = []
    c2.on_abort = lambda reply, reason: got2.append(reason)
    c2.set_handler(lambda prompt, reply: None)
    out = []
    t = threading.Thread(target=lambda: out.append(c2.confirm("y")))
    t.start()
    time.sleep(0.1)
    c2.cancel_pending()
    t.join(2)
    assert out == [False] and got2 == ["cancelled"]


def test_confirmer_answered_does_not_abort():
    c = GuiConfirmer(timeout_s=5)
    got = []
    c.on_abort = lambda reply, reason: got.append(reason)
    c.set_handler(lambda prompt, reply: reply("confirm"))
    assert c.confirm("x") is True and got == []


def test_timeout_closes_dialog_and_tells_chat(app, win):
    win.engine.confirmer.timeout_s = 0.3
    opened = []
    orig = win.on_confirm
    win.on_confirm = lambda prompt, reply: (opened.append(prompt), orig(prompt, reply))[1]
    win.bridge.confirm.disconnect()
    win.bridge.confirm.connect(win.on_confirm)
    results = []
    t = threading.Thread(target=lambda: results.append(win.engine.confirmer.confirm("danger")))
    t.start()
    # the dialog runs a nested event loop; the timeout must close it
    assert pump(app, lambda: results == [False], timeout=8)
    t.join(2)
    assert opened == ["danger"] and not win._confirm_dialogs
    assert any(r == "error" and "timed out" in x for r, x in win.chat.texts())
    assert not win.engine._confirming


def test_stop_rejects_every_open_dialog(app, win):
    results = []
    threads = [threading.Thread(target=lambda n=n: results.append(win.engine.confirmer.confirm(f"d{n}")))
               for n in range(2)]
    seen = []

    def start_second():
        seen.append(len(win._confirm_dialogs))
        threads[1].start()

    def stop_all():
        seen.append(len(win._confirm_dialogs))
        win.stop()

    QTimer.singleShot(300, start_second)
    QTimer.singleShot(900, stop_all)
    threads[0].start()
    assert pump(app, lambda: len(results) == 2, timeout=8)
    for t in threads:
        t.join(2)
    assert seen == [1, 2]  # both dialogs were open at the same time
    assert results == [False, False]
    assert not win._confirm_dialogs and not win.engine._confirming
    assert any(r == "error" and "cancelled" in x for r, x in win.chat.texts())


# ---------------------------------------------------------------- G5 stop order
def test_stop_cancels_session_before_tts():
    eng = Engine(load_config(), history=History(":memory:"), session_factory=_Sess)
    order = []
    eng.session.stop = lambda: order.append("session")

    class T:
        def stop(self):
            order.append("tts")

    eng._tts = T()
    eng.confirmer.cancel_pending = lambda: order.append("confirm")
    eng.stop()
    assert order == ["confirm", "session", "tts"]


# ---------------------------------------------------------------- G6 tool switches after set_tools
class _Tool:
    def __init__(self, name):
        self.name, self.schema = name, {"type": "function", "function": {"name": name}}

    def run(self, **kw):
        return name_ok(self.name)


def name_ok(n):
    return n


class _ToolAgent:
    def __init__(self):
        self.tools = {n: _Tool(n) for n in ("a", "b")}
        self.schemas = [t.schema for t in self.tools.values()]

    def set_tools(self, tools):  # like Agent.set_tools: forgets the GUI's switches
        self.tools = {t.name: t for t in tools}
        self.schemas = [t.schema for t in tools]


class _ToolSess(_Sess):
    def __init__(self, *a):
        super().__init__(*a)
        self.agent = _ToolAgent()


def test_reload_tools_keeps_switches_and_observers():
    eng = Engine(load_config(), history=History(":memory:"), session_factory=_ToolSess)
    events = []
    eng.on_tool = lambda phase, name, args: events.append((phase, name))
    eng.set_tools_off({"b"})
    agent = eng.session.agent
    agent.set_tools([_Tool("a"), _Tool("b"), _Tool("c")])
    assert set(agent.tools) == {"a", "c"}
    assert [s["function"]["name"] for s in agent.schemas] == ["a", "c"]
    agent.tools["c"].run()
    assert ("start", "c") in events and ("end", "c") in events
