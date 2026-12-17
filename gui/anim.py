"""Reusable Qt UI animations for the Sentinel GUI.

Kept separate from app.py so the motion is easy to tune in one place. Every helper
holds a Python reference to the running animation on its target widget, because
PySide6 will garbage-collect an animation that nothing references and it then
silently never runs. Opacity effects are torn down when the animation finishes so
they do not keep interfering with normal painting.
"""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QRect,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

_MAX_H = 16777215  # Qt's QWIDGETSIZE_MAX


def mix_color(a: QColor | str, b: QColor | str, t: float) -> QColor:
    """Linear blend from `a` (t = 0) to `b` (t = 1)."""
    ca, cb = QColor(a), QColor(b)
    return QColor(int(ca.red() + (cb.red() - ca.red()) * t), int(ca.green() + (cb.green() - ca.green()) * t),
                  int(ca.blue() + (cb.blue() - ca.blue()) * t))


def _keep(target, anim) -> None:
    """Hold a reference to `anim` on `target` until it finishes, then drop it."""
    store = getattr(target, "_anims", None)
    if store is None:
        store = []
        target._anims = store
    store.append(anim)

    def _drop() -> None:
        try:
            target._anims.remove(anim)
        except (ValueError, AttributeError):
            pass

    anim.finished.connect(_drop)


def fade_in(widget: QWidget, dur: int = 240, delay: int = 0) -> None:
    """Fade `widget` from transparent to opaque, then restore normal painting."""
    eff = QGraphicsOpacityEffect(widget)
    eff.setOpacity(0.0)
    widget.setGraphicsEffect(eff)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(dur)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)

    def _done() -> None:
        try:
            widget.setGraphicsEffect(None)
        except RuntimeError:
            pass

    anim.finished.connect(_done)
    _keep(widget, anim)
    if delay > 0:
        QTimer.singleShot(delay, anim.start)
    else:
        anim.start()


def grow_in(widget: QWidget, dur: int = 260, delay: int = 0) -> None:
    """Reveal `widget` by growing its height from 0 while fading in.

    Reads as the row sliding into place. Only use on rows whose content size is
    fixed at creation (a user message, a tool line, an error) -- never on a bubble
    that will keep growing as text streams, where fade_in is the right choice.
    """
    widget.setMaximumHeight(0)
    eff = QGraphicsOpacityEffect(widget)
    eff.setOpacity(0.0)
    widget.setGraphicsEffect(eff)

    def _start() -> None:
        try:
            target = max(1, widget.sizeHint().height())
        except RuntimeError:
            return
        grp = QParallelAnimationGroup(widget)
        a_h = QPropertyAnimation(widget, b"maximumHeight")
        a_h.setDuration(dur)
        a_h.setStartValue(0)
        a_h.setEndValue(target)
        a_h.setEasingCurve(QEasingCurve.OutCubic)
        a_o = QPropertyAnimation(eff, b"opacity")
        a_o.setDuration(dur)
        a_o.setStartValue(0.0)
        a_o.setEndValue(1.0)
        a_o.setEasingCurve(QEasingCurve.OutCubic)
        grp.addAnimation(a_h)
        grp.addAnimation(a_o)

        def _done() -> None:
            try:
                widget.setMaximumHeight(_MAX_H)  # let it grow freely again (streaming, resize)
                widget.setGraphicsEffect(None)
            except RuntimeError:
                pass

        grp.finished.connect(_done)
        _keep(widget, grp)
        grp.start()

    # Let the layout assign a real sizeHint before we measure the target height.
    QTimer.singleShot(max(0, delay), _start)


def slide_geometry(widget: QWidget, start: QRect, end: QRect, dur: int = 220,
                   on_finish=None, easing: QEasingCurve.Type = QEasingCurve.OutCubic):
    """Animate `widget` geometry from `start` to `end` (used for the sliding sidebar)."""
    anim = QPropertyAnimation(widget, b"geometry", widget)
    anim.setDuration(dur)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(easing)
    if on_finish is not None:
        anim.finished.connect(on_finish)
    _keep(widget, anim)
    anim.start()
    return anim


def flash_item(listw, item, color: str = "#ffffff", dur: int = 900) -> None:
    """Briefly tint a list item's background, fading the tint out -- a 'just added' cue."""
    base = QColor(color)
    anim = QVariantAnimation(listw)
    anim.setDuration(dur)
    anim.setStartValue(QColor(base.red(), base.green(), base.blue(), 130))
    anim.setEndValue(QColor(base.red(), base.green(), base.blue(), 0))
    anim.setEasingCurve(QEasingCurve.OutCubic)

    def _upd(val) -> None:
        try:
            item.setBackground(QBrush(val))
        except RuntimeError:
            anim.stop()

    anim.valueChanged.connect(_upd)
    _keep(listw, anim)
    anim.start()


class Pulse:
    """A looping opacity pulse on a widget. start()/stop() are idempotent.

    Used on the mic button so an active state visibly breathes.
    """

    def __init__(self, widget: QWidget, lo: float = 0.3, hi: float = 1.0, dur: int = 850) -> None:
        self.widget = widget
        self.eff = QGraphicsOpacityEffect(widget)
        self.eff.setOpacity(1.0)
        widget.setGraphicsEffect(self.eff)
        self.anim = QPropertyAnimation(self.eff, b"opacity", widget)
        self.anim.setDuration(dur)
        self.anim.setStartValue(hi)
        self.anim.setKeyValueAt(0.5, lo)
        self.anim.setEndValue(hi)
        self.anim.setLoopCount(-1)
        self.anim.setEasingCurve(QEasingCurve.InOutSine)

    def start(self) -> None:
        if self.anim.state() != QAbstractAnimation.Running:
            self.anim.start()

    def stop(self) -> None:
        self.anim.stop()
        try:
            self.eff.setOpacity(1.0)
        except RuntimeError:
            pass
