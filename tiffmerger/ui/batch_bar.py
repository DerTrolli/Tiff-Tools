"""Queue bar shown while several drawings are processed one after the other (batch mode)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy

from ..i18n import tr
from .icons import icon
from .widgets import button


class BatchBar(QFrame):
    """ "Zeichnung 2 von 4" with ◀ [drawing ▾] ▶, a saved counter and "end batch"."""
    switchRequested = Signal(int)
    endRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BatchBar")
        self.setFixedHeight(44)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 12, 0)
        lay.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("BatchTitle")
        lay.addWidget(self.title)
        self.prev = button("◀", "ghost", "sm")
        self.prev.setToolTip(tr("Previous drawing"))
        self.prev.clicked.connect(lambda: self.switchRequested.emit(self._idx - 1))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(260)
        self.combo.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.combo.activated.connect(lambda i: self.switchRequested.emit(i) if i != self._idx else None)
        self.next = button("▶", "ghost", "sm")
        self.next.setToolTip(tr("Next drawing"))
        self.next.clicked.connect(lambda: self.switchRequested.emit(self._idx + 1))
        for w in (self.prev, self.combo, self.next):
            lay.addWidget(w)
        self.saved = QLabel()
        self.saved.setProperty("role", "hint")
        lay.addSpacing(8)
        lay.addWidget(self.saved)
        lay.addStretch(1)
        self.end = button(tr("End batch"), "ghost", "sm", icon("close"))
        self.end.clicked.connect(self.endRequested.emit)
        lay.addWidget(self.end)
        self._idx = 0
        self.hide()

    def set_state(self, names: list[str], counts: list[int], idx: int, saved: set[int]) -> None:
        self._idx = idx
        n = len(names)
        self.title.setText(tr("Drawing {i} of {n}", i=idx + 1, n=n))
        self.combo.blockSignals(True)
        self.combo.clear()
        for i, (name, c) in enumerate(zip(names, counts)):
            mark = "✓  " if i in saved else "     "
            self.combo.addItem(mark + name + "  " + tr("({n} scans)", n=c) if c != 1
                               else mark + name + "  " + tr("(1 scan)"))
        self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        self.prev.setEnabled(idx > 0)
        self.next.setEnabled(idx < n - 1)
        self.saved.setText(tr("{k} of {n} saved", k=len(saved), n=n))
