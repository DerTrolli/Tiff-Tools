"""Settings-menu entries: About window (with the Troll-IT logo), changelog, version."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QLabel, QMenu, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ..version import RELEASE_DATE, __version__, read_changelog

COMPANY = "Troll-IT"


def asset_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", name)


def version_text() -> str:
    return tr("Version {v}", v=__version__)


def add_about_actions(menu: QMenu, parent: QWidget) -> None:
    menu.addSeparator()
    menu.addAction(tr("About TIFF Tools…"), lambda: show_about(parent))
    menu.addAction(tr("What's new (changelog)…"), lambda: show_changelog(parent))
    a = menu.addAction("TIFF Tools – " + version_text())
    a.setEnabled(False)


def _logo_card(width: int = 440) -> QFrame | None:
    pm = QPixmap(asset_path("trollit_logo.png"))
    if pm.isNull():
        return None
    card = QFrame()
    # always white: the logo's black lettering must stay readable in the dark theme too
    card.setStyleSheet("QFrame { background: #ffffff; border-radius: 10px; }")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(20, 16, 20, 16)
    lab = QLabel()
    lab.setStyleSheet("background: transparent;")
    dpr = card.devicePixelRatioF() or 1.0
    scaled = pm.scaledToWidth(int(width * dpr), Qt.TransformationMode.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    lab.setPixmap(scaled)
    lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(lab)
    return card


def show_about(parent: QWidget | None = None) -> None:
    d = QDialog(parent)
    d.setWindowTitle(tr("About TIFF Tools"))
    lay = QVBoxLayout(d)
    lay.setContentsMargins(28, 24, 28, 18)
    lay.setSpacing(10)
    card = _logo_card()
    if card is not None:
        lay.addWidget(card)
        lay.addSpacing(8)
    title = QLabel("TIFF Tools")
    title.setObjectName("PanelTitle")
    title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(title)
    y, m, day = RELEASE_DATE.split("-")
    info = QLabel(version_text() + f"  ·  {day}.{m}.{y}\n" + tr("Developed by {company}", company=COMPANY)
                  + f"\n© {y} {COMPANY}")
    info.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(info)
    lay.addSpacing(6)
    bb = QDialogButtonBox()
    news = bb.addButton(tr("What's new (changelog)…"), QDialogButtonBox.ButtonRole.ActionRole)
    news.clicked.connect(lambda: show_changelog(d))
    bb.addButton(tr("Close"), QDialogButtonBox.ButtonRole.RejectRole)
    bb.rejected.connect(d.reject)
    lay.addWidget(bb)
    d.exec()


def show_changelog(parent: QWidget | None = None) -> None:
    d = QDialog(parent)
    d.setWindowTitle("TIFF Tools – " + version_text())
    d.resize(720, 640)
    lay = QVBoxLayout(d)
    lay.setContentsMargins(16, 16, 16, 12)
    view = QTextBrowser()
    view.setOpenExternalLinks(False)
    view.setMarkdown(read_changelog())
    lay.addWidget(view, 1)
    bb = QDialogButtonBox()
    bb.addButton(tr("Close"), QDialogButtonBox.ButtonRole.RejectRole)
    bb.rejected.connect(d.reject)
    lay.addWidget(bb)
    d.exec()
