"""Builds the main window: toolbar, pages, chat list, status bar and signal wiring."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from agent.effort import LABELS as EFFORT_LABELS
from gui.anim import HoverLift, Pulse
from gui.chat import CenteredHeader, ChatView, InputBox, Shell
from gui.dialogs import ActivityDialog, NotesDialog, ScopeDialog
from gui.popups import ToolsPopup
from gui.style import MODE_HELP, MODE_LABELS, set_wordmark
from gui.widgets import ChevronButton, ElidedLabel, KaliPanel, RobotWidget, hbox, vbox


def _composer_button(name: str, icon_px: int, tip: str) -> QPushButton:
    b = QPushButton()
    b.setObjectName(name)
    b.setFixedSize(42, 42)
    b.setIconSize(QSize(icon_px, icon_px))
    b.setToolTip(tip)
    return b


def _centered(widget: QWidget, stretch: int) -> QHBoxLayout:
    """`widget` in the middle of a row, with an empty stretch on each side."""
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(widget, stretch)
    row.addStretch(1)
    return row


class BuildMixin:
    """Methods of MainWindow; they use the widgets and state that MainWindow builds."""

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
        row = hbox(box, spacing=10)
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
        self._build_toolbar()
        self.shell = Shell()
        self.setCentralWidget(self.shell)
        self.stack = QStackedWidget()
        self.shell.lay.addWidget(self.stack)
        self._build_welcome_page()
        self._build_chat_page()
        self._build_composer()
        self._build_chat_list()
        self._welcome: bool | None = None
        self._side_leave = 0
        self._side_pinned = False
        self.show_welcome(True)
        self._build_status_bar()
        self.notes_dlg = NotesDialog(self)
        self.activity_dlg = ActivityDialog(self)
        self.scope_dlg = ScopeDialog(self)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)

    def _build_toolbar(self) -> None:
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

        tb.addWidget(CenteredHeader(self._header_left(), self._header_center(), self._header_right()))

    def _header_left(self) -> QWidget:
        """Chat-list button, then the living robot, name and status (hidden on the welcome page)."""
        left = QWidget()
        ll = hbox(left, spacing=8)
        self.side_btn = QToolButton()
        self.side_btn.setObjectName("iconBtn")
        self.side_btn.setCheckable(True)
        self.side_btn.setIconSize(QSize(20, 20))
        self.side_btn.setToolTip("Show the chat list and keep it open (Ctrl+K searches it)")
        ll.addWidget(self.side_btn)
        self.brand_box = self._brand_box()
        ll.addWidget(self.brand_box)

        return left

    def _header_center(self) -> QWidget:
        """Model, effort, tools and the Regular/Kali switch."""
        center = QWidget()
        cl0 = hbox(center, spacing=8)
        self.model_box = QComboBox()
        self.model_box.setObjectName("pill")
        self.model_box.setEditable(False)
        self.model_box.setMinimumWidth(150)
        self.model_box.setToolTip("Model. Each model has its own colour.")
        cl0.addWidget(self.model_box)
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
        sgl = hbox(seg, (3, 3, 3, 3), 2)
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
        return center

    def _header_right(self) -> QWidget:
        """Notes, activity log, scope, the Kali panel and voice, as icon buttons."""
        right = QWidget()
        rl = hbox(right, spacing=4)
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
        return right

    def _build_welcome_page(self) -> None:
        # welcome page: logo, name and one long text box in the middle
        welcome = QWidget()
        welcome.setObjectName("root")
        wl = vbox(welcome, (40, 20, 40, 40), 0)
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
        self.welcome_slot = vbox(holder)
        wl.addLayout(_centered(holder, 10))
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

    def _build_chat_page(self) -> None:
        # chat page: messages, input bar at the bottom
        chatpage = QWidget()
        chatpage.setObjectName("root")
        crow = hbox(chatpage, spacing=0)
        chatcol = QWidget()
        chatcol.setObjectName("root")
        cl = vbox(chatcol, spacing=0)
        self.chat = ChatView()
        cl.addWidget(self.chat, 1)
        self.chat_slot = vbox()
        cl.addLayout(self.chat_slot)
        crow.addWidget(chatcol, 1)
        self.kali_panel = KaliPanel()  # scope radar + findings, Kali mode only
        self.kali_panel.hide()
        crow.addWidget(self.kali_panel)
        self.stack.addWidget(chatpage)

    def _build_composer(self) -> None:
        bar = QWidget()
        bar.setObjectName("root")
        bl = vbox(bar, (20, 8, 20, 12), 6)
        self.composer = QFrame()  # one rounded box: text, mic, and Send (Stop while busy)
        self.composer.setObjectName("composer")
        self.composer.setMaximumWidth(ChatView.COLUMN + 40)
        row = hbox(self.composer, (16, 6, 6, 6), 6)
        self.input = InputBox()
        self.input.focus_changed.connect(lambda on: self._set_prop(self.composer, "focus", on))
        row.addWidget(self.input, 1)
        self.mic_btn = _composer_button("mic", 20, "Click to switch voice mode on or off. When voice mode is on, "
                                                   "hold Mic (or Ctrl+Alt+Space) while you talk, then release.")
        self.send_btn = _composer_button("send", 20, "Send (Enter)")
        self.stop_btn = _composer_button("stop", 16, "Kill switch: stops the reply, the running tool and speech")
        for b in (self.mic_btn, self.send_btn, self.stop_btn):
            row.addWidget(b, 0, Qt.AlignBottom)
        bl.addLayout(_centered(self.composer, 100))
        optw = QWidget()
        optw.setMaximumWidth(ChatView.COLUMN + 40)
        opts = hbox(optw, (8, 0, 8, 0))
        self.speak_box = QCheckBox("Speak replies")
        opts.addWidget(self.speak_box)
        opts.addStretch(1)
        hint = QLabel("Enter to send  ·  Shift+Enter for a new line")
        hint.setObjectName("hint")
        opts.addWidget(hint)
        bl.addLayout(_centered(optw, 100))
        self.bar = bar

    def _build_chat_list(self) -> None:
        """The chat list: hidden; slides in when the mouse touches the left edge of the window."""
        shell = self.shell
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
        sl = vbox(side, (10, 12, 10, 10), 8)
        head = hbox(spacing=6)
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
        rv = vbox(rail, (10, 10, 10, 10), 6)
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

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.lbl_model = QLabel()
        self.lbl_session = QLabel()
        self.lbl_state = QLabel()
        self.lbl_ollama = QLabel()
        self.lbl_kali = QLabel()
        for w in (self.lbl_model, self.lbl_session, self.lbl_state, self.lbl_ollama, self.lbl_kali):
            sb.addWidget(w)
        sb.hide()  # the robot and the status next to it replace the status bar (labels stay for the log/tests)
        self._mic_pulse = Pulse(self.mic_btn, lo=0.55, hi=1.0, dur=800)
        self._lift_send = HoverLift(self.send_btn)        # soft glow on hover
        self._lift_new = HoverLift(self.new_btn)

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
        QShortcut(
            QKeySequence(Qt.Key_Delete),
            self.sessions,
            activated=lambda: self.delete_items(self.selected_items()),
            context=Qt.WidgetShortcut,
        )
        QShortcut(
            QKeySequence(Qt.Key_F2),
            self.sessions,
            activated=lambda: self.rename_item(self.sessions.currentItem()),
            context=Qt.WidgetShortcut,
        )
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
