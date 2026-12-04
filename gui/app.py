"""Sentinel desktop GUI (PySide6).

  uv run python -m gui.app [--voice] [--model NAME] [--config PATH]

All logic lives in gui.engine.Engine. Worker threads never touch widgets:
they emit Qt signals through the Bridge object, which are delivered on the UI thread.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QFont, QFontDatabase, QGuiApplication, QIcon, QKeySequence,
                           QPalette, QShortcut)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QTableWidget, QTableWidgetItem, QTextBrowser, QToolBar, QVBoxLayout, QWidget, QHeaderView,
    QAbstractItemView, QMenu, QSizePolicy, QStackedWidget, QToolButton,
)

from gui.render import render_html, strip_think_stream
from gui.anim import HoverLift, Pulse, fade_in, flash_item, grow_in, slide_geometry
from gui.theme import ModelSwitchOverlay, logo_pixmap, theme_for
from gui.widgets import (ChevronButton, ElidedLabel, KaliPanel, ModelPicker, RobotWidget, SessionRow, ToolCard, ToolsPopup,
                         dot_icon, icon, plain_tip)
from gui.state import GuiState, date_group
from gui.findings import load_scope, parse_findings, read_audit_record, scope_kind, targets_from_args

ROOT = Path(__file__).resolve().parent.parent
ICON_PATH = ROOT / "gui" / "assets" / "sentinel.svg"       # app/window icon (with its black card)
MARK_PATH = ROOT / "gui" / "assets" / "sentinel-mark.svg"  # in-app logo: the head only, no card
APP_ID = "sentinel"

ACCENT = "#ffffff"     # main buttons and selection (white on the black theme)
ON_ACCENT = "#000000"  # text on ACCENT
STATE_LABELS = {"idle": "Idle", "thinking": "Thinking", "tool": "Running tool", "listening": "Listening",
                "speaking": "Speaking", "loading": "Loading speech models",
                "recording": "Recording, release to send", "transcribing": "Transcribing"}
MODE_LABELS = {"regular": "Regular mode", "kali": "Kali mode"}
MODE_HELP = {"regular": "General assistant. No Kali container or scan tools.",
             "kali": "Pentest copilot. Kali container, lab and scan tools; active tools stay inside scope.yaml."}
MODEL_BLURBS = {  # opening screen; a "description" in llm.choices overrides these
    "qwen": "Stock Qwen 3.5. A quick general assistant.",
    "sentinel": "The Sentinel fine-tune, trained on security writeups and notes.",
    "heretic": "The Sentinel fine-tune with refusals removed. Works in Kali mode.",
}
SUGGESTIONS = {  # welcome-page starters; clicking one fills the text box
    "regular": ["Search my notes for kerberoasting", "Explain a CVE in plain words", "Draft a report section"],
    "kali": ["What's in scope?", "Scan the lab network", "Search Exploit-DB for vsftpd 2.3.4"],
}


START_MODE = "regular"  # the app always starts in Regular mode (CLI: --mode kali)


PTT_HINT = "Voice on, hold Mic or Ctrl+Alt+Space to talk"
LLM_FAIL_MARK = "the language model failed"

# Black theme: black background, dark grey surfaces, white text and accents. Red (the logo's eye colour) is kept
# only for danger and errors.
BG, SURFACE, SURFACE2 = "#000000", "#111113", "#1c1c20"
BORDER, BORDER2 = "#24242a", "#3a3a42"
NEUTRAL_THEME = {"key": "neutral", "name": "Sentinel", "accent": "#ffffff", "bg": BG, "surface": SURFACE,
                 "surface2": SURFACE2, "border": BORDER, "border2": BORDER2}  # before a model is chosen
TEXT, MUTED, FAINT = "#f2f2f2", "#a0a0a8", "#6e6e76"
DANGER = "#ff3b4a"
DANGER_BG = "#2a0b0f"  # error bubble / trash hover background
CHEVRON = (ROOT / "gui" / "assets" / "chevron.svg").as_posix()
BRAND_FONT_FILE = ROOT / "gui" / "assets" / "fonts" / "Orbitron-Variable.ttf"  # SIL OFL 1.1, see OFL.txt
BRAND_FONT = "Orbitron"

def brand_font(pt: float, spacing: float) -> QFont:
    """The wordmark font: Orbitron, extra bold."""
    f = QFont(BRAND_FONT)
    f.setPointSizeF(pt)
    f.setWeight(QFont.Weight.ExtraBold)
    try:  # variable font: set the weight axis itself (Qt 6.7+)
        f.setVariableAxis(QFont.Tag("wght"), 800.0)
    except (AttributeError, TypeError):
        pass
    f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def set_wordmark(label: "QLabel", text: str, pt: float, spacing: float) -> None:
    """Draw the wordmark into a pixmap on `label`. The app style sheet sets fonts on every widget and cannot pick
    a weight of the variable Orbitron font, so the text is painted with QPainter (which can)."""
    from PySide6.QtGui import QFontMetricsF, QPainter, QPixmap
    f = brand_font(pt, spacing)
    fm = QFontMetricsF(f)
    w, h = fm.horizontalAdvance(text) - spacing + 4, fm.height() + 2
    dpr = label.devicePixelRatioF() or 1.0
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setFont(f)
    p.setPen(QColor(TEXT))
    p.drawText(QRectF(0, 0, w, h), Qt.AlignVCenter | Qt.AlignLeft, text)
    p.end()
    label.setPixmap(pm)
    label.setAccessibleName(text)


def build_qss(theme: dict | None = None) -> str:
    """App style sheet. `theme` (gui.theme.THEMES) tints the background/surfaces and the focus colour."""
    _g, t = globals(), theme or {}
    BG, SURFACE, SURFACE2 = t.get("bg", _g["BG"]), t.get("surface", _g["SURFACE"]), t.get("surface2", _g["SURFACE2"])
    BORDER, BORDER2 = t.get("border", _g["BORDER"]), t.get("border2", _g["BORDER2"])
    GLOW = t.get("accent", ACCENT)
    return f"""
* {{ font-family: 'Inter','Noto Sans','DejaVu Sans',sans-serif; font-size: 10.5pt; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; color: {TEXT}; }}
QWidget {{ color: {TEXT}; }}
QToolBar {{ background: {BG}; border: none; border-bottom: 1px solid {BORDER}; padding: 10px 14px; spacing: 8px; }}
QToolBar QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 6px 12px; color: {TEXT}; }}
QToolBar QToolButton:hover {{ background: {SURFACE}; border-color: {BORDER}; }}
QToolBar QToolButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; }}
QStatusBar {{ background: {BG}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar QLabel {{ padding: 0 10px; color: {MUTED}; }}
QWidget#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
QWidget#brandBox, QWidget#header, QWidget#headerSide {{ background: transparent; }}
QToolButton#topBtn, QToolButton#topMenu {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px;
  padding: 6px 14px; color: {TEXT}; }}
QToolButton#topMenu {{ padding-right: 30px; }}
QToolButton#topBtn:hover, QToolButton#topMenu:hover {{ background: {SURFACE}; border-color: {ACCENT}; }}
QToolButton#topBtn:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; }}
QToolButton#topMenu::menu-indicator {{ image: url({CHEVRON}); subcontrol-origin: padding;
  subcontrol-position: center right; right: 10px; width: 12px; height: 12px; }}
QMenu {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 8px 28px 8px 14px; border-radius: 6px; color: {TEXT}; }}
QMenu::item:selected {{ background: {ACCENT}; color: {ON_ACCENT}; }}
QLabel#brand {{ color: {TEXT}; background: transparent; }}
QLineEdit, QPlainTextEdit, QComboBox, QTextBrowser#plain {{
  background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px; padding: 8px 10px;
  color: {TEXT}; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {GLOW}; }}
QComboBox {{ padding: 5px 10px; min-width: 130px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url({CHEVRON}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {BG}; border: 1px solid {BORDER2}; selection-background-color: {ACCENT};
  selection-color: {ON_ACCENT}; outline: none; }}
QPushButton {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px; padding: 8px 16px; color: {TEXT}; }}
QPushButton:hover {{ background: {SURFACE}; border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {SURFACE2}; }}
QPushButton:disabled {{ color: {FAINT}; background: {SURFACE}; border-color: {BORDER}; }}
QPushButton#trash {{ padding: 6px; }}
QPushButton#trash:hover {{ border-color: {DANGER}; background: {DANGER_BG}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; font-weight: 700; }}
QPushButton#primary:hover {{ background: #d9d9d9; }}
QPushButton#primary:disabled {{ background: {SURFACE2}; border-color: {SURFACE2}; color: {FAINT}; }}
QPushButton#danger {{ background: {BG}; border-color: {DANGER}; color: {DANGER}; font-weight: 600; }}
QPushButton#danger:hover {{ background: {DANGER}; color: #ffffff; }}
QPushButton#danger:disabled {{ background: {BG}; border-color: {BORDER}; color: {FAINT}; }}
QPushButton#mic:checked, QPushButton#mic:pressed {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; font-weight: 700; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 0; margin: 2px 4px; border-radius: 8px; color: {TEXT}; }}
QListWidget::item:hover {{ background: {SURFACE2}; }}
QListWidget::item:selected {{ background: {BG}; color: {TEXT}; border: 1px solid {GLOW}; }}
QScrollArea {{ border: none; background: {BG}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER2}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar::handle:horizontal {{ background: {BORDER2}; border-radius: 4px; }}
QFrame#bubbleUser {{ background: {SURFACE2}; border: 1px solid {BORDER2}; border-radius: 16px;
  border-bottom-right-radius: 4px; }}
QFrame#bubbleAssistant {{ background: transparent; border: none; }}
QFrame#bubbleError {{ background: {DANGER_BG}; border: 1px solid {DANGER}; border-radius: 12px; }}
QFrame#bubbleUser QTextBrowser, QFrame#bubbleAssistant QTextBrowser, QFrame#bubbleError QTextBrowser {{
  background: transparent; border: none; padding: 0; }}
QLabel#toolline {{ color: {MUTED}; font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; font-size: 9.5pt;
  background: {BG}; border: 1px dashed {BORDER2}; border-radius: 8px; padding: 4px 10px; }}
