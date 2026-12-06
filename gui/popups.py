"""Pop-up widgets: the Tools & plug-ins list and the opening model picker."""
from __future__ import annotations

import time
from html import escape

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gui.anim import fade_in, mix_color
from gui.widgets import WARN, RobotWidget, hbox, icon, plain_tip, vbox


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
        t = self._x
        p.setPen(Qt.NoPen)
        p.setBrush(mix_color("#3a3a42", self.accent, t))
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
        outer = vbox(self)
        card = QFrame()
        card.setObjectName("toolsCard")
        outer.addWidget(card)
        lay = vbox(card, spacing=0)
        head = hbox(margins=(16, 14, 10, 4))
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
        tabs = hbox(margins=(12, 6, 12, 2), spacing=4)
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
        fl = hbox(margins=(12, 6, 12, 4))
        fl.addWidget(self.filter)
        lay.addLayout(fl)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("toolsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("toolsBody")
        self.blay = vbox(self.body, (8, 0, 8, 8), 2)
        self.scroll.setWidget(self.body)
        lay.addWidget(self.scroll, 1)
        foot = QFrame()
        foot.setObjectName("toolsFoot")
        ftl = hbox(foot, (16, 10, 12, 12))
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
        shown = [
            e for e in self.entries if e["kind"] in kinds and (not q or q in (e["name"] + " " + e["desc"]).lower())
        ]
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
        row = QFrame()
        row.setObjectName("toolRow")
        row.setAttribute(Qt.WA_Hover)
        hl = hbox(row, (8, 8, 8, 8), 12)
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
            path = e.get("path", "")
            b.setToolTip(f"Copy {path} into plugins/ and load it")
            b.clicked.connect(lambda _c=False, path=path: self.add_sample.emit(path))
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
        lay = vbox(self, (34, 36, 34, 30), 10)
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
        p.setBrush(mix_color(QColor(14, 14, 17), acc, 0.08 * t))
        p.setPen(QPen(mix_color(QColor(42, 42, 48), acc, t), 1.5))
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
        lay = vbox(self, (40, 40, 40, 40), 0)
        lay.addStretch(3)
        self.head = QWidget()
        hl = vbox(self.head, spacing=10)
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

    def choose(self, card: ModelCard) -> None:
        """The picked card stays lit and its robot starts thinking; the others fade; then the screen fades away."""
        if self._done or not card.isEnabled():
            return
        self._done = True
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
