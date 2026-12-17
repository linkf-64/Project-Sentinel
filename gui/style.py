"""Colours, UI labels, fonts and the application style sheet."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPixmap
from PySide6.QtWidgets import QLabel

from core.config import ROOT

ICON_PATH = ROOT / "gui" / "assets" / "sentinel.svg"       # app/window icon (with its black card)

ACCENT = "#ffffff"     # main buttons and selection (white on the black theme)
ON_ACCENT = "#000000"  # text on ACCENT
STATE_LABELS = {"idle": "Idle", "thinking": "Thinking", "tool": "Running tool", "listening": "Listening",
                "speaking": "Speaking", "loading": "Loading speech models",
                "recording": "Recording, release to send", "transcribing": "Transcribing"}
MODE_LABELS = {"regular": "Regular mode", "kali": "Kali mode"}


def mode_label(mode: str) -> str:
    return MODE_LABELS.get(mode, mode)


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
DANGER_BG = "#2a0b0f"  # error bubble background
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


def set_wordmark(label: QLabel, text: str, pt: float, spacing: float) -> None:
    """Draw the wordmark into a pixmap on `label`. The app style sheet sets fonts on every widget and cannot pick
    a weight of the variable Orbitron font, so the text is painted with QPainter (which can)."""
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
    t = theme or NEUTRAL_THEME
    BG, SURFACE, SURFACE2 = t["bg"], t["surface"], t["surface2"]
    BORDER, BORDER2 = t["border"], t["border2"]
    GLOW = t["accent"]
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
QFrame#composer {{ background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 12px; }}
QFrame#composer[focus="true"] {{ border-color: {GLOW}; }}
QFrame#composer QPlainTextEdit {{ background: transparent; border: none; padding: 8px 0; font-size: 11pt; }}
QPushButton#send {{ background: {GLOW}; border: none; border-radius: 7px; padding: 0; }}
QPushButton#send:hover {{ background: {GLOW}; border: 2px solid {BORDER2}; }}
QPushButton#send:disabled {{ background: {SURFACE2}; }}
QPushButton#stop {{ background: transparent; border: 1px solid {GLOW}; border-radius: 7px; padding: 0; }}
QPushButton#stop:hover {{ background: {SURFACE2}; }}
QPushButton#mic {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 0; }}
QPushButton#mic:hover {{ background: {SURFACE2}; border-color: {BORDER}; }}
QPushButton#mic[on="true"], QPushButton#mic:pressed {{ background: {SURFACE2}; border-color: {GLOW}; }}
QLabel#hint {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QPushButton#suggest {{ background: transparent; border: 1px solid {BORDER2}; border-radius: 7px; padding: 8px 16px; }}
QPushButton#suggest:hover {{ background: {SURFACE}; border-color: {GLOW}; }}
QLabel#welcomeSub {{ color: {MUTED}; background: transparent; }}
QWidget#sessRow, QWidget#sessRow QLabel {{ background: transparent; }}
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
QLabel#panelHead {{ font-weight: 700; font-size: 9.5pt; }}
QLabel#panelMuted {{ color: {MUTED}; font-size: 9pt; }}
QLabel#pickSub {{ color: {MUTED}; font-size: 12pt; background: transparent; }}
QLabel#pickHint, QLabel#pickKey {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QLabel#pickName {{ font-size: 13pt; font-weight: 600; background: transparent; }}
QLabel#pickBlurb {{ color: {MUTED}; font-size: 10pt; background: transparent; }}
QLabel#pickTags {{ color: {TEXT}; font-size: 9pt; background: transparent; }}
QListWidget#sessions::item, QListWidget#sessions::item:hover, QListWidget#sessions::item:selected {{
  background: transparent; border: none; margin: 0; padding: 0; }}
QLabel#sessGroup {{ color: {MUTED}; font-size: 8.5pt; font-weight: 600; background: transparent; }}
QPushButton#newChat {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 7px; padding: 8px 12px;
  text-align: left; font-weight: 500; }}
QPushButton#newChat:hover {{ background: {SURFACE2}; border-color: {GLOW}; }}
QPushButton#newChat:disabled {{ color: {FAINT}; background: {BG}; border-color: {BORDER}; }}
QLineEdit#chatSearch {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 7px; padding: 5px 4px; }}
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
