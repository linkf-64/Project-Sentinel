"""Per-model themes (colour + logo) and the 2.5 s model-switch animation.

Qwen = green, Sentinel = blue, Sentinel Heretic = red. Each theme tints the app background and
surfaces, and recolours the robot logo. ModelSwitchOverlay covers the window while it plays:
the old robot powers down, the new background sweeps out from the centre in a circular reveal,
the new robot boots up and gets scanned, then the themed app is revealed underneath.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from gui.logo import logo_svg

THEMES = {
    "qwen": {"key": "qwen", "name": "Qwen 3.5", "accent": "#22c55e",
             "bg": "#020a05", "surface": "#0a1610", "surface2": "#12211a", "border": "#1a2e22", "border2": "#2b4536"},
    "sentinel": {"key": "sentinel", "name": "Sentinel", "accent": "#3b82f6",
                 "bg": "#02060e", "surface": "#0a1220", "surface2": "#121c2f", "border": "#1a2840", "border2": "#2b3d5c"},
    "heretic": {"key": "heretic", "name": "Sentinel Heretic", "accent": "#ff3b4a",
                "bg": "#0b0203", "surface": "#170a0c", "surface2": "#241114", "border": "#36181c", "border2": "#53262c"},
}

SWITCH_MS = 2_500  # how long a model switch animation takes (click or Esc skips it)


def theme_for(model: str) -> dict:
    """Theme for an Ollama model name: '...heretic...' red, '...qwen...' green, anything else Sentinel blue."""
    n = (model or "").lower()
    if "heretic" in n:
        return THEMES["heretic"]
    if "qwen" in n:
        return THEMES["qwen"]
    return THEMES["sentinel"]


@lru_cache(maxsize=32)
def _logo(accent: str, px: int, card: bool) -> QPixmap:
    pm = QPixmap()
    pm.loadFromData(logo_svg(accent, px, card).encode("utf-8"), "SVG")
    return pm


def logo_pixmap(accent: str, size: int, dpr: float = 1.0, card: bool = False) -> QPixmap:
    """The robot logo in `accent`, crisp at `size` logical px on a `dpr` screen."""
    dpr = dpr or 1.0
    pm = QPixmap(_logo(accent, max(1, round(size * dpr)), card))
    pm.setDevicePixelRatio(dpr)
    return pm


def _seg(p: float, a: float, b: float) -> float:
    """0 before a, 1 after b, linear in between."""
    return 0.0 if p <= a else 1.0 if p >= b else (p - a) / (b - a)


def _out(t: float) -> float:  # ease-out cubic
    return 1 - (1 - t) ** 3


def _back(t: float, s: float = 1.70158) -> float:  # ease-out with a small overshoot
    t -= 1
    return t * t * ((s + 1) * t + s) + 1


def _mix(a: str, b: str, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    return QColor(int(ca.red() + (cb.red() - ca.red()) * t), int(ca.green() + (cb.green() - ca.green()) * t),
                  int(ca.blue() + (cb.blue() - ca.blue()) * t))


class ModelSwitchOverlay(QWidget):
    """Full-window animation for a model switch. Blocks other input while it plays; a click or Esc skips it.

    on_apply() is called once, while the overlay still hides the app (at 86%), to restyle it underneath;
    on_done() when the overlay has gone. finish_now() skips to the end (e.g. another switch started).
    """
    LOGO = 168

    def __init__(self, parent: QWidget, old: dict | None, new: dict, label: str, on_apply, on_done,
                 duration: int = SWITCH_MS) -> None:
        super().__init__(parent)
        self.old = old or new
        self.new = new
        self.label = label
        self._on_apply, self._on_done = on_apply, on_done
        self._applied = self._finished = False
        self.p = 0.0
        self.setFocusPolicy(Qt.StrongFocus)
        dpr = parent.devicePixelRatioF()
        self.old_pix = logo_pixmap(self.old["accent"], self.LOGO, dpr)
        self.new_pix = logo_pixmap(self.new["accent"], self.LOGO, dpr)
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(duration)
        self.anim.valueChanged.connect(self._tick)
        self.anim.finished.connect(self._finish)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())

    def start(self) -> None:
        self.show()
        self.raise_()
        self.setFocus()
        self.anim.start()

    def finish_now(self) -> None:
        self.anim.stop()
        self._finish()

    # ---- internals
    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.parent() and ev.type() == QEvent.Resize:
            self.setGeometry(self.parent().rect())
        return False

    def _tick(self, v) -> None:
        self.p = float(v)
        if not self._applied and self.p >= 0.86:
            self._apply()
        self.update()

    def _apply(self) -> None:
        self._applied = True
        self._on_apply()
        self.raise_()

    def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        if not self._applied:
            self._apply()
        try:
            self.parent().removeEventFilter(self)
        except RuntimeError:
            pass
        self.hide()
        self.deleteLater()
        self._on_done()

    # a click or Esc skips to the end; all other input is swallowed while the animation plays
    def mousePressEvent(self, e) -> None:  # noqa: N802
        e.accept()
        self.finish_now()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        e.accept()
        if e.key() == Qt.Key_Escape:
            self.finish_now()

    def mouseReleaseEvent(self, e): e.accept()  # noqa: E704,N802
    def mouseDoubleClickEvent(self, e): e.accept()  # noqa: E704,N802
    def wheelEvent(self, e): e.accept()  # noqa: E704,N802

    def _status(self) -> str:
        p = self.p
        dots = "." * (int(p * 12) % 4)
        if p < 0.32:
            return f"Powering down {self.old['name']}{dots}"
        if p < 0.58:
            return f"Swapping neural core{dots}"
        if p < 0.82:
            return f"Calibrating sensors{dots}"
        return f"{self.new['name']} online"

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.p
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2 - 50
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        qp.setRenderHint(QPainter.SmoothPixmapTransform)
        alpha = _out(_seg(p, 0.0, 0.06)) * (1 - _out(_seg(p, 0.90, 1.0)))
        qp.setOpacity(alpha)
        swap = _out(_seg(p, 0.32, 0.58))
        accent = _mix(self.old["accent"], self.new["accent"], swap)

        # background: old colour, then the new colour sweeps out from the centre
        qp.fillRect(self.rect(), QColor(self.old["bg"]))
        if swap > 0:
            r = swap * math.hypot(w, h)
            qp.setPen(Qt.NoPen)
            qp.setBrush(QColor(self.new["bg"]))
            qp.drawEllipse(QPointF(cx, cy), r, r)
            if swap < 1:
                edge = QColor(self.new["accent"])
                edge.setAlpha(int(200 * (1 - swap)))
                qp.setBrush(Qt.NoBrush)
                qp.setPen(QPen(edge, 3))
                qp.drawEllipse(QPointF(cx, cy), r, r)

        # accent glow behind the robot
        g = QRadialGradient(QPointF(cx, cy), 280)
        c0, c1 = QColor(accent), QColor(accent)
        c0.setAlpha(90)
        c1.setAlpha(0)
        g.setColorAt(0, c0)
        g.setColorAt(1, c1)
        qp.setPen(Qt.NoPen)
        qp.setBrush(QBrush(g))
        qp.drawEllipse(QPointF(cx, cy), 280, 280)

        # HUD: two counter-rotating segmented rings and a progress tick ring
        spin = p * 360 * 2.5
        qp.setBrush(Qt.NoBrush)
        for radius, direction, width in ((128, 1, 3), (146, -1, 2)):
            pen = QPen(QColor(accent), width)
            pen.setCapStyle(Qt.RoundCap)
            qp.setPen(pen)
            rect = QRectF(cx - radius, cy - radius, 2 * radius, 2 * radius)
            for k in range(3):
                qp.drawArc(rect, int((direction * spin + k * 120) * 16), 70 * 16)
        ticks = 60
        lit = int(ticks * _seg(p, 0.05, 0.9))
        for i in range(ticks):
            a = math.radians(i * 360 / ticks - 90)
            col = QColor(accent)
            col.setAlpha(230 if i < lit else 45)
            qp.setPen(QPen(col, 2))
            qp.drawLine(QPointF(cx + 160 * math.cos(a), cy + 160 * math.sin(a)),
                        QPointF(cx + 168 * math.cos(a), cy + 168 * math.sin(a)))

        # robots: the old one powers down (shrinks, glitches, fades), the new one boots with an overshoot
        def draw_logo(pix: QPixmap, scale: float, opacity: float, dx: float = 0.0) -> None:
            if opacity <= 0 or scale <= 0:
                return
            s = self.LOGO * scale
            qp.save()
            qp.setOpacity(alpha * opacity)
            qp.drawPixmap(QRectF(cx - s / 2 + dx, cy - s / 2, s, s), pix, QRectF(pix.rect()))
            qp.restore()

        if p < 0.36:
            jitter = math.sin(p * 250) * 6 if 0.20 < p < 0.33 else 0.0
            draw_logo(self.old_pix, 1 - 0.18 * _out(_seg(p, 0.18, 0.34)), 1 - _seg(p, 0.24, 0.35), jitter)
        if p > 0.34:
            draw_logo(self.new_pix, 0.6 + 0.4 * _back(_seg(p, 0.36, 0.52)), _out(_seg(p, 0.36, 0.46)))

        # scan line sweeping over the new robot (two passes)
        if 0.52 < p < 0.82:
            t = (_seg(p, 0.52, 0.82) * 2) % 1.0
            half = self.LOGO / 2
            y = cy - half + t * self.LOGO
            band = QColor(self.new["accent"])
            band.setAlpha(45)
            qp.fillRect(QRectF(cx - half - 10, y - 14, self.LOGO + 20, 14), band)
            line = QColor(self.new["accent"])
            line.setAlpha(220)
            qp.setPen(QPen(line, 2))
            qp.drawLine(QPointF(cx - half - 10, y), QPointF(cx + half + 10, y))

        # title, status and progress bar
        qp.setOpacity(alpha)
        ty = cy + 200
        f = QFont("Inter")
        f.setPointSizeF(15)
        f.setWeight(QFont.Weight.DemiBold)
        qp.setFont(f)
        qp.setPen(QColor("#f2f2f2"))
        qp.drawText(QRectF(0, ty, w, 30), Qt.AlignHCenter | Qt.AlignVCenter, f"Switching to {self.label}")
        f2 = QFont("JetBrains Mono")
        f2.setStyleHint(QFont.Monospace)
        f2.setPointSizeF(10)
        qp.setFont(f2)
        qp.setPen(QColor(accent))
        qp.drawText(QRectF(0, ty + 34, w, 22), Qt.AlignHCenter | Qt.AlignVCenter, self._status())
        bw, bh = 300, 4
        bx, by = cx - bw / 2, ty + 70
        track = QColor("#ffffff")
        track.setAlpha(30)
        qp.setPen(Qt.NoPen)
        qp.setBrush(track)
        qp.drawRoundedRect(QRectF(bx, by, bw, bh), 2, 2)
        qp.setBrush(QColor(accent))
        qp.drawRoundedRect(QRectF(bx, by, bw * min(1.0, p / 0.9), bh), 2, 2)
        f2.setPointSizeF(8.5)
        qp.setFont(f2)
        qp.setPen(QColor("#a0a0a8"))
        qp.drawText(QRectF(0, by + 14, w, 18), Qt.AlignHCenter | Qt.AlignVCenter, "Click or press Esc to skip")
        qp.end()