QCheckBox {{ spacing: 8px; color: {TEXT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {BORDER2}; background: {BG}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QTableWidget {{ background: {BG}; alternate-background-color: {SURFACE}; gridline-color: {BORDER};
  border: 1px solid {BORDER}; border-radius: 8px; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QHeaderView::section {{ background: {SURFACE}; color: {MUTED}; border: none; padding: 6px; border-bottom: 1px solid {BORDER2};
  font-weight: 600; }}
QSplitter::handle {{ background: {BORDER}; width: 1px; }}
QToolTip {{ background: {ACCENT}; color: {ON_ACCENT}; border: none; padding: 4px 8px; }}
QDialog#confirm {{ background: {BG}; border: 2px solid {DANGER}; border-radius: 12px; }}
QDialog#confirm QPlainTextEdit {{ background: {SURFACE}; border-color: {BORDER2}; font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; }}
QDialog#confirm QLineEdit:focus {{ border-color: {DANGER}; }}
QLabel#confirmTitle {{ color: {DANGER}; font-size: 13pt; font-weight: 700; }}
QLabel#welcomeBrand {{ color: {TEXT}; background: transparent; }}
QLabel#welcomeInfo {{ color: {MUTED}; background: transparent; }}
QWidget#edge {{ background: {BORDER}; }}
QWidget#edge:hover {{ background: {BORDER2}; }}
QToolButton#iconBtn {{ background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 7px; }}
QToolButton#iconBtn:hover {{ background: {SURFACE}; border-color: {BORDER}; }}
QToolButton#iconBtn:checked {{ background: {SURFACE}; border-color: {BORDER2}; }}
QLabel#statusTop {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QComboBox#pill {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 17px; padding: 6px 14px;
  min-height: 22px; }}
QComboBox#pill:hover {{ border-color: {GLOW}; }}
QFrame#segBox {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 19px; }}
QPushButton#seg {{ background: transparent; border: none; border-radius: 15px; padding: 6px 16px; color: {MUTED};
  font-weight: 500; }}
QPushButton#seg:hover {{ color: {TEXT}; }}
QPushButton#seg:checked {{ background: {SURFACE2}; color: {TEXT}; }}
QPushButton#seg:disabled {{ color: {FAINT}; }}
QFrame#composer {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 18px; }}
QFrame#composer[focus="true"] {{ border-color: {GLOW}; }}
QFrame#composer QPlainTextEdit {{ background: transparent; border: none; padding: 8px 0; font-size: 11pt; }}
QPushButton#send {{ background: {GLOW}; border: none; border-radius: 12px; padding: 0; }}
QPushButton#send:hover {{ background: {GLOW}; }}
QPushButton#send:disabled {{ background: {SURFACE2}; }}
QPushButton#stop {{ background: transparent; border: 1px solid {GLOW}; border-radius: 12px; padding: 0; }}
QPushButton#stop:hover {{ background: {SURFACE2}; }}
QPushButton#mic {{ background: transparent; border: 1px solid transparent; border-radius: 12px; padding: 0; }}
QPushButton#mic:hover {{ background: {SURFACE2}; border-color: {BORDER}; }}
QPushButton#mic[on="true"], QPushButton#mic:pressed {{ background: {SURFACE2}; border-color: {GLOW}; }}
QLabel#hint {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QPushButton#suggest {{ background: transparent; border: 1px solid {BORDER2}; border-radius: 17px; padding: 8px 16px; }}
QPushButton#suggest:hover {{ background: {SURFACE}; border-color: {GLOW}; }}
QLabel#welcomeSub {{ color: {MUTED}; background: transparent; }}
QWidget#sessRow, QWidget#sessRow QLabel {{ background: transparent; }}
QLabel#sessDate {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#health {{ color: {MUTED}; font-size: 8.5pt; background: transparent; padding: 8px 4px 0 4px;
  border-top: 1px solid {BORDER}; }}
QFrame#toolCard {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 12px; }}
QFrame#toolCard[state="running"] {{ border-color: {GLOW}; }}
QFrame#toolCard[state="failed"] {{ border-color: {DANGER}; }}
QFrame#toolCard QWidget {{ background: transparent; }}
QWidget#toolHead:hover {{ background: {SURFACE2}; border-top-left-radius: 12px; border-top-right-radius: 12px; }}
QLabel#toolName {{ font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; font-weight: 600; }}
QLabel#toolArgs, QLabel#toolMeta {{ color: {MUTED}; font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace;
  font-size: 9pt; }}
QToolButton#chev {{ background: transparent; border: none; padding: 4px; }}
QFrame#toolCard QPlainTextEdit#toolOut {{ background: #050506; border: none; border-top: 1px solid {BORDER};
  border-radius: 0; color: #d8d8de; font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; font-size: 9pt;
  padding: 8px 10px; }}
QWidget#toolFoot {{ border-top: 1px solid {BORDER}; }}
QFrame#toolCard QLabel#chip {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px; padding: 2px 9px;
  font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; font-size: 9pt; }}
QPushButton#tbtn {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px 10px;
  color: {MUTED}; font-size: 9pt; }}
QPushButton#tbtn:hover {{ color: {TEXT}; background: {SURFACE2}; border-color: {BORDER}; }}
QFrame#kaliPanel {{ background: {SURFACE}; border-left: 1px solid {BORDER}; }}
QFrame#kaliPanel QLabel {{ background: transparent; }}
QLabel#panelHead {{ font-weight: 700; font-size: 9.5pt; letter-spacing: 1px; }}
QLabel#panelMuted {{ color: {MUTED}; font-size: 9pt; }}
QLabel#pickSub {{ color: {MUTED}; font-size: 12pt; background: transparent; }}
QLabel#pickHint, QLabel#pickKey {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QLabel#pickName {{ font-size: 13pt; font-weight: 600; background: transparent; }}
QLabel#pickBlurb {{ color: {MUTED}; font-size: 10pt; background: transparent; }}
QLabel#pickTags {{ color: {TEXT}; font-size: 9pt; background: transparent; }}
QLabel#sideTitle {{ font-size: 12pt; font-weight: 600; background: transparent; }}
QPushButton#sideIcon {{ background: transparent; border: 1px solid transparent; border-radius: 9px; padding: 0; }}
QPushButton#sideIcon:hover {{ background: {SURFACE2}; border-color: {BORDER}; }}
QPushButton#filt {{ background: transparent; border: 1px solid transparent; border-radius: 13px; padding: 4px 12px;
  color: {MUTED}; font-size: 9pt; }}
QPushButton#filt:hover {{ color: {TEXT}; }}
QPushButton#filt:checked {{ background: {BG}; border-color: {BORDER2}; color: {TEXT}; }}
QListWidget#sessions::item, QListWidget#sessions::item:hover, QListWidget#sessions::item:selected {{
  background: transparent; border: none; margin: 0; padding: 0; }}
QLabel#sessGroup {{ color: {MUTED}; font-size: 8.5pt; font-weight: 600; background: transparent; }}
QPushButton#newChat {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 10px; padding: 8px 12px;
  text-align: left; font-weight: 500; }}
QPushButton#newChat:hover {{ background: {SURFACE2}; border-color: {GLOW}; }}
QPushButton#newChat:disabled {{ color: {FAINT}; background: {BG}; border-color: {BORDER}; }}
QLineEdit#chatSearch {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 10px; padding: 5px 4px; }}
QLineEdit#chatSearch:focus {{ border-color: {GLOW}; }}
QLabel#sessTitle {{ color: #c8c8ce; font-size: 10pt; background: transparent; }}
QFrame#sessPill[sel="true"] QLabel#sessTitle {{ color: {TEXT}; }}
QListWidget#sessions QScrollBar:vertical {{ width: 6px; margin: 0; background: transparent; }}
QListWidget#sessions QScrollBar::handle:vertical {{ background: {BORDER2}; border-radius: 3px; min-height: 24px; }}
QFrame#sessPill {{ background: transparent; border: 1px solid transparent; border-radius: 10px; }}
QFrame#sessPill[hover="true"] {{ background: {SURFACE2}; }}
QFrame#sessPill[sel="true"] {{ border-color: transparent; }}
QFrame#sessPill QLabel {{ background: transparent; }}
QToolButton#rowBtn {{ background: transparent; border: none; border-radius: 7px; padding: 5px; }}
QToolButton#rowBtn:hover {{ background: {SURFACE}; }}
QWidget#rail {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
QFrame#railSep {{ background: {BORDER}; min-height: 1px; max-height: 1px; }}
QToolButton#railDot {{ background: transparent; border: 1px solid transparent; border-radius: 10px; }}
QToolButton#railDot:hover {{ background: {SURFACE2}; }}
QToolButton#railDot:checked {{ background: {BG}; border-color: {BORDER2}; }}
QPushButton#toolsPill {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 17px;
  padding: 6px 30px 6px 12px; min-height: 22px; text-align: left; }}
QPushButton#toolsPill:hover {{ border-color: {GLOW}; }}
QToolButton#toolsBtn {{ background: transparent; border: 1px solid {BORDER}; border-radius: 11px;
  padding: 6px 12px 6px 8px; color: {TEXT}; }}
