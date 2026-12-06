"""Sentinel desktop GUI (PySide6).

  uv run python -m gui.app [--voice] [--model NAME] [--config PATH]

All logic lives in gui.engine.Engine. Worker threads never touch widgets:
they emit Qt signals through the Bridge object, which are delivered on the UI thread.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPalette, QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox, QWidget

from agent.effort import LABELS as EFFORT_LABELS
from core.config import ROOT
from gui.anim import fade_in
from gui.build_ui import BuildMixin
from gui.chat import Bubble
from gui.dialogs import ConfirmDialog
from gui.engine import EngineBusy, compact_args, create_engine
from gui.findings import load_scope, parse_findings, read_audit_record, scope_kind, targets_from_args
from gui.models_panel import ModelsMixin
from gui.popups import ModelPicker
from gui.sessions_panel import SessionsMixin
from gui.state import GuiState
from gui.style import (
    ACCENT,
    BG,
    DANGER,
    FAINT,
    ICON_PATH,
    LLM_FAIL_MARK,
    MODE_HELP,
    MODE_LABELS,
    MUTED,
    NEUTRAL_THEME,
    ON_ACCENT,
    PTT_HINT,
    STATE_LABELS,
    SUGGESTIONS,
    SURFACE,
    TEXT,
    build_qss,
    load_brand_font,
    mode_label,
)
from gui.theme import ModelSwitchOverlay, theme_for
from gui.tools_panel import ToolsMixin
from gui.widgets import icon

APP_ID = "sentinel"
START_MODE = "regular"  # the app always starts in Regular mode (CLI: --mode kali)


# ------------------------------------------------------------------ thread -> UI bridge
class Bridge(QObject):
    """Signals emitted from worker threads, delivered on the UI thread (queued connections)."""
    text = Signal(int, str)    # (turn id, chunk)
    done = Signal(int, object)  # (turn id, reply)
    state = Signal(str)
    tool = Signal(str, str, object)
    confirm = Signal(str, object)
    voice_text = Signal(str)
    error = Signal(str)
    call = Signal(object)  # run an arbitrary callable on the UI thread
    warm = Signal(str)     # model warm-up: "warming" | "ready" | "failed"


class MainWindow(BuildMixin, SessionsMixin, ToolsMixin, ModelsMixin, QMainWindow):
    def __init__(self, engine, start_voice: bool = False, pick_model: bool = False) -> None:
        super().__init__()
        self.engine = engine
        self.bridge = Bridge()
        self._assistant: Bubble | None = None
        self._turn_text = ""
        self._confirm_dialogs: list[tuple[ConfirmDialog, object]] = []  # (dialog, reply), oldest first
        self._turn_id = 0  # id of the running turn; events of an older turn are ignored
        self._ptt_used = False
        self._ptt_key = False
        self._kali = "unknown"  # unknown | starting | ready | failed
        self._state = "idle"
        self._ollama_ok = False
        self.setWindowTitle("Sentinel")
        self._fit_to_screen(1180, 780)
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self._installed: list[str] | None = None
        self._theme: dict | None = None
        self._switch_overlay: ModelSwitchOverlay | None = None
        self._models_checked = False  # True after the first Ollama check (so the robot does not start "in error")
        self._error_until = 0.0       # the robot shows its error face until this time after a failed turn
        self._tool_name = ""
        self._runs: list[dict] = []   # running tool cards: card, name, args, panel row, targets
        self.gui_state = GuiState.for_history(engine.history)  # pins, mode/model per chat, tools switched off
        self._chat_filter = "all"
        self._seen_sids: set[str] | None = None  # chats already listed (new ones get a glow)
        self._build_ui()
        try:
            self.kali_panel.set_scope(load_scope(self.engine.scope_text()))
        except Exception:  # noqa: BLE001  (the radar is only a view; never block start)
            pass
        self._pick_model = pick_model  # True: the opening screen asks which model to use; nothing loads before
        self._picker: ModelPicker | None = None
        self.apply_theme(NEUTRAL_THEME if pick_model else theme_for(self.engine.model))
        self.fill_models()
        self._wire()
        self.refresh_sessions()
        self.update_status()
        self.set_busy(False)
        self.notify(f"{mode_label(self.engine.mode)}: " + MODE_HELP.get(self.engine.mode, ""))
        QTimer.singleShot(0, self.refresh_models)
        if self.engine.mode == "kali":
            QTimer.singleShot(200, self.start_kali)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self.refresh_models)
        self._poll.start(20000)
        self._side_timer = QTimer(self)
        self._side_timer.timeout.connect(self._check_sidebar)
        self._side_timer.start(80)
        QApplication.instance().installEventFilter(self)
        if start_voice:
            QTimer.singleShot(300, lambda: self.voice_action.setChecked(True))
        if pick_model:
            self.show_model_picker()

    @staticmethod
    def _show(dlg: QDialog) -> None:
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # ---- helpers
    def run_bg(self, fn, ok, err=None) -> None:
        """Run fn() in a thread; deliver ok(result) / err(exc) on the UI thread."""

        def work() -> None:
            try:
                try:
                    res = fn()
                except Exception as e:  # noqa: BLE001
                    self.bridge.call.emit(
                        lambda e=e: (err or (lambda x: self.show_error(f"{type(x).__name__}: {x}")))(e))
                    return
                self.bridge.call.emit(lambda: ok(res))
            except RuntimeError:  # window already destroyed
                pass

        threading.Thread(target=work, daemon=True).start()

    def attempt(self, what: str, fn, *args) -> tuple[bool, object]:
        """Call fn(*args) -> (True, result). On an error, show "what: error" in the UI and return (False, None)."""
        try:
            return True, fn(*args)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"{what}: {e}" if what else str(e))
            return False, None

    def show_error(self, msg: str) -> None:
        self.notify(msg, error=True)

    def report(self, ok: bool, msg: str) -> None:
        """Show the result of a background job."""
        self.notify(msg, error=not ok)

    def notify(self, msg: str, error: bool = False) -> None:
        """A status line: under the text box on the welcome page, else in the chat."""
        if self._welcome:
            self.welcome_info.setStyleSheet(f"color: {DANGER if error else MUTED}")
            self.welcome_info.setText(msg)
        elif error:
            self.chat.add_error(msg)
        else:
            self.chat.add_message("assistant", msg)

    # ---- pages and the hover sidebar
    def show_welcome(self, on: bool) -> None:
        if self._welcome is on:
            return
        self._welcome = on
        (self.welcome_slot if on else self.chat_slot).addWidget(self.bar)
        self.stack.setCurrentIndex(0 if on else 1)
        fade_in(self.stack.currentWidget(), dur=200)  # crossfade welcome <-> chat
        self.brand_box.setVisible(not on)
        if on:
            self.welcome_info.setText("")
        self.input.setFocus()

    def set_busy(self, busy: bool) -> None:
        self.stop_btn.setEnabled(busy)
        self.send_btn.setEnabled(not busy)
        self.stop_btn.setVisible(busy)  # Stop replaces Send while a reply runs
        self.send_btn.setVisible(not busy)
        self._sync_mode_btns(busy)
        self.model_box.setEnabled(not busy)
        self.effort_box.setEnabled(not busy)
        self.mode_box.setEnabled(not busy)
        self.new_btn.setEnabled(not busy)
        self.new_action.setEnabled(not busy)

    def update_status(self) -> None:
        self.sync_effort()
        eff = EFFORT_LABELS.get(self.engine.effort, self.engine.effort)
        picked = getattr(self.engine.session, "last_level", None) if self.engine.effort == "auto" else None
        if picked:
            eff += f" ({EFFORT_LABELS.get(picked, picked)})"
        self.lbl_model.setText(f"Model: {self.engine.model_label()}  |  {mode_label(self.engine.mode)}"
                               f"  |  Effort: {eff}")
        self.lbl_session.setText(f"Session: {self.engine.session_id}")
        label = STATE_LABELS.get(self._state, self._state)
        if self._state == "listening" and self.engine.ptt_supported() and not self._ptt_used:
            label = PTT_HINT
        self.lbl_state.setText("State: " + label)
        (self._mic_pulse.start if self._state in ("listening", "recording") else self._mic_pulse.stop)()
        warm = self.engine.warm_state
        down = not self._ollama_ok and warm != "warming"
        self.lbl_ollama.setText("Ollama: not reachable" if down else
                                {"warming": "Model: warming up... (first reply waits until ready)",
                                 "ready": "Model: ready"}.get(warm, "Ollama: reachable"))
        self.lbl_ollama.setStyleSheet(f"color: {DANGER if down else (FAINT if warm == 'warming' else ACCENT)}")
        kali_txt = {"starting": "Kali: starting...", "ready": "Kali: ready", "failed": "Kali: not running"}
        self.lbl_kali.setVisible(self.engine.mode == "kali" and self._kali in kali_txt)
        self.lbl_kali.setText(kali_txt.get(self._kali, ""))
        self.lbl_kali.setStyleSheet(f"color: {DANGER if self._kali == 'failed' else ACCENT}")
        self._update_chrome()

    ROBOT_FACES = {"thinking": "thinking", "tool": "tool", "listening": "listening", "recording": "listening",
                   "speaking": "speaking", "transcribing": "thinking", "loading": "thinking"}

    def _update_chrome(self) -> None:
        """The robot's face, the status next to it, the health line, the mode switch, welcome text, Kali panel."""
        warm = self.engine.warm_state
        ollama_down = self._models_checked and not self._ollama_ok and warm != "warming"
        kali = self.engine.mode == "kali"
        face = self.ROBOT_FACES.get(self._state, "idle")
        if face == "idle" and (ollama_down or time.monotonic() < self._error_until):
            face = "error"
        for robot in (self.brand_logo, self.welcome_logo):
            robot.set_state(face)
        if self._state == "idle":
            label = (
                "Warming up the model"
                if warm == "warming"
                else ("Starting Kali" if kali and self._kali == "starting" else "Ready")
            )
        elif self._state == "tool" and self._tool_name:
            label = f"Running {self._tool_name}"
        elif self._state == "listening" and self.engine.ptt_supported() and not self._ptt_used:
            label = "Listening (hold Mic to talk)"
        else:
            label = STATE_LABELS.get(self._state, self._state)
        problem = (
            "Ollama not reachable" if ollama_down else ("Kali not running" if kali and self._kali == "failed" else "")
        )
        self.status_top.setText(problem or label)
        self.status_top.setStyleSheet(f"color: {DANGER}" if problem else "")
        health = [
            "Ollama not reachable" if ollama_down else ("Model warming up" if warm == "warming" else "Ollama running")
        ]
        if kali:
            health.append({"starting": "Kali starting", "ready": "Kali running",
                           "failed": "Kali not running"}.get(self._kali, "Kali not started"))
        self.health_lbl.setText("  ·  ".join(health))
        self._sync_mode_btns(self.engine.busy)
        self.welcome_sub.setText(f"{mode_label(self.engine.mode)}  ·  {self.engine.model_label()}")
        for b, text in zip(self.suggest_btns, SUGGESTIONS.get(self.engine.mode, SUGGESTIONS["regular"])):
            b.setText(text)
        self.icon_btns["panel"].setVisible(kali)
        self.kali_panel.setVisible(kali and self.panel_action.isChecked())
        self._update_tools_btn()

    def _sync_mode_btns(self, busy: bool = False) -> None:
        for key, b in self.mode_btns.items():
            i = self.mode_box.findData(key)
            b.setChecked(key == self.engine.mode)
            b.setEnabled(not busy and i >= 0 and self.mode_box.model().item(i).isEnabled())

    def pick_mode(self, key: str) -> None:
        """The Regular/Kali switch: same path as choosing the mode in the (hidden) mode box."""
        i = self.mode_box.findData(key)
        if i >= 0 and key != self.engine.mode and self.mode_box.model().item(i).isEnabled():
            self.mode_box.setCurrentIndex(i)
            self.change_mode(i)
        self._sync_mode_btns(self.engine.busy)

    def use_suggestion(self, text: str) -> None:
        self.input.setPlainText(text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def build_report(self) -> None:
        """Kali panel: ask Sentinel to write a report from the findings of this chat."""
        if self.engine.busy or not self.kali_panel.findings:
            return
        self.send_text(self.kali_panel.report_prompt())

    @staticmethod
    def _set_prop(w: QWidget, name: str, value) -> None:
        w.setProperty(name, value)
        w.style().unpolish(w)
        w.style().polish(w)

    def _set_icons(self, accent: str) -> None:
        self.side_btn.setIcon(icon("sidebar", MUTED, accent))
        self.notes_action.setIcon(icon("notes", MUTED))
        self.activity_action.setIcon(icon("activity", MUTED))
        self.scope_action.setIcon(icon("scope", MUTED))
        self.panel_action.setIcon(icon("panel", MUTED, accent))
        self.voice_action.setIcon(icon("mic", MUTED, accent))
        self.mic_btn.setIcon(icon("mic", accent if self.engine.voice_active else MUTED))
        self.send_btn.setIcon(icon("send", "#ffffff"))
        self.stop_btn.setIcon(icon("stop", TEXT))
        self.new_btn.setIcon(icon("pencil", TEXT, size=16))
        self.search_icon.setIcon(icon("search", MUTED, size=16))
        self.filter_action.setIcon(icon("filter", accent if self._chat_filter != "all" else MUTED, size=16))
        self.collapse_btn.setIcon(icon("left", MUTED, size=18))
        self.rail_expand.setIcon(icon("right", MUTED))
        self.rail_new.setIcon(icon("pencil", MUTED))
        self.rail_search.setIcon(icon("search", MUTED))
        self.tools_btn.setIcon(icon("puzzle", MUTED, size=16))

    # ---- sending
    def submit(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or self.engine.busy:
            return
        self.input.clear()
        self.send_text(text)

    def send_text(self, text: str) -> None:
        if self.engine.busy:
            self.statusBar().showMessage("A reply is running. Press Stop first.", 4000)
            return
        self.gui_state.note_chat(self.engine.session_id, self.engine.mode, self.engine.model)
        self._apply_tool_switches()
        tid = self._turn_id + 1
        try:
            # Callbacks only emit queued signals, so the UI below is ready before any of them is handled.
            self.engine.send(text, lambda c: self.bridge.text.emit(tid, c),
                             lambda r: self.bridge.done.emit(tid, r))
        except EngineBusy:
            self.statusBar().showMessage("A reply is running. Press Stop first.", 4000)
            return
        except Exception as e:  # noqa: BLE001
            self.show_error(str(e))
            return
        self._turn_id = tid
        self.show_welcome(False)
        self.chat.add_message("user", text)
        self._assistant = self.chat.add_message("assistant", "")
        self._assistant.set_text("")
        self._turn_text = ""
        self.set_busy(True)
        self.refresh_sessions()  # the chat appears in the list with a spinner
        QTimer.singleShot(500, self.refresh_sessions)  # once the first prompt is saved, the new chat gets its title

    def _turn_text_signal(self, tid: int, chunk: str) -> None:
        if tid == self._turn_id:
            self.on_text(chunk)

    def _turn_done_signal(self, tid: int, reply) -> None:
        if tid == self._turn_id:
            self.on_done(reply)

    def on_text(self, chunk: str) -> None:
        if self._assistant is None:
            self._assistant = self.chat.add_message("assistant", "")
        self._turn_text += chunk
        self._assistant.append(chunk)

    def on_tool(self, phase: str, name: str, args) -> None:
        """A tool run becomes a card in the chat; in Kali mode it also pings the radar and fills Findings."""
        accent = (self._theme or {}).get("accent", ACCENT)
        argd = args if isinstance(args, dict) else {}
        radar = self.kali_panel.radar
        if phase == "start":
            # next assistant text goes into a fresh bubble after the tool card
            if self._assistant is not None and not self._assistant.raw.strip():
                self._assistant.stop_typing()
                self._assistant.setVisible(False)
            self._assistant = None
            card = self.chat.add_tool_card(name, compact_args(args), accent)
            card.activity_requested.connect(lambda: self._show(self.activity_dlg))
            try:
                targets = targets_from_args(argd)
            except Exception:  # noqa: BLE001  (display only)
                targets = []
            row = self.kali_panel.run_started(f"{name} → {targets[0]}" if targets else name)
            for t in targets:
                if t in radar.blips:
                    radar.touch(t, radar.blips[t]["kind"])
            self._runs.append({"card": card, "name": name, "args": argd, "row": row, "targets": targets})
            self._tool_name = name
            self.update_status()
        elif phase == "end":
            run = next((r for r in reversed(self._runs) if r["name"] == name), None)
            if run is None:
                return
            self._runs.remove(run)
            try:
                rec = read_audit_record(self.engine.audit_path(), name, argd or None)
            except Exception:  # noqa: BLE001  (display only)
                rec = None
            findings = parse_findings(name, (rec or {}).get("output", ""), argd)
            run["card"].finish(rec, findings, accent)
            kind = scope_kind((rec or {}).get("scope_decision"))
            for t in run["targets"]:
                if kind in ("in", "out", "excluded"):
                    radar.touch(t, {"in": "in", "out": "out", "excluded": "excl"}[kind])
                radar.release(t)
            where = {"in": "in scope", "out": "outside scope", "excluded": "excluded target"}.get(kind, "")
            meta = "  ·  ".join(x for x in (where, run["card"].meta.text()) if x)
            self.kali_panel.run_finished(run["row"], meta, kind in ("out", "excluded"))
            self.kali_panel.add_findings([f for f in findings if f.get("text") and not f.get("chip_only")], name)
            self._tool_name = ""

    def on_done(self, reply) -> None:
        a = self._assistant
        if a is not None:
            a.flush()
        if LLM_FAIL_MARK in self._turn_text or reply is None:
            msg = self._turn_text.strip() or "The turn failed."
            if a is not None and a.raw == self._turn_text:
                a.setVisible(False)
            self.chat.add_error(msg)
            self._error_until = time.monotonic() + 4
            QTimer.singleShot(4100, self.update_status)
        elif a is not None and not a.raw.strip():
            a.setVisible(False)
        self._assistant = None
        self.set_busy(False)
        self.refresh_sessions()
        QTimer.singleShot(300, self.refresh_sessions)  # the engine may mark itself idle a moment later
        self.update_status()

    def stop(self) -> None:
        self.engine.stop()
        for dlg, _reply in list(self._confirm_dialogs):
            dlg.reject()

    # ---- state / confirm
    def on_warm(self, state: str) -> None:
        if state == "ready":
            self._ollama_ok = True
        self.update_status()

    def on_state(self, state: str) -> None:
        if state == "listening" and self._ptt_used:
            state = "recording"  # a late engine update must not hide an active recording
        self._state = state
        self.update_status()

    def on_confirm(self, prompt: str, reply) -> None:
        dlg = ConfirmDialog(prompt, self)
        entry = (dlg, reply)
        self._confirm_dialogs.append(entry)
        self.engine.set_confirming(True)
        try:
            dlg.exec()
        finally:
            if entry in self._confirm_dialogs:
                self._confirm_dialogs.remove(entry)
            self.engine.set_confirming(bool(self._confirm_dialogs))
        reply(dlg.answer)

    @property
    def _confirm_dialog(self) -> ConfirmDialog | None:
        return self._confirm_dialogs[-1][0] if self._confirm_dialogs else None

    def on_confirm_abort(self, reply, reason: str) -> None:
        """The engine ended a confirmation (timeout or Stop): close its dialog and say so in the chat."""
        for dlg, r in list(self._confirm_dialogs):
            if r is reply:
                dlg.reject()
        what = "timed out" if reason == "timeout" else "was cancelled"
        self.chat.add_error(f"The confirmation request {what}; the action was denied.")

    # ---- voice
    def toggle_voice(self, on: bool) -> None:
        if on:
            self.engine.start_voice(self.bridge.voice_text.emit, self.bridge.error.emit)
            self.speak_box.blockSignals(True)
            self.speak_box.setChecked(True)
            self.speak_box.blockSignals(False)
        else:
            self.engine.stop_voice()
        self.mic_btn.setChecked(on)
        self._set_prop(self.mic_btn, "on", on)
        self.mic_btn.setIcon(icon("mic", (self._theme or {}).get("accent", ACCENT) if on else MUTED))

    def on_voice_text(self, text: str) -> None:
        if self.engine.busy:
            return
        self.send_text(text)

    def toggle_speak(self, on: bool) -> None:
        if not on:
            self.engine.speak_replies = False
            return
        self.speak_box.setEnabled(False)

        def ok(_r) -> None:
            self.speak_box.setEnabled(True)

        def err(e: Exception) -> None:
            self.speak_box.setEnabled(True)
            self.speak_box.blockSignals(True)
            self.speak_box.setChecked(False)
            self.speak_box.blockSignals(False)
            self.show_error(f"Cannot start text-to-speech: {type(e).__name__}: {e}")

        self.run_bg(lambda: self.engine.set_speak(True), ok, err)

    def mic_pressed(self) -> None:
        self._ptt_used = bool(self.engine.voice_active and self.engine.ptt_supported() and self.engine.ptt_press())
        if self._ptt_used:
            self.on_state("recording")

    def mic_released(self) -> None:
        if self._ptt_used:
            self.engine.ptt_release()
            self.on_state("transcribing")

    def mic_clicked(self) -> None:
        if self._ptt_used:
            self._ptt_used = False
            return
        if self.engine.voice_active and not self.engine.voice_ready:
            return  # speech models still load: do not switch voice off
        self.voice_action.setChecked(not self.voice_action.isChecked())

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        """In-app push-to-talk: hold Ctrl+Alt+Space while this window is active."""
        t = ev.type()
        if t in (QEvent.KeyPress, QEvent.KeyRelease) and ev.key() == Qt.Key_Space and self.isActiveWindow():
            if ev.isAutoRepeat():
                return self._ptt_key
            if t == QEvent.KeyPress:
                mods = ev.modifiers()
                if mods & Qt.ControlModifier and mods & Qt.AltModifier:
                    self._ptt_key = True
                    if not self.engine.voice_active:
                        self.voice_action.setChecked(True)  # first press turns voice mode on
                    elif self.engine.voice_ready:
                        self.mic_pressed()
                        self.mic_btn.setDown(self._ptt_used)
                    return True
            elif self._ptt_key:
                self._ptt_key = False
                self.mic_btn.setDown(False)
                self.mic_released()
                self._ptt_used = False
                return True
        return super().eventFilter(obj, ev)

    def closeEvent(self, ev) -> None:  # noqa: N802
        QApplication.instance().removeEventFilter(self)
        try:
            self.engine.stop_voice()
            self.engine.stop()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(ev)


# ------------------------------------------------------------------ entry
def make_app(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance() or QApplication(argv or sys.argv)
    load_brand_font()
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName("Sentinel")
    app.setDesktopFileName(APP_ID)
    app.setStyle("Fusion")  # do not inherit the dark system theme (KDE/Nord) in unstyled widgets
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.Base, BG), (QPalette.AlternateBase, SURFACE),
                      (QPalette.Button, BG), (QPalette.WindowText, TEXT), (QPalette.Text, TEXT),
                      (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, ACCENT), (QPalette.ToolTipText, ON_ACCENT),
                      (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, ON_ACCENT),
                      (QPalette.PlaceholderText, FAINT), (QPalette.Link, ACCENT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    app.setStyleSheet(build_qss())
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    return app


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sentinel desktop GUI")
    ap.add_argument("--voice", action=argparse.BooleanOptionalAction, default=True,
                    help="start with voice mode on (default: on; use --no-voice to start in text mode)")
    ap.add_argument("--model", help="override llm.model")
    ap.add_argument("--mode", choices=list(MODE_LABELS), help=f"regular | kali (default: {START_MODE})")
    ap.add_argument("--effort", choices=["auto", "low", "medium", "high"], help="start effort level for every model")
    ap.add_argument("--config", help="path to config.yaml")
    a, qt_args = ap.parse_known_args(argv if argv is not None else sys.argv[1:])
    os.chdir(ROOT)
    app = make_app([sys.argv[0], *qt_args])
    pick = a.model is None  # no --model: the opening screen asks which model to use
    try:
        engine = create_engine(a.config, a.model, mode=a.mode or START_MODE, effort=a.effort, keep_warm=not pick)
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "Sentinel", f"Cannot start the engine:\n{type(e).__name__}: {e}")
        return 1
    win = MainWindow(engine, start_voice=a.voice, pick_model=pick)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

