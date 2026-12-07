"""Chat column widgets: message bubbles, tool cards, the scrolling chat view, the input box and the window frame."""
from __future__ import annotations

import re
import time
from html import escape

from PySide6.QtCore import QEasingCurve, QMimeData, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QWidget,
)

from gui.anim import fade_in, grow_in, mix_color
from gui.render import render_html, strip_think_stream
from gui.style import DANGER, FAINT, MUTED, TEXT
from gui.widgets import FlowLayout, Spinner, hbox, icon, icon_pixmap, plain_tip, set_prop, vbox

# Only runs longer than 200 characters get break points (every 100), so normal hashes, URLs and
# payloads display unchanged. SelectableView strips the marks again when text is copied.
_LONG_RUN_RE = re.compile(r"\S{200,}")
_ZWSP = "\u200b"


def _break_run(m: re.Match[str]) -> str:
    run = m.group(0)
    return _ZWSP.join(run[i:i + 100] for i in range(0, len(run), 100))


def soft_breaks(text: str) -> str:
    """Display only: add zero-width break points inside very long unbroken runs (a 200 KB line with no
    spaces otherwise makes Qt's word wrap crawl). The stored text is not changed."""
    return _LONG_RUN_RE.sub(_break_run, text) if len(text) > 200 else text


class SelectableView(QTextBrowser):
    """Chat text view: copying never includes the display-only zero-width break marks."""

    def createMimeDataFromSelection(self):  # noqa: N802 (Qt name)
        md = QMimeData()
        md.setText(self.textCursor().selection().toPlainText().replace(_ZWSP, ""))
        return md


