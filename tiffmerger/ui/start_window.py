"""Start screen ("Was möchten Sie tun?") and the controller that switches between the tools."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

from ..i18n import tr
from .icons import app_icon, icon, logo_pixmap
from .theme import COLORS

TOOLS = ("stitch", "convert", "split")


class ToolCard(QPushButton):
    """Big clickable tile; files can be dropped straight onto it."""
    filesDropped = Signal(list)

    def __init__(self, icon_name: str, title: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("ToolCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setMinimumSize(340, 240)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 28, 28, 24)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icon(icon_name, COLORS["accent"], 48).pixmap(48, 48))
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        t = QLabel(title)
        t.setObjectName("ToolCardTitle")
        t.setWordWrap(True)
        t.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        d = QLabel(text)
        d.setObjectName("ToolCardText")
        d.setWordWrap(True)
        d.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(ic)
        lay.addSpacing(4)
        lay.addWidget(t)
        lay.addWidget(d)
        lay.addStretch(1)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self.setProperty("drag", "true")
            self.style().unpolish(self)
            self.style().polish(self)

    def dragLeaveEvent(self, e) -> None:
        self.setProperty("drag", "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dropEvent(self, e) -> None:
        self.dragLeaveEvent(e)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            self.filesDropped.emit(paths)


class StartWindow(QMainWindow):
    toolChosen = Signal(str, list)   # tool, files

    def __init__(self):
        super().__init__()
        self.setWindowTitle("TIFF Tools")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(900, 600)
        self.resize(1280, 780)
        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        h = QFrame()
        h.setObjectName("Header")
        h.setFixedHeight(52)
        hl = QHBoxLayout(h)
        hl.setContentsMargins(16, 0, 12, 0)
        hl.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(28))
        title = QLabel("TIFF Tools")
        title.setObjectName("AppTitle")
        hl.addWidget(logo)
        hl.addWidget(title)
        hl.addStretch(1)
        menu_btn = QToolButton()
        menu_btn.setObjectName("HeaderButton")
        menu_btn.setIcon(icon("more"))
        menu_btn.setIconSize(QSize(20, 20))
        menu_btn.setToolTip(tr("Settings"))
        menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu_btn.setMenu(self._settings_menu())
        hl.addWidget(menu_btn)
        v.addWidget(h)

        body = QWidget()
        body.setObjectName("CanvasHost")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(40, 40, 40, 40)
        bl.addStretch(2)
        q = QLabel(tr("What would you like to do?"))
        q.setObjectName("StartQuestion")
        q.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(q)
        bl.addSpacing(28)
        row = QHBoxLayout()
        row.setSpacing(24)
        row.addStretch(1)
        self.cards = {}
        for tool, ic, t, d in (
            ("stitch", "stitch", tr("Merge drawings"),
             tr("Align the overlapping microfilm sections of an oversize drawing and merge them "
                "into one image.")),
            ("convert", "convert", tr("Batch conversion"),
             tr("Convert many TIF files at once to PDF or another format – each on its own or "
                "combined into one PDF.")),
            ("split", "crop", tr("Split drawings"),
             tr("A scan contains several drawings? Cut each one out into its own file.")),
        ):
            c = ToolCard(ic, t, d)
            c.clicked.connect(lambda _=False, tool=tool: self.toolChosen.emit(tool, []))
            c.filesDropped.connect(lambda files, tool=tool: self.toolChosen.emit(tool, files))
            self.cards[tool] = c
            row.addWidget(c)
        row.addStretch(1)
        bl.addLayout(row)
        bl.addSpacing(20)
        tip = QLabel(tr("Tip: you can also drop files straight onto a tile."))
        tip.setProperty("role", "hint")
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(tip)
        bl.addStretch(3)
        v.addWidget(body, 1)
        self.setCentralWidget(root)

    def _settings_menu(self):
        from PySide6.QtGui import QActionGroup
        from PySide6.QtWidgets import QMenu
        from .. import settings
        from ..i18n import LANGUAGES
        m = QMenu(self)
        lang_m = m.addMenu("Language / Sprache")
        g1 = QActionGroup(lang_m)
        for code, name in LANGUAGES.items():
            a = lang_m.addAction(name)
            a.setCheckable(True)
            a.setChecked(settings.get("language") == code)
            g1.addAction(a)
            a.triggered.connect(lambda _=False, c=code: self._change("language", c))
        theme_m = m.addMenu(tr("Appearance"))
        g2 = QActionGroup(theme_m)
        for code, name in (("light", tr("Light")), ("dark", tr("Dark"))):
            a = theme_m.addAction(name)
            a.setCheckable(True)
            a.setChecked(settings.get("theme") == code)
            g2.addAction(a)
            a.triggered.connect(lambda _=False, c=code: self._change("theme", c))
        from .about import add_about_actions
        add_about_actions(m, self)
        return m

    def _change(self, key: str, value: str) -> None:
        from .. import settings
        if settings.get(key) == value:
            return
        settings.put(key, value)
        r = QMessageBox.question(self, "TIFF Tools – Neustart / Restart",
                                 tr("The change takes effect after a restart.\n\nRestart now?"),
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r == QMessageBox.StandardButton.Yes:
            cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "tiffmerger"]
            try:
                subprocess.Popen(cmd, close_fds=True)
            except Exception as e:
                QMessageBox.warning(self, "TIFF Tools", tr("Couldn't restart: {e}", e=e))
                return
            QApplication.instance().quit()


class Controller:
    """Owns the visible top-level window: start screen <-> one tool at a time. The app quits when
    the current window is closed by the user (not while switching)."""

    def __init__(self):
        self.window: QMainWindow | None = None
        QApplication.instance().setQuitOnLastWindowClosed(False)

    def _adopt(self, w: QMainWindow) -> None:
        w.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        w.destroyed.connect(lambda _=None, w=w: self._on_destroyed(w))

    def _on_destroyed(self, w) -> None:
        if w is self.window:
            QApplication.instance().quit()

    def _switch(self, new: QMainWindow) -> bool:
        """Close the current window (it may refuse) and show ``new`` in its place."""
        old = self.window
        geo = maxed = None
        if old is not None:
            geo, maxed = old.geometry(), old.isMaximized()
        self._adopt(new)
        self.window = new
        if old is not None and not old.close():
            self.window = old
            new.deleteLater()
            return False
        if maxed:
            new.showMaximized()
        else:
            if geo is not None:
                new.setGeometry(geo)
            new.show()
        return True

    def show_start(self) -> None:
        w = StartWindow()
        w.toolChosen.connect(self.open_tool)
        self._switch(w)

    def open_tool(self, tool: str, files: list | None = None, restore: bool = False) -> None:
        files = [f for f in (files or []) if os.path.exists(f)]
        if tool == "convert":
            try:
                from .convert_window import ConvertWindow
            except ImportError:   # tool not finished yet
                QMessageBox.information(self.window, "TIFF Tools", tr("This tool is not available yet."))
                return
            w = ConvertWindow(files)
        elif tool == "split":
            try:
                from .split_window import SplitWindow
            except ImportError:
                QMessageBox.information(self.window, "TIFF Tools", tr("This tool is not available yet."))
                return
            w = SplitWindow(files)
        else:
            from .main_window import MainWindow
            w = MainWindow([f for f in files if os.path.isfile(f)], restore=restore)
        w.homeRequested.connect(lambda w=w: self.show_start() if w is self.window else None)
        self._switch(w)
