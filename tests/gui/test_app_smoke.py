"""GUI smoke tests: offscreen Qt, real Engine with a fake streaming Session. No Ollama, no audio."""
from __future__ import annotations

import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402

from core.config import load_config  # noqa: E402
from gui.app import ConfirmDialog, MainWindow, make_app  # noqa: E402
from gui.engine import Engine  # noqa: E402
from memory.history import History  # noqa: E402


class FakeAgent:
    tools: dict = {}


class FakeSession:
    gate = threading.Event()
    ask_confirm: str | None = None
    confirm_result: list = []

    def __init__(self, cfg, confirmer, history, sid):
        self.cfg, self.confirmer, self.history = cfg, confirmer, history
        self.sid = sid or history.new_session()
        self.agent = FakeAgent()
        self.cancel = threading.Event()

    def turn(self, text, on_text, keep_cancel=False):
        self.cancel.clear()
        self.history.append(self.sid, {"role": "user", "content": text})
        out = ""
        if FakeSession.ask_confirm:
            FakeSession.confirm_result.append(self.confirmer.confirm(FakeSession.ask_confirm))
        for c in ("Alpha ", "**beta** ", "gamma"):
            on_text(c)
            out += c
            FakeSession.gate.wait(5)
            if self.cancel.is_set():
                break
        self.history.append(self.sid, {"role": "assistant", "content": out})
        return out

    def stop(self):
        self.cancel.set()
        FakeSession.gate.set()


@pytest.fixture(scope="module")
def app():
    return make_app([])


def pump(app, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    app.processEvents()
    return cond()


@pytest.fixture
def win(app):
    FakeSession.gate = threading.Event()
    FakeSession.ask_confirm = None
    FakeSession.confirm_result = []
    cfg = load_config()

    class R:
        def raise_for_status(self): pass
        # names exactly as Ollama reports them (":latest" suffix)
        def json(self):
            return {"models": [{"name": n} for n in ("sentinel-ft:latest", "sentinel-ft-heretic:latest", "other")]}

    eng = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_get=lambda url, timeout: R())
    w = MainWindow(eng)
    w.show()
    yield w
    FakeSession.gate.set()
    w.close()
    app.processEvents()


def test_streaming_and_stop_button_state(app, win):
    assert not win.stop_btn.isEnabled() and win.send_btn.isEnabled()
    win.input.setPlainText("hello there")
    win.submit()
    assert win.stop_btn.isEnabled() and not win.send_btn.isEnabled()
    assert pump(app, lambda: win._assistant is not None and "Alpha" in win._assistant.raw)
    assert win.stop_btn.isEnabled()  # still running: gate is closed
    FakeSession.gate.set()
    assert pump(app, lambda: not win.engine.busy and not win.stop_btn.isEnabled())
    assert win.send_btn.isEnabled()
    texts = win.chat.texts()
    assert ("user", "hello there") in texts
    assert any(r == "assistant" and t == "Alpha **beta** gamma" for r, t in texts)
    assert pump(app, lambda: any(i.data(256) == win.engine.session_id for i in
                                 [win.sessions.item(n) for n in range(win.sessions.count())]))


def test_stop_button_aborts_turn(app, win):
    win.input.setPlainText("long one")
    win.submit()
    assert pump(app, lambda: win._assistant is not None and "Alpha" in win._assistant.raw)
    win.stop_btn.click()
    assert pump(app, lambda: not win.engine.busy and not win.stop_btn.isEnabled())
    assert not win.stop_btn.isEnabled() and win.send_btn.isEnabled()
    assert "gamma" not in win._turn_text


def test_enter_sends_shift_enter_newline(app, win):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    FakeSession.gate.set()
    win.input.setFocus()
    QTest.keyClicks(win.input, "line1")
    QTest.keyClick(win.input, Qt.Key_Return, Qt.ShiftModifier)
    QTest.keyClicks(win.input, "line2")
    assert win.input.toPlainText() == "line1\nline2"
    QTest.keyClick(win.input, Qt.Key_Return)
    assert pump(app, lambda: ("user", "line1\nline2") in win.chat.texts())


def test_confirm_dialog_flow(app, win):
    FakeSession.ask_confirm = "Run rm -rf /tmp/x ?"
    FakeSession.gate.set()
    seen = {}

    def answer():
        dlg = win._confirm_dialog
        if dlg is None or seen:
            return
        seen["dlg"] = dlg
        assert isinstance(dlg, ConfirmDialog)
        assert not dlg.ok_btn.isEnabled()
        dlg.edit.setText("yes")
        assert not dlg.ok_btn.isEnabled()
        dlg.edit.setText("confirm")
        assert dlg.ok_btn.isEnabled()
        dlg.ok_btn.click()

    from PySide6.QtCore import QTimer
    t = QTimer()
    t.timeout.connect(answer)
    t.start(20)
    win.input.setPlainText("do it")
    win.submit()
    assert pump(app, lambda: FakeSession.confirm_result != [])
    t.stop()
    assert FakeSession.confirm_result == [True]
    assert pump(app, lambda: not win.engine.busy)


