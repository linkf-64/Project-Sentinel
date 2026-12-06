"""Dialogs: confirmation, notes search, activity log and scope."""
from __future__ import annotations

import json
from html import escape
from typing import TYPE_CHECKING

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
)

from gui.style import ACCENT, DANGER, FAINT, MUTED, TEXT
from gui.widgets import vbox

if TYPE_CHECKING:
    from gui.app import MainWindow

class ConfirmDialog(QDialog):
    """Modal, red border. Only the exact word 'confirm' enables approval."""

    def __init__(self, prompt: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("confirm")
        self.setWindowTitle("Confirmation required")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.answer: str | None = None
        lay = vbox(self, (22, 18, 22, 18), 12)
        title = QLabel("Confirmation required")
        title.setObjectName("confirmTitle")
        lay.addWidget(title)
        box = QPlainTextEdit(prompt)
        box.setReadOnly(True)
        box.setMinimumHeight(140)
        lay.addWidget(box)
        lay.addWidget(QLabel("Type  confirm  to approve. Anything else, Cancel or closing this window denies."))
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("confirm")
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.ok_btn = QPushButton("Approve")
        self.ok_btn.setObjectName("danger")
        self.ok_btn.setEnabled(False)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self.edit.textChanged.connect(lambda t: self.ok_btn.setEnabled(t.strip().lower() == "confirm"))
        self.edit.returnPressed.connect(self._approve)
        self.ok_btn.clicked.connect(self._approve)
        self.cancel_btn.clicked.connect(self.reject)
        self.cancel_btn.setDefault(True)
        self.edit.setFocus()

    def _approve(self) -> None:
        if self.edit.text().strip().lower() == "confirm":
            self.answer = self.edit.text()
            self.accept()


class NotesDialog(QDialog):
    def __init__(self, win: MainWindow) -> None:
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Search notes")
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search your notes (semantic)...")
        self.go = QPushButton("Search")
        self.go.setObjectName("primary")
        self.reindex = QPushButton("Re-index notes")
        row.addWidget(self.query, 1)
        row.addWidget(self.go)
        row.addWidget(self.reindex)
        lay.addLayout(row)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{MUTED}")
        lay.addWidget(self.status)
        self.results = QTextBrowser()
        self.results.setObjectName("plain")
        lay.addWidget(self.results, 1)
        self.query.returnPressed.connect(self.search)
        self.go.clicked.connect(self.search)
        self.reindex.clicked.connect(self.do_reindex)

    def search(self) -> None:
        q = self.query.text().strip()
        if not q:
            return
        self.status.setText("Searching...")
        self.go.setEnabled(False)

        def ok(hits) -> None:
            self.go.setEnabled(True)
            if not hits:
                self.status.setText("No results. Is the notes index built? Try Re-index notes.")
                self.results.setHtml("")
                return
            self.status.setText(f"{len(hits)} result(s)")
            parts = []
            for i, h in enumerate(hits, 1):
                parts.append(f"<p><b style='color:{ACCENT}'>[{i}] {escape(h['citation'])}</b> "
                             f"<span style='color:{FAINT}'>score {h['score']:.2f}</span></p>"
                             f"<pre style='color:{TEXT}'>{escape(h['snippet'][:1200])}</pre><hr>")
            self.results.setHtml("".join(parts))

        def err(e: Exception) -> None:
            self.go.setEnabled(True)
            self.status.setText(f"Search failed: {type(e).__name__}: {e}")

        self.win.run_bg(lambda: self.win.engine.search_notes(q), ok, err)

    def do_reindex(self) -> None:
        self.reindex.setEnabled(False)
        self.status.setText("Re-indexing notes (the first run loads the embedding model)...")

        def ok(stats) -> None:
            self.reindex.setEnabled(True)
            self.status.setText("Re-index done: " + ", ".join(f"{k}={v}" for k, v in stats.items()))

        def err(e: Exception) -> None:
            self.reindex.setEnabled(True)
            self.status.setText(f"Re-index failed: {type(e).__name__}: {e}")

        self.win.run_bg(self.win.engine.reindex_notes, ok, err)


class ActivityDialog(QDialog):
    COLS = ("Time", "Tool", "Target / args", "Status")

    def __init__(self, win: MainWindow) -> None:
        super().__init__(win)
        self.win = win
        self.rows: list[dict] = []
        self.shown: list[dict] = []  # rows in the table, newest first
        self.setWindowTitle("Activity log")
        self.resize(900, 600)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by tool, target or status...")
        self.refresh_btn = QPushButton("Refresh")
        top.addWidget(self.filter, 1)
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for col in range(len(self.COLS)):
            hh.setSectionResizeMode(col, QHeaderView.Stretch if col == 2 else QHeaderView.ResizeToContents)
        lay.addWidget(self.table, 3)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a row to see the command and output.")
        lay.addWidget(self.detail, 2)
        self.count = QLabel("")
        lay.addWidget(self.count)
        self.filter.textChanged.connect(self.apply)
        self.refresh_btn.clicked.connect(self.reload)
        self.table.itemSelectionChanged.connect(self.show_detail)

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.reload()

    def reload(self) -> None:
        try:
            self.rows = self.win.engine.audit_entries()
        except Exception as e:  # noqa: BLE001
            self.rows = []
            self.count.setText(f"Cannot read the audit log: {e}")
        self.apply()

    def apply(self) -> None:
        q = self.filter.text().strip().lower()
        shown = [
            r for r in self.rows if not q or q in " ".join((r["tool"], r["target"], r["status"], r["time"])).lower()
        ]
        self.shown = shown[::-1]  # newest first
        self.table.setRowCount(len(self.shown))
        for i, r in enumerate(self.shown):
            for j, v in enumerate((r["time"], r["tool"], r["target"], r["status"])):
                it = QTableWidgetItem(v)
                if r["status"] in ("BLOCKED", "DECLINED"):
                    it.setForeground(QColor(DANGER))
                elif r["status"].startswith("exit"):
                    it.setForeground(QColor("#e0b341"))
                self.table.setItem(i, j, it)
        self.count.setText(f"{len(self.shown)} of {len(self.rows)} entries")
        self.detail.clear()

    def show_detail(self) -> None:
        sel = self.table.selectedItems()
        if not sel:
            return
        e = self.shown[sel[0].row()]["raw"]
        self.detail.setPlainText(
            f"command: {e.get('command')}\nrisk: {e.get('risk')}   scope: {e.get('scope_decision')}   "
            f"confirmed: {e.get('confirmed')}   exit: {e.get('exit_code')}\nargs: {json.dumps(e.get('args', {}))}\n\n"
            f"{e.get('output') or ''}")


class ScopeDialog(QDialog):
    def __init__(self, win: MainWindow) -> None:
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Scope")
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        self.path = QLabel("")
        self.path.setStyleSheet(f"color:{MUTED}")
        lay.addWidget(self.path)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(QFont("monospace", 10))
        lay.addWidget(self.view, 1)
        note = QLabel("Read-only. Edit scope.yaml in a text editor; the tool layer enforces it.")
        note.setStyleSheet(f"color:{MUTED}")
        lay.addWidget(note)

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.path.setText(str(self.win.engine.scope_path()))
        self.view.setPlainText(self.win.engine.scope_text())


