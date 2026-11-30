"""Widgets for the cleaner Sentinel UI: the living robot, tool cards, the scope radar and the Kali panel."""
from __future__ import annotations

import math
import time
import zlib

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QPushButton, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from gui.logo import STATES, logo_svg, robot_pose

MONO = "'JetBrains Mono','DejaVu Sans Mono',monospace"
WARN = "#f59e0b"  # out-of-scope attempts (differs from every model colour in hue and lightness)

# ------------------------------------------------------------------ icons
_PATHS = {
    "sidebar": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>',
    "panel": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M15 4v16"/>',
    "notes": '<path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z"/><path d="M9 9h6M9 13h4"/>',
    "activity": '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
    "scope": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 12l6-6"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    "send": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2" fill="{c}"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>',
    "check": '<path d="M5 12l5 5 9-10"/>',
    "warn": '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17h.01"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
}


def _icon_pm(name: str, color: str, px: int) -> QPixmap:
    body = _PATHS[name].replace("{c}", color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="{px}" height="{px}" fill="none" '
           f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    pm = QPixmap()
    pm.loadFromData(svg.encode("utf-8"), "SVG")
    return pm


def icon(name: str, color: str = "#a0a0a8", on_color: str | None = None, size: int = 20) -> QIcon:
    """A stroke icon; `on_color` is used for the checked state of a checkable button."""
    ic = QIcon()
    for scale in (1, 2):
        ic.addPixmap(_icon_pm(name, color, size * scale), QIcon.Normal, QIcon.Off)
        ic.addPixmap(_icon_pm(name, on_color or color, size * scale), QIcon.Normal, QIcon.On)
    return ic


def dot_icon(color: str, size: int = 10) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(size * 0.4, size * 0.4, size * 1.2, size * 1.2))
    p.end()
    return QIcon(pm)


