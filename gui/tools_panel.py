"""The Tools & plug-ins drop-down: open it, switch tools on or off, add samples and reload plug-ins.

What the list contains is built in gui.tool_catalogue."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QPoint

from gui import tool_catalogue
from tools.plugins import plugin_errors


class ToolsMixin:
    """Methods of MainWindow; they use the widgets and state that MainWindow builds."""

    def _loaded_tools(self) -> dict:
        """Every tool the session loaded, switched on or off."""
        agent = getattr(self.engine.session, "agent", None)
        return dict(getattr(agent, "all_tools", None) or {})

    def _apply_tool_switches(self) -> None:
        """Hide switched-off tools from the model (tool list and tool schemas) before the next turn."""
        self.engine.set_tools_off(self.gui_state.tools_off)
        self._update_tools_btn()

    def _update_tools_btn(self) -> None:
        on = len([n for n in self._loaded_tools() if n not in self.gui_state.tools_off])
        self.tools_btn.setText(f"Tools  {on}")

    def _tool_catalogue(self) -> list[dict]:
        return tool_catalogue.catalogue(self.engine.cfg, self.engine.mode, self._loaded_tools(),
                                        self.gui_state.tools_off)

    def _tools_summary(self, entries: list[dict]) -> str:
        return tool_catalogue.summary(entries, self.engine.mode)

    def open_tools(self) -> None:
        self._apply_tool_switches()
        entries = self._tool_catalogue()
        errs = plugin_errors()
        note = ("Skipped plug-ins: " + "; ".join(errs)) if errs else ""
        self.tools_popup.set_entries(entries, self._tools_summary(entries), self.accent(), note)
        pos = self.tools_btn.mapToGlobal(QPoint(0, self.tools_btn.height() + 6))  # drops down under the box
        scr = self.tools_btn.screen().availableGeometry() if self.tools_btn.screen() else None
        if scr is not None:  # keep the whole list on screen
            pos.setX(max(scr.left() + 8, min(pos.x(), scr.right() - self.tools_popup.width() - 8)))
        self.tools_popup.move(pos)
        self.tools_popup.show()
        self.tools_popup.raise_()

    def toggle_tools(self) -> None:
        if self.tools_popup.isVisible():
            self.tools_popup.hide()
        elif time.monotonic() - self.tools_popup.hidden_at > 0.25:  # this click did not just close it
            self.open_tools()

    def on_tool_switch(self, name: str, on: bool) -> None:
        self.gui_state.set_tool(name, on)
        if not self.engine.busy:  # a running turn keeps its tools; the change applies from the next message
            self._apply_tool_switches()
        else:
            self._update_tools_btn()
        self.tools_popup.summary.setText(self._tools_summary(self._tool_catalogue()))

    def add_sample_plugin(self, path: str) -> None:
        src = Path(path)
        pdir, _disabled = tool_catalogue.plugin_dir(self.engine.cfg)
        dst = pdir / src.name
        if not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError as e:
                self.show_error(f"Cannot add the plug-in: {e}")
                return
        self.reload_plugins()

    def reload_plugins(self) -> None:
        """Load plug-ins again (rebuilds the session; the chat and its history stay)."""
        if self.engine.busy:
            self.show_error("A reply is running. Press Stop first, then reload the plug-ins.")
            return
        try:
            self.engine.set_model(self.engine.model)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot reload plug-ins: {e}")
            return
        self._apply_tool_switches()
        if self.tools_popup.isVisible():
            self.open_tools()

