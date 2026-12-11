"""Small reusable widgets: notices, toast, busy overlay, form helpers."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (QDoubleSpinBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ..i18n import tr
from .icons import pixmap
from .theme import COLORS, add_shadow, set_prop

_KIND_ICON = {"info": ("info", "accent_fg"), "warning": ("warning", "warning"),
              "success": ("check", "success"), "danger": ("warning", "danger")}


def section(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("SectionTitle")
    return lab


def hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setProperty("role", "hint")
    lab.setWordWrap(True)
    return lab


def value_label(text: str = "", mono: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setProperty("role", "mono" if mono else "value")
    return lab


def button(text: str, variant: str = "secondary", size: str | None = None, icon=None) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("variant", variant)
    if size:
        b.setProperty("size", size)
    if icon is not None:
        b.setIcon(icon)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def spin(decimals: int, lo: float, hi: float, step: float, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setAccelerated(True)
    return s


def field_row(label: str, widget: QWidget, label_width: int = 64) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    lab = QLabel(label)
    lab.setObjectName("FieldLabel")
    lab.setFixedWidth(label_width)
    lay.addWidget(lab)
    lay.addWidget(widget, 1)
    return w


def hbox(*widgets, spacing: int = 6, stretch_last: bool = False) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        if x is None:
            lay.addStretch(1)
        else:
            lay.addWidget(x)
    if stretch_last:
        lay.addStretch(1)
    return w


class Notice(QFrame):
    """Rounded message box (info/warning/success/danger) with optional action button."""
    actionClicked = Signal()

    def __init__(self, text: str = "", kind: str = "info", parent=None):
        super().__init__(parent)
        self.setProperty("role", "notice")
        self.setProperty("kind", kind)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(6)
        self._text = QLabel(text)
        self._text.setWordWrap(True)
        self._text.setTextFormat(Qt.TextFormat.RichText)
        self._text.setOpenExternalLinks(False)
        self._action = QPushButton()
        self._action.setProperty("variant", "secondary")
        self._action.setProperty("size", "sm")
        self._action.hide()
        self._action.clicked.connect(self.actionClicked)
        col.addWidget(self._text)
        col.addWidget(self._action, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(col, 1)
        self.set(text, kind)

    def set(self, text: str, kind: str = "info", action: str | None = None, primary: bool = False) -> None:
        self._text.setText(text)
        set_prop(self, "kind", kind)
        name, tok = _KIND_ICON.get(kind, _KIND_ICON["info"])
        self._icon.setPixmap(pixmap(name, COLORS[tok], 18))
        if action:
            self._action.setText(action)
            set_prop(self._action, "variant", "primary" if primary else "secondary")
            self._action.show()
        else:
            self._action.hide()
        self.setVisible(bool(text))


class Toast(QFrame):
    """Transient message floating over the canvas area (bottom-right)."""
    actionClicked = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setProperty("kind", "info")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)
        self._icon = QLabel()
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setMaximumWidth(380)
        self._btn = QPushButton()
        self._btn.setProperty("variant", "ghost")
        self._btn.setProperty("size", "sm")
        self._btn.clicked.connect(self._on_action)
        lay.addWidget(self._icon)
        lay.addWidget(self._text, 1)
        lay.addWidget(self._btn)
        add_shadow(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._callback = None
        self.hide()

    def show_message(self, text: str, kind: str = "info", action: str | None = None, callback=None,
                     ms: int = 5000) -> None:
        set_prop(self, "kind", kind)
        name, tok = _KIND_ICON.get(kind, _KIND_ICON["info"])
        self._icon.setPixmap(pixmap(name, COLORS[tok], 18))
        self._text.setText(text)
        self._callback = callback
        self._btn.setVisible(bool(action))
        if action:
            self._btn.setText(action)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def _on_action(self) -> None:
        if self._callback:
            self._callback()
        self.actionClicked.emit()
        self.hide()

    def reposition(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        self.adjustSize()
        self.move(p.width() - self.width() - 20, p.height() - self.height() - 84)


class BusyOverlay(QFrame):
    """Centered card with a message, progress bar and optional Cancel."""
    cancelled = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setProperty("kind", "info")
        self.setFixedWidth(360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 1000)
        self._cancel = QPushButton(tr("Cancel"))
        self._cancel.setProperty("variant", "secondary")
        self._cancel.setProperty("size", "sm")
        self._cancel.clicked.connect(self.cancelled)
        lay.addWidget(self._text)
        lay.addWidget(self._bar)
        lay.addWidget(self._cancel, 0, Qt.AlignmentFlag.AlignRight)
        add_shadow(self)
        self.hide()

    def start(self, text: str, cancellable: bool = True, indeterminate: bool = False) -> None:
        self._text.setText(text)
        self._cancel.setVisible(cancellable)
        if indeterminate:
            self._bar.setRange(0, 0)
        else:
            self._bar.setRange(0, 1000)
            self._bar.setValue(0)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()

    def set_progress(self, f: float) -> None:
        if f < 0:  # final phase (e.g. writing the file): no longer cancellable
            self._cancel.hide()
            self._bar.setRange(0, 0)
            return
        if self._bar.maximum() == 0:
            self._bar.setRange(0, 1000)
        self._bar.setValue(int(max(0.0, min(1.0, f)) * 1000))

    def set_text(self, text: str) -> None:
        self._text.setText(text)

    def reposition(self) -> None:
        p = self.parentWidget()
        if p is not None:
            self.adjustSize()
            self.move((p.width() - self.width()) // 2, (p.height() - self.height()) // 2)


def fade_in(w: QWidget, ms: int = 160) -> None:
    eff = QGraphicsOpacityEffect(w)
    w.setGraphicsEffect(eff)
    anim = QPropertyAnimation(eff, b"opacity", w)
    anim.setDuration(ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.finished.connect(lambda: w.setGraphicsEffect(None))
    anim.start()


def fmt_int(v: float) -> str:
    """Thousands separated with thin spaces: 12 480."""
    return f"{int(round(v)):,}".replace(",", " ")


def expanding(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return w


def exec_choice(box, buttons: dict) -> str | None:
    """Run a QMessageBox and return the key of the clicked button (None = closed/other).

    Uses the buttons' own clicked signals: comparing ``box.clickedButton()`` with the button
    objects is unreliable in PySide (the wrapper can differ once anything enumerated the
    dialog's children, e.g. the theme's button-width fix)."""
    chosen: list[str] = []
    for key, b in buttons.items():
        b.clicked.connect(lambda _=False, k=key: chosen.append(k))
    box.exec()
    return chosen[-1] if chosen else None
