"""Widgets for the cleaner Sentinel UI: the living robot, tool cards, the scope radar and the Kali panel."""
from __future__ import annotations

import math
import time
import zlib

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QPolygonF, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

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
    "pin": '<path d="M9 4h6l-1 6 4 3v2H6v-2l4-3z"/><path d="M12 15v5"/>',
    "more": '<circle cx="5" cy="12" r="1.4" fill="{c}"/><circle cx="12" cy="12" r="1.4" fill="{c}"/>'
            '<circle cx="19" cy="12" r="1.4" fill="{c}"/>',
    "pencil": '<path d="M12 20h8"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "left": '<path d="M15 6l-6 6 6 6"/>',
    "right": '<path d="M9 6l6 6-6 6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "filter": '<path d="M4 6h16M7 12h10M10 18h4"/>',
    "puzzle": '<path d="M10 4a2 2 0 1 1 4 0v2h3a1 1 0 0 1 1 1v3h-2a2 2 0 1 0 0 4h2v3a1 1 0 0 1-1 1h-3v-2a2 2 0 1 0-4 '
              '0v2H7a1 1 0 0 1-1-1v-3h2a2 2 0 1 0 0-4H6V7a1 1 0 0 1 1-1h3z"/>',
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


def plain_tip(text: str) -> str:
    """A tooltip that shows `text` literally: Qt would render model/tool text as rich text otherwise."""
    from html import escape
    return "<qt>" + escape(str(text)).replace("\n", "<br>") + "</qt>"


_plain_tip = plain_tip


