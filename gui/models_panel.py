"""Model, effort and mode choice, model themes, the opening model picker and the Kali box."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from gui.chat import Bubble
from gui.popups import ModelPicker
from gui.style import MODE_HELP, MODE_LABELS, MODEL_BLURBS, build_qss, mode_label, set_wordmark
from gui.theme import ModelSwitchOverlay, logo_pixmap, theme_for
from gui.widgets import SessionRow, dot_icon


class ModelsMixin:
    """Methods of MainWindow; they use the widgets and state that MainWindow builds."""

    def refresh_models(self) -> None:
        def ok(res) -> None:
            names, reachable = res
            self._ollama_ok = reachable
            self._models_checked = True
            self._installed = names if reachable else None
            self.fill_models()
            self.update_status()
            if self._picker is not None:
                self._picker.update_cards(self._picker_states())

        self.run_bg(self.engine.list_models, ok, lambda e: None)

    def fill_models(self) -> None:
        """Model drop-down from llm.choices.

        Models that do not work in this mode, or are not installed, are greyed out."""
        box = self.model_box
        choices = self.engine.model_choices(self._installed)
        allowed = [c["label"] for c in choices if c["allowed"]]
        box.blockSignals(True)
        box.clear()
        for c in choices:
            box.addItem(c["label"], c["name"])
            i = box.count() - 1
            box.setItemIcon(i, dot_icon(theme_for(c["name"])["accent"]))
            tip = c["name"]
            if not c["allowed"]:
                tip = f"Does not work in {mode_label(self.engine.mode)}. Use {', '.join(allowed)}."
            elif not c["installed"]:
                tip = f"Not installed in Ollama. Run: ollama pull {c['name']}"
            box.setItemData(i, tip, Qt.ToolTipRole)
            if not (c["allowed"] and c["installed"]):
                box.model().item(i).setEnabled(False)
        if box.findData(self.engine.model) < 0:  # e.g. --model NAME outside the list
            box.addItem(self.engine.model_label(), self.engine.model)
        box.setCurrentIndex(box.findData(self.engine.model))
        box.blockSignals(False)

    def sync_effort(self) -> None:
        """Show the effort level of the current model (each model keeps its own)."""
        box = self.effort_box
        i = box.findData(self.engine.effort)
        if i >= 0 and i != box.currentIndex():
            box.blockSignals(True)
            box.setCurrentIndex(i)
            box.blockSignals(False)

    def change_effort(self, _idx: int) -> None:
        level = self.effort_box.currentData()
        self.attempt("Cannot change effort", self.engine.set_effort, level)
        self.update_status()

    def change_model(self, _idx: int) -> None:
        name = self.model_box.currentData() or self.model_box.currentText()
        if name == self.engine.model:
            return
        if not self.attempt("Cannot switch model", self.engine.set_model, name)[0]:
            self.model_box.setCurrentIndex(self.model_box.findData(self.engine.model))
            return
        self.update_status()
        self._retheme()

    # ---- model themes
    def apply_theme(self, theme: dict) -> None:
        """Recolour the app (background, surfaces, focus) and the robot logos for a model theme."""
        self._theme = theme
        Bubble.SHIMMER = theme["accent"]  # "Thinking" sweeps in the model's colour
        SessionRow.COLORS = {"hover": theme["surface2"], "sel": theme["border"], "accent": theme["accent"]}
        app = QApplication.instance()
        app.setStyleSheet(build_qss(theme))
        pal = app.palette()
        for role, col in ((QPalette.Window, theme["bg"]), (QPalette.Base, theme["bg"]),
                          (QPalette.AlternateBase, theme["surface"]), (QPalette.Button, theme["bg"])):
            pal.setColor(role, QColor(col))
        app.setPalette(pal)
        self.brand_logo.set_accent(theme["accent"])
        self.welcome_logo.set_accent(theme["accent"])
        self.kali_panel.set_accent(theme["accent"])
        self._set_icons(theme["accent"])
        self.setWindowIcon(QIcon(logo_pixmap(theme["accent"], 256, 1.0, card=True)))

    def _retheme(self) -> None:
        """Play the switch animation (2.5 s, skippable) if the active model's theme changed."""
        new = theme_for(self.engine.model)
        if self._switch_overlay is not None:  # a switch during a switch: jump to the end, then start over
            self._switch_overlay.finish_now()
        if self._theme is not None and new["key"] == self._theme["key"]:
            return
        self._switch_overlay = ModelSwitchOverlay(self, self._theme, new, self.engine.model_label(),
                                                  on_apply=lambda: self.apply_theme(new),
                                                  on_done=self._switch_finished)
        self._switch_overlay.start()

    def _switch_finished(self) -> None:
        self._switch_overlay = None
        self.input.setFocus()

    # ---- opening screen: choose a model
    def _picker_states(self) -> dict:
        out = {}
        for c in self.engine.model_choices(self._installed):
            reason = "" if c["allowed"] else f"Not for {mode_label(self.engine.mode)}"
            if not c["installed"]:
                reason = "Not installed in Ollama"
            out[c["name"]] = (c["allowed"] and c["installed"], reason)
        return out

    def show_model_picker(self) -> None:
        cfg_choices = {c["name"]: c for c in (self.engine.cfg["llm"].get("choices") or [])}
        states = self._picker_states()
        cards = []
        for c in self.engine.model_choices(self._installed):
            th = theme_for(c["name"])
            cc = cfg_choices.get(c["name"], {})
            modes = [mode_label(m).replace(" mode", "") for m in (cc.get("modes") or list(MODE_LABELS))]
            enabled, reason = states[c["name"]]
            cards.append({"name": c["name"], "label": c["label"], "accent": th["accent"], "modes": modes,
                          "blurb": cc.get("description") or MODEL_BLURBS.get(th["key"], ""),
                          "enabled": enabled, "reason": reason})
        mark = QLabel()
        mark.setObjectName("welcomeBrand")
        set_wordmark(mark, "SENTINEL", 24, 7)
        self._picker = ModelPicker(self, cards, mark)
        self._picker.chosen.connect(self.choose_model)
        self._picker.destroyed.connect(lambda *_: setattr(self, "_picker", None))
        self._picker.start()

    def choose_model(self, name: str) -> None:
        """The opening screen's choice: load that model, colour the app for it, start keeping it warm."""
        if name != self.engine.model:
            self.attempt(f"Cannot use {name}", self.engine.set_model, name)
        self.fill_models()
        self.apply_theme(theme_for(self.engine.model))
        if self._pick_model and self.engine.cfg["llm"].get("keep_warm", True):
            self.engine.start_keep_warm()  # held back until now, so only the chosen model loads
        self.update_status()
        self.input.setFocus()

    def change_mode(self, _idx: int) -> None:
        name = self.mode_box.currentData()
        if name == self.engine.mode:
            return
        leaving_kali = self.engine.mode == "kali"
        if not self.attempt("Cannot switch mode", self.engine.set_mode, name)[0]:
            self.mode_box.setCurrentIndex(self.mode_box.findData(self.engine.mode))
            return
        if leaving_kali and name != "kali":
            self.offer_vm_shutdown()
        self.fill_models()
        self._retheme()  # Kali mode can force a different model
        msg = f"Switched to {MODE_LABELS[name]}. " + MODE_HELP[name]
        if name == "kali":
            msg += f" Model: {self.engine.model_label()}."
        self.notify(msg)
        if name == "kali":
            self.start_kali()
        self.update_status()

    def offer_vm_shutdown(self) -> None:
        """Kali mode ended: free the VM's RAM if this app booted it (tools.kali.vm.shutdown_on_leave)."""
        if not self.engine.vm_started_by_app():
            return
        policy = str(self.engine.cfg["tools"]["kali"].get("vm", {}).get("shutdown_on_leave", "ask")).lower()
        if policy == "never":
            return
        if policy != "always":
            ans = QMessageBox.question(
                self, "Shut down the Kali VM?",
                "Sentinel started the Kali VM for Kali mode. Shut it down now to free about 3 GB of RAM?\n\n"
                "Kali mode starts it again when you need it (about a minute).",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if ans != QMessageBox.Yes:
                return

        def done(ok: bool, msg: str) -> None:
            def ui() -> None:
                if ok:
                    self._kali = ""
                self.report(ok, msg)
                self.update_status()
            self.bridge.call.emit(ui)
        self.engine.shutdown_vm(done)

    def start_kali(self) -> None:
        """Kali mode: start the Kali box (and lab targets, per tools.kali.autostart) in the background."""
        if self._kali == "starting":
            return
        self._kali = "starting"
        self.update_status()

        def status(msg: str) -> None:
            self.bridge.call.emit(lambda: self.notify(msg))

        def done(ok: bool, msg: str) -> None:
            def ui() -> None:
                self._kali = "ready" if ok else "failed"
                self.report(ok, msg)
                self.update_status()
            self.bridge.call.emit(ui)

        self.engine.ensure_kali(status, done)

