"""Shared widget primitives: icons, layout helpers, the living robot, spinner, flow layout and small labels.

Feature widgets live next to their feature: ToolCard in gui.chat, KaliPanel in gui.kali_panel,
SessionRow in gui.sessions_panel."""
from __future__ import annotations

import time
from html import escape

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gui.logo import STATES, logo_svg, robot_pose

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


def icon_pixmap(name: str, color: str, px: int) -> QPixmap:
    """One stroke icon (see icon()) as a pixmap of `px` pixels."""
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
        ic.addPixmap(icon_pixmap(name, color, size * scale), QIcon.Normal, QIcon.Off)
        ic.addPixmap(icon_pixmap(name, on_color or color, size * scale), QIcon.Normal, QIcon.On)
    return ic


def hbox(parent: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, 0, 0),
         spacing: int | None = None) -> QHBoxLayout:
    """A horizontal layout on `parent` with the given margins (left, top, right, bottom) and spacing."""
    return _box(QHBoxLayout(parent), margins, spacing)


def vbox(parent: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, 0, 0),
         spacing: int | None = None) -> QVBoxLayout:
    return _box(QVBoxLayout(parent), margins, spacing)


def _box(lay, margins, spacing):
    lay.setContentsMargins(*margins)
    if spacing is not None:
        lay.setSpacing(spacing)
    return lay


def set_prop(w: QWidget, name: str, value) -> None:
    """Set a dynamic property that the style sheet selects on, and re-apply the style."""
    w.setProperty(name, value)
    repolish(w)


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def set_checked_quietly(button, on: bool) -> None:
    """Check or uncheck `button` without emitting its toggled signal."""
    button.blockSignals(True)
    button.setChecked(on)
    button.blockSignals(False)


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
    return "<qt>" + escape(str(text)).replace("\n", "<br>") + "</qt>"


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
        p.drawText(
            r, Qt.AlignVCenter | Qt.AlignLeft, self.fontMetrics().elidedText(self._full, Qt.ElideRight, r.width())
        )
        p.end()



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