class Bubble(QFrame):
    """One chat message. Size is computed explicitly so streaming text always fits."""
    PAD_X, PAD_Y = 16, 11
    SHIMMER = TEXT  # colour of the light band in the "Thinking" animation; apply_theme sets the model colour

    def __init__(self, role: str, text: str = "") -> None:
        super().__init__()
        self.role = role
        self.setObjectName({"user": "bubbleUser", "error": "bubbleError"}.get(role, "bubbleAssistant"))
        self.view = SelectableView()
        self.view.setFrameShape(QFrame.NoFrame)
        self.view.setOpenExternalLinks(False)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.document().setDocumentMargin(0)
        self.view.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self._px = 0 if role == "assistant" else self.PAD_X  # replies sit in the column without a bubble
        py = 4 if role == "assistant" else self.PAD_Y
        vbox(self, (self._px, py, self._px, py)).addWidget(self.view)
        self.raw = ""
        self.max_w = 700
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._render)
        self._typing_on = False
        self._typing_phase = 0
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(60)  # smooth sweep for the "Thinking" shimmer
        self._typing_timer.timeout.connect(self._tick_typing)
        if text:
            self.set_text(text)
        elif role == "assistant":
            self.start_typing()  # animated "Thinking" until the first token arrives

    def set_text(self, text: str) -> None:
        self.raw = text
        if text:
            self.stop_typing()
        self._schedule()

    def append(self, chunk: str) -> None:
        self.raw += chunk
        if self._typing_on and self.raw.strip():
            self.stop_typing()
        self._schedule()

    def _schedule(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _shown_text(self) -> str:
        return self.raw if self.role == "user" else strip_think_stream(self.raw)

    def _render(self) -> None:
        if self._typing_on and not self.raw.strip():
            self._render_typing()
            return
        shown = soft_breaks(self._shown_text())
        color = DANGER if self.role == "error" else TEXT
        if self.role in ("user", "error"):
            body = escape(shown).replace("\n", "<br>")
        else:
            body = render_html(shown) or f"<span style='color:{FAINT}'>...</span>"
        self.view.setHtml(f"<div style='color:{color};line-height:135%'>{body}</div>")
        self.fit()

    def flush(self) -> None:
        self._timer.stop()
        self.stop_typing()
        self._render()

    def start_typing(self) -> None:
        if self.role != "assistant":
            return
        self._typing_on = True
        self._typing_phase = 0
        self._typing_timer.start()
        self._render_typing()

    def stop_typing(self) -> None:
        if not self._typing_on:
            return
        self._typing_on = False
        self._typing_timer.stop()

    def _tick_typing(self) -> None:
        self._typing_phase += 1
        self._render_typing()

    def _render_typing(self) -> None:
        """The word "Thinking" with a band of light sweeping across it, a short pause, then again."""
        word = "Thinking"
        span = len(word) + 8                         # the sweep crosses the word, then pauses
        pos = (self._typing_phase * 0.4) % span - 2  # centre of the light band, in letters
        base, peak = MUTED, self.SHIMMER
        out = []
        for i, ch in enumerate(word):
            t = max(0.0, 1.0 - abs(i - pos) / 2.2)   # 1 at the centre of the band, 0 outside it
            c = mix_color(base, peak, t)
            out.append(f"<span style='color:{c.name()}'>{ch}</span>")
        self.view.setHtml(f"<div style='line-height:135%;font-weight:600'>{''.join(out)}</div>")
        self.fit()

    def fit(self, max_w: int | None = None) -> None:
        if max_w:
            self.max_w = max_w
        inner_max = max(120, self.max_w - 2 * self._px)
        doc = self.view.document()
        doc.setTextWidth(inner_max)
        ideal = int(doc.idealWidth()) + 6
        inner_w = min(inner_max, max(ideal, 60))
        doc.setTextWidth(inner_w)
        h = int(doc.size().height()) + 4
        self.view.setFixedSize(inner_w, h)
        self.setFixedWidth(inner_w + 2 * self._px)


def chip(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setTextFormat(Qt.PlainText)
    lab.setObjectName("chip")
    return lab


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
        lay = vbox(self, spacing=0)

        head = _ClickArea()
        head.setObjectName("toolHead")
        head.setCursor(Qt.PointingHandCursor)
        head.clicked.connect(self.toggle)
        hl = hbox(head, (12, 8, 8, 8), 10)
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
        self.args.setToolTip(plain_tip(args_text))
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
        fl = hbox(self.foot, (12, 8, 8, 8), 6)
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
        self.status_icon.setPixmap(icon_pixmap("warn" if failed else "check", "#ff3b4a" if failed else ok_color, 32))
        self.status_icon.setScaledContents(True)
        self.status_icon.show()
        set_prop(self, "state", "failed" if failed else "done")
        self.output = str(rec.get("output") or "")
        self.out.setPlainText(self.output or "No output was recorded for this run.")
        for f in findings[:6]:
            if f.get("chip"):
                self.flow.addWidget(chip(f["chip"]))
        self.foot.show()


class ChatView(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("root")
        self.lay = vbox(self.body, (24, 18, 24, 18), 12)
        self.lay.addStretch(1)
        self.setWidget(self.body)
        self.bubbles: list[Bubble] = []
        self.cards: list[ToolCard] = []
        self._stick = True
        self.verticalScrollBar().valueChanged.connect(self._track)
        self.verticalScrollBar().rangeChanged.connect(self._range_changed)
        self.next_anim: int | None = None  # None: normal entrance; -1: none; >= 0: entrance after that many ms

    def _track(self, v: int) -> None:
        sb = self.verticalScrollBar()
        self._stick = v >= sb.maximum() - 40

    def _range_changed(self, _lo: int, hi: int) -> None:
        if self._stick:
            self.verticalScrollBar().setValue(hi)

    COLUMN = 760  # width of the reading column

    def _col(self) -> int:
        return max(260, min(self.COLUMN, self.viewport().width() - 48))

    def _bubble_w(self, role: str) -> int:
        return int(self._col() * 0.8) if role == "user" else self._col()

    def _center(self) -> None:
        side = max(24, (self.viewport().width() - self._col()) // 2)
        self.lay.setContentsMargins(side, 18, side, 18)

    def add_tool_card(self, name: str, args_text: str, accent: str) -> ToolCard:
        card = ToolCard(name, args_text, accent)
        card.setFixedWidth(self._col())
        self.cards.append(card)
        self._add_row(card, "left")
        self._stick = True
        return card

    def _add_row(self, w: QWidget, align: str, grow: bool = True) -> None:
        row = QWidget()
        h = hbox(row)
        if align == "right":
            h.addStretch(1)
        h.addWidget(w)
        if align != "right":
            h.addStretch(1)
        self.lay.insertWidget(self.lay.count() - 1, row)
        delay = self.next_anim
        if delay is None:
            (grow_in if grow else fade_in)(row)  # entrance animation for the new message
        elif delay >= 0:
            (grow_in if grow else fade_in)(row, delay=delay)

    def add_message(self, role: str, text: str = "") -> Bubble:
        b = Bubble(role, text)
        b.fit(self._bubble_w(role))
        self.bubbles.append(b)
        self._add_row(b, "right" if role == "user" else "left", grow=role != "assistant")
        self._stick = True
        return b

    def add_tool_line(self, text: str) -> None:
        lab = QLabel(text)
        lab.setObjectName("toolline")
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lab.setWordWrap(True)
        lab.ensurePolished()  # apply the style sheet (monospace font, padding) before measuring
        m = lab.contentsMargins()
        pad = m.left() + m.right() + 2 * 10 + 2 * 1 + 8  # margins, QSS padding, border, rounding
        want = lab.fontMetrics().horizontalAdvance(text) + pad
        lab.setFixedWidth(min(want, self._col()))
        self._add_row(lab, "left")

    def add_error(self, text: str) -> Bubble:
        return self.add_message("error", text)

    def clear(self) -> None:
        while self.lay.count() > 1:
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.bubbles.clear()
        self.cards.clear()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._center()
        for b in self.bubbles:
            b.fit(self._bubble_w(b.role))
        for c in self.cards:
            c.setFixedWidth(self._col())

    def texts(self) -> list[tuple[str, str]]:
        return [(b.role, b._shown_text()) for b in self.bubbles]


class InputBox(QPlainTextEdit):
    """Enter sends, Shift+Enter inserts a newline."""
    submitted = Signal()
    focus_changed = Signal(bool)

    MIN_H = 44          # one line
    MAX_SHARE = 0.4     # at most this share of the window's height, then it scrolls

    def __init__(self) -> None:
        super().__init__()
        self.setPlaceholderText("Ask Sentinel anything")
        self.setFixedHeight(self.MIN_H)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._last_w = -1
        self._grow = QVariantAnimation(self)  # the box eases to its new height instead of jumping
        self._grow.setDuration(110)
        self._grow.setEasingCurve(QEasingCurve.OutCubic)
        self._grow.valueChanged.connect(lambda v: self.setFixedHeight(int(v)))
        self.document().documentLayout().documentSizeChanged.connect(lambda _size: self._fit())
        QTimer.singleShot(0, self._fit)

    def _target_height(self) -> int:
        """Height that shows every line (wrapped lines included), between one line and MAX_SHARE of the window."""
        lines = max(1, int(round(self.document().size().height())))  # QPlainTextEdit: size is in lines
        chrome = self.height() - self.viewport().height()  # frame and style padding around the text
        want = lines * self.fontMetrics().lineSpacing() + 2 * self.document().documentMargin() + chrome
        win = self.window()
        cap = max(120, int((win.height() if win is not None else 800) * self.MAX_SHARE))
        return int(max(self.MIN_H, min(want, cap)))

    def _fit(self) -> None:
        target = self._target_height()
        end = self._grow.endValue() if self._grow.state() == QVariantAnimation.Running else self.height()
        if target == end:
            return
        self._grow.stop()
        self._grow.setStartValue(self.height())
        self._grow.setEndValue(target)
        self._grow.start()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        if self.width() != self._last_w:  # a new width re-wraps the text: refit (height changes are ours)
            self._last_w = self.width()
            QTimer.singleShot(0, self._fit)

    def focusInEvent(self, ev) -> None:  # noqa: N802
        super().focusInEvent(ev)
        self.focus_changed.emit(True)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        super().focusOutEvent(ev)
        self.focus_changed.emit(False)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and not (ev.modifiers() & Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(ev)


class Shell(QWidget):
    """Central widget: the pages fill it; the chat sidebar floats over the left side when shown."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.lay = vbox(self, spacing=0)
        self.sidebar: QWidget | None = None
        self.edge: QWidget | None = None
        self.rail: QWidget | None = None

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        h = self.height()
        if self.rail is not None:
            self.rail.setGeometry(0, 0, self.rail.width(), h)
            self.rail.raise_()
        if self.edge is not None:
            self.edge.setGeometry(0, 0, self.edge.width(), h)
            self.edge.raise_()
        if self.sidebar is not None:
            self.sidebar.setGeometry(0, 0, self.sidebar.width(), h)
            self.sidebar.raise_()




class CenteredHeader(QWidget):
    """Top bar: `left` and `right` at the edges and `center` in the middle, all in one layout, so they can never
    overlap (also when a side grows, e.g. the Kali panel button appearing). The two sides get equal stretch, so
    `center` sits exactly in the middle while both fit in half the leftover space; on a narrow window the wider
    side keeps what it needs and `center` moves over instead of covering it."""

    GAP = 16

    def __init__(self, left: QWidget, center: QWidget, right: QWidget) -> None:
        super().__init__()
        self.setObjectName("header")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.left, self.center, self.right = left, center, right
        self.lbox, self.rbox = QWidget(), QWidget()
        for box, w, at_end in ((self.lbox, left, False), (self.rbox, right, True)):
            box.setObjectName("headerSide")
            box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            bl = hbox(box, spacing=0)
            if at_end:
                bl.addStretch(1)
            bl.addWidget(w)
            if not at_end:
                bl.addStretch(1)
        row = hbox(self, spacing=self.GAP)
        row.addWidget(self.lbox, 1)
        row.addWidget(center, 0, Qt.AlignVCenter)
        row.addWidget(self.rbox, 1)