def test_confirm_dialog_cancel_denies(app, win):
    FakeSession.ask_confirm = "danger"
    FakeSession.gate.set()
    from PySide6.QtCore import QTimer
    t = QTimer()
    t.timeout.connect(lambda: win._confirm_dialog and win._confirm_dialog.cancel_btn.click())
    t.start(20)
    win.input.setPlainText("go")
    win.submit()
    assert pump(app, lambda: FakeSession.confirm_result != [])
    t.stop()
    assert FakeSession.confirm_result == [False]


def test_models_status_and_new_session(app, win):
    assert pump(app, lambda: win._installed is not None)
    assert [win.model_box.itemText(i) for i in range(win.model_box.count())] == [
        "Qwen 3.5 9B",
        "Sentinel",
        "Sentinel Heretic",
    ]
    m = win.model_box.model()
    assert not m.item(0).isEnabled()                    # qwen3.5:9b is not installed in this fake Ollama
    assert m.item(1).isEnabled() and m.item(2).isEnabled()
    assert "reachable" in win.lbl_ollama.text() and "not" not in win.lbl_ollama.text()
    old = win.engine.session_id
    win.new_btn.click()
    assert win.engine.session_id != old
    assert win.engine.session_id in win.lbl_session.text()
    win.model_box.setCurrentIndex(win.model_box.findData("sentinel-ft-heretic"))
    win.model_box.activated.emit(win.model_box.currentIndex())
    assert win.engine.model == win.model_box.currentData() == "sentinel-ft-heretic"
    assert win.lbl_model.text().startswith("Model: Sentinel Heretic  |  ")


def test_mode_selector_switches_mode(app, win, monkeypatch):
    from gui.style import MODE_LABELS
    monkeypatch.setattr(win.engine, "ensure_kali", lambda status, done: done(True, "fake"))  # no real docker
    sid = win.engine.session_id
    target = "kali" if win.engine.mode == "regular" else "regular"
    win.mode_box.setCurrentIndex(win.mode_box.findData(target))
    win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert win.engine.mode == target
    assert win.engine.session_id == sid
    assert MODE_LABELS[target] in win.lbl_model.text()


def test_dialogs_open(app, win, tmp_path):
    win.scope_action.trigger()
    assert win.scope_dlg.isVisible() and "authorized_targets" in win.scope_dlg.view.toPlainText()
    win.activity_action.trigger()
    assert win.activity_dlg.isVisible()
    win.notes_action.trigger()
    assert win.notes_dlg.isVisible()
    for d in (win.scope_dlg, win.activity_dlg, win.notes_dlg):
        d.close()


def _send_key(app, w, kind):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    t = QEvent.KeyPress if kind == "press" else QEvent.KeyRelease
    app.sendEvent(w.input, QKeyEvent(t, Qt.Key_Space, Qt.ControlModifier | Qt.AltModifier))


def test_mic_click_while_loading_keeps_voice_on(app, win, monkeypatch):
    calls = []
    monkeypatch.setattr(
        win.engine, "start_voice", lambda *a: calls.append("start") or setattr(win.engine, "_voice_on", True)
    )
    monkeypatch.setattr(
        win.engine, "stop_voice", lambda: calls.append("stop") or setattr(win.engine, "_voice_on", False)
    )
    win.mic_clicked()  # voice on, listener not ready yet (models load)
    assert win.voice_action.isChecked() and calls == ["start"]
    win.mic_clicked()  # second click during loading is ignored
    assert win.voice_action.isChecked() and calls == ["start"]


def test_ctrl_alt_space_push_to_talk(app, win, monkeypatch):
    ev = []
    win.engine._voice_on = True
    win.engine._listener = object()  # voice_ready
    monkeypatch.setattr(win, "isActiveWindow", lambda: True)
    monkeypatch.setattr(win.engine, "ptt_press", lambda: ev.append("press") or True)
    monkeypatch.setattr(win.engine, "ptt_release", lambda: ev.append("release"))
    _send_key(app, win, "press")
    assert ev == ["press"] and "Recording" in win.lbl_state.text()
    win.on_state("listening")  # late engine update must not hide the recording
    assert "Recording" in win.lbl_state.text()
    _send_key(app, win, "release")
    assert ev == ["press", "release"] and "Transcribing" in win.lbl_state.text()
    win.engine._voice_on = False
    win.engine._listener = None


