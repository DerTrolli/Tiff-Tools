"""Split window ("Zeichnungen trennen"): cut several drawings out of one scan into separate files.

Three steps (header stepper): 1 Scans, 2 Separate (check / correct the detected areas), 3 Save.
Per scan only a downscaled preview (~2500 px) is kept in memory; the full-resolution pixels are
read again when exporting. ``self.scans`` (one :class:`Scan` per image page, in file order) is the
single source of truth for steps 2 and 3.
"""
from __future__ import annotations

import os
import subprocess
import sys
import traceback
from dataclasses import dataclass, field

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QAction, QColor, QCursor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QPushButton,
                               QScrollArea, QStackedWidget, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..core import compose, convert, imaging, split
from ..core.split import Region
from ..i18n import tr
from .convert_window import FILE_FILTER, FileTree, human_size
from .icons import app_icon, icon, logo_pixmap, pixmap
from .qtutil import gray_qimage
from .theme import COLORS, make_segmented, make_step_button, qcolor, set_prop, set_step_state
from .widgets import BusyOverlay, Notice, Toast, button, field_row, hbox, hint, section
from .workers import Job

STEPS = ("scans", "split", "save")
STEP_TITLES = {"scans": "Scans", "split": "Separate", "save": "Save"}
PREVIEW_SIDE = 2500
MAX_HISTORY = 60


def _pl(n: int, one: str, many: str) -> str:
    return tr(one if n == 1 else many, n=n)


def _pm(arr: np.ndarray, w: int, h: int) -> QPixmap:
    """Gray array -> pixmap fitted into w x h."""
    ah, aw = arr.shape[:2]
    f = min(w / aw, h / ah, 1.0)
    if f < 1.0:
        arr = cv2.resize(arr, (max(1, int(aw * f)), max(1, int(ah * f))), interpolation=cv2.INTER_AREA)
    return QPixmap.fromImage(gray_qimage(arr).copy())


# =========================================================================================
@dataclass
class Scan:
    """One image page with its drawings. ``preview`` is a downscaled copy; ``scale`` = full/preview."""
    path: str
    page: int
    name: str                       # base name for the output files
    label: str                      # shown in lists
    size: tuple[int, int]           # (w, h) full resolution
    dpi: tuple | None
    bilevel: bool
    preview: np.ndarray
    scale: float
    regions: list[Region] = field(default_factory=list)
    history: list[list[Region]] = field(default_factory=list)
    _thumb: QIcon | None = None

    def thumb(self) -> QIcon:
        if self._thumb is None:
            self._thumb = QIcon(_pm(self.preview, 96, 72))
        return self._thumb

    def snapshot(self) -> list[Region]:
        return [r.copy() for r in self.regions]


def make_scan(page: imaging.LoadedPage, regions: list[Region], n_pages: int) -> Scan:
    px = page.pixels
    h, w = px.shape[:2]
    f = max(h, w) / PREVIEW_SIDE
    prev = px if f <= 1 else cv2.resize(px, (max(1, round(w / f)), max(1, round(h / f))),
                                        interpolation=cv2.INTER_AREA)
    stem = os.path.splitext(os.path.basename(page.path))[0]
    name = stem if n_pages == 1 else f"{stem}_S{page.page + 1}"
    label = stem if n_pages == 1 else f"{stem} · {page.page + 1}"
    return Scan(page.path, page.page, name, label, (w, h), page.dpi, bool(page.bilevel),
                np.ascontiguousarray(prev), w / prev.shape[1], regions)