def chip(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setTextFormat(Qt.PlainText)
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
        lab.setTextFormat(Qt.PlainText)
        lab.setObjectName("toolName")
        hl.addWidget(lab)
        self.args = QLabel(args_text)
        self.args.setTextFormat(Qt.PlainText)  # model-chosen text: never rich text
        self.args.setObjectName("toolArgs")
        self.args.setToolTip(_plain_tip(args_text))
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


# ------------------------------------------------------------------ chat list row
class ElidedLabel(QLabel):
    """One line of text, cut with "…" to the width the label really has (measured when it paints)."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._full = text
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(10)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        super().setText(text)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        r = self.contentsRect()
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, self.fontMetrics().elidedText(self._full, Qt.ElideRight, r.width()))
        p.end()


def clean_title(text: str | None) -> str:
    """A chat title on one line: markdown marks and line breaks removed."""
    import re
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
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if header:
            h = QLabel(header)
            h.setObjectName("sessGroup")
            h.setContentsMargins(10, 12, 0, 4)
            lay.addWidget(h)
        self.pill = QFrame()
        self.pill.setObjectName("sessPill")
        self.pill.setFixedHeight(self.HEIGHT - 4)
        hl = QHBoxLayout(self.pill)
        hl.setContentsMargins(10, 0, 4, 0)
        hl.setSpacing(8)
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
            c = QColor(int(c.red() + (acc.red() - c.red()) * f), int(c.green() + (acc.green() - c.green()) * f),
                       int(c.blue() + (acc.blue() - c.blue()) * f))
            a = max(a, int(255 * f * 2))
        self.pill.setStyleSheet(f"QFrame#sessPill {{ background: rgba({c.red()},{c.green()},{c.blue()},{a}); }}")

    def animate_in(self, delay: int = 0) -> None:
        """Fade in while sliding a few pixels from the left (staggered by the caller)."""
        from gui.anim import fade_in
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
        self.pill.style().unpolish(self.pill)
        self.pill.style().polish(self.pill)
        self.title.style().unpolish(self.title)
        self.title.style().polish(self.title)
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

# ------------------------------------------------------------------ tools menu
class ToggleSwitch(QAbstractButton):
    """An on/off switch (checkable; Space toggles it when focused)."""

    def __init__(self, accent: str = "#3b82f6") -> None:
        super().__init__()
        self.setCheckable(True)
        self.setFixedSize(40, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.accent = accent
        self._x = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._moved)
        self.toggled.connect(self._go)

    def _moved(self, v) -> None:
        self._x = float(v)
        self.update()

    def _go(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._x)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on: bool) -> None:  # noqa: N802  (no animation when set from code)
        super().setChecked(on)
        self._anim.stop()
        self._x = 1.0 if on else 0.0
        self.update()

    def sizeHint(self):  # noqa: N802
        return QSize(40, 24)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.35)
        off, on = QColor("#3a3a42"), QColor(self.accent)
        t = self._x
        track = QColor(int(off.red() + (on.red() - off.red()) * t), int(off.green() + (on.green() - off.green()) * t),
                       int(off.blue() + (on.blue() - off.blue()) * t))
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1, 2, 38, 20), 10, 10)
        p.setBrush(QColor("#f2f2f2"))
        p.drawEllipse(QPointF(12 + 16 * t, 12), 7.5, 7.5)
        if self.hasFocus():
            ring = QColor(self.accent)
            ring.setAlpha(110)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ring, 2))
            p.drawRoundedRect(QRectF(0.5, 1, 39, 22), 11, 11)
        p.end()


class ToolsPopup(QFrame):
    """The Tools & plug-ins menu under the top-bar Tools button.

    Entries are dicts: name, desc, risk, where, group, kind (builtin | plugin | sample), on (bool),
    locked (reason str or ""), path (samples: file to copy). Signals carry the user's changes back."""

    toggled = Signal(str, bool)
    add_sample = Signal(str)
    reload_requested = Signal()
    activity_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.Popup)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("toolsPopup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("toolsCard")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(16, 14, 10, 4)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("Tools & plug-ins")
        t.setObjectName("toolsTitle")
        col.addWidget(t)
        self.summary = QLabel()
        self.summary.setObjectName("panelMuted")
        self.summary.setWordWrap(True)
        col.addWidget(self.summary)
        head.addLayout(col, 1)
        close = QToolButton()
        close.setObjectName("rowBtn")
        close.setIcon(icon("close", "#a0a0a8", size=16))
        close.setToolTip("Close")
        close.clicked.connect(self.hide)
        head.addWidget(close, 0, Qt.AlignTop)
        lay.addLayout(head)
        tabs = QHBoxLayout()
        tabs.setContentsMargins(12, 6, 12, 2)
        tabs.setSpacing(4)
        self.tab_btns = {}
        for key in ("builtin", "plugins"):
            b = QPushButton()
            b.setObjectName("ttab")
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, k=key: self._set_tab(k))
            tabs.addWidget(b)
            self.tab_btns[key] = b
        tabs.addStretch(1)
        lay.addLayout(tabs)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter tools")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _t: self._fill())
        fl = QHBoxLayout()
        fl.setContentsMargins(12, 6, 12, 4)
        fl.addWidget(self.filter)
        lay.addLayout(fl)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("toolsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("toolsBody")
        self.blay = QVBoxLayout(self.body)
        self.blay.setContentsMargins(8, 0, 8, 8)
        self.blay.setSpacing(2)
        self.scroll.setWidget(self.body)
        lay.addWidget(self.scroll, 1)
        foot = QFrame()
        foot.setObjectName("toolsFoot")
        ftl = QHBoxLayout(foot)
        ftl.setContentsMargins(16, 10, 12, 12)
        self.foot_text = QLabel()
        self.foot_text.setObjectName("panelMuted")
        self.foot_text.setWordWrap(True)
        ftl.addWidget(self.foot_text, 1)
        self.foot_btn = QPushButton()
        self.foot_btn.setObjectName("tbtn")
        self.foot_btn.clicked.connect(self._foot)
        ftl.addWidget(self.foot_btn)
        lay.addWidget(foot)
        self.setFixedWidth(410)
        self.entries: list[dict] = []
        self.accent = "#3b82f6"
        self.note = ""
        self._tab = "builtin"
        self._set_tab("builtin")

    hidden_at = 0.0  # when the list last closed (a click on the drop-down that closed it must not reopen it)

    def hideEvent(self, ev) -> None:  # noqa: N802
        self.hidden_at = time.monotonic()
        super().hideEvent(ev)

    def set_entries(self, entries: list[dict], summary: str, accent: str, note: str = "") -> None:
        self.entries, self.accent, self.note = entries, accent, note
        self.summary.setText(summary)
        nb = sum(1 for e in entries if e["kind"] == "builtin")
        npl = sum(1 for e in entries if e["kind"] == "plugin")
        self.tab_btns["builtin"].setText(f"Built-in · {nb}")
        self.tab_btns["plugins"].setText(f"Plug-ins · {npl}")
        self._fill()

    def _set_tab(self, key: str) -> None:
        self._tab = key
        for k, b in self.tab_btns.items():
            b.setChecked(k == key)
        self.foot_text.setText("Switched-off tools are hidden from the model." if key == "builtin"
                               else "Drop a .yaml or .py file into plugins/ to add a tool.")
        self.foot_btn.setText("Activity log" if key == "builtin" else "Reload plug-ins")
        self._fill()

    def _foot(self) -> None:
        (self.activity_requested if self._tab == "builtin" else self.reload_requested).emit()

    def _fill(self) -> None:
        while self.blay.count():
            it = self.blay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        q = self.filter.text().strip().lower()
        kinds = ("builtin",) if self._tab == "builtin" else ("plugin", "sample")
        shown = [e for e in self.entries if e["kind"] in kinds and (not q or q in (e["name"] + " " + e["desc"]).lower())]
        if self._tab == "plugins" and self.note:
            n = QLabel(self.note)
            n.setObjectName("toolNote")
            n.setWordWrap(True)
            self.blay.addWidget(n)
        group = None
        for e in shown:
            if e["group"] != group:
                group = e["group"]
                g = QLabel(group.upper())
                g.setObjectName("sessGroup")
                g.setContentsMargins(8, 12, 0, 4)
                self.blay.addWidget(g)
            self.blay.addWidget(self._row(e))
        if not shown:
            empty = QLabel("No tools match." if q else "Nothing here yet.")
            empty.setObjectName("panelMuted")
            empty.setAlignment(Qt.AlignHCenter)
            empty.setContentsMargins(0, 24, 0, 24)
            self.blay.addWidget(empty)
        self.blay.addStretch(1)
        h = min(560, 210 + 74 * max(1, len(shown)))
        self.setFixedHeight(h)

    def _row(self, e: dict) -> QWidget:
        from html import escape
        row = QFrame()
        row.setObjectName("toolRow")
        row.setAttribute(Qt.WA_Hover)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(8, 8, 8, 8)
        hl.setSpacing(12)
        info = QVBoxLayout()
        info.setSpacing(2)
        name = QLabel(e["name"])
        name.setTextFormat(Qt.PlainText)
        name.setObjectName("toolName")
        info.addWidget(name)
        desc = QLabel(e["desc"])
        desc.setObjectName("panelMuted")
        desc.setTextFormat(Qt.PlainText)
        desc.setToolTip(plain_tip(e["desc"]))
        desc.setWordWrap(True)
        info.addWidget(desc)
        risk_col = {"Network": WARN, "Destructive": "#ff6b78", "Write": WARN}.get(e["risk"], "#a0a0a8")
        tags = [f"<span style='color:{risk_col}'>{escape(e['risk'])}</span>", escape(e["where"])]
        if e.get("locked"):
            tags.append(escape(e["locked"]))
        if e["kind"] == "sample":
            tags.append("Sample")
        t = QLabel("  ·  ".join(tags))
        t.setObjectName("toolTags")
        t.setTextFormat(Qt.RichText)
        info.addWidget(t)
        hl.addLayout(info, 1)
        if e["kind"] == "sample":
            b = QPushButton("Add")
            b.setObjectName("tbtn")
            b.setToolTip(f"Copy {e.get('path', '')} into plugins/ and load it")
            b.clicked.connect(lambda _c=False, path=e.get("path", ""): self.add_sample.emit(path))
            hl.addWidget(b, 0, Qt.AlignVCenter)
        else:
            sw = ToggleSwitch(self.accent)
            sw.setChecked(bool(e["on"]))
            sw.setEnabled(not e.get("locked"))
            sw.setAccessibleName(f"Use {e['name']}")
            sw.setToolTip(e.get("locked") or ("On: the model can use it" if e["on"] else "Off: hidden from the model"))
            sw.toggled.connect(lambda on, n=e["name"]: self.toggled.emit(n, on))
            hl.addWidget(sw, 0, Qt.AlignVCenter)
            if not e["on"]:
                name.setProperty("off", True)
        return row



# ------------------------------------------------------------------ opening screen: choose a model
class ModelCard(QAbstractButton):
    """One model on the opening screen: its robot in the model's colour, name, a line about it, the modes it
    works in. Hover or keyboard focus wakes the robot and lights the card in the model's colour."""

    hovered = Signal(str)  # accent colour

    def __init__(self, info: dict, number: int) -> None:
        super().__init__()
        self.info, self.accent = info, info["accent"]
        self.setFixedSize(260, 330)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"{info['label']}. {info['blurb']}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(34, 36, 34, 30)
        lay.setSpacing(10)
        self.robot = RobotWidget(104)
        self.robot.set_accent(self.accent)
        lay.addWidget(self.robot, 0, Qt.AlignHCenter)
        lay.addSpacing(6)
        name = QLabel(info["label"])
        name.setObjectName("pickName")
        name.setAlignment(Qt.AlignHCenter)
        lay.addWidget(name)
        blurb = QLabel(info["blurb"])
        blurb.setObjectName("pickBlurb")
        blurb.setAlignment(Qt.AlignHCenter)
        blurb.setWordWrap(True)
        lay.addWidget(blurb)
        lay.addStretch(1)
        self.tags = QLabel()
        self.tags.setObjectName("pickTags")
        self.tags.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.tags)
        self.key = QLabel(f"Press {number}")
        self.key.setObjectName("pickKey")
        self.key.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.key)
        for w in (self.robot, name, blurb, self.tags, self.key):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._t = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_t)
        self.set_state(info.get("enabled", True), info.get("reason", ""))

    def set_state(self, enabled: bool, reason: str) -> None:
        self.setEnabled(enabled)
        tags = " · ".join(self.info.get("modes", []))
        self.tags.setText(reason or tags)
        self.setToolTip(reason)
        self.update()

    def _set_t(self, v) -> None:
        self._t = float(v)
        self.update()

    def _light(self, on: bool) -> None:
        if not self.isEnabled():
            return
        self.robot.set_state("listening" if on else "idle")
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()
        if on:
            self.hovered.emit(self.accent)

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._light(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        if not self.hasFocus():
            self._light(False)
        super().leaveEvent(ev)

    def focusInEvent(self, ev) -> None:  # noqa: N802
        self._light(True)
        super().focusInEvent(ev)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        if not self.underMouse():
            self._light(False)
        super().focusOutEvent(ev)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            return
        super().keyPressEvent(ev)

    def sizeHint(self):  # noqa: N802
        return QSize(260, 330)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        acc, t = QColor(self.accent), self._t
        r = QRectF(12, 12, self.width() - 24, self.height() - 24)
        if t > 0:  # soft glow around the card
            for i in range(6, 0, -1):
                g = QColor(acc)
                g.setAlpha(int(14 * t * (7 - i) / 6))
                p.setPen(Qt.NoPen)
                p.setBrush(g)
                p.drawRoundedRect(r.adjusted(-i * 2, -i * 2, i * 2, i * 2), 20 + i * 2, 20 + i * 2)
        base = QColor(14, 14, 17)
        fill = QColor(int(base.red() + (acc.red() - base.red()) * 0.08 * t),
                      int(base.green() + (acc.green() - base.green()) * 0.08 * t),
                      int(base.blue() + (acc.blue() - base.blue()) * 0.08 * t))
        edge = QColor(42, 42, 48)
        edge = QColor(int(edge.red() + (acc.red() - edge.red()) * t), int(edge.green() + (acc.green() - edge.green()) * t),
                      int(edge.blue() + (acc.blue() - edge.blue()) * t))
        p.setBrush(fill)
        p.setPen(QPen(edge, 1.5))
        p.drawRoundedRect(r, 20, 20)
        p.end()


class ModelPicker(QWidget):
    """The opening screen: choose the model before anything loads. Covers the whole window.

    Keys 1-3 pick a model, arrows move between cards, Enter or Space picks the focused one.
    `chosen(name)` fires as the screen starts to fade, so the themed app shows through."""

    chosen = Signal(str)

    def __init__(self, parent: QWidget, cards: list[dict], wordmark: QLabel) -> None:
        super().__init__(parent)
        self.setObjectName("picker")
        self.setFocusPolicy(Qt.StrongFocus)
        self._glow, self._strength, self._done = QColor("#ffffff"), 0.0, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 40, 40, 40)
        lay.setSpacing(0)
        lay.addStretch(3)
        self.head = QWidget()
        hl = QVBoxLayout(self.head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        hl.addWidget(wordmark, 0, Qt.AlignHCenter)
        sub = QLabel("Choose a model to start")
        sub.setObjectName("pickSub")
        hl.addWidget(sub, 0, Qt.AlignHCenter)
        lay.addWidget(self.head)
        lay.addSpacing(36)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addStretch(1)
        self.cards: list[ModelCard] = []
        for i, info in enumerate(cards, 1):
            c = ModelCard(info, i)
            c.clicked.connect(lambda _c=False, card=c: self.choose(card))
            c.hovered.connect(self._tint)
            row.addWidget(c)
            self.cards.append(c)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(28)
        self.hint = QLabel("You can switch models any time from the top bar.")
        self.hint.setObjectName("pickHint")
        lay.addWidget(self.hint, 0, Qt.AlignHCenter)
        lay.addStretch(4)
        self._tint_anim = QVariantAnimation(self)
        self._tint_anim.setDuration(420)
        self._tint_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._tint_anim.valueChanged.connect(self._set_strength)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())

    # ---- appearance
    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is self.parent() and ev.type() == QEvent.Resize:
            self.setGeometry(self.parent().rect())
        return False

    def _set_strength(self, v) -> None:
        self._strength = float(v)
        self.update()

    def _tint(self, color: str) -> None:
        """Light the background in the colour of the card under the mouse (or with keyboard focus)."""
        self._glow = QColor(color)
        self._tint_anim.stop()
        self._tint_anim.setStartValue(self._strength * 0.4)
        self._tint_anim.setEndValue(1.0)
        self._tint_anim.start()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        if self._strength > 0:
            c = QPointF(self.width() / 2, self.height() * 0.55)
            g = QRadialGradient(c, max(self.width(), self.height()) * 0.55)
            a0 = QColor(self._glow)
            a0.setAlpha(int(60 * self._strength))
            a1 = QColor(self._glow)
            a1.setAlpha(0)
            g.setColorAt(0, a0)
            g.setColorAt(1, a1)
            p.fillRect(self.rect(), QBrush(g))
        p.end()

    # ---- behaviour
    def start(self) -> None:
        from gui.anim import fade_in
        self.show()
        self.raise_()
        fade_in(self.head, dur=420)
        for i, c in enumerate(self.cards):
            fade_in(c, dur=380, delay=120 + 90 * i)
        fade_in(self.hint, dur=400, delay=120 + 90 * len(self.cards))
        first = next((c for c in self.cards if c.isEnabled()), None)
        (first or self).setFocus()

    def update_cards(self, states: dict) -> None:
        """states: name -> (enabled, reason). Called when the installed models are known."""
        for c in self.cards:
            if c.info["name"] in states:
                c.set_state(*states[c.info["name"]])

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        k = ev.key()
        if Qt.Key_1 <= k <= Qt.Key_9:
            i = k - Qt.Key_1
            if i < len(self.cards) and self.cards[i].isEnabled():
                self.choose(self.cards[i])
            return
        if k in (Qt.Key_Left, Qt.Key_Right):
            enabled = [c for c in self.cards if c.isEnabled()]
            if enabled:
                cur = next((i for i, c in enumerate(enabled) if c.hasFocus()), -1)
                step = 1 if k == Qt.Key_Right else -1
                enabled[(cur + step) % len(enabled)].setFocus()
            return
        super().keyPressEvent(ev)

    def choose(self, card: "ModelCard") -> None:
        """The picked card stays lit and its robot starts thinking; the others fade; then the screen fades away."""
        if self._done or not card.isEnabled():
            return
        self._done = True
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        from PySide6.QtCore import QPropertyAnimation
        card.robot.set_state("thinking")
        self._tint(card.accent)
        for c in self.cards:
            if c is not card:
                eff = QGraphicsOpacityEffect(c)
                c.setGraphicsEffect(eff)
                a = QPropertyAnimation(eff, b"opacity", c)
                a.setDuration(220)
                a.setStartValue(1.0)
                a.setEndValue(0.15)
                a.start()

        def leave() -> None:
            self.chosen.emit(card.info["name"])
            eff = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(eff)
            a = QPropertyAnimation(eff, b"opacity", self)
            a.setDuration(380)
            a.setStartValue(1.0)
            a.setEndValue(0.0)
            a.setEasingCurve(QEasingCurve.InCubic)
            a.finished.connect(self._gone)
            a.start()

        QTimer.singleShot(420, leave)

    def _gone(self) -> None:
        try:
            self.parent().removeEventFilter(self)
        except RuntimeError:
            pass
        self.hide()
        self.deleteLater()


class ChevronButton(QPushButton):
    """A pill button with a small down arrow on the right, so it reads as a drop-down box."""

    def paintEvent(self, ev) -> None:  # noqa: N802
        super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#a0a0a8"), 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        x, y = self.width() - 18, self.height() / 2
        p.drawPolyline(QPolygonF([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)]))
        p.end()