def test_delete_chat_button_asks_first(app, win, monkeypatch):
    from memory.history import History  # noqa: F401
    h = win.engine.history
    sid = h.new_session()
    h.append(sid, {"role": "user", "content": "delete me please"})
    h.append(sid, {"role": "assistant", "content": "ok"})
    win.refresh_sessions()
    item = next(win.sessions.item(i) for i in range(win.sessions.count())
                if win.sessions.item(i).data(Qt.UserRole) == sid)
    monkeypatch.setattr(win, "confirm_delete", lambda title: False)
    win.delete_item(item)
    assert h.load(sid)  # cancelled: still there
    monkeypatch.setattr(win, "confirm_delete", lambda title: title == "delete me please")
    win.delete_item(item)
    assert h.load(sid) == []
    assert all(win.sessions.item(i).data(Qt.UserRole) != sid for i in range(win.sessions.count()))


def test_deleting_the_open_chat_clears_the_kali_panel(app, win, monkeypatch):
    """Deleting the open chat resets the view the same way as a new chat: no findings or tool runs stay."""
    sid = win.engine.session_id
    win.engine.history.append(sid, {"role": "user", "content": "scan it"})
    win.refresh_sessions()
    win.kali_panel.findings = [{"stale": True}]
    win._runs.append({"name": "nmap_scan"})
    item = next(win.sessions.item(i) for i in range(win.sessions.count())
                if win.sessions.item(i).data(Qt.UserRole) == sid)
    monkeypatch.setattr(win, "confirm_delete", lambda title: True)
    win.delete_item(item)
    assert win.kali_panel.findings == [] and win._runs == []


def test_kali_mode_starts_kali_box(app, win, monkeypatch):
    calls = []

    def fake(status, done):
        calls.append(1)
        status("Starting the Kali box...")
        done(True, "Kali box is ready.")
    monkeypatch.setattr(win.engine, "ensure_kali", fake)
    win.engine.set_mode("regular")
    win.mode_box.setCurrentIndex(win.mode_box.findData("kali"))
    win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert pump(app, lambda: win._kali == "ready")
    assert calls == [1] and win.lbl_kali.text() == "Kali: ready" and not win.lbl_kali.isHidden()
    win.engine.set_mode("regular")
    win.update_status()
    assert win.lbl_kali.isHidden()


def test_kali_start_failure_shows_error(app, win, monkeypatch):
    monkeypatch.setattr(win.engine, "ensure_kali", lambda status, done: done(False, "Docker is not installed."))
    win.engine.set_mode("kali")
    win.start_kali()
    assert pump(app, lambda: win._kali == "failed")
    assert win.lbl_kali.text() == "Kali: not running"
    win.engine.set_mode("regular")


def test_starts_on_welcome_page_then_chat(app, win):
    assert win._welcome and win.stack.currentIndex() == 0
    assert not win.side.isVisible() and not win.brand_box.isVisible()
    assert win.bar.parent() is not None and win.welcome_slot.indexOf(win.bar) >= 0
    win.input.setPlainText("hi")
    win.submit()
    assert not win._welcome and win.stack.currentIndex() == 1 and win.chat_slot.indexOf(win.bar) >= 0
    FakeSession.gate.set()
    assert pump(app, lambda: not win.engine.busy and win.new_btn.isEnabled())
    win.new_btn.click()
    assert win._welcome and win.stack.currentIndex() == 0


def test_sidebar_shows_on_left_edge_and_hides(app, win, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor
    monkeypatch.setattr(win, "isActiveWindow", lambda: True)
    pos = {"p": QPoint(300, 200)}
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: win.shell.mapToGlobal(pos["p"])))
    win._check_sidebar()
    assert not win.side.isVisible()
    pos["p"] = QPoint(2, 200)                      # mouse at the left edge
    win._check_sidebar()
    assert win.side.isVisible()
    # show and hide are 220 ms slides (gui/anim.py slide_geometry): wait for each to finish
    assert pump(app, lambda: win.side.geometry().x() == 0, timeout=2.0)
    pos["p"] = QPoint(150, 200)                    # inside the sidebar: stays
    for _ in range(6):
        win._check_sidebar()
    assert win.side.isVisible() and win.side.geometry().x() == 0
    pos["p"] = QPoint(700, 200)                    # far away: hides after a short delay
    for _ in range(3):
        win._check_sidebar()
    assert win.side.isVisible()                    # not yet: needs 4 ticks outside
    win._check_sidebar()
    assert pump(app, lambda: not win.side.isVisible(), timeout=2.0)
    assert win.side.geometry().right() < 0         # slid fully off to the left