# =========================================================================================
class SplitView(QGraphicsView):
    """Zoom/pan view of one scan with the drawing areas on top. The areas are the ``Region``
    objects of the scan (edited in place); the window listens to the signals."""
    beforeEdit = Signal()            # first change of a gesture: take an undo snapshot now
    edited = Signal()                # gesture finished
    selectionChanged = Signal(int)
    regionDrawn = Signal(tuple)
    zoomChanged = Signal()

    HANDLE = 9                      # grab distance in view pixels

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Canvas")
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMouseTracking(True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self._item = None
        self._W = self._H = 0
        self._regions: list[Region] = []
        self._sel = -1
        self._tool_draw = False
        self._fitted = True
        self._drag = None            # (mode, index, start scene pos, original rect, moved)
        self._pan = None
        self._draw = None            # (start, current) scene points
        self._badge_font = QFont(self.font())
        self._badge_font.setBold(True)
        self._badge_font.setPointSizeF(13)

    # ------------------------------------------------------------------ content
    def set_scan(self, preview: np.ndarray | None, scale: float, size: tuple[int, int],
                 regions: list[Region]) -> None:
        self.scene().clear()
        self._item = None
        self._regions = regions
        self._sel = -1
        self._drag = self._pan = self._draw = None
        if preview is None:
            self._W = self._H = 0
            return
        self._W, self._H = size
        self._item = self.scene().addPixmap(QPixmap.fromImage(gray_qimage(preview).copy()))
        self._item.setScale(scale)
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setSceneRect(-self._W, -self._H, 3 * self._W, 3 * self._H)
        self.fit()

    def set_regions(self, regions: list[Region]) -> None:
        self._regions = regions
        self.viewport().update()

    def set_selected(self, i: int) -> None:
        if i != self._sel:
            self._sel = i
            self.viewport().update()

    def set_draw_tool(self, on: bool) -> None:
        self._tool_draw = on
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    # ------------------------------------------------------------------ zoom / pan
    def zoom(self) -> float:
        return self.transform().m11()

    def fit(self) -> None:
        if not self._W:
            return
        vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
        z = min(vw / self._W, vh / self._H) * 0.96
        self.resetTransform()
        self.scale(z, z)
        self.centerOn(self._W / 2, self._H / 2)
        self._fitted = True
        self.zoomChanged.emit()

    def _zoom_at(self, z_new: float, pos) -> None:
        if not self._W:
            return
        vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
        zfit = min(vw / self._W, vh / self._H)
        z_new = max(zfit * 0.3, min(3.0, z_new))
        before = self.mapToScene(pos.toPoint() if hasattr(pos, "toPoint") else pos)
        f = z_new / self.zoom()
        self.scale(f, f)
        after = self.mapToScene(pos.toPoint() if hasattr(pos, "toPoint") else pos)
        self.translate(after.x() - before.x(), after.y() - before.y())
        self._fitted = False
        self.zoomChanged.emit()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta().y() or e.pixelDelta().y() * 1.6
        if d == 0:
            e.ignore()
            return
        self._zoom_at(self.zoom() * (1.0015 ** d), e.position())
        e.accept()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._fitted:
            self.fit()

    def _pan_by(self, dx: float, dy: float) -> None:
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(h.value() - int(dx))
        v.setValue(v.value() - int(dy))
        self._fitted = False

    # ------------------------------------------------------------------ hit testing
    def _clamp(self, p: QPointF) -> QPointF:
        return QPointF(min(max(p.x(), 0.0), self._W), min(max(p.y(), 0.0), self._H))

    def _hit(self, p: QPointF) -> tuple[int, str]:
        """-> (index, mode); mode is "move" or an edge/corner string like "l", "tr". (-1, "")."""
        if not self._regions:
            return -1, ""
        tol0 = self.HANDLE / max(self.zoom(), 1e-9)
        order = list(range(len(self._regions)))
        order.sort(key=lambda i: (i != self._sel, -i))
        for i in order:                                 # edges / corners first
            x0, y0, x1, y1 = self._regions[i].rect
            tol = min(tol0, (x1 - x0) / 3, (y1 - y0) / 3)
            if not (x0 - tol <= p.x() <= x1 + tol and y0 - tol <= p.y() <= y1 + tol):
                continue
            l, r = abs(p.x() - x0) <= tol, abs(p.x() - x1) <= tol
            t, b = abs(p.y() - y0) <= tol, abs(p.y() - y1) <= tol
            m = ("t" if t else "b" if b else "") + ("l" if l else "r" if r else "")
            if m:
                return i, m
        inside = [i for i in order if self._regions[i].rect[0] <= p.x() <= self._regions[i].rect[2]
                  and self._regions[i].rect[1] <= p.y() <= self._regions[i].rect[3]]
        if inside:
            sel = [i for i in inside if i == self._sel]
            i = sel[0] if sel else min(inside, key=lambda i: (self._regions[i].rect[2] - self._regions[i].rect[0])
                                       * (self._regions[i].rect[3] - self._regions[i].rect[1]))
            return i, "move"
        return -1, ""

    _CURSORS = {"l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                "move": Qt.CursorShape.SizeAllCursor}

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:
        if self._item is None:
            return
        p = self.mapToScene(e.position().toPoint())
        if e.button() == Qt.MouseButton.MiddleButton:
            self._pan = e.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._tool_draw:
            self._draw = (self._clamp(p), self._clamp(p))
            return
        i, mode = self._hit(p)
        if i >= 0:
            self._select(i)
            self._drag = (mode, i, p, self._regions[i].rect, False)
        else:
            self._select(-1)
            self._pan = e.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseDoubleClickEvent(self, e) -> None:
        if self._item is None or e.button() != Qt.MouseButton.LeftButton:
            return
        p = self.mapToScene(e.position().toPoint())
        if self._hit(p)[0] < 0:                          # empty spot: draw a new area from here
            self._pan = None
            self._draw = (self._clamp(p), self._clamp(p))
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def mouseMoveEvent(self, e) -> None:
        if self._item is None:
            return
        p = self.mapToScene(e.position().toPoint())
        if self._draw is not None:
            self._draw = (self._draw[0], self._clamp(p))
            self.viewport().update()
        elif self._drag is not None:
            self._do_drag(p)
        elif self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self._pan_by(d.x(), d.y())
        elif not e.buttons():
            if self._tool_draw:
                return
            _i, mode = self._hit(p)
            self.viewport().setCursor(self._CURSORS.get(mode, Qt.CursorShape.ArrowCursor))

    def mouseReleaseEvent(self, e) -> None:
        if self._draw is not None:
            a, b = self._draw
            self._draw = None
            self.viewport().update()
            self.viewport().setCursor(Qt.CursorShape.CrossCursor if self._tool_draw else Qt.CursorShape.ArrowCursor)
            z = self.zoom()
            if abs(b.x() - a.x()) * z >= 20 and abs(b.y() - a.y()) * z >= 20:
                self.regionDrawn.emit((int(min(a.x(), b.x())), int(min(a.y(), b.y())),
                                       int(max(a.x(), b.x())), int(max(a.y(), b.y()))))
            return
        if self._drag is not None:
            moved = self._drag[4]
            self._drag = None
            if moved:
                self.edited.emit()
        if self._pan is not None:
            self._pan = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def _select(self, i: int) -> None:
        if i != self._sel:
            self._sel = i
            self.viewport().update()
            self.selectionChanged.emit(i)

    def _do_drag(self, p: QPointF) -> None:
        mode, i, start, orig, moved = self._drag
        if not moved and abs(p.x() - start.x()) * self.zoom() < 3 and abs(p.y() - start.y()) * self.zoom() < 3:
            return
        if not moved:
            self.beforeEdit.emit()
            self._drag = (mode, i, start, orig, True)
        dx, dy = p.x() - start.x(), p.y() - start.y()
        x0, y0, x1, y1 = orig
        W, H = self._W, self._H
        ms = max(20, int(0.01 * max(W, H)))
        if mode == "move":
            dx = min(max(dx, -x0), W - x1)
            dy = min(max(dy, -y0), H - y1)
            x0, x1, y0, y1 = x0 + dx, x1 + dx, y0 + dy, y1 + dy
        else:
            if "l" in mode:
                x0 = min(max(x0 + dx, 0), x1 - ms)
            if "r" in mode:
                x1 = max(min(x1 + dx, W), x0 + ms)
            if "t" in mode:
                y0 = min(max(y0 + dy, 0), y1 - ms)
            if "b" in mode:
                y1 = max(min(y1 + dy, H), y0 + ms)
        self._regions[i].rect = (int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))
        self.viewport().update()

    def keyPressEvent(self, e) -> None:
        e.ignore()                      # shortcuts live in the window

    # ------------------------------------------------------------------ painting
    def drawForeground(self, painter: QPainter, rect) -> None:
        if self._item is None:
            return
        acc = qcolor("accent")
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, r in enumerate(self._regions):
            sel = i == self._sel
            fill = QColor(acc)
            fill.setAlpha(70 if sel else 38)
            pen = QPen(acc, 3.0 if sel else 2.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRect(QRectF(QPointF(r.rect[0], r.rect[1]), QPointF(r.rect[2], r.rect[3])))
        if self._draw is not None:
            a, b = self._draw
            pen = QPen(acc, 2.0, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(a, b).normalized())
        # badges + handles in view pixels
        painter.save()
        painter.resetTransform()
        painter.setFont(self._badge_font)
        fm = QFontMetrics(self._badge_font)
        vp = self.viewport().rect()
        for i, r in enumerate(self._regions):
            tl = self.mapFromScene(QPointF(r.rect[0], r.rect[1]))
            br = self.mapFromScene(QPointF(r.rect[2], r.rect[3]))
            text = str(i + 1) + (f"  ↻ {r.turns % 4 * 90}°" if r.turns % 4 else "")
            bw, bh = fm.horizontalAdvance(text) + 18, fm.height() + 8
            bx = min(max(tl.x(), 0) + 6, max(tl.x() + 6, br.x() - bw - 6))
            by = max(tl.y(), 0) + 6
            by = min(by, max(tl.y() + 6, br.y() - bh - 6))
            if bx > vp.width() or by > vp.height():
                continue
            sel = i == self._sel
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(acc if sel else qcolor("accent_hover"))
            badge = QRectF(bx, by, bw, bh)
            painter.drawRoundedRect(badge, 7, 7)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
            if sel:
                painter.setPen(QPen(acc, 1.5))
                painter.setBrush(QColor("#ffffff"))
                xs = (tl.x(), (tl.x() + br.x()) / 2, br.x())
                ys = (tl.y(), (tl.y() + br.y()) / 2, br.y())
                for xi, x in enumerate(xs):
                    for yi, y in enumerate(ys):
                        if xi == 1 and yi == 1:
                            continue
                        painter.drawRect(QRectF(x - 4, y - 4, 8, 8))
        painter.restore()


# =========================================================================================
class SplitWindow(QMainWindow):
    homeRequested = Signal()

    def __init__(self, files: list[str] | None = None):
        super().__init__()
        self.setWindowTitle("TIFF Tools – " + tr("Split drawings"))
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1100, 680)
        self.resize(1400, 860)
        self.setAcceptDrops(True)

        self.files: list[str] = []
        self.scans: list[Scan] = []
        self.cur = -1
        self.step = "scans"
        self._job: Job | None = None
        self._out_dir: str | None = None
        self._last_result: str | None = None
        self._bw_touched = False
        self._busy_sync = False

        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.header = self._build_header()
        v.addWidget(self.header)
        self.body = QStackedWidget()
        self.body.setObjectName("CanvasHost")
        self.page_scans = self._build_scans_page()
        self.page_split = self._build_split_page()
        self.page_save = self._build_save_page()
        for p in (self.page_scans, self.page_split, self.page_save):
            self.body.addWidget(p)
        v.addWidget(self.body, 1)
        self.setCentralWidget(root)
        self.toast = Toast(self.body)
        self.busy = BusyOverlay(root)
        self.busy.cancelled.connect(self._cancel_busy)

        for seq, slot in ((QKeySequence(QKeySequence.StandardKey.Delete), self._on_delete_key),
                          (QKeySequence("Ctrl+O"), self.browse),
                          (QKeySequence("Ctrl+Z"), self.undo),
                          (QKeySequence("F"), self._on_fit_key)):
            act = QAction(self)
            act.setShortcut(seq)
            act.triggered.connect(slot)
            self.addAction(act)

        if files:
            self.add_paths(files)
        self._refresh_files()

    # ===================================================================== header
    def _build_header(self) -> QFrame:
        h = QFrame()
        h.setObjectName("Header")
        h.setFixedHeight(52)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(16, 0, 12, 0)
        lay.setSpacing(8)
        home = QToolButton()
        home.setObjectName("HeaderButton")
        home.setIcon(icon("home"))
        home.setIconSize(QSize(20, 20))
        home.setToolTip(tr("Back to tool selection"))
        home.setCursor(Qt.CursorShape.PointingHandCursor)
        home.clicked.connect(self._go_home)
        lay.addWidget(home)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(28))
        title = QLabel(tr("Split drawings"))
        title.setObjectName("AppTitle")
        lay.addWidget(logo)
        lay.addWidget(title)
        lay.addStretch(1)
        self.step_buttons: dict[str, QToolButton] = {}
        for i, s in enumerate(STEPS):
            if i:
                chev = QLabel()
                chev.setPixmap(pixmap("chevron_right", COLORS["text_disabled"], 14))
                lay.addWidget(chev)
            b = make_step_button(i + 1, tr(STEP_TITLES[s]))
            b.clicked.connect(lambda _=False, s=s: self.go_step(s))
            self.step_buttons[s] = b
            lay.addWidget(b)
        lay.addStretch(1)
        spacer = QWidget()
        spacer.setFixedWidth(34)
        lay.addWidget(spacer)
        return h

    def _go_home(self) -> None:
        if self._job is None:
            self.homeRequested.emit()

    def _update_steps(self) -> None:
        cur = STEPS.index(self.step)
        for i, s in enumerate(STEPS):
            b = self.step_buttons[s]
            state = "current" if i == cur else ("done" if i < cur else "upcoming")
            set_step_state(b, i + 1, state)
            b.setEnabled(i == 0 or bool(self.files))

    def go_step(self, step: str) -> None:
        if self._job is not None:
            return
        if not self.files:
            step = "scans"
        if step != "scans" and self._missing():
            self._start_detect(step)
            return
        if step != "scans" and not self.scans:
            step = "scans"
        self._show_step(step)

    def go_next(self) -> None:
        self.go_step("split")

    def _show_step(self, step: str) -> None:
        self.step = step
        self.body.setCurrentIndex(STEPS.index(step))
        if step == "split":
            if not (0 <= self.cur < len(self.scans)):
                self.cur = 0
            self._fill_scan_list()
            self.select_scan(self.cur)
        elif step == "save":
            self._last_result = None
            self.notice.hide()
            self._refresh_save()
        self._update_steps()

    # ===================================================================== step 1: scans
    def _build_scans_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        self.files_stack = QStackedWidget()
        outer.addWidget(self.files_stack)

        empty = QWidget()
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(32, 32, 32, 32)
        self.drop_card = QFrame()
        self.drop_card.setObjectName("DropCard")
        self.drop_card.setProperty("active", "false")
        self.drop_card.setMaximumWidth(560)
        cl = QVBoxLayout(self.drop_card)
        cl.setContentsMargins(40, 40, 40, 36)
        cl.setSpacing(12)
        ic = QLabel()
        ic.setPixmap(pixmap("upload", COLORS["accent_fg"], 64))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet("background: transparent;")
        t = QLabel(tr("Drop scans here"))
        t.setObjectName("DropTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t.setWordWrap(True)
        sub = QLabel(tr("or"))
        sub.setObjectName("DropSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b = button(tr("Select files…"), "primary", "lg")
        b.setMinimumWidth(200)
        b.clicked.connect(self.browse)
        fm = hint(tr("Scans with several drawings are cut into one file per drawing."))
        fm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(ic)
        cl.addWidget(t)
        cl.addWidget(sub)
        cl.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        cl.addSpacing(6)
        cl.addWidget(fm)
        ev.addStretch(1)
        eh = QHBoxLayout()
        eh.addStretch(1)
        eh.addWidget(self.drop_card, 100)
        eh.addStretch(1)
        ev.addLayout(eh)
        ev.addStretch(1)
        self.files_stack.addWidget(empty)

        lst = QWidget()
        lv = QVBoxLayout(lst)
        lv.setContentsMargins(24, 20, 24, 20)
        lv.setSpacing(12)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_add = button(tr("Add…"), "secondary", None, icon("plus"))
        self.btn_add.clicked.connect(self.browse)
        self.btn_remove = button(tr("Remove"), "secondary", None, icon("trash"))
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear = button(tr("Remove all"), "ghost")
        self.btn_clear.clicked.connect(self.clear_files)
        self.lbl_count = QLabel()
        self.lbl_count.setProperty("role", "value")
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_remove)
        bar.addWidget(self.btn_clear)
        bar.addStretch(1)
        bar.addWidget(self.lbl_count)
        lv.addLayout(bar)
        self.tree = FileTree()
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        lv.addWidget(self.tree, 1)
        foot = QHBoxLayout()
        foot.addWidget(hint(tr("The drawings on each scan are found automatically. You can correct them in the next step.")), 1)
        self.btn_next = button(tr("Continue") + "  →", "primary", "lg")
        self.btn_next.setMinimumWidth(180)
        self.btn_next.clicked.connect(self.go_next)
        foot.addWidget(self.btn_next)
        lv.addLayout(foot)
        self.files_stack.addWidget(lst)
        return page

    # ===================================================================== step 2: separate
    def _build_split_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        hb = QHBoxLayout(page)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(0)

        # left: scans
        left = QFrame()
        left.setObjectName("SidePanel")
        left.setFixedWidth(220)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 14, 12, 12)
        ll.setSpacing(8)
        t = QLabel(tr("Scans"))
        t.setObjectName("PanelTitle")
        ll.addWidget(t)
        self.scan_list = QListWidget()
        self.scan_list.setIconSize(QSize(64, 48))
        self.scan_list.setSpacing(2)
        self.scan_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.scan_list.currentRowChanged.connect(self._on_scan_row)
        ll.addWidget(self.scan_list, 1)
        hb.addWidget(left)
        sep = QFrame()
        sep.setProperty("role", "separator")
        sep.setFixedWidth(1)
        hb.addWidget(sep)

        # centre: tool row, view, footer
        centre = QWidget()
        centre.setObjectName("CanvasHost")
        cv = QVBoxLayout(centre)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        tools = QWidget()
        tl = QHBoxLayout(tools)
        tl.setContentsMargins(12, 8, 12, 8)
        tl.setSpacing(6)
        self.btn_new_area = button(tr("New area"), "secondary", "sm", icon("plus"))
        self.btn_new_area.setCheckable(True)
        self.btn_new_area.setToolTip(tr("Draw a new area: drag over the drawing (or double-click an empty spot)"))
        self.btn_new_area.toggled.connect(lambda on: self.view.set_draw_tool(on))
        self.btn_del_area = button(tr("Delete"), "secondary", "sm", icon("trash"))
        self.btn_del_area.setToolTip(tr("Delete the selected area (Del)"))
        self.btn_del_area.clicked.connect(self.delete_selected)
        self.btn_rot_l = button("", "secondary", "sm", icon("rotate_left"))
        self.btn_rot_l.setToolTip(tr("Rotate the selected drawing a quarter turn to the left"))
        self.btn_rot_l.clicked.connect(lambda: self.rotate_selected(-1))
        self.btn_rot_r = button("", "secondary", "sm", icon("rotate_right"))
        self.btn_rot_r.setToolTip(tr("Rotate the selected drawing a quarter turn to the right"))
        self.btn_rot_r.clicked.connect(lambda: self.rotate_selected(1))
        for b in (self.btn_rot_l, self.btn_rot_r):
            b.setFixedWidth(40)
        self.btn_auto = button(tr("Detect automatically"), "secondary", "sm", icon("auto"))
        self.btn_auto.setToolTip(tr("Search this scan for drawings again (replaces the areas)"))
        self.btn_auto.clicked.connect(self.detect_current)
        self.btn_undo = button("", "secondary", "sm", icon("undo"))
        self.btn_undo.setToolTip(tr("Undo (Ctrl+Z)"))
        self.btn_undo.setFixedWidth(40)
        self.btn_undo.clicked.connect(self.undo)
        self.btn_fit = button("", "secondary", "sm", icon("fit"))
        self.btn_fit.setToolTip(tr("Fit to window (F)"))
        self.btn_fit.setFixedWidth(40)
        self.btn_fit.clicked.connect(lambda: self.view.fit())
        for w in (self.btn_new_area, self.btn_del_area, self.btn_rot_l, self.btn_rot_r):
            tl.addWidget(w)
        tl.addStretch(1)
        for w in (self.btn_auto, self.btn_undo, self.btn_fit):
            tl.addWidget(w)
        cv.addWidget(tools)
        self.view = SplitView()
        self.view.beforeEdit.connect(self._push_history)
        self.view.edited.connect(self._after_edit)
        self.view.selectionChanged.connect(self._on_view_selected)
        self.view.regionDrawn.connect(self._on_region_drawn)
        cv.addWidget(self.view, 1)
        foot = QFrame()
        foot.setObjectName("Header")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(12, 8, 12, 8)
        fl.setSpacing(10)
        back = button("←  " + tr("Back to scans"), "ghost")
        back.clicked.connect(lambda: self.go_step("scans"))
        self.lbl_summary = QLabel()
        self.lbl_summary.setProperty("role", "value")
        self.btn_to_save = button(tr("Continue") + "  →", "primary", "lg")
        self.btn_to_save.setMinimumWidth(180)
        self.btn_to_save.clicked.connect(lambda: self.go_step("save"))
        fl.addWidget(back)
        fl.addStretch(1)
        fl.addWidget(self.lbl_summary)
        fl.addStretch(1)
        fl.addWidget(self.btn_to_save)
        cv.addWidget(foot)
        hb.addWidget(centre, 1)

        sep2 = QFrame()
        sep2.setProperty("role", "separator")
        sep2.setFixedWidth(1)
        hb.addWidget(sep2)

        # right: regions
        right = QFrame()
        right.setObjectName("SidePanel")
        right.setFixedWidth(320)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 14, 12, 12)
        rl.setSpacing(8)
        rt = QLabel(tr("Drawings on this scan"))
        rt.setObjectName("PanelTitle")
        rl.addWidget(rt)
        rl.addWidget(hint(tr("Drag an edge or corner to change an area, or drag inside to move it. "
                             "To add one, double-click an empty spot and drag. Del removes the selected area.")))
        self.region_list = QListWidget()
        self.region_list.setIconSize(QSize(72, 56))
        self.region_list.setSpacing(2)
        self.region_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.region_list.currentRowChanged.connect(self._on_region_row)
        rl.addWidget(self.region_list, 1)
        self.lbl_region_empty = hint(tr("No drawing found. Draw an area yourself or try “Detect automatically”."))
        rl.addWidget(self.lbl_region_empty)
        hb.addWidget(right)
        return page

    # ----------------------------------------------------------------- scan / region lists
    def _scan(self) -> Scan | None:
        return self.scans[self.cur] if 0 <= self.cur < len(self.scans) else None

    def _fill_scan_list(self) -> None:
        self.scan_list.blockSignals(True)
        self.scan_list.clear()
        for s in self.scans:
            it = QListWidgetItem(s.thumb(), "")
            it.setToolTip(s.path)
            it.setSizeHint(QSize(180, 58))
            self.scan_list.addItem(it)
        self.scan_list.blockSignals(False)
        for i in range(len(self.scans)):
            self._update_scan_item(i)
        if 0 <= self.cur < len(self.scans):
            self.scan_list.setCurrentRow(self.cur)

    def _update_scan_item(self, i: int) -> None:
        s = self.scans[i]
        n = len(s.regions)
        it = self.scan_list.item(i)
        if it is not None:
            it.setText(s.label + "\n" + _pl(n, "{n} drawing", "{n} drawings"))

    def _on_scan_row(self, row: int) -> None:
        if row >= 0 and row != self.cur and self._job is None:
            self.select_scan(row)

    def select_scan(self, i: int) -> None:
        self.cur = i
        s = self._scan()
        self.btn_new_area.setChecked(False)
        if s is None:
            self.view.set_scan(None, 1.0, (0, 0), [])
        else:
            self.view.set_scan(s.preview, s.scale, s.size, s.regions)
            if self.scan_list.currentRow() != i:
                self.scan_list.blockSignals(True)
                self.scan_list.setCurrentRow(i)
                self.scan_list.blockSignals(False)
        self._refresh_regions()

    def selected_index(self) -> int | None:
        r = self.region_list.currentRow()
        s = self._scan()
        return r if s is not None and 0 <= r < len(s.regions) else None

    def select_region(self, i: int) -> None:
        self.region_list.setCurrentRow(i)

    def _on_region_row(self, row: int) -> None:
        if self._busy_sync:
            return
        self.view.set_selected(row)
        self._update_tool_state()

    def _on_view_selected(self, i: int) -> None:
        self._busy_sync = True
        self.region_list.setCurrentRow(i)
        self._busy_sync = False
        self._update_tool_state()

    def _names(self, s: Scan) -> list[str]:
        return split.output_names(s.name, len(s.regions), self.ed_pattern.text(), self.fmt)

    def _refresh_regions(self, keep: Region | None = None) -> None:
        """Re-fill the region list (and everything derived) from the current scan."""
        s = self._scan()
        regs = s.regions if s else []
        sel = None
        if keep is not None:
            sel = next((i for i, r in enumerate(regs) if r is keep), None)
        elif self.selected_index() is not None:
            sel = self.selected_index()
        self._busy_sync = True
        self.region_list.clear()
        if s:
            names = self._names(s)
            for i, (r, nm) in enumerate(zip(regs, names)):
                it = QListWidgetItem(QIcon(self._region_pixmap(s, r)), "")
                w, h = r.size
                it.setText(f"{i + 1}   {nm}\n{w} × {h} px" + (f"  ·  ↻ {r.turns % 4 * 90}°" if r.turns % 4 else ""))
                it.setSizeHint(QSize(260, 64))
                self.region_list.addItem(it)
            if sel is not None and sel < len(regs):
                self.region_list.setCurrentRow(sel)
        self._busy_sync = False
        self.view.set_regions(regs)
        self.view.set_selected(self.region_list.currentRow() if self.region_list.currentRow() >= 0 else -1)
        self.lbl_region_empty.setVisible(bool(s) and not regs)
        if s and 0 <= self.cur < self.scan_list.count():
            self._update_scan_item(self.cur)
        total = sum(len(x.regions) for x in self.scans)
        self.lbl_summary.setText(_pl(total, "{n} drawing", "{n} drawings") + " · "
                                 + _pl(len(self.scans), "{n} scan", "{n} scans"))
        self.btn_to_save.setEnabled(total > 0)
        self._update_tool_state()

    def _update_tool_state(self) -> None:
        s = self._scan()
        has = self.selected_index() is not None
        self.btn_del_area.setEnabled(has)
        self.btn_rot_l.setEnabled(has)
        self.btn_rot_r.setEnabled(has)
        self.btn_undo.setEnabled(bool(s and s.history))
        self.btn_auto.setEnabled(s is not None)

    @staticmethod
    def _region_pixmap(s: Scan, r: Region) -> QPixmap:
        f = s.scale
        ph, pw = s.preview.shape[:2]
        x0, y0 = max(0, int(r.rect[0] / f)), max(0, int(r.rect[1] / f))
        x1, y1 = min(pw, max(x0 + 1, int(r.rect[2] / f))), min(ph, max(y0 + 1, int(r.rect[3] / f)))
        crop = s.preview[y0:y1, x0:x1]
        if r.turns % 4:
            crop = np.ascontiguousarray(np.rot90(crop, k=-(r.turns % 4)))
        return _pm(crop, 72, 56)

    # ----------------------------------------------------------------- editing (with history)
    def _push_history(self) -> None:
        s = self._scan()
        if s is None:
            return
        s.history.append(s.snapshot())
        del s.history[:-MAX_HISTORY]
        self._update_tool_state()

    def _resort(self, s: Scan) -> None:
        s.regions[:] = split.reading_order(s.regions)

    def _after_edit(self, keep: Region | None = None) -> None:
        s = self._scan()
        if s is None:
            return
        if keep is None and self.selected_index() is not None:
            keep = s.regions[self.selected_index()]
        self._resort(s)
        self._refresh_regions(keep)

    def _on_region_drawn(self, rect: tuple) -> None:
        self.btn_new_area.setChecked(False)
        self.add_region(rect)

    def add_region(self, rect: tuple[int, int, int, int]) -> None:
        s = self._scan()
        if s is None:
            return
        w, h = s.size
        x0, y0, x1, y1 = (max(0, int(rect[0])), max(0, int(rect[1])), min(w, int(rect[2])), min(h, int(rect[3])))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return
        self._push_history()
        r = Region((x0, y0, x1, y1))
        s.regions.append(r)
        self._after_edit(r)

    def delete_selected(self) -> None:
        s, i = self._scan(), self.selected_index()
        if s is None or i is None or self._job is not None:
            return
        self._push_history()
        del s.regions[i]
        self.region_list.blockSignals(True)
        self._after_edit(None)
        self.region_list.blockSignals(False)
        n = len(s.regions)
        if n:
            self.region_list.setCurrentRow(min(i, n - 1))

    def rotate_selected(self, d: int) -> None:
        s, i = self._scan(), self.selected_index()
        if s is None or i is None:
            return
        self._push_history()
        s.regions[i].turns = (s.regions[i].turns + d) % 4
        self._after_edit(s.regions[i])

    def undo(self) -> None:
        s = self._scan()
        if s is None or self.step != "split" or not s.history or self._job is not None:
            return
        s.regions[:] = s.history.pop()
        self.view.set_regions(s.regions)
        self._refresh_regions()

    def _on_delete_key(self) -> None:
        if self._job is not None:
            return
        if self.step == "scans":
            self.remove_selected()
        elif self.step == "split":
            self.delete_selected()

    def _on_fit_key(self) -> None:
        if self.step == "split":
            self.view.fit()

    def detect_current(self) -> None:
        s = self._scan()
        if s is None or self._job is not None:
            return
        path, page = s.path, s.page

        def run(progress, cancel):
            pg = imaging.load_tiff(path)[page]
            return split.detect_regions(pg.pixels, pg.dpi, progress, cancel)

        def done(rects):
            self._end_busy()
            self._push_history()
            s.regions[:] = [Region(tuple(r)) for r in rects]
            self._resort(s)
            self.view.set_regions(s.regions)
            self._refresh_regions()

        self._run(run, lambda f: tr("Looking for drawings…"), done)

    # ===================================================================== step 3: save
    def _build_save_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        hb = QHBoxLayout(page)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(0)

        centre = QWidget()
        centre.setObjectName("CanvasHost")
        cv = QVBoxLayout(centre)
        cv.setContentsMargins(24, 20, 24, 20)
        cv.setSpacing(8)
        self.lbl_prev_title = QLabel()
        self.lbl_prev_title.setObjectName("PanelTitle")
        cv.addWidget(self.lbl_prev_title)
        self.preview = QTreeWidget()
        self.preview.setRootIsDecorated(True)
        self.preview.setAlternatingRowColors(True)
        self.preview.setUniformRowHeights(True)
        self.preview.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.preview.setIconSize(QSize(36, 28))
        self.preview.setColumnCount(2)
        self.preview.setHeaderLabels([tr("Scan"), tr("Will be saved as")])
        self.preview.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cv.addWidget(self.preview, 1)
        back = button("←  " + tr("Back to drawings"), "ghost")
        back.clicked.connect(lambda: self.go_step("split"))
        cv.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        hb.addWidget(centre, 1)

        sep = QFrame()
        sep.setProperty("role", "separator")
        sep.setFixedWidth(1)
        hb.addWidget(sep)

        panel = QFrame()
        panel.setObjectName("SidePanel")
        panel.setFixedWidth(380)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        head = QWidget()
        head.setObjectName("Transparent")
        hl = QVBoxLayout(head)
        hl.setContentsMargins(16, 16, 16, 4)
        t = QLabel(tr("Save drawings"))
        t.setObjectName("PanelTitle")
        hl.addWidget(t)
        pl.addWidget(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("Transparent")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 10, 16, 16)
        lay.setSpacing(12)

        lay.addWidget(section(tr("File type")))
        seg, self.fmt_group = make_segmented(["TIFF", "PDF"])
        self.fmt_group.idClicked.connect(lambda _i: self._on_option())
        lay.addWidget(seg)
        lay.addWidget(section(tr("Colour")))
        seg2, self.color_group = make_segmented([tr("Black and white"), tr("Grayscale")])
        self.color_group.idClicked.connect(self._on_color_clicked)
        lay.addWidget(seg2)
        self.lbl_color_hint = hint("")
        lay.addWidget(self.lbl_color_hint)

        lay.addWidget(section(tr("Straighten")))
        self.chk_straighten = QCheckBox(tr("Straighten drawings along their frame"))
        self.chk_straighten.setChecked(True)
        lay.addWidget(self.chk_straighten)
        lay.addWidget(hint(tr("Skewed or bent frame lines (film distortion) are pulled into a straight "
                              "rectangle. Drawings without a recognisable frame are cut as they are.")))

        lay.addWidget(section(tr("File name")))
        self.ed_pattern = QLineEdit(split.DEFAULT_PATTERN)
        self.ed_pattern.textChanged.connect(self._on_option)
        lay.addWidget(self.ed_pattern)
        lay.addWidget(hint(tr("{name} = name of the scan, {n} = number of the drawing")))
        self.lbl_example = QLabel()
        self.lbl_example.setProperty("role", "hint")
        self.lbl_example.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_example.setWordWrap(True)
        lay.addWidget(self.lbl_example)

        lay.addWidget(section(tr("Save to")))
        self.cmb_where = QComboBox()
        self.cmb_where.addItem(tr("Next to the original files"), "next")
        self.cmb_where.addItem(tr("In this folder:"), "folder")
        self.cmb_where.currentIndexChanged.connect(self._on_where)
        lay.addWidget(self.cmb_where)
        self.ed_out = QLineEdit()
        self.ed_out.setReadOnly(True)
        self.btn_out = button(tr("Change…"), "secondary", "sm")
        self.btn_out.clicked.connect(self._choose_out_dir)
        self.folder_row = hbox(self.ed_out, self.btn_out, spacing=8)
        lay.addWidget(self.folder_row)
        self.chk_over = QCheckBox(tr("Overwrite existing files"))
        self.chk_over.setToolTip(tr("If off, existing files are kept and the new file gets a number, e.g. “name (2)”."))
        self.chk_over.toggled.connect(self._on_option)
        lay.addWidget(self.chk_over)
        lay.addStretch(1)
        scroll.setWidget(body)
        pl.addWidget(scroll, 1)

        foot = QWidget()
        foot.setObjectName("Transparent")
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(16, 8, 16, 16)
        fl.setSpacing(8)
        self.notice = Notice("", "success")
        self.notice.actionClicked.connect(self.open_result_folder)
        self.notice.hide()
        fl.addWidget(self.notice)
        self.btn_run = button("", "primary", "lg")
        self.btn_run.clicked.connect(self.start)
        fl.addWidget(self.btn_run)
        self.btn_new = button(tr("Split more scans"), "ghost")
        self.btn_new.clicked.connect(self.new_session)
        fl.addWidget(self.btn_new)
        pl.addWidget(foot)
        hb.addWidget(panel)
        self.folder_row.setVisible(False)
        return page

    @property
    def fmt(self) -> str:
        return ("tiff", "pdf")[max(0, self.fmt_group.checkedId())]

    @property
    def bw(self) -> bool:
        return self.color_group.checkedId() <= 0

    def _on_color_clicked(self, _i: int) -> None:
        self._bw_touched = True
        self._on_option()

    def _on_where(self) -> None:
        folder = self.cmb_where.currentData() == "folder"
        self.folder_row.setVisible(folder)
        if folder and not self._out_dir:
            self._choose_out_dir(first=True)
        if not folder:
            self._out_dir = None
        self._on_option()

    def _choose_out_dir(self, first: bool = False) -> None:
        start = self._out_dir or (os.path.dirname(self.files[0]) if self.files else "")
        d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), start)
        if d:
            self._out_dir = os.path.normpath(d)
            self.ed_out.setText(self._out_dir)
        elif first and not self._out_dir:
            self.cmb_where.setCurrentIndex(0)
        self._on_option()

    def _on_option(self, *_a) -> None:
        if self.step == "save":
            self._refresh_save()
        elif self.scans:
            self._refresh_regions()          # names in the region list follow the pattern

    def _plan(self) -> list[tuple[Scan, list[str]]]:
        taken: set[str] = set()
        out = []
        for s in self.scans:
            if not s.regions:
                continue
            out.append((s, split.plan_outputs(s.path, len(s.regions), self._out_dir, self.fmt,
                                              self.ed_pattern.text(), self.chk_over.isChecked(), s.name, taken)))
        return out

    def _refresh_save(self) -> None:
        if not self.scans:
            return
        if not self._bw_touched:
            self.color_group.button(0 if all(s.bilevel for s in self.scans) else 1).setChecked(True)
        self.lbl_color_hint.setText(tr("Smallest files. Everything becomes pure black or white.") if self.bw
                                    else tr("Keeps all gray values. Files become larger."))
        if self.cmb_where.currentData() != "folder":
            self.ed_out.setText("")
        plan = self._plan()
        total = sum(len(p) for _s, p in plan)
        self.lbl_prev_title.setText(_pl(total, "{n} file will be created", "{n} files will be created"))
        self.btn_run.setText(_pl(total, "Save {n} drawing", "Save {n} drawings"))
        self.btn_run.setEnabled(total > 0)
        first = self.scans[0]
        ex = split.output_names(first.name, 1, self.ed_pattern.text(), self.fmt)[0]
        self.lbl_example.setText(tr("Example: ") + f"<b>{ex.replace('&', '&amp;').replace('<', '&lt;')}</b>")
        self.preview.setUpdatesEnabled(False)
        self.preview.clear()
        for s, paths in plan:
            top = QTreeWidgetItem([s.label, _pl(len(paths), "{n} drawing", "{n} drawings")])
            top.setIcon(0, s.thumb())
            top.setToolTip(0, s.path)
            self.preview.addTopLevelItem(top)
            for r, p in zip(s.regions, paths):
                w, h = r.size
                ch = QTreeWidgetItem(["", f"{os.path.basename(p)}   ({w} × {h} px)"])
                ch.setToolTip(1, p)
                top.addChild(ch)
            top.setExpanded(True)
        self.preview.setUpdatesEnabled(True)

    # ----------------------------------------------------------------- running the export
    def start(self) -> None:
        if self._job is not None or not self.scans:
            return
        self.notice.hide()
        plan = self._plan()
        n = len(plan)
        if not n:
            return
        fmt, bw = self.fmt, self.bw
        pattern, out_dir, over = self.ed_pattern.text(), self._out_dir, self.chk_over.isChecked()
        straighten = self.chk_straighten.isChecked()
        jobs = [(s.path, s.page, s.name, [r.copy() for r in s.regions], s.label) for s, _p in plan]

        def run(progress, cancel):
            written: list[str] = []
            errors: list[str] = []
            taken: set[str] = set()
            for i, (path, page, name, regs, label) in enumerate(jobs):
                if cancel():
                    raise compose.Cancelled()
                try:
                    pg = imaging.load_tiff(path)[page]
                    written += split.export_regions(
                        pg.pixels, regs, path, out_dir, fmt, bw, pg.dpi, pattern, over, name,
                        progress=lambda f, i=i: progress((i + f) / n), cancel=cancel, taken=taken,
                        straighten=straighten)
                except compose.Cancelled:
                    raise
                except Exception as e:
                    traceback.print_exc()
                    errors.append(f"{label}: {e}")
                progress((i + 1) / n)
            return written, errors

        self._run(run, lambda f: tr("Saving… scan {i} of {n}", i=min(n, int(f * n) + 1), n=n), self._on_saved)

    def _on_saved(self, res) -> None:
        self._end_busy()
        written, errors = res
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
        self._last_result = written[0] if written else None
        text = _pl(len(written), "<b>Done</b> – {n} file created", "<b>Done</b> – {n} files created")
        kind = "success"
        if errors:
            kind = "warning"
            shown = "".join(f"<br>• {esc(e)}" for e in errors[:5])
            more = "<br>" + tr("+ {n} more", n=len(errors) - 5) if len(errors) > 5 else ""
            text += "<br>" + _pl(len(errors), "{n} scan could not be processed:", "{n} scans could not be processed:") \
                + shown + more
        if not written:
            kind = "danger"
            text = tr("<b>Nothing was created</b>") + (text[text.index("<br>"):] if "<br>" in text else "")
        self.notice.set(text, kind, tr("Open folder") if self._last_result else None, primary=kind == "success")
        self._refresh_save()

    def open_result_folder(self) -> None:
        p = self._last_result
        if not p or not os.path.exists(p):
            return
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", p])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(p)])
        except Exception:
            traceback.print_exc()

    def new_session(self) -> None:
        if self._job is not None:
            return
        self.files = []
        self.scans = []
        self.cur = -1
        self._bw_touched = False
        self._last_result = None
        self.notice.hide()
        self.step = "scans"
        self._refresh_files()

    # ===================================================================== detection job
    def _missing(self) -> list[str]:
        have = {os.path.normcase(os.path.abspath(s.path)) for s in self.scans}
        return [p for p in self.files if os.path.normcase(os.path.abspath(p)) not in have]

    def _start_detect(self, target: str) -> None:
        todo = self._missing()
        n = len(todo)
        if not n or self._job is not None:
            return

        def run(progress, cancel):
            out: list[Scan] = []
            errors: list[str] = []
            for i, p in enumerate(todo):
                if cancel():
                    raise compose.Cancelled()
                try:
                    pages = imaging.load_tiff(p)
                    for pg in pages:
                        regs = split.detect_regions(pg.pixels, pg.dpi, lambda f, i=i: progress((i + f) / n), cancel)
                        out.append(make_scan(pg, [Region(tuple(r)) for r in regs], len(pages)))
                except compose.Cancelled:
                    raise
                except Exception as e:
                    traceback.print_exc()
                    errors.append(f"{os.path.basename(p)}: {e}")
                progress((i + 1) / n)
            return out, errors

        def done(res):
            self._end_busy()
            new, errors = res
            self.scans += new
            order = {os.path.normcase(os.path.abspath(p)): i for i, p in enumerate(self.files)}
            self.scans.sort(key=lambda s: (order.get(os.path.normcase(os.path.abspath(s.path)), 1 << 30), s.page))
            bad = [os.path.normcase(os.path.abspath(p)) for p in self._missing()]
            if bad:
                self.files = [f for f in self.files if os.path.normcase(os.path.abspath(f)) not in bad]
            if errors:
                self.toast.show_message(_pl(len(errors), "{n} file could not be read and was removed",
                                            "{n} files could not be read and were removed") + ": " + errors[0],
                                        "warning", ms=9000)
            self._refresh_files()
            if self.scans:
                self.cur = min(max(self.cur, 0), len(self.scans) - 1)
                self._show_step(target)

        self._run(run, lambda f: tr("Looking for drawings… scan {i} of {n}", i=min(n, int(f * n) + 1), n=n), done)

    # ===================================================================== file list
    def browse(self) -> None:
        if self._job is not None or self.step != "scans":
            return
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Select files"), "", tr(FILE_FILTER))
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths: list[str]) -> None:
        found: list[str] = []
        skipped = 0
        for p in paths:
            if os.path.isdir(p):
                try:
                    names = [os.path.join(p, n) for n in os.listdir(p)]
                except OSError:
                    continue
                found += convert.sort_files([x for x in names if convert.is_input(x)], "name")
            elif convert.is_input(p):
                found.append(p)
            elif os.path.exists(p):
                skipped += 1
        have = {os.path.normcase(os.path.abspath(f)) for f in self.files}
        for p in convert.sort_files(found, "name"):
            key = os.path.normcase(os.path.abspath(p))
            if key in have:
                continue
            have.add(key)
            self.files.append(os.path.normpath(p))
        if skipped:
            self.toast.show_message(_pl(skipped, "{n} file skipped (not an image format)",
                                        "{n} files skipped (not an image format)"), "warning", ms=6000)
        self._refresh_files()

    def remove_selected(self) -> None:
        if self._job is not None:
            return
        sel = set(self.tree.selected_paths())
        if sel:
            self.files = [f for f in self.files if f not in sel]
            self._refresh_files()

    def clear_files(self) -> None:
        if self._job is None:
            self.files = []
            self._refresh_files()

    def _refresh_files(self) -> None:
        keep = {os.path.normcase(os.path.abspath(f)) for f in self.files}
        if any(os.path.normcase(os.path.abspath(s.path)) not in keep for s in self.scans):
            self.scans = [s for s in self.scans if os.path.normcase(os.path.abspath(s.path)) in keep]
            self.cur = min(self.cur, len(self.scans) - 1)
        n = len(self.files)
        self.tree.fill(self.files)
        self.files_stack.setCurrentIndex(1 if n else 0)
        total = 0
        for p in self.files:
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
        self.lbl_count.setText(tr("{n} file · {size}" if n == 1 else "{n} files · {size}", n=n, size=human_size(total)))
        if not n:
            self.step = "scans"
        self.body.setCurrentIndex(STEPS.index(self.step))
        self._update_steps()
        self._update_buttons()

    def _update_buttons(self) -> None:
        has = bool(self.files)
        self.btn_remove.setEnabled(bool(self.tree.selectedItems()))
        self.btn_clear.setEnabled(has)
        self.btn_next.setEnabled(has)

    # ===================================================================== job plumbing
    def _run(self, fn, text_for, on_done) -> None:
        job = Job(fn, self)
        self._job = job
        self._text_for = text_for
        self.busy.start(text_for(0.0), True)
        job.progressed.connect(self._on_progress)
        job.succeeded.connect(on_done)
        job.failed.connect(self._on_failed)
        job.finished.connect(job.deleteLater)
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.body.setEnabled(False)
        self.header.setEnabled(False)
        job.start()

    def _on_progress(self, f: float) -> None:
        if f < 0:
            return
        self.busy.set_progress(f)
        self.busy.set_text(self._text_for(f))

    def _end_busy(self) -> None:
        self._job = None
        self.busy.hide()
        self.body.setEnabled(True)
        self.header.setEnabled(True)
        QApplication.restoreOverrideCursor()

    def _cancel_busy(self) -> None:
        if self._job is not None:
            self._job.cancel()
            self.busy.set_text(tr("Cancelling…"))

    def _on_failed(self, msg: str) -> None:
        self._end_busy()
        if msg == "__cancelled__":
            self.toast.show_message(tr("Cancelled."), "info")
        elif self.step == "save":
            self.notice.set(tr("<b>Failed</b> – {msg}", msg=msg), "danger")
        else:
            self.toast.show_message(tr("<b>Failed</b> – {msg}", msg=msg).replace("<b>", "").replace("</b>", ""),
                                    "danger", ms=9000)

    # ===================================================================== events
    def closeEvent(self, e) -> None:
        if self._job is not None:
            e.ignore()
            self.toast.show_message(tr("Please wait for the current task to finish."), "info")
            return
        super().closeEvent(e)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if hasattr(self, "busy") and self.busy.isVisible():
            self.busy.reposition()

    def dragEnterEvent(self, e) -> None:
        if (self._job is None and self.step == "scans" and e.mimeData().hasUrls()
                and any(u.isLocalFile() for u in e.mimeData().urls())):
            e.acceptProposedAction()
            set_prop(self.drop_card, "active", "true")

    def dragLeaveEvent(self, e) -> None:
        set_prop(self.drop_card, "active", "false")

    def dropEvent(self, e) -> None:
        set_prop(self.drop_card, "active", "false")
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths and self._job is None and self.step == "scans":
            e.acceptProposedAction()
            self.add_paths(paths)