QToolButton#toolsBtn:hover {{ background: {SURFACE}; border-color: {BORDER2}; }}
QFrame#toolsCard {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 16px; }}
QScrollArea#toolsScroll, QWidget#toolsBody {{ background: {SURFACE}; border: none; }}
QLabel#toolsTitle {{ font-size: 11.5pt; font-weight: 600; background: transparent; }}
QPushButton#ttab {{ background: transparent; border: none; border-radius: 8px; padding: 6px 12px; color: {MUTED}; }}
QPushButton#ttab:checked {{ background: {SURFACE2}; color: {TEXT}; }}
QFrame#toolRow {{ background: transparent; border-radius: 10px; }}
QFrame#toolRow:hover {{ background: {SURFACE2}; }}
QFrame#toolRow QLabel {{ background: transparent; }}
QFrame#toolRow QLabel#toolName[off="true"] {{ color: {MUTED}; }}
QLabel#toolTags {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#toolNote {{ color: {DANGER}; font-size: 9pt; background: transparent; padding: 8px; }}
QFrame#toolsFoot {{ border-top: 1px solid {BORDER}; background: transparent; }}
QFrame#toolsCard QLineEdit {{ background: {BG}; }}
QFrame#kaliPanel QLabel#runRow, QFrame#kaliPanel QLabel#findRow {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 10px; padding: 7px 10px; }}
"""


QSS = build_qss()


# ------------------------------------------------------------------ thread -> UI bridge
class Bridge(QObject):
    """Signals emitted from worker threads, delivered on the UI thread (queued connections)."""
    text = Signal(int, str)    # (turn id, chunk)
    done = Signal(int, object)  # (turn id, reply)
    state = Signal(str)
    tool = Signal(str, str, object)
    confirm = Signal(str, object)
    voice_text = Signal(str)
    error = Signal(str)
    call = Signal(object)  # run an arbitrary callable on the UI thread
    warm = Signal(str)     # model warm-up: "warming" | "ready" | "failed"


# ------------------------------------------------------------------ chat widgets
# Only runs longer than 200 characters get break points (every 100), so normal hashes, URLs and
# payloads display unchanged. SelectableView strips the marks again when text is copied.
_LONG_RUN_RE = re.compile(r"\S{200,}")
_ZWSP = "\u200b"


def _break_run(m: "re.Match[str]") -> str:
    run = m.group(0)
    return _ZWSP.join(run[i:i + 100] for i in range(0, len(run), 100))


def soft_breaks(text: str) -> str:
    """Display only: add zero-width break points inside very long unbroken runs (a 200 KB line with no
    spaces otherwise makes Qt's word wrap crawl). The stored text is not changed."""
    return _LONG_RUN_RE.sub(_break_run, text) if len(text) > 200 else text


class SelectableView(QTextBrowser):
    """Chat text view: copying never includes the display-only zero-width break marks."""

    def createMimeDataFromSelection(self):  # noqa: N802 (Qt name)
        from PySide6.QtCore import QMimeData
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
        lay = QVBoxLayout(self)
        self._px = 0 if role == "assistant" else self.PAD_X  # replies sit in the column without a bubble
        lay.setContentsMargins(self._px, 4 if role == "assistant" else self.PAD_Y, self._px,
                               4 if role == "assistant" else self.PAD_Y)
        lay.addWidget(self.view)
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
            from html import escape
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
        base, peak = QColor(MUTED), QColor(self.SHIMMER)
        out = []
        for i, ch in enumerate(word):
            t = max(0.0, 1.0 - abs(i - pos) / 2.2)   # 1 at the centre of the band, 0 outside it
            c = QColor(int(base.red() + (peak.red() - base.red()) * t),
                       int(base.green() + (peak.green() - base.green()) * t),
                       int(base.blue() + (peak.blue() - base.blue()) * t))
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


class ChatView(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("root")
        self.lay = QVBoxLayout(self.body)
        self.lay.setContentsMargins(24, 18, 24, 18)
        self.lay.setSpacing(12)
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

    def _max_bubble(self) -> int:
        return self._col()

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
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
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
        lab.setFixedWidth(min(want, self._max_bubble()))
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
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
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


# ------------------------------------------------------------------ dialogs
class ConfirmDialog(QDialog):
    """Modal, red border. Only the exact word 'confirm' enables approval."""

    def __init__(self, prompt: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("confirm")
        self.setWindowTitle("Confirmation required")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.answer: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)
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
    def __init__(self, win: "MainWindow") -> None:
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
            from html import escape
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

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.rows: list[dict] = []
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
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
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
        shown = [r for r in self.rows if not q or q in " ".join((r["tool"], r["target"], r["status"], r["time"])).lower()]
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
        import json
        self.detail.setPlainText(
            f"command: {e.get('command')}\nrisk: {e.get('risk')}   scope: {e.get('scope_decision')}   "
            f"confirmed: {e.get('confirmed')}   exit: {e.get('exit_code')}\nargs: {json.dumps(e.get('args', {}))}\n\n"
            f"{e.get('output') or ''}")


class ScopeDialog(QDialog):
    def __init__(self, win: "MainWindow") -> None:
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


# ------------------------------------------------------------------ main window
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
            bl = QHBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(0)
            if at_end:
                bl.addStretch(1)
            bl.addWidget(w)
            if not at_end:
                bl.addStretch(1)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(self.GAP)
        row.addWidget(self.lbox, 1)
        row.addWidget(center, 0, Qt.AlignVCenter)
        row.addWidget(self.rbox, 1)


class MainWindow(QMainWindow):
    def __init__(self, engine, start_voice: bool = False, pick_model: bool = False) -> None:
        super().__init__()
        self.engine = engine
        self.bridge = Bridge()
        self._assistant: Bubble | None = None
        self._turn_text = ""
        self._confirm_dialogs: list[tuple[ConfirmDialog, object]] = []  # (dialog, reply), oldest first
        self._turn_id = 0  # id of the running turn; events of an older turn are ignored
        self._ptt_used = False
        self._ptt_key = False
        self._kali = "unknown"  # unknown | starting | ready | failed
        self._state = "idle"
        self._ollama_ok = False
        self.setWindowTitle("Sentinel")
        self._fit_to_screen(1180, 780)
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self._installed: list[str] | None = None
        self._theme: dict | None = None
        self._switch_overlay: ModelSwitchOverlay | None = None
        self._models_checked = False  # True after the first Ollama check (so the robot does not start "in error")
        self._error_until = 0.0       # the robot shows its error face until this time after a failed turn
        self._tool_name = ""
        self._runs: list[dict] = []   # running tool cards: card, name, args, panel row, targets
        self.gui_state = GuiState.for_history(engine.history)  # pins, mode/model per chat, tools switched off
        self._chat_filter = "all"
        self._seen_sids: set[str] | None = None  # chats already listed (new ones get a glow)
        self._build_ui()
        try:
            self.kali_panel.set_scope(load_scope(self.engine.scope_text()))
        except Exception:  # noqa: BLE001  (the radar is only a view; never block start)
            pass
        self._pick_model = pick_model  # True: the opening screen asks which model to use; nothing loads before
        self._picker: ModelPicker | None = None
        self.apply_theme(NEUTRAL_THEME if pick_model else theme_for(self.engine.model))
        self.fill_models()
        self._wire()
        self.refresh_sessions()
        self.update_status()
        self.set_busy(False)
        self.notify(f"{MODE_LABELS.get(self.engine.mode, self.engine.mode)}: " + MODE_HELP.get(self.engine.mode, ""))
        QTimer.singleShot(0, self.refresh_models)
        if self.engine.mode == "kali":
            QTimer.singleShot(200, self.start_kali)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self.refresh_models)
        self._poll.start(20000)
        self._side_timer = QTimer(self)
        self._side_timer.timeout.connect(self._check_sidebar)
        self._side_timer.start(80)
        QApplication.instance().installEventFilter(self)
        if start_voice:
            QTimer.singleShot(300, lambda: self.voice_action.setChecked(True))
        if pick_model:
            self.show_model_picker()

    # ---- construction
    def _fit_to_screen(self, w: int, h: int) -> None:
        """Default size, but at most 80% x 85% of the screen (small screens, e.g. the Kali VM), centred."""
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            self.resize(w, h)
            return
        g = scr.availableGeometry()
        w, h = min(w, int(g.width() * 0.80)), min(h, int(g.height() * 0.85))
        self.resize(w, h)
        self.move(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2)

    def _brand_box(self) -> QWidget:
        """Living robot, wordmark and a short live status, for the left of the top bar."""
        box = QWidget()
        box.setObjectName("brandBox")
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.brand_logo = RobotWidget(30)
        row.addWidget(self.brand_logo, 0, Qt.AlignVCenter)
        text = QLabel()
        text.setObjectName("brand")
        set_wordmark(text, "SENTINEL", 13, 3)
        row.addWidget(text, 0, Qt.AlignVCenter)
        self.status_top = ElidedLabel("Ready")  # shortens with "…" on a narrow window instead of widening the bar
        self.status_top.setObjectName("statusTop")
        self.status_top.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.status_top.setMaximumWidth(180)
        row.addWidget(self.status_top, 0, Qt.AlignVCenter)
        return box

    def _build_ui(self) -> None:
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setContextMenuPolicy(Qt.PreventContextMenu)
        self.addToolBar(Qt.TopToolBarArea, tb)

        # actions (also reachable by shortcut / tests)
        self.voice_action = QAction("Voice mode", self)
        self.voice_action.setCheckable(True)
        self.voice_action.setToolTip("Hands-free voice: listens, transcribes, answers aloud")
        self.notes_action = QAction("Notes", self)
        self.notes_action.setToolTip("Search your notes, re-index")
        self.activity_action = QAction("Activity log", self)
        self.activity_action.setToolTip("Every tool run, from logs/audit.jsonl")
        self.scope_action = QAction("Scope", self)
        self.scope_action.setToolTip("Targets that active tools may reach (scope.yaml)")
        self.new_action = QAction("New chat", self)
        self.new_action.setShortcut(QKeySequence("Ctrl+N"))
        self.addAction(self.new_action)  # shortcut only; the button is "New chat" in the sidebar

        # left: chat-list button, then the living robot, name and status (hidden on the welcome page)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        self.side_btn = QToolButton()
        self.side_btn.setObjectName("iconBtn")
        self.side_btn.setCheckable(True)
        self.side_btn.setIconSize(QSize(20, 20))
        self.side_btn.setToolTip("Show the chat list and keep it open (Ctrl+K searches it)")
        ll.addWidget(self.side_btn)
        self.brand_box = self._brand_box()
        ll.addWidget(self.brand_box)

        # middle: model, effort and the Regular/Kali switch
        center = QWidget()
        cl0 = QHBoxLayout(center)
        cl0.setContentsMargins(0, 0, 0, 0)
        cl0.setSpacing(8)
        self.model_box = QComboBox()
        self.model_box.setObjectName("pill")
        self.model_box.setEditable(False)
        self.model_box.setMinimumWidth(150)
        self.model_box.setToolTip("Model. Each model has its own colour.")
        cl0.addWidget(self.model_box)
        from agent.effort import LABELS as EFFORT_LABELS
        self.effort_box = QComboBox()
        self.effort_box.setObjectName("pill")
        for key, text in EFFORT_LABELS.items():
            self.effort_box.addItem(text, key)
        self.effort_box.setMinimumWidth(100)
        self.effort_box.setToolTip("Auto: picks Low, Medium or High for each question (fast rules, no delay).\n"
                                   "Low: fastest, one or two sentences, no thinking.\n"
                                   "Medium: normal answers (default).\n"
                                   "High: the model thinks first; slower, more complete answers for complex tasks.\n"
                                   "Each model keeps its own level.")
        self.effort_box.setCurrentIndex(max(0, self.effort_box.findData(self.engine.effort)))
        cl0.addWidget(self.effort_box)
        self.tools_btn = ChevronButton("Tools")  # drop-down: the Tools & plug-ins list opens underneath
        self.tools_btn.setObjectName("toolsPill")
        self.tools_btn.setIconSize(QSize(16, 16))
        self.tools_btn.setToolTip("Tools and plug-ins: see what Sentinel can use, and switch tools on or off")
        cl0.addWidget(self.tools_btn)
        self.mode_box = QComboBox(center)  # hidden: the Regular/Kali switch drives it
        for key, text in MODE_LABELS.items():
            self.mode_box.addItem(text, key)
        self.mode_box.setCurrentIndex(max(0, self.mode_box.findData(self.engine.mode)))
        if self.engine.locked_mode:  # e.g. Sentinel inside the Kali VM: Kali mode only
            for i in range(self.mode_box.count()):
                if self.mode_box.itemData(i) != self.engine.locked_mode:
                    self.mode_box.model().item(i).setEnabled(False)
                    self.mode_box.setItemData(i, "This machine runs Sentinel in "
                                              f"{MODE_LABELS.get(self.engine.locked_mode)} only.", Qt.ToolTipRole)
        self.mode_box.hide()
        seg = QFrame()
        seg.setObjectName("segBox")
        sgl = QHBoxLayout(seg)
        sgl.setContentsMargins(3, 3, 3, 3)
        sgl.setSpacing(2)
        self.mode_btns: dict[str, QPushButton] = {}
        for key, text in (("regular", "Regular"), ("kali", "Kali")):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setToolTip(MODE_HELP.get(key, ""))
            b.clicked.connect(lambda _c=False, k=key: self.pick_mode(k))
            sgl.addWidget(b)
            self.mode_btns[key] = b
        cl0.addWidget(seg)

        # right: notes, activity log, scope, the Kali panel and voice, as icon buttons
        right = QWidget()
        rl = QHBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        self.tools_popup = ToolsPopup(self)
        self.panel_action = QAction("Scope and findings panel", self)
        self.panel_action.setCheckable(True)
        self.panel_action.setChecked(True)
        self.panel_action.setToolTip("Show or hide the scope radar and findings (Kali mode)")
        self.icon_btns: dict[str, QToolButton] = {}
        for key, act in (("notes", self.notes_action), ("activity", self.activity_action),
                         ("scope", self.scope_action), ("panel", self.panel_action), ("mic", self.voice_action)):
            b = QToolButton()
            b.setObjectName("iconBtn")
            b.setDefaultAction(act)
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            b.setIconSize(QSize(20, 20))
            rl.addWidget(b)
            self.icon_btns[key] = b
        self.voice_btn = self.icon_btns["mic"]

        header = CenteredHeader(left, center, right)
        tb.addWidget(header)

        shell = Shell()
        self.shell = shell
        self.setCentralWidget(shell)
        self.stack = QStackedWidget()
        shell.lay.addWidget(self.stack)

        # welcome page: logo, name and one long text box in the middle
        welcome = QWidget()
        welcome.setObjectName("root")
        wl = QVBoxLayout(welcome)
        wl.setContentsMargins(40, 20, 40, 40)
        wl.setSpacing(0)
        wl.addStretch(3)
        big = RobotWidget(132)  # the living robot
        self.welcome_logo = big
        wl.addWidget(big, 0, Qt.AlignHCenter)
        wl.addSpacing(14)
        name = QLabel()
        name.setObjectName("welcomeBrand")
        set_wordmark(name, "SENTINEL", 30, 6)
        wl.addWidget(name, 0, Qt.AlignHCenter)
        wl.addSpacing(6)
        self.welcome_sub = QLabel()
        self.welcome_sub.setObjectName("welcomeSub")
        wl.addWidget(self.welcome_sub, 0, Qt.AlignHCenter)
        wl.addSpacing(24)
        holder = QWidget()
        holder.setMaximumWidth(900)
        holder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.welcome_slot = QVBoxLayout(holder)
        self.welcome_slot.setContentsMargins(0, 0, 0, 0)
        hrow = QHBoxLayout()
        hrow.addStretch(1)
        hrow.addWidget(holder, 10)
        hrow.addStretch(1)
        wl.addLayout(hrow)
        wl.addSpacing(8)
        self.welcome_info = QLabel()
        self.welcome_info.setObjectName("welcomeInfo")
        self.welcome_info.setWordWrap(True)
        self.welcome_info.setAlignment(Qt.AlignHCenter)
        wl.addWidget(self.welcome_info)
        wl.addSpacing(10)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        chips.addStretch(1)
        self.suggest_btns: list[QPushButton] = []
        for _ in range(3):
            b = QPushButton()
            b.setObjectName("suggest")
            b.clicked.connect(lambda _c=False, btn=b: self.use_suggestion(btn.text()))
            chips.addWidget(b)
            self.suggest_btns.append(b)
        chips.addStretch(1)
        wl.addLayout(chips)
        wl.addSpacing(12)
        fine = QLabel("Risky actions always ask you before they run.")
        fine.setObjectName("hint")
        fine.setAlignment(Qt.AlignHCenter)
        wl.addWidget(fine)
        wl.addStretch(4)
        self.stack.addWidget(welcome)

        # chat page: messages, input bar at the bottom
        chatpage = QWidget()
        chatpage.setObjectName("root")
        crow = QHBoxLayout(chatpage)
        crow.setContentsMargins(0, 0, 0, 0)
        crow.setSpacing(0)
        chatcol = QWidget()
        chatcol.setObjectName("root")
        cl = QVBoxLayout(chatcol)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.chat = ChatView()
        cl.addWidget(self.chat, 1)
        self.chat_slot = QVBoxLayout()
        self.chat_slot.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(self.chat_slot)
        crow.addWidget(chatcol, 1)
        self.kali_panel = KaliPanel()  # scope radar + findings, Kali mode only
        self.kali_panel.hide()
        crow.addWidget(self.kali_panel)
        self.stack.addWidget(chatpage)

        bar = QWidget()
        bar.setObjectName("root")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(20, 8, 20, 12)
        bl.setSpacing(6)
        self.composer = QFrame()  # one rounded box: text, mic, and Send (Stop while busy)
        self.composer.setObjectName("composer")
        self.composer.setMaximumWidth(ChatView.COLUMN + 40)
        row = QHBoxLayout(self.composer)
        row.setContentsMargins(16, 6, 6, 6)
        row.setSpacing(6)
        self.input = InputBox()
        self.input.focus_changed.connect(lambda on: self._set_prop(self.composer, "focus", on))
        row.addWidget(self.input, 1)
        self.mic_btn = QPushButton()
        self.mic_btn.setObjectName("mic")
        self.mic_btn.setFixedSize(42, 42)
        self.mic_btn.setIconSize(QSize(20, 20))
        self.mic_btn.setToolTip("Click to switch voice mode on or off. When voice mode is on, "
                                "hold Mic (or Ctrl+Alt+Space) while you talk, then release.")
        row.addWidget(self.mic_btn, 0, Qt.AlignBottom)
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("send")
        self.send_btn.setFixedSize(42, 42)
        self.send_btn.setIconSize(QSize(20, 20))
        self.send_btn.setToolTip("Send (Enter)")
        row.addWidget(self.send_btn, 0, Qt.AlignBottom)
        self.stop_btn = QPushButton()
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setFixedSize(42, 42)
        self.stop_btn.setIconSize(QSize(16, 16))
        self.stop_btn.setToolTip("Kill switch: stops the reply, the running tool and speech")
        row.addWidget(self.stop_btn, 0, Qt.AlignBottom)
        crow2 = QHBoxLayout()
        crow2.addStretch(1)
        crow2.addWidget(self.composer, 100)
        crow2.addStretch(1)
        bl.addLayout(crow2)
        optw = QWidget()
        optw.setMaximumWidth(ChatView.COLUMN + 40)
        opts = QHBoxLayout(optw)
        opts.setContentsMargins(8, 0, 8, 0)
        self.speak_box = QCheckBox("Speak replies")
        opts.addWidget(self.speak_box)
        opts.addStretch(1)
        hint = QLabel("Enter to send  ·  Shift+Enter for a new line")
        hint.setObjectName("hint")
        opts.addWidget(hint)
        crow3 = QHBoxLayout()
        crow3.addStretch(1)
        crow3.addWidget(optw, 100)
        crow3.addStretch(1)
        bl.addLayout(crow3)
        self.bar = bar

        # chat list: hidden; slides in when the mouse touches the left edge of the window
        edge = QWidget(shell)
        edge.setObjectName("edge")
        edge.setAttribute(Qt.WA_StyledBackground, True)
        edge.setFixedWidth(4)
        edge.setToolTip("Move the mouse to the left edge to see your chats")
        shell.edge = edge
        side = QWidget(shell)
        side.setObjectName("sidebar")
        side.setAttribute(Qt.WA_StyledBackground, True)
        side.setFixedWidth(272)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 10, 10)
        sl.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.new_btn = QPushButton("New chat")
        self.new_btn.setObjectName("newChat")
        self.new_btn.setIconSize(QSize(16, 16))
        self.new_btn.setToolTip("New chat (Ctrl+N)")
        head.addWidget(self.new_btn, 1)
        self.collapse_btn = QToolButton()
        self.collapse_btn.setObjectName("iconBtn")
        self.collapse_btn.setIconSize(QSize(18, 18))
        self.collapse_btn.setToolTip("Collapse the chat list to a narrow strip")
        head.addWidget(self.collapse_btn)
        sl.addLayout(head)
        self.del_btn = QPushButton(side)  # kept for the Delete key path; deleting is in each chat's menu now
        self.del_btn.setObjectName("trash")
        self.del_btn.hide()
        self.search = QLineEdit()
        self.search.setObjectName("chatSearch")
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Search chat titles and messages (Ctrl+K)")
        self.search_icon = self.search.addAction(QIcon(), QLineEdit.LeadingPosition)
        self.filter_action = self.search.addAction(QIcon(), QLineEdit.TrailingPosition)
        self.filter_action.setToolTip("Show all chats, or only Kali or Regular chats")
        self.filter_menu = QMenu(self)
        self.filter_btns: dict[str, QAction] = {}
        for key, text in (("all", "All chats"), ("kali", "Kali chats"), ("regular", "Regular chats")):
            a = self.filter_menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(key == "all")
            self.filter_btns[key] = a
        sl.addWidget(self.search)
        self.sessions = QListWidget()
        self.sessions.setObjectName("sessions")
        self.sessions.setWordWrap(True)
        self.sessions.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sessions.setSelectionMode(QAbstractItemView.ExtendedSelection)  # Ctrl/Shift+click: several chats
        self.sessions.setToolTip("Click: open. Ctrl+click or Shift+click: select several. "
                                 "F2: rename. Delete: delete the selected chats.")
        sl.addWidget(self.sessions, 1)
        self.health_lbl = QLabel()
        self.health_lbl.setObjectName("health")
        self.health_lbl.setWordWrap(True)
        sl.addWidget(self.health_lbl)
        side.hide()
        self.side = side
        shell.sidebar = side
        rail = QWidget(shell)  # the chat list collapsed to a strip: expand, new chat, search, recent chats
        rail.setObjectName("rail")
        rail.setAttribute(Qt.WA_StyledBackground, True)
        rail.setFixedWidth(64)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(10, 10, 10, 10)
        rv.setSpacing(6)
        self.rail_expand, self.rail_new, self.rail_search = QToolButton(), QToolButton(), QToolButton()
        for b, tip in ((self.rail_expand, "Expand the chat list"), (self.rail_new, "New chat (Ctrl+N)"),
                       (self.rail_search, "Search chats (Ctrl+K)")):
            b.setObjectName("iconBtn")
            b.setIconSize(QSize(20, 20))
            b.setToolTip(tip)
            rv.addWidget(b, 0, Qt.AlignHCenter)
        sep = QFrame()
        sep.setObjectName("railSep")
        rv.addWidget(sep)
        self.rail_dots = QVBoxLayout()
        self.rail_dots.setSpacing(4)
        rv.addLayout(self.rail_dots)
        rv.addStretch(1)
        rail.hide()
        self.rail = rail
        shell.rail = rail
        self._welcome: bool | None = None
        self._side_leave = 0
        self._side_pinned = False
        self.show_welcome(True)

        sb = self.statusBar()
        self.state_dot = QLabel()  # small circle that breathes while Sentinel is working
        self.state_dot.setFixedSize(10, 10)
        self.state_dot.setStyleSheet(f"background:{FAINT}; border-radius:5px;")
        sb.addWidget(self.state_dot)
        self.lbl_model = QLabel()
        self.lbl_session = QLabel()
        self.lbl_state = QLabel()
        self.lbl_ollama = QLabel()
        self.lbl_kali = QLabel()
        for w in (self.lbl_model, self.lbl_session, self.lbl_state, self.lbl_ollama, self.lbl_kali):
            sb.addWidget(w)
        sb.hide()  # the robot and the status next to it replace the status bar (labels stay for the log/tests)
        self._dot_pulse = Pulse(self.state_dot, lo=0.25, hi=1.0, dur=900)
        self._mic_pulse = Pulse(self.mic_btn, lo=0.55, hi=1.0, dur=800)
        self._lift_send = HoverLift(self.send_btn)        # soft glow on hover
        self._lift_new = HoverLift(self.new_btn)
        self._lift_del = HoverLift(self.del_btn, color=DANGER)

        self.notes_dlg = NotesDialog(self)
        self.activity_dlg = ActivityDialog(self)
        self.scope_dlg = ScopeDialog(self)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)

    def _wire(self) -> None:
        b = self.bridge
        b.text.connect(self._turn_text_signal)
        b.done.connect(self._turn_done_signal)
        b.state.connect(self.on_state)
        b.tool.connect(self.on_tool)
        b.confirm.connect(self.on_confirm)
        b.voice_text.connect(self.on_voice_text)
        b.error.connect(self.show_error)
        b.call.connect(lambda f: f())

        self.engine.on_state = b.state.emit
        b.warm.connect(self.on_warm)
        self.engine.on_warm = b.warm.emit
        self.engine.on_tool = b.tool.emit
        self.engine.confirmer.set_handler(lambda prompt, reply: b.confirm.emit(prompt, reply))
        self.engine.confirmer.on_abort = lambda reply, reason: b.call.emit(lambda: self.on_confirm_abort(reply, reason))

        self.send_btn.clicked.connect(self.submit)
        self.input.submitted.connect(self.submit)
        self.stop_btn.clicked.connect(self.stop)
        self.new_btn.clicked.connect(self.new_session)
        self.new_action.triggered.connect(self.new_session)
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        self._debounce.timeout.connect(lambda: self.refresh_sessions(animate=True))
        self.sessions.itemClicked.connect(self.open_item)
        self.sessions.customContextMenuRequested.connect(self.session_menu)
        self.del_btn.clicked.connect(lambda: self.delete_items(self.selected_items()))
        QShortcut(QKeySequence(Qt.Key_Delete), self.sessions, activated=lambda: self.delete_items(self.selected_items()),
                  context=Qt.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key_F2), self.sessions, activated=lambda: self.rename_item(self.sessions.currentItem()),
                  context=Qt.WidgetShortcut)
        self.model_box.activated.connect(self.change_model)
        self.effort_box.activated.connect(self.change_effort)
        self.mode_box.activated.connect(self.change_mode)
        self.voice_action.toggled.connect(self.toggle_voice)
        self.speak_box.toggled.connect(self.toggle_speak)
        self.mic_btn.pressed.connect(self.mic_pressed)
        self.mic_btn.released.connect(self.mic_released)
        self.mic_btn.clicked.connect(self.mic_clicked)
        self.notes_action.triggered.connect(lambda: self._show(self.notes_dlg))
        self.activity_action.triggered.connect(lambda: self._show(self.activity_dlg))
        self.scope_action.triggered.connect(lambda: self._show(self.scope_dlg))
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.focus_chat_search)
        self.collapse_btn.clicked.connect(self.collapse_side)
        self.rail_expand.clicked.connect(self.expand_side)
        self.rail_new.clicked.connect(self.new_session)
        self.rail_search.clicked.connect(self.focus_chat_search)
        for key, a in self.filter_btns.items():
            a.triggered.connect(lambda _c=False, k=key: self.set_chat_filter(k))
        self.filter_action.triggered.connect(
            lambda: self.filter_menu.exec(self.search.mapToGlobal(self.search.rect().bottomRight())
                                          - QPoint(self.filter_menu.sizeHint().width(), -4)))
        self.sessions.itemSelectionChanged.connect(self._sync_rows)
        self.tools_btn.clicked.connect(self.toggle_tools)
        self.tools_popup.toggled.connect(self.on_tool_switch)
        self.tools_popup.add_sample.connect(self.add_sample_plugin)
        self.tools_popup.reload_requested.connect(self.reload_plugins)
        self.tools_popup.activity_requested.connect(lambda: (self.tools_popup.hide(), self._show(self.activity_dlg)))
        self.side_btn.toggled.connect(self.toggle_side_pin)
        self.panel_action.toggled.connect(lambda _on: self.update_status())
        self.kali_panel.report_requested.connect(self.build_report)
        self.kali_panel.scope_requested.connect(self.scope_action.trigger)

    @staticmethod
    def _show(dlg: QDialog) -> None:
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # ---- helpers
    def run_bg(self, fn, ok, err=None) -> None:
        """Run fn() in a thread; deliver ok(result) / err(exc) on the UI thread."""
        import threading

        def work() -> None:
            try:
                try:
                    res = fn()
                except Exception as e:  # noqa: BLE001
                    self.bridge.call.emit(
                        lambda e=e: (err or (lambda x: self.show_error(f"{type(x).__name__}: {x}")))(e))
                    return
                self.bridge.call.emit(lambda: ok(res))
            except RuntimeError:  # window already destroyed
                pass

        threading.Thread(target=work, daemon=True).start()

    def show_error(self, msg: str) -> None:
        self.notify(msg, error=True)

    def notify(self, msg: str, error: bool = False) -> None:
        """A status line: under the text box on the welcome page, else in the chat."""
        if self._welcome:
            self.welcome_info.setStyleSheet(f"color: {DANGER if error else MUTED}")
            self.welcome_info.setText(msg)
        elif error:
            self.chat.add_error(msg)
        else:
            self.chat.add_message("assistant", msg)

    # ---- pages and the hover sidebar
    def show_welcome(self, on: bool) -> None:
        if self._welcome is on:
            return
        self._welcome = on
        (self.welcome_slot if on else self.chat_slot).addWidget(self.bar)
        self.stack.setCurrentIndex(0 if on else 1)
        fade_in(self.stack.currentWidget(), dur=200)  # crossfade welcome <-> chat
        self.brand_box.setVisible(not on)
        if on:
            self.welcome_info.setText("")
        self.input.setFocus()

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
        self.side_btn.blockSignals(True)
        self.side_btn.setChecked(True)
        self.side_btn.blockSignals(False)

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

    def set_busy(self, busy: bool) -> None:
        self.stop_btn.setEnabled(busy)
        self.send_btn.setEnabled(not busy)
        self.stop_btn.setVisible(busy)  # Stop replaces Send while a reply runs
        self.send_btn.setVisible(not busy)
        self._sync_mode_btns(busy)
        self.model_box.setEnabled(not busy)
        self.effort_box.setEnabled(not busy)
        self.mode_box.setEnabled(not busy)
        self.new_btn.setEnabled(not busy)
        self.new_action.setEnabled(not busy)
        self.del_btn.setEnabled(not busy)

    def update_status(self) -> None:
        from agent.effort import LABELS as EFFORT_LABELS
        self.sync_effort()
        eff = EFFORT_LABELS.get(self.engine.effort, self.engine.effort)
        picked = getattr(self.engine.session, "last_level", None) if self.engine.effort == "auto" else None
        if picked:
            eff += f" ({EFFORT_LABELS.get(picked, picked)})"
        self.lbl_model.setText(f"Model: {self.engine.model_label()}  |  {MODE_LABELS.get(self.engine.mode, self.engine.mode)}"
                               f"  |  Effort: {eff}")
        self.lbl_session.setText(f"Session: {self.engine.session_id}")
        label = STATE_LABELS.get(self._state, self._state)
        if self._state == "listening" and self.engine.ptt_supported() and not self._ptt_used:
            label = PTT_HINT
        self.lbl_state.setText("State: " + label)
        dot = {"idle": FAINT, "recording": DANGER}.get(self._state, ACCENT)
        self.state_dot.setStyleSheet(f"background:{dot}; border-radius:5px;")
        (self._dot_pulse.stop if self._state == "idle" else self._dot_pulse.start)()
        (self._mic_pulse.start if self._state in ("listening", "recording") else self._mic_pulse.stop)()
        warm = getattr(self.engine, "warm_state", "cold")
        if not self._ollama_ok and warm != "warming":
            self.lbl_ollama.setText("Ollama: not reachable")
        elif warm == "warming":
            self.lbl_ollama.setText("Model: warming up... (first reply waits until ready)")
        elif warm == "ready":
            self.lbl_ollama.setText("Model: ready")
        else:
            self.lbl_ollama.setText("Ollama: reachable")
        bad = not self._ollama_ok and warm != "warming"
        self.lbl_ollama.setStyleSheet(f"color: {DANGER if bad else (FAINT if warm == 'warming' else ACCENT)}")
        kali_txt = {"starting": "Kali: starting...", "ready": "Kali: ready", "failed": "Kali: not running"}
        self.lbl_kali.setVisible(self.engine.mode == "kali" and self._kali in kali_txt)
        self.lbl_kali.setText(kali_txt.get(self._kali, ""))
        self.lbl_kali.setStyleSheet(f"color: {DANGER if self._kali == 'failed' else ACCENT}")
        self._update_chrome()

    ROBOT_FACES = {"thinking": "thinking", "tool": "tool", "listening": "listening", "recording": "listening",
                   "speaking": "speaking", "transcribing": "thinking", "loading": "thinking"}

    def _update_chrome(self) -> None:
        """The robot's face, the status next to it, the health line, the mode switch, welcome text, Kali panel."""
        warm = getattr(self.engine, "warm_state", "cold")
        ollama_down = self._models_checked and not self._ollama_ok and warm != "warming"
        kali = self.engine.mode == "kali"
        face = self.ROBOT_FACES.get(self._state, "idle")
        if face == "idle" and (ollama_down or time.monotonic() < self._error_until):
            face = "error"
        for robot in (self.brand_logo, self.welcome_logo):
            robot.set_state(face)
        if self._state == "idle":
            label = "Warming up the model" if warm == "warming" else ("Starting Kali" if kali and self._kali == "starting"
                                                                       else "Ready")
        elif self._state == "tool" and self._tool_name:
            label = f"Running {self._tool_name}"
        elif self._state == "listening" and self.engine.ptt_supported() and not self._ptt_used:
            label = "Listening (hold Mic to talk)"
        else:
            label = STATE_LABELS.get(self._state, self._state)
        problem = "Ollama not reachable" if ollama_down else ("Kali not running" if kali and self._kali == "failed" else "")
        self.status_top.setText(problem or label)
        self.status_top.setStyleSheet(f"color: {DANGER}" if problem else "")
        health = ["Ollama not reachable" if ollama_down else ("Model warming up" if warm == "warming" else "Ollama running")]
        if kali:
            health.append({"starting": "Kali starting", "ready": "Kali running",
                           "failed": "Kali not running"}.get(self._kali, "Kali not started"))
        self.health_lbl.setText("  ·  ".join(health))
        self._sync_mode_btns(self.engine.busy)
        self.welcome_sub.setText(f"{MODE_LABELS.get(self.engine.mode, self.engine.mode)}  ·  {self.engine.model_label()}")
        for b, text in zip(self.suggest_btns, SUGGESTIONS.get(self.engine.mode, SUGGESTIONS["regular"])):
            b.setText(text)
        self.icon_btns["panel"].setVisible(kali)
        self.kali_panel.setVisible(kali and self.panel_action.isChecked())
        self._update_tools_btn()

    def _sync_mode_btns(self, busy: bool = False) -> None:
        for key, b in self.mode_btns.items():
            i = self.mode_box.findData(key)
            b.setChecked(key == self.engine.mode)
            b.setEnabled(not busy and i >= 0 and self.mode_box.model().item(i).isEnabled())

    def pick_mode(self, key: str) -> None:
        """The Regular/Kali switch: same path as choosing the mode in the (hidden) mode box."""
        i = self.mode_box.findData(key)
        if i >= 0 and key != self.engine.mode and self.mode_box.model().item(i).isEnabled():
            self.mode_box.setCurrentIndex(i)
            self.change_mode(i)
        self._sync_mode_btns(self.engine.busy)

    def use_suggestion(self, text: str) -> None:
        self.input.setPlainText(text)
        from PySide6.QtGui import QTextCursor
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def build_report(self) -> None:
        """Kali panel: ask Sentinel to write a report from the findings of this chat."""
        if self.engine.busy or not self.kali_panel.findings:
            return
        self.send_text(self.kali_panel.report_prompt())

    @staticmethod
    def _set_prop(w: QWidget, name: str, value) -> None:
        w.setProperty(name, value)
        w.style().unpolish(w)
        w.style().polish(w)

    def _set_icons(self, accent: str) -> None:
        self.side_btn.setIcon(icon("sidebar", MUTED, accent))
        self.notes_action.setIcon(icon("notes", MUTED))
        self.activity_action.setIcon(icon("activity", MUTED))
        self.scope_action.setIcon(icon("scope", MUTED))
        self.panel_action.setIcon(icon("panel", MUTED, accent))
        self.voice_action.setIcon(icon("mic", MUTED, accent))
        self.mic_btn.setIcon(icon("mic", accent if self.engine.voice_active else MUTED))
        self.send_btn.setIcon(icon("send", "#ffffff"))
        self.stop_btn.setIcon(icon("stop", TEXT))
        self.new_btn.setIcon(icon("pencil", TEXT, size=16))
        self.search_icon.setIcon(icon("search", MUTED, size=16))
        self.filter_action.setIcon(icon("filter", accent if self._chat_filter != "all" else MUTED, size=16))
        self.collapse_btn.setIcon(icon("left", MUTED, size=18))
        self.rail_expand.setIcon(icon("right", MUTED))
        self.rail_new.setIcon(icon("pencil", MUTED))
        self.rail_search.setIcon(icon("search", MUTED))
        self.tools_btn.setIcon(icon("puzzle", MUTED, size=16))

    # ---- sessions
    def refresh_sessions(self, animate: bool = False) -> None:
        """Chats grouped Pinned / Today / Yesterday / Previous 7 days / Older, one row per chat.
        animate: rows fade in one after another (filter, search). A chat that is new since the last refresh
        always slides in with a short glow."""
        q = self.search.text().strip()
        try:
            rows = self.engine.search_sessions(q)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Session search failed: {e}")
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
            row = SessionRow(r["title"], grp if grp != prev else "", color, st.is_pinned(sid), running and sid == cur, tip)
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
        accent = (self._theme or {}).get("accent", ACCENT)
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
        import re
        from PySide6.QtWidgets import QFileDialog
        sid, title = item.data(Qt.UserRole), item.data(Qt.UserRole + 1) or "chat"
        try:
            msgs = self.engine.load_messages(sid)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot export: {e}")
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

    # ---- Tools & plug-ins menu
    BUILTIN_TOOLS = {  # name: (group, short description, where it runs)
        "nmap_scan": ("Recon", "Port and service scan of a target", "Kali"),
        "whatweb": ("Recon", "Identify the tech behind a website", "Kali"),
        "nikto": ("Web", "Web server checks for common issues", "Kali"),
        "ffuf": ("Web", "Find hidden paths and files", "Kali"),
        "searchsploit": ("Research", "Search Exploit-DB offline", "Kali"),
        "web_search": ("Research", "Search the web (SearXNG)", "Internet"),
        "fetch_page": ("Research", "Read a public web page", "Internet"),
        "search_notes": ("Research", "Search your notes", "Your notes"),
        "read_file": ("Files", "Read files in data, logs and reports", "This computer"),
        "list_dir": ("Files", "List a folder", "This computer"),
        "write_file": ("Files", "Save notes and reports", "This computer"),
        "kali_shell": ("Shell", "Run a command in the Kali box", "Kali"),
        "host_shell": ("Shell", "Run an allowlisted command on this computer", "This computer"),
    }
    DEFAULT_RISK = {"nmap_scan": "network_active", "whatweb": "network_active", "nikto": "network_active",
                    "ffuf": "network_active", "kali_shell": "network_active", "host_shell": "write", "write_file": "write"}
    RISK_LABELS = {"read": "Read", "write": "Write", "network_active": "Network", "destructive": "Destructive"}

    def _all_tools(self):
        """(agent, every tool the session loaded). The full set is remembered on the agent, so a tool that was
        switched off can be switched on again."""
        agent = getattr(self.engine.session, "agent", None)
        if agent is None:
            return None, {}
        full = getattr(agent, "_gui_all_tools", None)
        if full is None:
            full = (dict(getattr(agent, "tools", None) or {}), list(getattr(agent, "schemas", None) or []))
            try:
                agent._gui_all_tools = full
            except Exception:  # noqa: BLE001
                return agent, full[0]
        return agent, full[0]

    def _apply_tool_switches(self) -> None:
        """Hide switched-off tools from the model (tool list and tool schemas) before the next turn."""
        agent, tools = self._all_tools()
        self.engine.set_tools_off(self.gui_state.tools_off)  # also applied when reload_tools rebuilds the tools
        if agent is not None and hasattr(agent, "_gui_all_tools"):
            off = self.gui_state.tools_off
            try:
                agent.tools = {n: t for n, t in tools.items() if n not in off}
                if hasattr(agent, "schemas"):
                    agent.schemas = [sc for sc in agent._gui_all_tools[1]
                                     if (sc.get("function") or sc).get("name") not in off]
            except Exception:  # noqa: BLE001
                pass
        self._update_tools_btn()

    def _update_tools_btn(self) -> None:
        _agent, tools = self._all_tools()
        on = len([n for n in tools if n not in self.gui_state.tools_off])
        self.tools_btn.setText(f"Tools  {on}")

    def _plugin_dir(self):
        pc = (self.engine.cfg.get("tools") or {}).get("plugins") or {}
        d = Path(str(pc.get("dir") or "plugins")).expanduser()
        return (d if d.is_absolute() else ROOT / d), set(pc.get("disabled") or [])

    @staticmethod
    def _read_spec(path: Path) -> dict | None:
        try:
            import yaml
            spec = yaml.safe_load(path.read_text(encoding="utf-8"))
            return spec if isinstance(spec, dict) and spec.get("name") else None
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _py_doc(path: Path) -> str:
        try:
            import ast
            doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
            return doc.strip().splitlines()[0] if doc.strip() else "Python plug-in"
        except Exception:  # noqa: BLE001
            return "Python plug-in"

    def _tool_catalogue(self) -> list[dict]:
        _agent, tools = self._all_tools()
        off = self.gui_state.tools_off
        modes = (self.engine.cfg.get("agent") or {}).get("modes") or {}
        cur = self.engine.mode

        def allowed(name: str, mode: str) -> bool:
            al = (modes.get(mode) or {}).get("tools", "all")
            return al == "all" or name in (al or [])

        out = []
        for name, (grp, desc, where) in self.BUILTIN_TOOLS.items():
            t = tools.get(name)
            risk = getattr(t, "risk", None) if t is not None else None
            locked = ""
            if t is None:
                others = [m for m in modes if m != cur and allowed(name, m)]
                locked = (f"{MODE_LABELS.get(others[0], others[0])} only" if others and not allowed(name, cur)
                          else "Not loaded at this effort level")
            out.append({"name": name, "desc": desc, "where": where, "group": grp, "kind": "builtin",
                        "risk": self.RISK_LABELS.get(risk or self.DEFAULT_RISK.get(name, "read"), "Read"),
                        "on": t is not None and name not in off, "locked": locked})
        for name, t in tools.items():
            inner = getattr(t, "_inner", t)
            if not getattr(inner, "plugin", False):
                continue
            spec = getattr(inner, "spec", None) or {}
            fn = (getattr(inner, "schema", None) or {}).get("function") or {}
            where = {"kali": "Kali", "host": "This computer"}.get(spec.get("run_on"), "Plug-in")
            out.append({"name": name, "desc": fn.get("description") or spec.get("description", ""),
                        "where": where + (" · YAML" if spec else " · Python"), "group": "Installed", "kind": "plugin",
                        "risk": self.RISK_LABELS.get(getattr(inner, "risk", "read"), "Read"),
                        "on": name not in off, "locked": ""})
        pdir, disabled = self._plugin_dir()
        have = {e["name"] for e in out}
        if pdir.is_dir():
            for f in sorted(list(pdir.glob("*.yaml")) + list(pdir.glob("*.yml"))):
                spec = self._read_spec(f)
                if not spec or spec["name"] in have:
                    continue
                why = ("Off in config.yaml" if spec["name"] in disabled else
                       "Not for this mode" if spec.get("modes") and cur not in spec["modes"] else
                       "Not loaded: see the terminal log")
                out.append({"name": spec["name"], "desc": str(spec.get("description", "")),
                            "where": ("Kali" if spec.get("run_on") == "kali" else "This computer") + " · YAML",
                            "group": "Installed", "kind": "plugin", "on": False, "locked": why,
                            "risk": self.RISK_LABELS.get(spec.get("risk", "read"), "Read")})
            ex = pdir / "examples"
            if ex.is_dir():
                for f in sorted(ex.iterdir()):
                    if f.suffix not in (".yaml", ".yml", ".py") or (pdir / f.name).exists():
                        continue
                    spec = self._read_spec(f) if f.suffix != ".py" else None
                    out.append({"name": spec["name"] if spec else f.stem,
                                "desc": str(spec.get("description", "")) if spec else self._py_doc(f),
                                "where": (("Kali" if spec.get("run_on") == "kali" else "This computer") + " · YAML")
                                if spec else "Python",
                                "group": "Samples in plugins/examples", "kind": "sample", "on": False, "locked": "",
                                "risk": self.RISK_LABELS.get((spec or {}).get("risk", "read"), "Read"),
                                "path": str(f)})
        return out

    def _tools_summary(self, entries: list[dict]) -> str:
        real = [e for e in entries if e["kind"] != "sample"]
        on = sum(1 for e in real if e["on"])
        tail = "" if self.engine.mode == "kali" else " Scan tools need Kali mode."
        return f"{on} of {len(real)} on in {MODE_LABELS.get(self.engine.mode, self.engine.mode)}.{tail}"

    def open_tools(self) -> None:
        self._apply_tool_switches()
        entries = self._tool_catalogue()
        try:
            from tools.plugins import plugin_errors
            errs = plugin_errors()
        except Exception:  # noqa: BLE001
            errs = []
        note = ("Skipped plug-ins: " + "; ".join(errs)) if errs else ""
        self.tools_popup.set_entries(entries, self._tools_summary(entries),
                                     (self._theme or {}).get("accent", ACCENT), note)
        pos = self.tools_btn.mapToGlobal(QPoint(0, self.tools_btn.height() + 6))  # drops down under the box
        scr = self.tools_btn.screen().availableGeometry() if self.tools_btn.screen() else None
        if scr is not None:  # keep the whole list on screen
            pos.setX(max(scr.left() + 8, min(pos.x(), scr.right() - self.tools_popup.width() - 8)))
        self.tools_popup.move(pos)
        self.tools_popup.show()
        self.tools_popup.raise_()

    def toggle_tools(self) -> None:
        if self.tools_popup.isVisible():
            self.tools_popup.hide()
        elif time.monotonic() - self.tools_popup.hidden_at > 0.25:  # this click did not just close it
            self.open_tools()

    def on_tool_switch(self, name: str, on: bool) -> None:
        self.gui_state.set_tool(name, on)
        if not self.engine.busy:  # a running turn keeps its tools; the change applies from the next message
            self._apply_tool_switches()
        else:
            self._update_tools_btn()
        self.tools_popup.summary.setText(self._tools_summary(self._tool_catalogue()))

    def add_sample_plugin(self, path: str) -> None:
        import shutil
        src = Path(path)
        pdir, _disabled = self._plugin_dir()
        dst = pdir / src.name
        if not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError as e:
                self.show_error(f"Cannot add the plug-in: {e}")
                return
        self.reload_plugins()

    def reload_plugins(self) -> None:
        """Load plug-ins again (rebuilds the session; the chat and its history stay)."""
        if self.engine.busy:
            self.show_error("A reply is running. Press Stop first, then reload the plug-ins.")
            return
        try:
            self.engine.set_model(self.engine.model)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot reload plug-ins: {e}")
            return
        self._apply_tool_switches()
        if self.tools_popup.isVisible():
            self.open_tools()

    def new_session(self) -> None:
        if self.engine.busy:
            return
        try:
            self.engine.new_session()
        except Exception as e:  # noqa: BLE001
            self.show_error(str(e))
            return
        self.chat.clear()
        self.kali_panel.clear_session()
        self._runs.clear()
        self._assistant = None
        self.show_welcome(True)
        self.refresh_sessions()
        self.update_status()
        it = self.sessions.currentItem()
        if it is not None:
            flash_item(self.sessions, it)  # highlight the just-created chat
        self.input.setFocus()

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
        from PySide6.QtWidgets import QInputDialog
        old = item.data(Qt.UserRole + 1) or ""
        text, ok = QInputDialog.getText(self, "Rename chat", "New name:", QLineEdit.Normal,
                                        "" if old == "(new chat)" else old)
        if not ok:
            return
        try:
            self.engine.rename_session(item.data(Qt.UserRole), text)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot rename chat: {e}")
            return
        self.refresh_sessions()

    def confirm_delete(self, title) -> bool:
        """title: one chat title (str) or the titles of several chats (list)."""
        many = isinstance(title, list)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete chats" if many else "Delete chat")
        if many:
            shown = "\n".join(f"- {t}" for t in title[:8]) + (f"\n... and {len(title) - 8} more" if len(title) > 8 else "")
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
        try:
            self.engine.delete_sessions(sids)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot delete: {e}")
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
        try:
            self.engine.open_session(sid)
            msgs = self.engine.load_messages(sid)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot open session: {e}")
            return
        self.chat.clear()
        self.kali_panel.clear_session()
        self._runs.clear()
        self._assistant = None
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

    # ---- models
    def refresh_models(self) -> None:
        def ok(res) -> None:
            names, reachable = res
            self._ollama_ok = reachable
            self._models_checked = True
            self._installed = names if reachable else None
            self.fill_models()
            self.update_status()
            if self._picker is not None:
                self._picker.update_cards(self._picker_states())

        self.run_bg(self.engine.list_models, ok, lambda e: None)

    def fill_models(self) -> None:
        """Model drop-down from llm.choices. Models that do not work in this mode, or are not installed, are greyed out."""
        box = self.model_box
        choices = self.engine.model_choices(getattr(self, "_installed", None))
        allowed = [c["label"] for c in choices if c["allowed"]]
        box.blockSignals(True)
        box.clear()
        for c in choices:
            box.addItem(c["label"], c["name"])
            i = box.count() - 1
            box.setItemIcon(i, dot_icon(theme_for(c["name"])["accent"]))
            tip = c["name"]
            if not c["allowed"]:
                tip = f"Does not work in {MODE_LABELS.get(self.engine.mode, self.engine.mode)}. Use {', '.join(allowed)}."
            elif not c["installed"]:
                tip = f"Not installed in Ollama. Run: ollama pull {c['name']}"
            box.setItemData(i, tip, Qt.ToolTipRole)
            if not (c["allowed"] and c["installed"]):
                box.model().item(i).setEnabled(False)
        if box.findData(self.engine.model) < 0:  # e.g. --model NAME outside the list
            box.addItem(self.engine.model_label(), self.engine.model)
        box.setCurrentIndex(box.findData(self.engine.model))
        box.blockSignals(False)

    def sync_effort(self) -> None:
        """Show the effort level of the current model (each model keeps its own)."""
        box = getattr(self, "effort_box", None)
        if box is None:
            return
        i = box.findData(self.engine.effort)
        if i >= 0 and i != box.currentIndex():
            box.blockSignals(True)
            box.setCurrentIndex(i)
            box.blockSignals(False)

    def change_effort(self, _idx: int) -> None:
        level = self.effort_box.currentData()
        try:
            self.engine.set_effort(level)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot change effort: {e}")
        self.update_status()

    def change_model(self, _idx: int) -> None:
        name = self.model_box.currentData() or self.model_box.currentText()
        if name == self.engine.model:
            return
        try:
            self.engine.set_model(name)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot switch model: {e}")
            self.model_box.setCurrentIndex(self.model_box.findData(self.engine.model))
            return
        self.update_status()
        self._retheme()

    # ---- model themes
    def apply_theme(self, theme: dict) -> None:
        """Recolour the app (background, surfaces, focus) and the robot logos for a model theme."""
        self._theme = theme
        Bubble.SHIMMER = theme["accent"]  # "Thinking" sweeps in the model's colour
        SessionRow.COLORS = {"hover": theme["surface2"], "sel": theme["border"], "accent": theme["accent"]}
        app = QApplication.instance()
        app.setStyleSheet(build_qss(theme))
        pal = app.palette()
        for role, col in ((QPalette.Window, theme["bg"]), (QPalette.Base, theme["bg"]),
                          (QPalette.AlternateBase, theme["surface"]), (QPalette.Button, theme["bg"])):
            pal.setColor(role, QColor(col))
        app.setPalette(pal)
        self.brand_logo.set_accent(theme["accent"])
        self.welcome_logo.set_accent(theme["accent"])
        self.kali_panel.set_accent(theme["accent"])
        self._set_icons(theme["accent"])
        self.setWindowIcon(QIcon(logo_pixmap(theme["accent"], 256, 1.0, card=True)))

    def _retheme(self) -> None:
        """Play the switch animation (2.5 s, skippable) if the active model's theme changed."""
        new = theme_for(self.engine.model)
        if self._switch_overlay is not None:  # a switch during a switch: jump to the end, then start over
            self._switch_overlay.finish_now()
        if self._theme is not None and new["key"] == self._theme["key"]:
            return
        self._switch_overlay = ModelSwitchOverlay(self, self._theme, new, self.engine.model_label(),
                                                  on_apply=lambda: self.apply_theme(new),
                                                  on_done=self._switch_finished)
        self._switch_overlay.start()

    def _switch_finished(self) -> None:
        self._switch_overlay = None
        self.input.setFocus()

    # ---- opening screen: choose a model
    def _picker_states(self) -> dict:
        out = {}
        for c in self.engine.model_choices(self._installed):
            reason = "" if c["allowed"] else f"Not for {MODE_LABELS.get(self.engine.mode, self.engine.mode)}"
            if not c["installed"]:
                reason = "Not installed in Ollama"
            out[c["name"]] = (c["allowed"] and c["installed"], reason)
        return out

    def show_model_picker(self) -> None:
        cfg_choices = {c["name"]: c for c in (self.engine.cfg["llm"].get("choices") or [])}
        states = self._picker_states()
        cards = []
        for c in self.engine.model_choices(self._installed):
            th = theme_for(c["name"])
            cc = cfg_choices.get(c["name"], {})
            modes = [MODE_LABELS.get(m, m).replace(" mode", "") for m in (cc.get("modes") or list(MODE_LABELS))]
            enabled, reason = states[c["name"]]
            cards.append({"name": c["name"], "label": c["label"], "accent": th["accent"], "modes": modes,
                          "blurb": cc.get("description") or MODEL_BLURBS.get(th["key"], ""),
                          "enabled": enabled, "reason": reason})
        mark = QLabel()
        mark.setObjectName("welcomeBrand")
        set_wordmark(mark, "SENTINEL", 24, 7)
        self._picker = ModelPicker(self, cards, mark)
        self._picker.chosen.connect(self.choose_model)
        self._picker.destroyed.connect(lambda *_: setattr(self, "_picker", None))
        self._picker.start()

    def choose_model(self, name: str) -> None:
        """The opening screen's choice: load that model, colour the app for it, start keeping it warm."""
        if name != self.engine.model:
            try:
                self.engine.set_model(name)
            except Exception as e:  # noqa: BLE001
                self.show_error(f"Cannot use {name}: {e}")
        self.fill_models()
        self.apply_theme(theme_for(self.engine.model))
        if self._pick_model and self.engine.cfg["llm"].get("keep_warm", True):
            self.engine.start_keep_warm()  # held back until now, so only the chosen model loads
        self.update_status()
        self.input.setFocus()

    def change_mode(self, _idx: int) -> None:
        name = self.mode_box.currentData()
        if name == self.engine.mode:
            return
        leaving_kali = self.engine.mode == "kali"
        try:
            self.engine.set_mode(name)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot switch mode: {e}")
            self.mode_box.setCurrentIndex(self.mode_box.findData(self.engine.mode))
            return
        if leaving_kali and name != "kali":
            self.offer_vm_shutdown()
        self.fill_models()
        self._retheme()  # Kali mode can force a different model
        msg = f"Switched to {MODE_LABELS[name]}. " + MODE_HELP[name]
        if name == "kali":
            msg += f" Model: {self.engine.model_label()}."
        self.notify(msg)
        if name == "kali":
            self.start_kali()
        self.update_status()

    def offer_vm_shutdown(self) -> None:
        """Kali mode ended: free the VM's RAM if this app booted it (tools.kali.vm.shutdown_on_leave)."""
        if not self.engine.vm_started_by_app():
            return
        policy = str(self.engine.cfg["tools"]["kali"].get("vm", {}).get("shutdown_on_leave", "ask")).lower()
        if policy == "never":
            return
        if policy != "always":
            ans = QMessageBox.question(
                self, "Shut down the Kali VM?",
                "Sentinel started the Kali VM for Kali mode. Shut it down now to free about 3 GB of RAM?\n\n"
                "Kali mode starts it again when you need it (about a minute).",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if ans != QMessageBox.Yes:
                return
        call = self.bridge.call.emit

        def done(ok: bool, msg: str) -> None:
            def ui() -> None:
                if ok:
                    self._kali = ""
                    self.notify(msg)
                else:
                    self.show_error(msg)
                self.update_status()
            call(ui)
        self.engine.shutdown_vm(done)

    def start_kali(self) -> None:
        """Kali mode: start the Kali box (and lab targets, per tools.kali.autostart) in the background."""
        if self._kali == "starting":
            return
        self._kali = "starting"
        self.update_status()
        call = self.bridge.call.emit

        def status(msg: str) -> None:
            call(lambda: self.notify(msg))

        def done(ok: bool, msg: str) -> None:
            def ui() -> None:
                self._kali = "ready" if ok else "failed"
                if ok:
                    self.notify(msg)
                else:
                    self.show_error(msg)
                self.update_status()
            call(ui)

        self.engine.ensure_kali(status, done)

    # ---- sending
    def submit(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or self.engine.busy:
            return
        self.input.clear()
        self.send_text(text)

    def send_text(self, text: str) -> None:
        from gui.engine import EngineBusy
        if self.engine.busy:
            self.statusBar().showMessage("A reply is running. Press Stop first.", 4000)
            return
        self.gui_state.note_chat(self.engine.session_id, self.engine.mode, self.engine.model)
        self._apply_tool_switches()
        tid = self._turn_id + 1
        try:
            # Callbacks only emit queued signals, so the UI below is ready before any of them is handled.
            self.engine.send(text, lambda c: self.bridge.text.emit(tid, c),
                             lambda r: self.bridge.done.emit(tid, r))
        except EngineBusy:
            self.statusBar().showMessage("A reply is running. Press Stop first.", 4000)
            return
        except Exception as e:  # noqa: BLE001
            self.show_error(str(e))
            return
        self._turn_id = tid
        self.show_welcome(False)
        self.chat.add_message("user", text)
        self._assistant = self.chat.add_message("assistant", "")
        self._assistant.set_text("")
        self._turn_text = ""
        self.set_busy(True)
        self.refresh_sessions()  # the chat appears in the list with a spinner
        QTimer.singleShot(500, self.refresh_sessions)  # once the first prompt is saved, the new chat gets its title

    def _turn_text_signal(self, tid: int, chunk: str) -> None:
        if tid == self._turn_id:
            self.on_text(chunk)

    def _turn_done_signal(self, tid: int, reply) -> None:
        if tid == self._turn_id:
            self.on_done(reply)

    def on_text(self, chunk: str) -> None:
        if self._assistant is None:
            self._assistant = self.chat.add_message("assistant", "")
        self._turn_text += chunk
        self._assistant.append(chunk)

    def on_tool(self, phase: str, name: str, args) -> None:
        """A tool run becomes a card in the chat; in Kali mode it also pings the radar and fills Findings."""
        from gui.engine import _compact_args
        accent = (self._theme or {}).get("accent", ACCENT)
        argd = args if isinstance(args, dict) else {}
        radar = self.kali_panel.radar
        if phase == "start":
            # next assistant text goes into a fresh bubble after the tool card
            if self._assistant is not None and not self._assistant.raw.strip():
                self._assistant.stop_typing()
                self._assistant.setVisible(False)
            self._assistant = None
            card = self.chat.add_tool_card(name, _compact_args(args), accent)
            card.activity_requested.connect(lambda: self._show(self.activity_dlg))
            try:
                targets = targets_from_args(argd)
            except Exception:  # noqa: BLE001  (display only)
                targets = []
            row = self.kali_panel.run_started(f"{name} → {targets[0]}" if targets else name)
            for t in targets:
                if t in radar.blips:
                    radar.touch(t, radar.blips[t]["kind"])
            self._runs.append({"card": card, "name": name, "args": argd, "row": row, "targets": targets})
            self._tool_name = name
            self.update_status()
        elif phase == "end":
            run = next((r for r in reversed(self._runs) if r["name"] == name), None)
            if run is None:
                return
            self._runs.remove(run)
            try:
                rec = read_audit_record(self.engine.audit_path(), name, argd or None)
            except Exception:  # noqa: BLE001  (display only)
                rec = None
            findings = parse_findings(name, (rec or {}).get("output", ""), argd)
            run["card"].finish(rec, findings, accent)
            kind = scope_kind((rec or {}).get("scope_decision"))
            for t in run["targets"]:
                if kind in ("in", "out", "excluded"):
                    radar.touch(t, {"in": "in", "out": "out", "excluded": "excl"}[kind])
                radar.release(t)
            where = {"in": "in scope", "out": "outside scope", "excluded": "excluded target"}.get(kind, "")
            meta = "  ·  ".join(x for x in (where, run["card"].meta.text()) if x)
            self.kali_panel.run_finished(run["row"], meta, kind in ("out", "excluded"))
            self.kali_panel.add_findings([f for f in findings if f.get("text") and not f.get("chip_only")], name)
            self._tool_name = ""

    def on_done(self, reply) -> None:
        a = self._assistant
        if a is not None:
            a.flush()
        if LLM_FAIL_MARK in self._turn_text or reply is None:
            msg = self._turn_text.strip() or "The turn failed."
            if a is not None and a.raw == self._turn_text:
                a.setVisible(False)
            self.chat.add_error(msg)
            self._error_until = time.monotonic() + 4
            QTimer.singleShot(4100, self.update_status)
        elif a is not None and not a.raw.strip():
            a.setVisible(False)
        self._assistant = None
        self.set_busy(False)
        self.refresh_sessions()
        QTimer.singleShot(300, self.refresh_sessions)  # the engine may mark itself idle a moment later
        self.update_status()

    def stop(self) -> None:
        self.engine.stop()
        for dlg, _reply in list(self._confirm_dialogs):
            dlg.reject()

    # ---- state / confirm
    def on_warm(self, state: str) -> None:
        if state == "ready":
            self._ollama_ok = True
        self.update_status()

    def on_state(self, state: str) -> None:
        if state == "listening" and self._ptt_used:
            state = "recording"  # a late engine update must not hide an active recording
        self._state = state
        self.update_status()

    def on_confirm(self, prompt: str, reply) -> None:
        dlg = ConfirmDialog(prompt, self)
        entry = (dlg, reply)
        self._confirm_dialogs.append(entry)
        self.engine.set_confirming(True)
        try:
            dlg.exec()
        finally:
            if entry in self._confirm_dialogs:
                self._confirm_dialogs.remove(entry)
            self.engine.set_confirming(bool(self._confirm_dialogs))
        reply(dlg.answer)

    @property
    def _confirm_dialog(self) -> "ConfirmDialog | None":
        return self._confirm_dialogs[-1][0] if self._confirm_dialogs else None

    def on_confirm_abort(self, reply, reason: str) -> None:
        """The engine ended a confirmation (timeout or Stop): close its dialog and say so in the chat."""
        for dlg, r in list(self._confirm_dialogs):
            if r is reply:
                dlg.reject()
        what = "timed out" if reason == "timeout" else "was cancelled"
        self.chat.add_error(f"The confirmation request {what}; the action was denied.")

    # ---- voice
    def toggle_voice(self, on: bool) -> None:
        if on:
            self.engine.start_voice(self.bridge.voice_text.emit, self.bridge.error.emit)
            self.speak_box.blockSignals(True)
            self.speak_box.setChecked(True)
            self.speak_box.blockSignals(False)
        else:
            self.engine.stop_voice()
        self.mic_btn.setChecked(on)
        self._set_prop(self.mic_btn, "on", on)
        self.mic_btn.setIcon(icon("mic", (self._theme or {}).get("accent", ACCENT) if on else MUTED))

    def on_voice_text(self, text: str) -> None:
        if self.engine.busy:
            return
        self.send_text(text)

    def toggle_speak(self, on: bool) -> None:
        if not on:
            self.engine.speak_replies = False
            return
        self.speak_box.setEnabled(False)

        def ok(_r) -> None:
            self.speak_box.setEnabled(True)

        def err(e: Exception) -> None:
            self.speak_box.setEnabled(True)
            self.speak_box.blockSignals(True)
            self.speak_box.setChecked(False)
            self.speak_box.blockSignals(False)
            self.show_error(f"Cannot start text-to-speech: {type(e).__name__}: {e}")

        self.run_bg(lambda: self.engine.set_speak(True), ok, err)

    def mic_pressed(self) -> None:
        self._ptt_used = bool(self.engine.voice_active and self.engine.ptt_supported() and self.engine.ptt_press())
        if self._ptt_used:
            self.on_state("recording")

    def mic_released(self) -> None:
        if self._ptt_used:
            self.engine.ptt_release()
            self.on_state("transcribing")

    def mic_clicked(self) -> None:
        if self._ptt_used:
            self._ptt_used = False
            return
        if self.engine.voice_active and not self.engine.voice_ready:
            return  # speech models still load: do not switch voice off
        self.voice_action.setChecked(not self.voice_action.isChecked())

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        """In-app push-to-talk: hold Ctrl+Alt+Space while this window is active."""
        t = ev.type()
        if t in (QEvent.KeyPress, QEvent.KeyRelease) and ev.key() == Qt.Key_Space and self.isActiveWindow():
            if ev.isAutoRepeat():
                return self._ptt_key
            if t == QEvent.KeyPress:
                mods = ev.modifiers()
                if mods & Qt.ControlModifier and mods & Qt.AltModifier:
                    self._ptt_key = True
                    if not self.engine.voice_active:
                        self.voice_action.setChecked(True)  # first press turns voice mode on
                    elif self.engine.voice_ready:
                        self.mic_pressed()
                        self.mic_btn.setDown(self._ptt_used)
                    return True
            elif self._ptt_key:
                self._ptt_key = False
                self.mic_btn.setDown(False)
                self.mic_released()
                self._ptt_used = False
                return True
        return super().eventFilter(obj, ev)

    def closeEvent(self, ev) -> None:  # noqa: N802
        QApplication.instance().removeEventFilter(self)
        try:
            self.engine.stop_voice()
            self.engine.stop()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(ev)


# ------------------------------------------------------------------ entry
def load_brand_font() -> str:
    """Register the bundled wordmark font; fall back to the UI font when it is missing."""
    global BRAND_FONT
    if BRAND_FONT_FILE.exists():
        fid = QFontDatabase.addApplicationFont(str(BRAND_FONT_FILE))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams:
            BRAND_FONT = fams[0]
            return BRAND_FONT
    BRAND_FONT = "Fira Sans"
    return BRAND_FONT


def make_app(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance() or QApplication(argv or sys.argv)
    load_brand_font()
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName("Sentinel")
    app.setDesktopFileName(APP_ID)
    app.setStyle("Fusion")  # do not inherit the dark system theme (KDE/Nord) in unstyled widgets
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.Base, BG), (QPalette.AlternateBase, SURFACE),
                      (QPalette.Button, BG), (QPalette.WindowText, TEXT), (QPalette.Text, TEXT),
                      (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, ACCENT), (QPalette.ToolTipText, ON_ACCENT),
                      (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, ON_ACCENT),
                      (QPalette.PlaceholderText, FAINT), (QPalette.Link, ACCENT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    app.setStyleSheet(build_qss())
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    return app


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sentinel desktop GUI")
    ap.add_argument("--voice", action=argparse.BooleanOptionalAction, default=True,
                    help="start with voice mode on (default: on; use --no-voice to start in text mode)")
    ap.add_argument("--model", help="override llm.model")
    ap.add_argument("--mode", choices=list(MODE_LABELS), help=f"regular | kali (default: {START_MODE})")
    ap.add_argument("--effort", choices=["auto", "low", "medium", "high"], help="start effort level for every model")
    ap.add_argument("--config", help="path to config.yaml")
    a, qt_args = ap.parse_known_args(argv if argv is not None else sys.argv[1:])
    os.chdir(ROOT)
    app = make_app([sys.argv[0], *qt_args])
    pick = a.model is None  # no --model: the opening screen asks which model to use
    try:
        from gui import engine as engine_mod
        keep_warm = engine_mod.Engine.start_keep_warm
        if pick:  # do not load the config's default model before the user has chosen one
            engine_mod.Engine.start_keep_warm = lambda self: None
        try:
            engine = engine_mod.create_engine(a.config, a.model, mode=a.mode or START_MODE, effort=a.effort)
        finally:
            engine_mod.Engine.start_keep_warm = keep_warm
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "Sentinel", f"Cannot start the engine:\n{type(e).__name__}: {e}")
        return 1
    win = MainWindow(engine, start_voice=a.voice, pick_model=pick)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
