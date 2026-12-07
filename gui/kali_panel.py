"""Kali mode's right-hand panel: the scope radar, recent tool runs and findings."""
from __future__ import annotations

import math
import zlib
from html import escape

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gui.widgets import WARN, vbox

MONO = "'JetBrains Mono','DejaVu Sans Mono',monospace"
SCOPE_KINDS = {"in": "in", "out": "out", "excluded": "excl"}  # findings.scope_kind -> radar blip kind
SCOPE_WORDS = {"in": "in scope", "out": "outside scope", "excluded": "excluded target"}


class ScopeRadar(QWidget):
    """Radar of scope.yaml targets. Tool runs ping the targets they hit; attempts outside scope blink amber."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(220, 220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(240)
        self.accent = "#ff3b4a"
        self.center_label = ""
        self.blips: dict[str, dict] = {}  # label -> {"kind": in|excl|out, "hit": bool}
        self._a = 0.0
        self._t = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._timer.start(40)
        self.setToolTip("Scope radar: filled dots are in scope, grey rings are excluded, amber rings were "
                        "attempts outside scope. A target pulses while a tool runs against it.")

    def _step(self) -> None:
        if not self.isVisible():
            return
        self._a = (self._a + 2.2) % 360
        self._t += 0.04
        self.update()

    def set_targets(self, inside: list[str], excluded: list[str], center: str = "") -> None:
        keep = {k: v for k, v in self.blips.items() if v["kind"] == "out"}
        self.blips = {t: {"kind": "in", "hit": False} for t in inside}
        self.blips.update({t: {"kind": "excl", "hit": False} for t in excluded})
        self.blips.update(keep)
        self.center_label = center
        self.update()

    def touch(self, label: str, kind: str) -> None:
        """Add `label` if new (kind in|out|excl) and make it pulse."""
        b = self.blips.setdefault(label, {"kind": kind, "hit": False})
        if kind == "out":
            b["kind"] = "out"
        b["hit"] = True
        self.update()

    def release(self, label: str) -> None:
        if label in self.blips:
            self.blips[label]["hit"] = False
            self.update()

    def _pos(self, label: str, kind: str, cx: float, cy: float, R: float) -> QPointF:
        h = zlib.crc32(label.encode("utf-8"))
        ang = math.radians(h % 360)
        r = {"in": 0.3 + (h >> 9) % 35 / 100, "excl": 0.78, "out": 0.9}[kind]
        return QPointF(cx + R * r * math.cos(ang), cy - R * r * math.sin(ang))

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 4
        cx, cy, R = self.width() / 2, self.height() / 2, side / 2
        acc = QColor(self.accent)
        g = QRadialGradient(QPointF(cx, cy), R)
        a0 = QColor(acc)
        a0.setAlpha(34)
        a1 = QColor(acc)
        a1.setAlpha(0)
        g.setColorAt(0, a0)
        g.setColorAt(1, a1)
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawEllipse(QPointF(cx, cy), R, R)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        for f in (1 / 3, 2 / 3):
            p.drawEllipse(QPointF(cx, cy), R * f, R * f)
        p.drawLine(QPointF(cx - R, cy), QPointF(cx + R, cy))
        p.drawLine(QPointF(cx, cy - R), QPointF(cx, cy + R))
        sweep = QConicalGradient(QPointF(cx, cy), -self._a)
        s0 = QColor(acc)
        s0.setAlpha(95)
        s1 = QColor(acc)
        s1.setAlpha(0)
        sweep.setColorAt(0.0, s0)
        sweep.setColorAt(0.2, s1)
        sweep.setColorAt(1.0, s1)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sweep))
        p.drawEllipse(QPointF(cx, cy), R, R)
        f = QFont("JetBrains Mono")
        f.setStyleHint(QFont.Monospace)
        f.setPointSizeF(7.5)
        p.setFont(f)
        if self.center_label:
            p.setPen(QColor(160, 160, 168))
            p.drawText(QRectF(cx - 60, cy + 4, 120, 14), Qt.AlignHCenter, self.center_label)
        fm = p.fontMetrics()
        colors = {"in": acc, "excl": QColor(160, 160, 168), "out": QColor(WARN)}
        for label, b in self.blips.items():
            pt = self._pos(label, b["kind"], cx, cy, R)
            col = colors[b["kind"]]
            if b["kind"] == "in":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawEllipse(pt, 4.5, 4.5)
            else:
                blink = b["kind"] != "out" or int(self._t * 2) % 2 == 0
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(col if blink else QColor(col.red(), col.green(), col.blue(), 60), 2))
                p.drawEllipse(pt, 4, 4)
            if b["hit"]:
                ph = (self._t % 1.0)
                ring = QColor(col)
                ring.setAlpha(int(255 * (1 - ph)))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(ring, 2))
                p.drawEllipse(pt, 5 + 10 * ph, 5 + 10 * ph)
            tw = fm.horizontalAdvance(label) + 8
            x = min(max(2.0, pt.x() - tw / 2), self.width() - tw - 2)
            box = QRectF(x, pt.y() + 7, tw, fm.height() + 2)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawRoundedRect(box, 3, 3)
            p.setPen(QColor("#f2f2f2"))
            p.drawText(box, Qt.AlignCenter, label)
        p.end()


# ------------------------------------------------------------------ Kali panel
class KaliPanel(QFrame):
    """Right-hand panel in Kali mode: scope radar, recent tool runs and findings."""

    report_requested = Signal()
    scope_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("kaliPanel")
        self.setFixedWidth(300)
        outer = vbox(self, (16, 14, 16, 14), 10)

        row = QHBoxLayout()
        h = QLabel("SCOPE")
        h.setObjectName("panelHead")
        row.addWidget(h)
        row.addStretch(1)
        self.scope_info = QLabel("")
        self.scope_info.setObjectName("panelMuted")
        row.addWidget(self.scope_info)
        outer.addLayout(row)
        self.radar = ScopeRadar()
        outer.addWidget(self.radar)
        self.legend = QLabel()
        self.legend.setObjectName("panelMuted")
        self.legend.setTextFormat(Qt.RichText)
        outer.addWidget(self.legend)
        open_scope = QPushButton("Open scope.yaml")
        open_scope.setObjectName("tbtn")
        open_scope.clicked.connect(self.scope_requested.emit)
        outer.addWidget(open_scope, 0, Qt.AlignLeft)

        self.runs = QVBoxLayout()
        self.runs.setSpacing(6)
        outer.addLayout(self.runs)

        row = QHBoxLayout()
        h = QLabel("FINDINGS")
        h.setObjectName("panelHead")
        row.addWidget(h)
        row.addStretch(1)
        self.count = QLabel("0 items")
        self.count.setObjectName("panelMuted")
        row.addWidget(self.count)
        outer.addLayout(row)
        self.flist = QVBoxLayout()
        self.flist.setSpacing(6)
        outer.addLayout(self.flist)
        self.empty = QLabel("Findings from tool runs in this chat show up here.")
        self.empty.setObjectName("panelMuted")
        self.empty.setWordWrap(True)
        self.flist.addWidget(self.empty)
        outer.addStretch(1)
        self.report_btn = QPushButton("Build report")
        self.report_btn.setEnabled(False)
        self.report_btn.setToolTip("Ask Sentinel to write a short report from these findings")
        self.report_btn.clicked.connect(self.report_requested.emit)
        outer.addWidget(self.report_btn)
        self.findings: list[dict] = []
        self._run_rows: list[QLabel] = []
        self.set_accent("#ff3b4a")

    def set_accent(self, color: str) -> None:
        self.radar.accent = color
        self.legend.setText(f"<span style='color:{color}'>&#9679;</span> In scope &nbsp; "
                            f"<span style='color:#a0a0a8'>&#9675;</span> Excluded &nbsp; "
                            f"<span style='color:{WARN}'>&#9675;</span> Outside scope")
        self.radar.update()

    def set_scope(self, scope: dict) -> None:
        inside = scope.get("domains", [])
        cidrs = scope.get("cidrs", [])
        self.radar.set_targets(inside, scope.get("excluded", []), ", ".join(cidrs[:2]))
        self.scope_info.setTextFormat(Qt.PlainText)
        self.scope_info.setText(scope.get("engagement", ""))

    def run_started(self, text: str) -> QLabel:
        lab = QLabel()
        lab.setObjectName("runRow")
        lab.setTextFormat(Qt.RichText)
        lab.setWordWrap(True)
        self._set_run(lab, text, "running", False)
        self.runs.insertWidget(0, lab)
        self._run_rows.insert(0, lab)
        while len(self._run_rows) > 4:
            old = self._run_rows.pop()
            old.deleteLater()
        return lab

    @staticmethod
    def _set_run(lab: QLabel, text: str, meta: str, warn: bool) -> None:
        col = WARN if warn else "#a0a0a8"
        lab.setText(f"<span style=\"font-family:{MONO}\">{escape(text)}</span><br>"
                    f"<span style='color:{col};font-size:8.5pt'>{escape(meta)}</span>")
        lab.setProperty("text_", text)

    def run_finished(self, lab: QLabel, meta: str, warn: bool) -> None:
        try:
            self._set_run(lab, lab.property("text_") or "", meta, warn)
        except RuntimeError:
            pass

    def tool_started(self, name: str, targets: list[str]) -> QLabel:
        """A tool run began: add its row and make the known targets it hits pulse. Returns the row."""
        row = self.run_started(f"{name} → {targets[0]}" if targets else name)
        for t in targets:
            if t in self.radar.blips:
                self.radar.touch(t, self.radar.blips[t]["kind"])
        return row

    def tool_finished(self, row: QLabel, name: str, targets: list[str], kind: str, meta: str,
                      findings: list[dict]) -> None:
        """A tool run ended. `kind` is gui.findings.scope_kind() of its audit record; `meta` the card's summary."""
        for t in targets:
            if kind in SCOPE_KINDS:
                self.radar.touch(t, SCOPE_KINDS[kind])
            self.radar.release(t)
        meta = "  ·  ".join(x for x in (SCOPE_WORDS.get(kind, ""), meta) if x)
        self.run_finished(row, meta, kind in ("out", "excluded"))
        self.add_findings([f for f in findings if f.get("text") and not f.get("chip_only")], name)

    def add_findings(self, items: list[dict], source: str) -> None:
        for f in items:
            if not f.get("text") or any(x["text"] == f["text"] for x in self.findings):
                continue
            self.findings.append({**f, "src": source})
            self.empty.hide()
            sev = f.get("sev", "Info")
            col = WARN if sev == "Medium" else "#a0a0a8"
            lab = QLabel(f"<span style='color:{col};font-size:8pt;font-weight:700'>{escape(sev.upper())}</span><br>"
                         f"{escape(f['text'])}<br><span style='color:#a0a0a8;font-size:8.5pt'>{escape(source)}</span>")
            lab.setObjectName("findRow")
            lab.setTextFormat(Qt.RichText)
            lab.setWordWrap(True)
            self.flist.addWidget(lab)
        n = len(self.findings)
        self.count.setText(f"{n} item{'s' if n != 1 else ''}")
        self.report_btn.setEnabled(n > 0)

    def clear_session(self) -> None:
        self.findings = []
        for lab in self._run_rows:
            lab.deleteLater()
        self._run_rows = []
        while self.flist.count() > 1:
            it = self.flist.takeAt(1)
            if it.widget():
                it.widget().deleteLater()
        self.empty.show()
        self.count.setText("0 items")
        self.report_btn.setEnabled(False)
        for b in self.radar.blips.values():
            b["hit"] = False
        self.radar.blips = {k: v for k, v in self.radar.blips.items() if v["kind"] != "out"}
        self.radar.update()

    def report_prompt(self) -> str:
        lines = [f"- [{f.get('sev', 'Info')}] {f['text']} (from {f['src']})" for f in self.findings]
        return ("Write a short pentest report for this engagement from these findings. Group them by host, "
                "rate severity, and give one fix per finding:\n" + "\n".join(lines))