def test_kali_mode_allows_only_heretic(app, win, monkeypatch):
    monkeypatch.setattr(win.engine, "ensure_kali", lambda status, done: done(True, "fake"))
    assert pump(app, lambda: win._installed is not None)
    win.model_box.setCurrentIndex(win.model_box.findData("sentinel-ft"))
    win.model_box.activated.emit(win.model_box.currentIndex())
    assert win.engine.model == "sentinel-ft"
    win.mode_box.setCurrentIndex(win.mode_box.findData("kali"))
    win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert win.engine.mode == "kali" and win.engine.model == "sentinel-ft-heretic"
    m = win.model_box.model()
    enabled = [win.model_box.itemData(i) for i in range(win.model_box.count()) if m.item(i).isEnabled()]
    assert enabled == ["sentinel-ft-heretic"] and win.model_box.currentData() == "sentinel-ft-heretic"
    win.mode_box.setCurrentIndex(win.mode_box.findData("regular"))
    win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert m.item(1).isEnabled()                   # Regular mode: Sentinel works again


def test_can_switch_back_after_qwen(app, win, monkeypatch):
    class R:
        def raise_for_status(self): pass
        def json(self): return {"models": [{"name": n} for n in
                                           ("sentinel-ft:latest", "sentinel-ft-heretic:latest", "qwen3.5:9b")]}
    monkeypatch.setattr(win.engine, "_http_get", lambda url, timeout: R())
    win.refresh_models()
    assert pump(app, lambda: win._installed is not None and "qwen3.5:9b" in win._installed)
    m = win.model_box.model()
    assert all(m.item(i).isEnabled() for i in range(3))
    for name in ("qwen3.5:9b", "sentinel-ft", "sentinel-ft-heretic", "sentinel-ft"):
        win.model_box.setCurrentIndex(win.model_box.findData(name))
        win.model_box.activated.emit(win.model_box.currentIndex())
        win.refresh_models()                      # the 20 s refresh must not lock anything
        assert pump(app, lambda: True)
        assert win.engine.model == name and all(m.item(i).isEnabled() for i in range(3))


def test_locked_kali_window_greys_out_regular_and_models(app, monkeypatch):
    cfg = load_config()
    cfg["agent"]["lock_mode"] = "kali"
    cfg["agent"]["mode"] = "kali"
    cfg["llm"]["model"] = "sentinel-ft-heretic"

    class R:
        def raise_for_status(self): pass
        def json(self): return {"models": [{"name": n} for n in
                                           ("sentinel-ft:latest", "sentinel-ft-heretic:latest", "qwen3.5:9b")]}
    eng = Engine(cfg, history=History(":memory:"), session_factory=FakeSession, http_get=lambda url, timeout: R())
    monkeypatch.setattr(eng, "ensure_kali", lambda status, done: done(True, "fake"))
    w = MainWindow(eng)
    w.show()
    try:
        mm = w.mode_box.model()
        assert not mm.item(w.mode_box.findData("regular")).isEnabled()
        assert mm.item(w.mode_box.findData("kali")).isEnabled()
        assert pump(app, lambda: w._installed is not None)
        m = w.model_box.model()
        enabled = [w.model_box.itemData(i) for i in range(w.model_box.count()) if m.item(i).isEnabled()]
        assert enabled == ["sentinel-ft-heretic"]
        scr = app.primaryScreen().availableGeometry()
        mh = w.minimumSizeHint()
        assert w.width() <= max(scr.width() * 0.8, mh.width()) + 1
        assert w.height() <= max(scr.height() * 0.85, mh.height()) + 1
    finally:
        FakeSession.gate.set()
        w.close()


def _item(win, sid):
    return next(win.sessions.item(i) for i in range(win.sessions.count())
                if win.sessions.item(i).data(Qt.UserRole) == sid)