# ------------------------------------------------------------------ living robot
class RobotWidget(QWidget):
    """The Sentinel robot, animated per app state (see gui.logo.robot_pose). Error turns it red."""

    def __init__(self, size: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self._state, self._accent = "idle", "#3b82f6"
        self._t0 = time.monotonic()
        self._pm: QPixmap | None = None
        self._key = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(100)

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        state = state if state in STATES else "idle"
        if state == self._state:
            return
        self._state, self._t0 = state, time.monotonic()
        self._timer.setInterval(100 if state == "idle" else 40)
        self._tick()

    def set_accent(self, color: str) -> None:
        self._accent, self._key = color, None
        self._tick()

    def _tick(self) -> None:
        if not self.isVisible():
            return
        pose = robot_pose(self._state, time.monotonic() - self._t0)
        accent = "#ff3b4a" if self._state == "error" else self._accent
        key = (accent, round(pose["eye_sy"], 2), round(pose["eye_dx"], 1), round(pose["eye_op"], 1),
               tuple(round(b, 2) for b in pose["bars"]), pose["tip"], tuple(pose["chip"]), round(pose["glow"], 2))
        if key == self._key:
            return
        self._key = key
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap()
        pm.loadFromData(logo_svg(accent, max(1, round(self._size * dpr)), pose=pose).encode("utf-8"), "SVG")
        pm.setDevicePixelRatio(dpr)
        self._pm = pm
        self.update()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._key = None
        self._tick()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        if self._pm is not None:
            p = QPainter(self)
            p.drawPixmap(0, 0, self._pm)
            p.end()


# ------------------------------------------------------------------ small helpers
class Spinner(QWidget):
    """A small rotating arc while a tool runs."""

    def __init__(self, color: str, size: int = 16) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.color = color
        self._a = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._timer.start(30)

    def _step(self) -> None:
        self._a = (self._a + 12) % 360
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(self.color), 2.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        r = QRectF(2, 2, self.width() - 4, self.height() - 4)
        p.drawArc(r, int(-self._a * 16), 270 * 16)
        p.end()


class FlowLayout(QLayout):
    """Lays children out left to right and wraps them (for finding chips)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test: bool) -> int:
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > rect.right() and line_h > 0:
                x, y = rect.x(), y + line_h + self._sp
                nx, line_h = x + hint.width() + self._sp, 0
            if not test:
                it.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x, line_h = nx, max(line_h, hint.height())
        return y + line_h - rect.y()


def chip(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("chip")
    return lab


# ------------------------------------------------------------------ tool card
class _ClickArea(QWidget):
    clicked = Signal()

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


class ToolCard(QFrame):
    """One tool run in the chat: spinner and timer while it runs; exit code, time, finding chips and the
    full output (from the activity log) when it ends. Click the header to show or hide the output."""

    activity_requested = Signal()

    def __init__(self, name: str, args_text: str, accent: str) -> None:
        super().__init__()
        self.setObjectName("toolCard")
        self.setProperty("state", "running")
        self.name, self.output, self._t0, self.finished = name, "", time.monotonic(), False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = _ClickArea()
        head.setObjectName("toolHead")
        head.setCursor(Qt.PointingHandCursor)
        head.clicked.connect(self.toggle)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 8, 8, 8)
        hl.setSpacing(10)
        self.spinner = Spinner(accent)
        hl.addWidget(self.spinner)
        self.status_icon = QLabel()
        self.status_icon.setFixedSize(16, 16)
        self.status_icon.hide()
        hl.addWidget(self.status_icon)
        lab = QLabel(name)
        lab.setObjectName("toolName")
        hl.addWidget(lab)
        self.args = QLabel(args_text)
        self.args.setObjectName("toolArgs")
        self.args.setToolTip(args_text)
        self.args.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._args_full = args_text
        hl.addWidget(self.args, 1)
        self.meta = QLabel("running")
        self.meta.setObjectName("toolMeta")
        hl.addWidget(self.meta)
        self.chev = QToolButton()
        self.chev.setObjectName("chev")
        self.chev.setIcon(icon("down", "#a0a0a8", size=16))
        self.chev.setToolTip("Show or hide the output")
        self.chev.clicked.connect(self.toggle)
        hl.addWidget(self.chev)
        lay.addWidget(head)

        self.out = QPlainTextEdit()
        self.out.setObjectName("toolOut")
        self.out.setReadOnly(True)
        self.out.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.out.setMaximumHeight(190)
        self.out.hide()
        lay.addWidget(self.out)

        self.foot = QWidget()
        self.foot.setObjectName("toolFoot")
        fl = QHBoxLayout(self.foot)
        fl.setContentsMargins(12, 8, 8, 8)
        fl.setSpacing(6)
        self.chips = QWidget()
        self.flow = FlowLayout(self.chips)
        fl.addWidget(self.chips, 1)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setObjectName("tbtn")
        self.copy_btn.setIcon(icon("copy", "#a0a0a8", size=14))
        self.copy_btn.clicked.connect(self._copy)
        fl.addWidget(self.copy_btn, 0, Qt.AlignTop)
        log_btn = QPushButton("Activity log")
        log_btn.setObjectName("tbtn")
        log_btn.setIcon(icon("activity", "#a0a0a8", size=14))
        log_btn.clicked.connect(self.activity_requested.emit)
        fl.addWidget(log_btn, 0, Qt.AlignTop)
        self.foot.hide()
        lay.addWidget(self.foot)

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(1000)

    def _tick(self) -> None:
        self.meta.setText(f"running · {int(time.monotonic() - self._t0)} s")

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        fm = self.args.fontMetrics()
        self.args.setText(fm.elidedText(self._args_full, Qt.ElideRight, max(20, self.args.width())))

    def toggle(self) -> None:
        if not self.finished:
            return
        on = not self.out.isVisible()
        self.out.setVisible(on)
        self.chev.setIcon(icon("up" if on else "down", "#a0a0a8", size=16))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.output)
        self.copy_btn.setText("Copied")
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("Copy"))

    def finish(self, rec: dict | None, findings: list[dict], ok_color: str) -> None:
        """Fill the card from the activity-log record of this run."""
        self.finished = True
        self._clock.stop()
        self.spinner.stop()
        self.spinner.hide()
        rec = rec or {}
        code, dur = rec.get("exit_code"), rec.get("duration_s")
        decision = str(rec.get("scope_decision") or "")
        blocked = decision.startswith("blocked")
        failed = blocked or (code not in (None, 0))
        parts = []
        if blocked:
            parts.append(decision.replace("blocked:", "blocked: ").replace("_", " ").split(";")[0])
        elif code is not None:
            parts.append(f"exit {code}")
        if isinstance(dur, (int, float)) and not blocked:
            parts.append(f"{dur:.1f} s")
        self.meta.setText(" · ".join(parts) or "done")
        self.status_icon.setPixmap(_icon_pm("warn" if failed else "check", "#ff3b4a" if failed else ok_color, 32))
        self.status_icon.setScaledContents(True)
        self.status_icon.show()
        self.setProperty("state", "failed" if failed else "done")
        self.style().unpolish(self)
        self.style().polish(self)
        self.output = str(rec.get("output") or "")
        self.out.setPlainText(self.output or "No output was recorded for this run.")
        for f in findings[:6]:
            if f.get("chip"):
                self.flow.addWidget(chip(f["chip"]))
        self.foot.show()


# ------------------------------------------------------------------ scope radar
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
        if self.center_label:
            f = QFont("JetBrains Mono")
            f.setStyleHint(QFont.Monospace)
            f.setPointSizeF(7.5)
            p.setFont(f)
            p.setPen(QColor(160, 160, 168))
            p.drawText(QRectF(cx - 60, cy + 4, 120, 14), Qt.AlignHCenter, self.center_label)
        f = QFont("JetBrains Mono")
        f.setStyleHint(QFont.Monospace)
        f.setPointSizeF(7.5)
        p.setFont(f)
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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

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
        from html import escape
        col = WARN if warn else "#a0a0a8"
        lab.setText(f"<span style=\"font-family:{MONO}\">{escape(text)}</span><br>"
                    f"<span style='color:{col};font-size:8.5pt'>{escape(meta)}</span>")
        lab.setProperty("text_", text)

    def run_finished(self, lab: QLabel, meta: str, warn: bool) -> None:
        try:
            self._set_run(lab, lab.property("text_") or "", meta, warn)
        except RuntimeError:
            pass

    def add_findings(self, items: list[dict], source: str) -> None:
        from html import escape
        for f in items:
            if not f.get("text") or any(x["text"] == f["text"] for x in self.findings):
                continue
            self.findings.append({**f, "src": source})
            self.empty.hide()
            sev = f.get("sev", "Info")
            col = WARN if sev == "Medium" else "#a0a0a8"
            lab = QLabel(f"<span style='color:{col};font-size:8pt;font-weight:700'>{sev.upper()}</span><br>"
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
