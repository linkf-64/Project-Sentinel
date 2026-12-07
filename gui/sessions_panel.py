"""Chat list: the chat row widget, hover sidebar, rail, search, pin, rename, delete, export and open."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRect, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QCursor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QToolButton,
    QWidget,
)

from core.config import ROOT
from gui.anim import fade_in, flash_item, mix_color, slide_geometry
from gui.state import date_group
from gui.style import MODE_LABELS, MUTED
from gui.theme import theme_for
from gui.widgets import ElidedLabel, Spinner, dot_icon, hbox, icon, plain_tip, repolish, set_checked_quietly, vbox


def clean_title(text: str | None) -> str:
    """A chat title on one line: markdown marks and line breaks removed."""
    t = re.sub(r"[`*_#>~|\[\]]+", "", text or "")
    t = " ".join(t.split())
    return t or "Untitled chat"


class SessionRow(QWidget):
    """One chat in the list: a dot in the colour of the model it used (spinner while a reply runs), the title,
    and pin / more buttons that show on hover. An optional group label (Pinned, Today, ...) sits above it.
    Clicks outside the buttons fall through to the list, so selection, Ctrl/Shift+click and opening still work."""

    pin_clicked = Signal()
    more_clicked = Signal(QWidget)
    HEIGHT, HEADER = 36, 32
    COLORS = {"hover": "#1c1c20", "sel": "#000000", "accent": "#ffffff"}  # set from the theme by the window

    def __init__(self, title: str, header: str = "", color: str | None = None, pinned: bool = False,
                 running: bool = False, tip: str = "") -> None:
        super().__init__()
        self.setObjectName("sessRow")
        lay = vbox(self, spacing=0)
        if header:
            h = QLabel(header)
            h.setObjectName("sessGroup")
            h.setContentsMargins(10, 12, 0, 4)
            lay.addWidget(h)
        self.pill = QFrame()
        self.pill.setObjectName("sessPill")
        self.pill.setFixedHeight(self.HEIGHT - 4)
        hl = hbox(self.pill, (10, 0, 4, 0), 8)
        if running:  # a reply is being written in this chat
            spin = Spinner(color or "#a0a0a8", 12)
            spin.setToolTip("Sentinel is replying")
            hl.addWidget(spin, 0, Qt.AlignVCenter)
        self.title = ElidedLabel(clean_title(title))
        self.title.setObjectName("sessTitle")
        self.title.setToolTip(plain_tip(tip) if tip else "")
        hl.addWidget(self.title, 1)
        self.pin_btn = QToolButton()
        self.pin_btn.setObjectName("rowBtn")
        self.pin_btn.setProperty("on", pinned)
        self.pin_btn.setToolTip("Unpin" if pinned else "Pin to top")
        self.pin_btn.setIcon(icon("pin", "#f2f2f2" if pinned else "#a0a0a8", size=16))
        self.pin_btn.clicked.connect(self.pin_clicked.emit)
        hl.addWidget(self.pin_btn)
        self.more_btn = QToolButton()
        self.more_btn.setObjectName("rowBtn")
        self.more_btn.setToolTip("More actions")
        self.more_btn.setIcon(icon("more", "#a0a0a8", size=16))
        self.more_btn.clicked.connect(lambda: self.more_clicked.emit(self.more_btn))
        hl.addWidget(self.more_btn)
        lay.addWidget(self.pill)
        self.pinned, self._hover, self._sel = pinned, False, False
        self._t, self._flash = 0.0, 0.0  # hover amount and "new chat" flash, 0..1
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(140)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_t)
        self._flash_anim = QVariantAnimation(self)
        self._flash_anim.setDuration(1100)
        self._flash_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._flash_anim.valueChanged.connect(self._set_flash)
        self._show_actions()
        self._paint_bg()

    # ---- motion
    def _set_t(self, v) -> None:
        self._t = float(v)
        self._paint_bg()

    def _set_flash(self, v) -> None:
        self._flash = float(v)
        self._paint_bg()

    def _paint_bg(self) -> None:
        """Background of the row: eased hover tint, the selected colour, plus a fading accent flash."""
        sel, hov, acc = (QColor(self.COLORS[k]) for k in ("sel", "hover", "accent"))
        if self._sel:
            c, a = sel, 255
        else:
            c, a = hov, int(255 * self._t)
        if self._flash > 0:
            f = 0.35 * self._flash
            c = mix_color(c, acc, f)
            a = max(a, int(255 * f * 2))
        self.pill.setStyleSheet(f"QFrame#sessPill {{ background: rgba({c.red()},{c.green()},{c.blue()},{a}); }}")

    def animate_in(self, delay: int = 0) -> None:
        """Fade in while sliding a few pixels from the left (staggered by the caller)."""
        fade_in(self, dur=260, delay=delay)
        lay = self.layout()
        lay.setContentsMargins(14, 0, 0, 0)
        slide = QVariantAnimation(self)
        slide.setDuration(300)
        slide.setStartValue(14)
        slide.setEndValue(0)
        slide.setEasingCurve(QEasingCurve.OutCubic)
        slide.valueChanged.connect(lambda v: lay.setContentsMargins(int(v), 0, 0, 0))
        QTimer.singleShot(max(0, delay), slide.start)

    def flash(self) -> None:
        """A soft accent glow that fades out: this chat was just created."""
        self._flash_anim.stop()
        self._flash_anim.setStartValue(1.0)
        self._flash_anim.setEndValue(0.0)
        self._flash_anim.start()

    def row_height(self) -> int:
        return self.HEIGHT + (self.HEADER if self.layout().count() > 1 else 0)

    def _show_actions(self) -> None:
        self.pin_btn.setVisible(self._hover or self.pinned)
        self.more_btn.setVisible(self._hover)

    def _restyle(self) -> None:
        self.pill.setProperty("hover", self._hover)
        self.pill.setProperty("sel", self._sel)
        repolish(self.pill)
        repolish(self.title)
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._t)
        self._hover_anim.setEndValue(1.0 if self._hover else 0.0)
        self._hover_anim.start()
        self._paint_bg()

    def set_selected(self, on: bool) -> None:
        self._sel = on
        self._restyle()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._hover = True
        self._show_actions()
        self._restyle()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = False
        self._show_actions()
        self._restyle()
        super().leaveEvent(ev)


class SessionsMixin:
    """Methods of MainWindow; they use the widgets and state that MainWindow builds."""

    def toggle_side_pin(self, on: bool) -> None:
        """The chat-list button: keep the list open next to the chat (it still slides in on the left edge)."""
        self._side_pinned = on
        self.rail.hide()
        self.shell.lay.setContentsMargins(self.side.width() if on else 0, 0, 0, 0)
        self.show_sidebar(on, force=True)

    def collapse_side(self) -> None:
        """Shrink the chat list to the narrow rail (dots for recent chats)."""
        self._side_pinned = False
        self.show_sidebar(False, force=True)
        self.rail.setGeometry(0, 0, self.rail.width(), self.shell.height())
        self.rail.show()
        self.rail.raise_()
        self.shell.lay.setContentsMargins(self.rail.width(), 0, 0, 0)
        set_checked_quietly(self.side_btn, True)

    def expand_side(self) -> None:
        if self.side_btn.isChecked():
            self.toggle_side_pin(True)
        else:
            self.side_btn.setChecked(True)

    def focus_chat_search(self) -> None:
        if self.rail.isVisible():
            self.expand_side()
        else:
            self.show_sidebar(True)
        self.search.setFocus()
        self.search.selectAll()

    def show_sidebar(self, on: bool, force: bool = False) -> None:
        if not on and self._side_pinned and not force:
            return  # pinned open with the chat-list button
        self._side_leave = 0
        w, h = self.side.width(), self.shell.height()
        if on:
            if self.side.isVisible():
                self.side.setGeometry(0, 0, w, h)
                return
            self.side.setGeometry(-w, 0, w, h)
            self.side.show()
            self.side.raise_()
            self._animate_rows()  # rows follow the panel in, one after another
            slide_geometry(self.side, QRect(-w, 0, w, h), QRect(0, 0, w, h))
        else:
            if not self.side.isVisible():
                return
            slide_geometry(self.side, QRect(0, 0, w, h), QRect(-w, 0, w, h),
                           on_finish=self.side.hide)

    def _check_sidebar(self) -> None:
        """Show the chat list when the mouse touches the left edge; hide it when the mouse leaves it."""
        p = self.shell.mapFromGlobal(QCursor.pos())
        if not self.side.isVisible():
            if self.isActiveWindow() and self.shell.rect().contains(p) and p.x() <= 6 and not self.rail.isVisible():
                self.show_sidebar(True)
            return
        if self._side_pinned:
            return
        busy_ui = QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None
        if busy_ui or self.search.hasFocus() or self.side.geometry().adjusted(0, 0, 24, 0).contains(p):
            self._side_leave = 0
            return
        self._side_leave += 1
        if self._side_leave >= 4:  # about 0.3 s outside
            self.show_sidebar(False)


    def refresh_sessions(self, animate: bool = False) -> None:
        """Chats grouped Pinned / Today / Yesterday / Previous 7 days / Older, one row per chat.
        animate: rows fade in one after another (filter, search). A chat that is new since the last refresh
        always slides in with a short glow."""
        q = self.search.text().strip()
        ok, rows = self.attempt("Session search failed", self.engine.search_sessions, q)
        if not ok:
            return
        rows = [r for r in rows if r.get("n", 1)]  # a new chat appears once its first prompt is in
        cur = self.engine.session_id
        st = self.gui_state
        if self._chat_filter != "all":
            rows = [r for r in rows if st.chat_info(r["id"]).get("mode") == self._chat_filter]
        ordered = [(r, "Pinned") for r in rows if st.is_pinned(r["id"])] + \
                  [(r, date_group(r.get("created_at"))) for r in rows if not st.is_pinned(r["id"])]
        running = self.engine.busy
        self.sessions.blockSignals(True)
        self.sessions.clear()
        prev = None
        for r, grp in ordered:
            sid = r["id"]
            info = st.chat_info(sid)
            color = theme_for(info["model"])["accent"] if info.get("model") else None
            tip = r["title"]
            if info:
                tip += f"  ·  {self.engine.model_label(info.get('model'))}  ·  {MODE_LABELS.get(info.get('mode'), '')}"
            sub = r["date"] + (f"  -  {r['snippet']}" if r.get("snippet") else "")
            it = QListWidgetItem()
            it.setData(Qt.UserRole, sid)
            it.setData(Qt.UserRole + 1, r["title"])
            it.setToolTip(plain_tip(f"{tip}\n{sub}"))
            row = SessionRow(
                r["title"], grp if grp != prev else "", color, st.is_pinned(sid), running and sid == cur, tip
            )
            prev = grp
            it.setSizeHint(QSize(0, row.row_height()))
            self.sessions.addItem(it)
            self.sessions.setItemWidget(it, row)
            row.pin_clicked.connect(lambda s_=sid: self.toggle_pin(s_))
            if animate and self.sessions.count() <= 14:
                row.animate_in(22 * (self.sessions.count() - 1))
            elif self._seen_sids is not None and sid not in self._seen_sids:
                row.animate_in()
                row.flash()
            row.more_clicked.connect(lambda btn, i=it: self.row_menu(i, btn))
            if sid == cur:
                self.sessions.setCurrentItem(it)
        self.sessions.blockSignals(False)
        self._sync_rows()
        self._fill_rail(ordered)
        if not q and self._chat_filter == "all":
            self._seen_sids = {r["id"] for r in rows}

    def _animate_rows(self) -> None:
        for i in range(min(14, self.sessions.count())):
            w = self.sessions.itemWidget(self.sessions.item(i))
            if w is not None:
                w.animate_in(22 * i)

    def _sync_rows(self) -> None:
        for i in range(self.sessions.count()):
            it = self.sessions.item(i)
            w = self.sessions.itemWidget(it)
            if w is not None:
                w.set_selected(it.isSelected())

    def _fill_rail(self, ordered: list) -> None:
        while self.rail_dots.count():
            w = self.rail_dots.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        cur = self.engine.session_id
        for r, _grp in ordered[:7]:
            info = self.gui_state.chat_info(r["id"])
            b = QToolButton()
            b.setObjectName("railDot")
            b.setCheckable(True)
            b.setChecked(r["id"] == cur)
            b.setFixedSize(44, 40)
            b.setIcon(dot_icon(theme_for(info["model"])["accent"] if info.get("model") else "#4a4a52", 12))
            b.setToolTip(plain_tip(r["title"]))
            b.clicked.connect(lambda _c=False, sid=r["id"]: self.open_sid(sid))
            self.rail_dots.addWidget(b, 0, Qt.AlignHCenter)

    def open_sid(self, sid: str) -> None:
        for i in range(self.sessions.count()):
            if self.sessions.item(i).data(Qt.UserRole) == sid:
                self.open_item(self.sessions.item(i), force=True)
                return

    def set_chat_filter(self, key: str) -> None:
        self._chat_filter = key
        for k, b in self.filter_btns.items():
            b.setChecked(k == key)
        accent = self.accent()
        self.filter_action.setIcon(icon("filter", accent if key != "all" else MUTED, size=16))
        self.search.setPlaceholderText({"all": "Search", "kali": "Search Kali chats",
                                        "regular": "Search Regular chats"}[key])
        self.refresh_sessions(animate=True)

    def toggle_pin(self, sid: str) -> None:
        self.gui_state.toggle_pin(sid)
        self.refresh_sessions()

    def row_menu(self, item: QListWidgetItem, btn: QWidget) -> None:
        sid = item.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Open", lambda: self.open_item(item, force=True))
        m.addAction("Rename...", lambda: self.rename_item(item))
        m.addAction("Unpin" if self.gui_state.is_pinned(sid) else "Pin to top", lambda: self.toggle_pin(sid))
        m.addAction("Export as Markdown...", lambda: self.export_chat(item))
        m.addSeparator()
        m.addAction("Delete chat...", lambda: self.delete_items([item]))
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def export_chat(self, item: QListWidgetItem) -> None:
        sid, title = item.data(Qt.UserRole), item.data(Qt.UserRole + 1) or "chat"
        ok, msgs = self.attempt("Cannot export", self.engine.load_messages, sid)
        if not ok:
            return
        safe = re.sub(r"[^\w\- ]+", "", title).strip()[:60] or "chat"
        path, _ = QFileDialog.getSaveFileName(self, "Export chat", str(ROOT / "reports" / f"{safe}.md"),
                                              "Markdown (*.md)")
        if not path:
            return
        lines = [f"# {title}", ""]
        for msg in msgs:
            if msg["role"] == "tool":
                lines += [f"`tool: {msg['text']}`", ""]
            else:
                lines += [f"**{'You' if msg['role'] == 'user' else 'Sentinel'}:** {msg['text']}", ""]
        try:
            Path(path).write_text("\n".join(lines), encoding="utf-8")
        except OSError as e:
            self.show_error(f"Cannot export: {e}")
            return
        self.notify(f"Chat exported to {path}")


    def new_session(self) -> None:
        if self.engine.busy:
            return
        if not self.attempt("", self.engine.new_session)[0]:
            return
        self._clear_chat_view()
        self.show_welcome(True)
        self.refresh_sessions()
        self.update_status()
        it = self.sessions.currentItem()
        if it is not None:
            flash_item(self.sessions, it)  # highlight the just-created chat
        self.input.setFocus()

    def _clear_chat_view(self) -> None:
        """Empty the chat column and the Kali panel for another chat."""
        self.chat.clear()
        self.kali_panel.clear_session()
        self._runs.clear()
        self._assistant = None

    def selected_items(self) -> list[QListWidgetItem]:
        items = self.sessions.selectedItems()
        if not items and self.sessions.currentItem() is not None:
            items = [self.sessions.currentItem()]
        return items

    def session_menu(self, pos) -> None:
        item = self.sessions.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():  # right-click outside the selection: act on this chat only
            self.sessions.clearSelection()
            item.setSelected(True)
            self.sessions.setCurrentItem(item)
        sel = self.selected_items()
        m = QMenu(self)
        if len(sel) == 1:
            m.addAction("Open", lambda: self.open_item(item, force=True))
            m.addAction("Rename...", lambda: self.rename_item(item))
            m.addSeparator()
            m.addAction("Delete chat...", lambda: self.delete_items([item]))
        else:
            m.addAction(f"Delete {len(sel)} chats...", lambda: self.delete_items(sel))
        m.addSeparator()
        m.addAction("Select all", self.sessions.selectAll)
        m.exec(self.sessions.viewport().mapToGlobal(pos))

    def rename_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        old = item.data(Qt.UserRole + 1) or ""
        text, ok = QInputDialog.getText(self, "Rename chat", "New name:", QLineEdit.Normal,
                                        "" if old == "(new chat)" else old)
        if not ok:
            return
        if not self.attempt("Cannot rename chat", self.engine.rename_session, item.data(Qt.UserRole), text)[0]:
            return
        self.refresh_sessions()

    def confirm_delete(self, title) -> bool:
        """title: one chat title (str) or the titles of several chats (list)."""
        many = isinstance(title, list)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete chats" if many else "Delete chat")
        if many:
            shown = "\n".join(f"- {t}" for t in title[:8]) + (
                f"\n... and {len(title) - 8} more" if len(title) > 8 else ""
            )
            box.setText(f"Delete these {len(title)} chats?\n\n{shown}")
        else:
            box.setText(f"Delete the chat \"{title}\"?")
        box.setInformativeText("All their messages are deleted. You cannot undo this.\n"
                               "Tool runs stay in the activity log." if many else
                               "All its messages are deleted. You cannot undo this.\n"
                               "Tool runs stay in the activity log.")
        yes = box.addButton("Delete", QMessageBox.DestructiveRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def delete_item(self, item: QListWidgetItem | None) -> None:
        self.delete_items([item] if item is not None else [])

    def delete_items(self, items: list[QListWidgetItem]) -> None:
        """Delete one or more chats after one confirmation."""
        if not items:
            self.show_error("Select a chat in the list first.")
            return
        if self.engine.busy:
            self.show_error("A reply is running. Press Stop first.")
            return
        sids = [it.data(Qt.UserRole) for it in items]
        titles = [it.data(Qt.UserRole + 1) or "this chat" for it in items]
        if not self.confirm_delete(titles[0] if len(titles) == 1 else titles):
            return
        was_open = self.engine.session_id in sids
        if not self.attempt("Cannot delete", self.engine.delete_sessions, sids)[0]:
            return
        self.gui_state.forget(sids)
        if was_open:
            self.chat.clear()
            self._assistant = None
            self.show_welcome(True)
            self.notify("Chat deleted." if len(sids) == 1 else f"{len(sids)} chats deleted.")
        self.refresh_sessions()
        self.update_status()

    def open_item(self, item: QListWidgetItem, force: bool = False) -> None:
        if not force and QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return  # Ctrl/Shift+click selects several chats; it does not open one
        sid = item.data(Qt.UserRole)
        if sid == self.engine.session_id:
            return
        if self.engine.busy:
            self.show_error("A reply is running. Press Stop first.")
            self.refresh_sessions()
            return
        ok, msgs = self.attempt("Cannot open session", lambda: (self.engine.open_session(sid),
                                                                 self.engine.load_messages(sid))[1])
        if not ok:
            return
        self._clear_chat_view()
        self.show_welcome(False)
        self.show_sidebar(False)
        n = len(msgs)
        for i, m in enumerate(msgs):
            k = i - (n - 12)  # the last 12 messages come in one after another; older ones appear at once
            self.chat.next_anim = k * 45 if k >= 0 else -1
            if m["role"] == "tool":
                self.chat.add_tool_line("tool: " + m["text"])
            else:
                self.chat.add_message(m["role"], m["text"])
        self.chat.next_anim = None
        for b in self.chat.bubbles:
            b.flush()
        self.update_status()