def test_multi_select_delete_and_rename(app, win, monkeypatch):
    h = win.engine.history
    sids = []
    for t in ("alpha chat", "beta chat", "gamma chat"):
        s = h.new_session()
        h.append(s, {"role": "user", "content": t})
        sids.append(s)
    win.refresh_sessions()
    # rename
    import PySide6.QtWidgets as qw
    monkeypatch.setattr(qw.QInputDialog, "getText", staticmethod(lambda *a, **k: ("Renamed chat", True)))
    win.rename_item(_item(win, sids[0]))
    assert _item(win, sids[0]).data(Qt.UserRole + 1) == "Renamed chat"
    # select two, delete with one confirmation
    win.sessions.clearSelection()
    _item(win, sids[0]).setSelected(True)
    _item(win, sids[1]).setSelected(True)
    asked = []
    monkeypatch.setattr(win, "confirm_delete", lambda titles: asked.append(titles) or True)
    win.delete_items(win.selected_items())
    assert len(asked) == 1 and sorted(asked[0]) == ["Renamed chat", "beta chat"]
    left = {win.sessions.item(i).data(Qt.UserRole) for i in range(win.sessions.count())}
    assert sids[0] not in left and sids[1] not in left and sids[2] in left


def test_ctrl_click_selects_without_opening(app, win, monkeypatch):
    h = win.engine.history
    s = h.new_session()
    h.append(s, {"role": "user", "content": "other chat"})
    win.refresh_sessions()
    cur = win.engine.session_id
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(QApplication, "keyboardModifiers", staticmethod(lambda: Qt.ControlModifier))
    win.open_item(_item(win, s))
    assert win.engine.session_id == cur
    monkeypatch.setattr(QApplication, "keyboardModifiers", staticmethod(lambda: Qt.NoModifier))
    win.open_item(_item(win, s))
    assert win.engine.session_id == s


def test_tool_line_is_wide_enough(app, win):
    from PySide6.QtWidgets import QLabel
    win.show_welcome(False)
    text = "tool: nmap_scan(target=172.30.0.12)"
    win.chat.add_tool_line(text)
    app.processEvents()
    lab = [w for w in win.chat.findChildren(QLabel) if w.objectName() == "toolline"][-1]
    need = lab.fontMetrics().horizontalAdvance(text)
    assert lab.contentsRect().width() >= need
    pad_v = lab.height() - lab.contentsRect().height()
    assert lab.heightForWidth(lab.width()) - pad_v < 2 * lab.fontMetrics().height()  # one line, no wrap


def test_effort_box_per_model(app, win):
    box = win.effort_box
    assert [box.itemData(i) for i in range(box.count())] == ["auto", "low", "medium", "high"]
    start = win.engine.cfg["agent"]["effort"]["default"]
    assert box.currentData() == win.engine.effort == start
    box.setCurrentIndex(box.findData("high"))
    win.change_effort(box.currentIndex())
    assert win.engine.effort == "high" and "Effort: High" in win.lbl_model.text()
    first = win.engine.model
    i = next(i for i in range(win.model_box.count())
             if win.model_box.model().item(i).isEnabled() and win.model_box.itemData(i) != first)
    win.model_box.setCurrentIndex(i)
    win.change_model(i)
    assert box.currentData() == start              # other model: its own level
    win.model_box.setCurrentIndex(win.model_box.findData(first))
    win.change_model(win.model_box.currentIndex())
    assert box.currentData() == "high"
    win.set_busy(True)
    assert not box.isEnabled()
    win.set_busy(False)


def test_warm_status_label(app, win):
    win.on_warm("warming")
    win.engine.warm_state = "warming"
    win.update_status()
    assert "warming up" in win.lbl_ollama.text()
    win.engine.warm_state = "ready"
    win.on_warm("ready")
    assert win.lbl_ollama.text() == "Model: ready"


def test_leaving_kali_offers_vm_shutdown(app, win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(win.engine, "ensure_kali", lambda status, done: done(True, "fake"))
    asked, shut = [], []
    monkeypatch.setattr(win.engine, "vm_started_by_app", lambda: True)
    monkeypatch.setattr(win.engine, "shutdown_vm", lambda done: shut.append(1) or done(True, "VM is shutting down."))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(1) or QMessageBox.Yes))
    for mode in ("kali", "regular"):
        win.mode_box.setCurrentIndex(win.mode_box.findData(mode))
        win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert asked == [1] and shut == [1]
    win.engine.cfg["tools"]["kali"].setdefault("vm", {})["shutdown_on_leave"] = "never"
    for mode in ("kali", "regular"):
        win.mode_box.setCurrentIndex(win.mode_box.findData(mode))
        win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert asked == [1] and shut == [1]
    monkeypatch.setattr(win.engine, "vm_started_by_app", lambda: False)   # not ours: never asks
    win.engine.cfg["tools"]["kali"]["vm"]["shutdown_on_leave"] = "ask"
    for mode in ("kali", "regular"):
        win.mode_box.setCurrentIndex(win.mode_box.findData(mode))
        win.mode_box.activated.emit(win.mode_box.currentIndex())
    assert asked == [1]
