"""Main canvas of TIFF Merger: zoom/pan view, per-mode interaction, overlays, export-quality preview.

Scene units are full-resolution pixels.  In 'import' / 'align' modes the scene is the world, in
'crop' mode it is the selected layer's image space and in 'finish' mode it is the output frame
(``world`` item carries ``project.output_frame()``).  All model edits done here are live drags;
on release the matching ``*Edited`` signal carries old/new values (see DESIGN.md).
"""
from __future__ import annotations

import logging
import math

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF,
                           QTransform, QImage)
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..core import geometry as G
from ..core.compose import Cancelled, compose, output_size
from ..i18n import num, signed, tr
from .icons import icon
from .imageitem import LayerImageItem, PaperItem, device_scale
from .qtutil import gray_qimage, qtransform, rectf
from .theme import COLORS, add_shadow, qcolor, set_prop

log = logging.getLogger("tiffmerger.canvas")

MIN_ZOOM = 1.0 / 300.0
MAX_ZOOM = 32.0
CROP_OUTSIDE_OPACITY = 0.35      # crop mode: opacity of the selected sheet outside its crop
GRAY_TINT =QColor("#8a8f98")


def _col(token: str, alpha: int | None = None) -> QColor:
    c = qcolor(token)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def _wrap180(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def _fmt_int(v: float) -> str:
    return f"{int(round(v)):,}".replace(",", " ")


# =============================================================================================
# Floating widgets
# =============================================================================================
class _ClickLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        e.accept()


class ZoomBar(QFrame):
    zoomOutClicked = Signal()
    zoomInClicked = Signal()
    fitClicked = Signal()
    actualClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("FloatingBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        def btn(name, tip):
            b = QToolButton(self)
            b.setIcon(icon(name))
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.ArrowCursor)
            return b

        self.out_btn = btn("zoom_out", tr("Zoom out"))
        self.in_btn = btn("zoom_in", tr("Zoom in"))
        self.fit_btn = btn("fit", tr("Fit to view (Ctrl+0)"))
        self.one_btn = btn("one_to_one", tr("Actual size, 100 % (Ctrl+1)"))
        self.label = _ClickLabel("100 %", self)
        self.label.setObjectName("ZoomLabel")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setMinimumWidth(56)
        self.label.setToolTip(tr("Click for 100 % (Ctrl+1)"))
        self.label.setCursor(Qt.CursorShape.PointingHandCursor)
        for w in (self.out_btn, self.label, self.in_btn, self.fit_btn, self.one_btn):
            lay.addWidget(w)
        self.out_btn.clicked.connect(self.zoomOutClicked)
        self.in_btn.clicked.connect(self.zoomInClicked)
        self.fit_btn.clicked.connect(self.fitClicked)
        self.one_btn.clicked.connect(self.actualClicked)
        self.label.clicked.connect(self.actualClicked)
        add_shadow(self)

    def set_zoom(self, z: float) -> None:
        pct = z * 100.0
        if pct >= 10:
            txt = f"{num(pct, 0)} %"
        elif pct >= 1:
            txt = f"{num(pct, 1)} %"
        else:
            txt = f"{num(pct, 2)} %"
        self.label.setText(txt)


class ToolPalette(QFrame):
    toolChosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("FloatingBar")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(6, 6, 6, 6)
        self._lay.setSpacing(4)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QToolButton] = {}
        self._tools: list[tuple[str, str, str]] = []
        add_shadow(self)
        self.hide()

    def tools(self) -> list[tuple[str, str, str]]:
        return list(self._tools)

    def set_tools(self, tools: list[tuple[str, str, str]]) -> None:
        tools = list(tools)
        if tools == self._tools:
            return
        for b in self._buttons.values():
            self._group.removeButton(b)
            self._lay.removeWidget(b)
            b.hide()
            b.deleteLater()
        self._buttons.clear()
        self._tools = tools
        for tid, ic, tip in tools:
            b = QToolButton(self)
            b.setObjectName("ToolButton")
            b.setCheckable(True)
            b.setIcon(icon(ic, size=20))
            b.setIconSize(QSize(20, 20))
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._group.addButton(b)
            self._lay.addWidget(b)
            b.clicked.connect(lambda _=False, t=tid: self.toolChosen.emit(t))
            self._buttons[tid] = b
            b.show()
        self.setVisible(bool(tools))
        self.adjustSize()

    def set_current(self, tool: str) -> None:
        b = self._buttons.get(tool)
        if b is not None and not b.isChecked():
            b.setChecked(True)
        elif b is None:
            self._group.setExclusive(False)
            for x in self._buttons.values():
                x.setChecked(False)
            self._group.setExclusive(True)


class HintStrip(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HintStrip")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        add_shadow(self, blur=20, dy=3, alpha=120)
        self.hide()


# =============================================================================================
# Scene items
# =============================================================================================
class _World(QGraphicsItem):
    """Empty group item carrying the world -> scene transform."""

    def boundingRect(self) -> QRectF:
        return QRectF()

    def paint(self, painter, option, widget=None) -> None:
        pass


class CompositePreviewItem(QGraphicsItem):
    """Shows the last real `compose()` render of (part of) the output rect, in scene coords."""

    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.rect = QRectF()
        self.scale = 1.0
        self.setZValue(100)

    def boundingRect(self) -> QRectF:
        return self.rect if self.image is not None else QRectF()

    def set_result(self, image: QImage | None, rect: QRectF, scale: float) -> None:
        self.prepareGeometryChange()
        self.image = image
        self.rect = QRectF(rect) if image is not None else QRectF()
        self.scale = scale
        self.update()

    def paint(self, painter, option, widget=None) -> None:
        if self.image is None:
            return
        s = device_scale(painter, widget, (self.rect.center().x(), self.rect.center().y()))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, s < self.scale * 0.999)
        painter.drawImage(self.rect, self.image)


# =============================================================================================
# Rect editors (crop overlay / output frame)
# =============================================================================================
_HANDLE_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
    "move": Qt.CursorShape.SizeAllCursor,
}


class RectEditor:
    HANDLE_PX = 10
    HIT_PX = 8
    EDGE_PX = 6
    ORDER = ("nw", "ne", "se", "sw", "n", "e", "s", "w")

    def __init__(self, view: "CanvasView"):
        self.view = view
        self.handle: str | None = None
        self._start = None
        self._p0 = QPointF()
        self.dragging = False

    # --- to override --------------------------------------------------------------
    def rect(self):
        raise NotImplementedError

    def set_rect(self, r) -> None:
        raise NotImplementedError

    def bounds(self):
        return None

    def min_size(self) -> float:
        return 16.0

    def begin_edit(self) -> None:
        pass

    # --- geometry -----------------------------------------------------------------
    def xform(self) -> QTransform:
        """rect coords -> viewport pixels (the layer matrix is part of it for the crop overlay)."""
        return self.view.viewportTransform()

    def to_local(self, scene_pos: QPointF) -> QPointF:
        """scene position -> rect coords."""
        return scene_pos

    def screen_poly(self) -> QPolygonF:
        t = self.xform()
        x0, y0, x1, y1 = self.rect()
        return QPolygonF([t.map(QPointF(x0, y0)), t.map(QPointF(x1, y0)),
                          t.map(QPointF(x1, y1)), t.map(QPointF(x0, y1))])

    def screen_rect(self) -> QRectF:
        return self.screen_poly().boundingRect()

    def _points(self) -> dict[str, QPointF]:
        q = self.screen_poly()
        nw, ne, se, sw = q[0], q[1], q[2], q[3]
        mid = lambda a, b: QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)  # noqa: E731
        return {"nw": nw, "ne": ne, "se": se, "sw": sw,
                "n": mid(nw, ne), "s": mid(sw, se), "w": mid(nw, sw), "e": mid(ne, se)}

    @staticmethod
    def _seg_dist(p: QPointF, a: QPointF, b: QPointF) -> float:
        dx, dy = b.x() - a.x(), b.y() - a.y()
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / L2))
        return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))

    def hit(self, p: QPointF) -> str | None:
        poly = self.screen_poly()
        pts = self._points()
        width = math.hypot(pts["ne"].x() - pts["nw"].x(), pts["ne"].y() - pts["nw"].y())
        height = math.hypot(pts["sw"].x() - pts["nw"].x(), pts["sw"].y() - pts["nw"].y())
        big_w, big_h = width > 44, height > 44
        for name in self.ORDER:
            q = pts[name]
            if name in ("n", "s") and not big_w:
                continue
            if name in ("e", "w") and not big_h:
                continue
            if abs(p.x() - q.x()) <= self.HIT_PX and abs(p.y() - q.y()) <= self.HIT_PX:
                return name
        e = self.EDGE_PX
        edges = (("w", "nw", "sw", big_h), ("e", "ne", "se", big_h), ("n", "nw", "ne", big_w), ("s", "sw", "se", big_w))
        for name, a, b, ok in edges:
            if ok and self._seg_dist(p, pts[a], pts[b]) <= e:
                return name
        if poly.containsPoint(p, Qt.FillRule.OddEvenFill):
            return "move"
        return None

    # --- dragging -----------------------------------------------------------------
    def begin(self, handle: str, scene_pos: QPointF) -> None:
        self.begin_edit()
        self.handle = handle
        self._start = tuple(float(v) for v in self.rect())
        self._p0 = QPointF(self.to_local(scene_pos))
        self.dragging = True

    def start_rect(self):
        return self._start

    def drag(self, scene_pos: QPointF) -> bool:
        if not self.dragging:
            return False
        lp = self.to_local(scene_pos)
        dx, dy = lp.x() - self._p0.x(), lp.y() - self._p0.y()
        x0, y0, x1, y1 = self._start
        b = self.bounds()
        bx0, by0, bx1, by1 = b if b is not None else (-math.inf, -math.inf, math.inf, math.inf)
        h = self.handle
        ms = min(self.min_size(), (bx1 - bx0) if b else math.inf)
        if h == "move":
            w, hh = x1 - x0, y1 - y0
            nx0 = min(max(round(x0 + dx), bx0), bx1 - w)
            ny0 = min(max(round(y0 + dy), by0), by1 - hh)
            new = (nx0, ny0, nx0 + w, ny0 + hh)
        else:
            if "w" in h:
                x0 = min(max(round(x0 + dx), bx0), x1 - ms)
            if "e" in h:
                x1 = max(min(round(x1 + dx), bx1), x0 + ms)
            if "n" in h:
                y0 = min(max(round(y0 + dy), by0), y1 - ms)
            if "s" in h:
                y1 = max(min(round(y1 + dy), by1), y0 + ms)
            new = (x0, y0, x1, y1)
        new = tuple(float(v) for v in new)
        if new != tuple(self.rect()):
            self.set_rect(new)
            return True
        return False

    def end(self) -> None:
        self.dragging = False
        self.handle = None

    # --- painting (device coordinates) ---------------------------------------------
    def paint(self, painter: QPainter, *, handles: bool = True, grid: bool = False, dim: bool = True) -> None:
        poly = self.screen_poly()
        sr = poly.boundingRect()
        if dim:
            path = self.dim_path(poly)
            path.setFillRule(Qt.FillRule.OddEvenFill)
            painter.fillPath(path, self.dim_color())
        accent = _col("accent_hover")
        if grid and self.dragging:
            painter.setPen(QPen(_col("guide_line"), 1))
            t = self.xform()
            x0, y0, x1, y1 = self.rect()
            for i in (1, 2):
                x = x0 + (x1 - x0) * i / 3
                y = y0 + (y1 - y0) * i / 3
                painter.drawLine(t.map(QPointF(x, y0)), t.map(QPointF(x, y1)))
                painter.drawLine(t.map(QPointF(x0, y)), t.map(QPointF(x1, y)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 120), 3.0))
        painter.drawPolygon(poly)
        painter.setPen(QPen(accent, 1.6))
        painter.drawPolygon(poly)
        if handles:
            hs = self.HANDLE_PX
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(QColor("#ffffff"))
            pts = self._points()
            width = math.hypot(pts["ne"].x() - pts["nw"].x(), pts["ne"].y() - pts["nw"].y())
            height = math.hypot(pts["sw"].x() - pts["nw"].x(), pts["sw"].y() - pts["nw"].y())
            for name, q in pts.items():
                if name in ("n", "s") and width <= 44:
                    continue
                if name in ("e", "w") and height <= 44:
                    continue
                painter.drawRect(QRectF(q.x() - hs / 2, q.y() - hs / 2, hs, hs))
        self._paint_label(painter, sr)

    def dim_color(self) -> QColor:
        return _col("crop_dim")

    def dim_path(self, poly: QPolygonF) -> QPainterPath:
        path = QPainterPath()
        path.addRect(QRectF(self.view.viewport().rect()).adjusted(-2, -2, 2, 2))
        path.addPolygon(poly)
        path.closeSubpath()
        return path

    def label_text(self) -> str:
        x0, y0, x1, y1 = self.rect()
        return f"{_fmt_int(x1 - x0)} × {_fmt_int(y1 - y0)} px"

    def _paint_label(self, painter: QPainter, sr: QRectF) -> None:
        txt = self.label_text()
        fm = QFontMetrics(painter.font())
        w, h = fm.horizontalAdvance(txt) + 16, fm.height() + 8
        vp = self.view.viewport().rect()
        x = sr.center().x() - w / 2
        y = sr.bottom() + 12
        if y + h > vp.height() - 76:            # keep clear of the floating bars
            y = sr.top() - h - 12
            if y < 8:
                y = sr.top() + 12
        x = min(max(x, 8), max(8, vp.width() - w - 8))
        y = min(max(y, 8), max(8, vp.height() - h - 8))
        r = QRectF(x, y, w, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_col("label_bg"))
        painter.drawRoundedRect(r, 6, 6)
        painter.setPen(_col("label_text"))
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)


class CropOverlay(RectEditor):
    """Crop rectangle of the selected layer, living in the layer's image coordinates (drawn through
    layer.matrix, so it rotates/scales with the sheet; handles and label stay screen-sized)."""

    def layer(self):
        return self.view._selected_layer()

    def xform(self) -> QTransform:
        l = self.layer()
        m = qtransform(l.matrix) if l is not None else QTransform()
        return m * self.view.viewportTransform()

    def to_local(self, scene_pos: QPointF) -> QPointF:
        l = self.layer()
        if l is None:
            return scene_pos
        x, y = G.apply_point(G.invert(l.matrix), scene_pos.x(), scene_pos.y())
        return QPointF(x, y)

    def dim_color(self) -> QColor:
        return _col("crop_dim", 80)           # light tint (the sheet itself is already 35 % opaque here)

    def dim_path(self, poly: QPolygonF) -> QPainterPath:
        l = self.layer()
        t = self.xform()
        x0, y0, x1, y1 = l.full_rect() if l is not None else (0, 0, 1, 1)
        full = QPolygonF([t.map(QPointF(x0, y0)), t.map(QPointF(x1, y0)),
                          t.map(QPointF(x1, y1)), t.map(QPointF(x0, y1))])
        path = QPainterPath()
        path.addPolygon(full)
        path.closeSubpath()
        path.addPolygon(poly)
        path.closeSubpath()
        return path

    def rect(self):
        l = self.layer()
        return l.crop if l is not None else (0, 0, 1, 1)

    def set_rect(self, r) -> None:
        l = self.layer()
        if l is not None:
            l.crop = tuple(float(v) for v in r)

    def bounds(self):
        l = self.layer()
        return l.full_rect() if l is not None else None


class CropFrame(RectEditor):
    """Axis-aligned output crop frame in output-frame (= scene) coords."""

    def rect(self):
        p = self.view.project
        return p.output_rect() if p is not None else (0, 0, 1, 1)

    def set_rect(self, r) -> None:
        self.view.project.output_crop = tuple(float(v) for v in r)

    def begin_edit(self) -> None:
        p = self.view.project
        self.old_value = None if p.output_crop is None else tuple(p.output_crop)
        if p.output_crop is None:
            p.output_crop = tuple(float(v) for v in p.fit_rect())


# =============================================================================================
# Preview worker
# =============================================================================================
class _PreviewSignals(QObject):
    done = Signal(int, object, object, float)   # generation, array, rect tuple, scale
    failed = Signal(int, str)


class _PreviewJob(QRunnable):
    def __init__(self, view: "CanvasView", gen: int, project, rect, scale: float):
        super().__init__()
        self.setAutoDelete(True)
        self._view = view
        self.gen, self.project, self.rect, self.scale = gen, project, rect, scale
        self.sigs = view._sigs

    def run(self) -> None:
        try:
            # Below 50 % a threshold only produces aliasing (thin lines vanish): show grey there.
            kw = {} if self.scale >= 0.5 else {"bw": False}
            arr = compose(self.project, self.rect, self.scale, cancel=lambda: self._view._gen != self.gen, **kw)
        except Cancelled:
            return
        except Exception as ex:  # noqa: BLE001 - must never crash the UI
            log.exception("preview render failed")
            try:
                self.sigs.failed.emit(self.gen, str(ex))
            except RuntimeError:
                pass
            return
        try:
            self.sigs.done.emit(self.gen, arr, tuple(self.rect), float(self.scale))
        except RuntimeError:
            pass


# =============================================================================================
# The view
# =============================================================================================
class _Entry:
    __slots__ = ("paper", "image", "top")

    def __init__(self, paper: PaperItem, image: LayerImageItem, top: LayerImageItem):
        # `top` = the in-crop part of the sheet, opaque, used only for the selected sheet in crop mode
        self.paper, self.image, self.top = paper, image, top


class CanvasView(QGraphicsView):
    layerClicked = Signal(int)
    transformEdited = Signal(int, object, object)
    cropEdited = Signal(int, object, object)
    outputCropEdited = Signal(object, object)
    straightenRequested = Signal(float)
    straightenPointsChanged = Signal(int)          # number of placed straighten points (0..2)
    pivotChanged = Signal(float, float)
    cursorMoved = Signal(float, float)
    zoomChanged = Signal(float)
    liveChanged = Signal()
    toolChanged = Signal(str)
    previewReady = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Canvas")
        self.project = None
        self._mode = "import"
        self._selected: int | None = None
        self._target: int | None = None
        self._overlay = "color"
        self._tool = ""
        self._locked: set[int] = set()
        self._pivot: tuple[float, float] | None = None
        self._items: dict[int, _Entry] = {}
        self._zoom = 1.0
        self._last_emitted_zoom = None
        self._space = False
        self._drag: dict | None = None
        self._spts: list = []                      # straighten points in WORLD coords (x, y)
        self._pending_fit = False
        self._bg = QColor(COLORS["canvas_bg"])

        sc = QGraphicsScene(self)
        sc.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setScene(sc)
        self.world = _World()
        sc.addItem(self.world)
        self.preview_item = CompositePreviewItem()
        sc.addItem(self.preview_item)
        self.preview_item.setVisible(False)

        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.viewport().setMouseTracking(True)
        self.setMinimumSize(200, 150)

        self._crop_ctx_opacity = 0.5
        self.crop_overlay = CropOverlay(self)
        self.crop_frame = CropFrame(self)

        # preview machinery
        self._gen = 0
        self._sigs = _PreviewSignals(self)
        self._sigs.done.connect(self._on_preview_done)
        self._sigs.failed.connect(self._on_preview_failed)
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(2)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self.start_preview)
        self.last_preview_error: str | None = None

        # floating overlays
        vp = self.viewport()
        self.zoombar = ZoomBar(vp)
        self.palette = ToolPalette(vp)
        self.hint = HintStrip(vp)
        self.zoombar.zoomOutClicked.connect(self.zoom_out)
        self.zoombar.zoomInClicked.connect(self.zoom_in)
        self.zoombar.fitClicked.connect(self.fit_all)
        self.zoombar.actualClicked.connect(self.zoom_100)
        self.palette.toolChosen.connect(self.set_tool)
        self.zoombar.set_zoom(self._zoom)
        self._configure_tools()

    # =========================================================================== public API
    def set_project(self, project) -> None:
        self.project = project
        self._selected = None
        self._target = None
        self._pivot = None
        self._drag = None
        self.rebuild()
        self._pending_fit = True
        self._maybe_fit()

    def set_mode(self, mode: str) -> None:
        if mode not in ("import", "crop", "align", "finish"):
            raise ValueError(mode)
        if mode == self._mode:
            return
        old = self._mode
        self._drag = None
        self._mode = mode
        self._configure_tools()
        self._layout_items()
        self._update_scene_rect()
        self.preview_item.setVisible(mode == "finish")
        if mode != "finish":
            self._gen += 1   # drop in-flight previews
            self._preview_timer.stop()
        keep = {old, mode} <= {"import", "align"}
        if not keep:
            self._pending_fit = True
            self._maybe_fit()
        elif mode == "finish":
            self.schedule_preview()
        self._update_cursor(None)
        self.viewport().update()

    def mode(self) -> str:
        return self._mode

    def set_selected(self, layer_id: int | None) -> None:
        if layer_id == self._selected:
            return
        self._selected = layer_id
        self._layout_items()
        if self._mode == "crop":
            self.fit_layer(layer_id)
        self.viewport().update()

    def set_target(self, layer_id: int | None) -> None:
        if layer_id == self._target:
            return
        self._target = layer_id
        self._layout_items()
        self.viewport().update()

    def set_overlay(self, mode: str) -> None:
        if mode not in ("color", "normal"):
            raise ValueError(mode)
        if mode != self._overlay:
            self._overlay = mode
            self._layout_items()
            self.viewport().update()

    def set_tool(self, tool: str) -> None:
        if tool == self._tool:
            self.palette.set_current(tool)
            return
        self._tool = tool
        self.palette.set_current(tool)
        self._update_cursor(None)
        self.viewport().update()
        self.toolChanged.emit(tool)

    def tool(self) -> str:
        return self._tool

    def set_locked_ids(self, ids) -> None:
        self._locked = set(ids)
        self._update_cursor(None)

    def set_pivot(self, x: float, y: float) -> None:
        self._pivot = (float(x), float(y))
        self.viewport().update()

    def pivot(self):
        return self._pivot

    def set_hint(self, text: str) -> None:
        self.hint.setText(text or "")
        self.hint.setVisible(bool(text))
        self._place_overlays()

    def rebuild(self) -> None:
        sc = self.scene()
        for e in self._items.values():
            sc.removeItem(e.paper)
            sc.removeItem(e.image)
            sc.removeItem(e.top)
        self._items.clear()
        if self.project is not None:
            for i, l in enumerate(self.project.layers):
                paper = PaperItem(l, self.world)
                paper.setZValue(-1)
                img = LayerImageItem(l, parent=self.world)
                img.setZValue(i)
                top = LayerImageItem(l, parent=self.world)
                top.setVisible(False)
                self._items[l.id] = _Entry(paper, img, top)
        if self._selected is not None and (self.project is None or self.project.layer(self._selected) is None):
            self._selected = None
        self._layout_items()
        self._update_scene_rect()
        self._drag = None
        if self._mode == "finish":
            self.schedule_preview()
        self.viewport().update()

    def refresh_layer(self, layer_id: int, pixels: bool = False) -> None:
        e = self._items.get(layer_id)
        l = self.project.layer(layer_id) if self.project else None
        if e is None or l is None:
            return
        self._place_entry(l, e)
        e.paper.invalidate()
        e.image.invalidate()
        e.top.invalidate()
        if self._mode == "finish":
            self.schedule_preview()
        self.viewport().update()

    def refresh_all(self) -> None:
        for e in self._items.values():
            e.paper.invalidate()
            e.image.invalidate()
        self._layout_items()
        self._update_scene_rect()
        if self._mode == "finish":
            self.schedule_preview()
        self.viewport().update()

    def refresh_output(self) -> None:
        self._layout_items()
        self._update_scene_rect()
        if self._mode == "finish":
            self._gen += 1   # whatever is in flight is out of date
            self.schedule_preview()
        self.viewport().update()

    # --- view ------------------------------------------------------------------------
    def zoom_factor(self) -> float:
        return self._zoom

    def zoom_in(self) -> None:
        self._zoom_at(self._zoom * 1.25, None)

    def zoom_out(self) -> None:
        self._zoom_at(self._zoom / 1.25, None)

    def zoom_100(self) -> None:
        self._zoom_at(1.0, None)

    def center_on_world(self, x: float, y: float) -> None:
        if self._mode == "finish" and self.project is not None:
            x, y = G.apply_point(self.project.output_frame(), x, y)
        self.centerOn(QPointF(x, y))
        self._after_view_change()

    def fit_all(self) -> None:
        r = self._content_rect()
        if r is not None:
            self.fit_rect_scene(r)

    def set_crop_context_opacity(self, value: float) -> None:
        """Opacity of the neighbouring sheets in crop mode (default 0.5)."""
        self._crop_ctx_opacity = min(max(float(value), 0.0), 1.0)
        self._layout_items()
        self.viewport().update()

    def fit_layer(self, layer_id) -> None:
        l = self.project.layer(layer_id) if (self.project and layer_id is not None) else None
        if l is None:
            return
        if self._mode == "crop":
            self.fit_rect_scene(rectf(G.transformed_bounds(l.matrix, l.full_rect())))
        else:
            b = l.world_bounds()
            if self._mode == "finish":
                b = G.bounds(G.apply(self.project.output_frame(), l.crop_corners_world()))
            self.fit_rect_scene(rectf(b))

    def fit_rect_scene(self, r: QRectF) -> None:
        vw, vh = self.viewport().width(), self.viewport().height()
        if vw < 20 or vh < 20 or r.width() <= 0 or r.height() <= 0:
            return
        z = min(vw * 0.90 / r.width(), vh * 0.90 / r.height())
        z = min(max(z, MIN_ZOOM), MAX_ZOOM)
        self._set_view(r.center(), z)

    # =========================================================================== internals
    def _p2s(self, p: QPointF) -> QPointF:
        inv, _ok = self.viewportTransform().inverted()
        return inv.map(QPointF(p))

    def _selected_layer(self):
        if self.project is None or self._selected is None:
            return None
        return self.project.layer(self._selected)

    def _vp_size(self):
        return self.viewport().width(), self.viewport().height()

    def _maybe_fit(self) -> None:
        if self._pending_fit and self.viewport().width() >= 100 and self.project is not None:
            self._pending_fit = False
            if self._mode == "crop" and self._selected is not None:
                self.fit_layer(self._selected)
            else:
                self.fit_all()

    def _content_rect(self) -> QRectF | None:
        p = self.project
        if p is None:
            return None
        if self._mode == "crop":
            l = self._selected_layer()
            return rectf(G.transformed_bounds(l.matrix, l.full_rect())) if l is not None else None
        if self._mode == "finish":
            return rectf(p.output_rect())
        ls = p.visible_layers() or p.layers
        r = G.union(l.world_bounds() for l in ls)
        return rectf(r) if r is not None else None

    def _all_bounds(self) -> tuple[float, float, float, float]:
        p = self.project
        rects = []
        if p is not None:
            F = p.output_frame() if self._mode == "finish" else G.identity()
            for l in p.layers:
                rects.append(G.bounds(G.apply(F, l.crop_corners_world())))
                rects.append(G.bounds(G.apply(F, G.apply(l.matrix, G.rect_corners(l.full_rect())))))
            if self._mode == "finish":
                rects.append(tuple(p.output_rect()))
        r = G.union(rects)
        return r if r is not None else (0.0, 0.0, 1000.0, 1000.0)

    def _update_scene_rect(self) -> None:
        x0, y0, x1, y1 = self._all_bounds()
        m = 2.0 * max(x1 - x0, y1 - y0) + 300000.0
        new = QRectF(x0 - m, y0 - m, (x1 - x0) + 2 * m, (y1 - y0) + 2 * m)
        if new == self.sceneRect():
            return
        c = self.mapToScene(self.viewport().rect().center()) if self.viewport().width() > 0 else None
        self.setSceneRect(new)
        if c is not None:
            self.centerOn(c)

    # --- items -----------------------------------------------------------------------
    def _place_entry(self, l, e: _Entry) -> None:
        t = qtransform(l.matrix)
        e.paper.setTransform(t)
        e.image.setTransform(t)
        e.top.setTransform(t)

    def _layout_items(self) -> None:
        p = self.project
        mode = self._mode
        if p is None:
            return
        self.world.setTransform(qtransform(p.output_frame()) if mode == "finish" else QTransform())
        S = QPainter.CompositionMode
        for i, l in enumerate(p.layers):
            e = self._items.get(l.id)
            if e is None:
                continue
            e.paper.setZValue(-1)
            e.image.setZValue(i)
            self._place_entry(l, e)
            tint = None
            comp = S.CompositionMode_SourceOver
            paper = False
            opacity = 1.0
            two_pass = False
            if mode == "crop":
                is_sel = l.id == self._selected
                vis = l.visible or is_sel
                e.image.set_clip_to_crop(not is_sel)
                if is_sel:
                    # pass 1: whole image, see-through; pass 2 (`top`): the crop, opaque
                    two_pass = True
                    opacity = CROP_OUTSIDE_OPACITY
                    e.image.setZValue(9999)
                    e.top.setZValue(10000)
                else:
                    opacity = self._crop_ctx_opacity
            else:
                vis = l.visible
                e.image.set_clip_to_crop(True)
                if mode == "align" and self._overlay == "color":
                    comp = S.CompositionMode_Multiply
                    paper = True
                    if l.id == self._selected:
                        tint = QColor(COLORS["overlay_mov_red"])
                    elif l.id == self._target:
                        tint = QColor(COLORS["overlay_ref_cyan"])
                    else:
                        tint = GRAY_TINT
                elif mode == "finish":
                    comp = S.CompositionMode_Darken
                    paper = True
            e.image.set_tint(tint)
            e.image.set_composition(comp)
            e.image.setOpacity(opacity)
            e.image.setVisible(vis)
            e.top.setVisible(vis and two_pass)
            e.paper.setVisible(vis and paper)
            e.paper.invalidate()
            e.image.invalidate()
            e.top.invalidate()

    # --- tools -----------------------------------------------------------------------
    def _configure_tools(self) -> None:
        if self._mode == "align":
            tools = [("move", "move", tr("Move sheet – drag (Shift = straight)")),
                     ("rotate", "rotate", tr("Rotate sheet around the pivot – drag (Shift = fine)")),
                     ("pivot", "pivot", tr("Set pivot – click (Alt+click in any tool)")),
                     ("hand", "hand", tr("Pan (or hold Space)"))]
            default = "move"
        elif self._mode == "finish":
            tools = [("crop", "crop", tr("Crop frame – drag the frame or its handles")),
                     ("straighten", "straighten", tr("Straighten – click two points on a straight line")),
                     ("hand", "hand", tr("Pan (or hold Space)"))]
            default = "crop"
        else:
            tools, default = [], ""
        self.palette.set_tools(tools)
        ids = [t[0] for t in tools]
        self._tool = self._tool if self._tool in ids else default
        self.palette.set_current(self._tool)
        self._place_overlays()

    # --- view transform --------------------------------------------------------------
    def _set_view(self, center: QPointF | None, zoom: float) -> None:
        z = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        self.setTransform(QTransform.fromScale(z, z))
        self._zoom = z
        if center is not None:
            self.centerOn(center)
        self._after_view_change()

    def _zoom_at(self, new_zoom: float, anchor: QPointF | None) -> None:
        z = min(max(new_zoom, MIN_ZOOM), MAX_ZOOM)
        vc = QPointF(self.viewport().width() / 2.0, self.viewport().height() / 2.0)
        a = anchor if anchor is not None else vc
        p = self._p2s(a)
        c = QPointF(p.x() + (vc.x() - a.x()) / z, p.y() + (vc.y() - a.y()) / z)
        self._set_view(c, z)

    def _after_view_change(self) -> None:
        self.zoombar.set_zoom(self._zoom)
        if self._last_emitted_zoom != self._zoom:
            self._last_emitted_zoom = self._zoom
            self.zoomChanged.emit(self._zoom)
        if self._mode == "finish":
            self.schedule_preview()
        self.viewport().update()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        if self._mode == "finish":
            self.schedule_preview()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place_overlays()
        self._maybe_fit()
        if self._mode == "finish":
            self.schedule_preview()

    def _place_overlays(self) -> None:
        w, h = self.viewport().width(), self.viewport().height()
        self.zoombar.adjustSize()
        zb = self.zoombar
        zb.move(int((w - zb.width()) / 2), h - zb.height() - 16)
        self.palette.adjustSize()
        self.palette.move(16, 16)
        if self.hint.isVisibleTo(self.viewport()) or self.hint.text():
            avail = max(220, (w - zb.width()) // 2 - 32)
            self.hint.setWordWrap(False)
            nat = self.hint.sizeHint().width()
            self.hint.setWordWrap(True)
            fw = min(nat, avail)
            self.hint.setFixedWidth(fw)
            self.hint.setFixedHeight(self.hint.heightForWidth(fw))
            self.hint.move(16, h - self.hint.height() - 16)
            self.hint.raise_()

    # --- preview ---------------------------------------------------------------------
    def schedule_preview(self) -> None:
        if self._mode == "finish" and self.project is not None:
            self._preview_timer.start()

    def start_preview(self) -> None:
        """Start (now) a worker render of the visible part of the output rect."""
        self._preview_timer.stop()
        p = self.project
        if self._mode != "finish" or p is None or not p.visible_layers():
            self.preview_item.set_result(None, QRectF(), 1.0)
            return
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        ox0, oy0, ox1, oy1 = (float(v) for v in p.output_rect())
        m = 0.08 * max(vis.width(), vis.height())
        x0, y0 = max(ox0, vis.left() - m), max(oy0, vis.top() - m)
        x1, y1 = min(ox1, vis.right() + m), min(oy1, vis.bottom() + m)
        if x1 - x0 < 1e-3 or y1 - y0 < 1e-3:
            return
        scale = min(self._zoom, 4.0)
        while (x1 - x0) * scale * (y1 - y0) * scale > 30e6:
            scale *= 0.8
        self._gen += 1
        job = _PreviewJob(self, self._gen, p, (x0, y0, x1, y1), scale)
        self._pool.start(job)

    def _on_preview_done(self, gen: int, arr, rect, scale: float) -> None:
        if gen != self._gen or self._mode != "finish":
            return
        h, w = arr.shape[:2]
        img = gray_qimage(arr)
        self.last_preview_error = None
        self.preview_item.set_result(img, QRectF(rect[0], rect[1], w / scale, h / scale), scale)
        self.viewport().update()
        self.previewReady.emit()

    def _on_preview_failed(self, gen: int, msg: str) -> None:
        self.last_preview_error = msg

    def shutdown(self) -> None:
        """Cancel and wait for background renders (call before destroying the view)."""
        self._gen += 1
        self._preview_timer.stop()
        self._pool.waitForDone(5000)

    def closeEvent(self, e) -> None:
        self.shutdown()
        super().closeEvent(e)

    # --- hit testing -----------------------------------------------------------------
    def _hit_layer(self, wp: QPointF):
        p = self.project
        if p is None:
            return None
        for l in reversed(p.layers):
            if not l.visible:
                continue
            try:
                x, y = G.apply_point(G.invert(l.matrix), wp.x(), wp.y())
            except np.linalg.LinAlgError:
                continue
            x0, y0, x1, y1 = l.crop
            if x0 <= x <= x1 and y0 <= y <= y1:
                return l
        return None

    def _is_locked(self, layer_id) -> bool:
        return layer_id in self._locked

    def _hand_active(self) -> bool:
        return self._space or (self._mode in ("align", "finish") and self._tool == "hand")

    # --- mouse -----------------------------------------------------------------------
    def _begin_pan(self, pos: QPointF) -> None:
        self._drag = {"kind": "pan", "last": QPointF(pos)}
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)

    def mousePressEvent(self, e) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = e.position()
        btn = e.button()
        if self._drag is not None:
            return
        if btn == Qt.MouseButton.MiddleButton or (btn == Qt.MouseButton.LeftButton and self._hand_active()):
            self._begin_pan(pos)
            e.accept()
            return
        if btn != Qt.MouseButton.LeftButton or self.project is None:
            e.ignore()
            return
        sp = self._p2s(pos)
        mode = self._mode
        mods = e.modifiers()
        if mode == "import":
            l = self._hit_layer(sp)
            if l is not None:
                self._selected = l.id
                self._layout_items()
                self.layerClicked.emit(l.id)
            else:
                self._begin_pan(pos)
        elif mode == "crop":
            l = self._selected_layer()
            h = self.crop_overlay.hit(pos) if l is not None else None
            if h is None:
                other = self._hit_layer(sp)
                if other is not None and other.id != self._selected:
                    self.layerClicked.emit(other.id)
                else:
                    self._begin_pan(pos)
            else:
                self.crop_overlay.begin(h, sp)
                self._drag = {"kind": "crop", "layer": l, "old": tuple(l.crop)}
        elif mode == "align":
            self._press_align(sp, pos, mods)
        elif mode == "finish":
            if self._tool == "straighten":
                hit = self._spt_hit(pos)
                if hit is not None:
                    self._drag = {"kind": "spt", "i": hit}
                else:
                    self._drag = {"kind": "sclick", "press": QPointF(pos), "last": QPointF(pos),
                                  "sp": QPointF(sp), "panning": False}
            else:
                h = self.crop_frame.hit(pos)
                if h is None:
                    self._begin_pan(pos)
                else:
                    self.crop_frame.begin(h, sp)
                    self._drag = {"kind": "frame", "old": self.crop_frame.old_value}
        e.accept()
        self.viewport().update()

    def _press_align(self, sp: QPointF, pos: QPointF, mods) -> None:
        tool = self._tool
        if tool == "pivot" or (mods & Qt.KeyboardModifier.AltModifier):
            self._pivot = (sp.x(), sp.y())
            self.pivotChanged.emit(sp.x(), sp.y())
            return
        hit = self._hit_layer(sp)
        if hit is not None:
            self._selected = hit.id
            self._layout_items()
            self.layerClicked.emit(hit.id)
            if self._selected != hit.id:      # owner took another decision
                return
        layer = self._selected_layer()
        if layer is None or self._is_locked(layer.id) or not layer.visible:
            if hit is None:
                self._begin_pan(pos)
            return
        if tool == "move":
            self._drag = {"kind": "move", "layer": layer, "old": layer.matrix.copy(), "p0": QPointF(sp)}
        elif tool == "rotate":
            if self._pivot is None:
                c = layer.crop_center_world()
                self._pivot = c
                self.pivotChanged.emit(c[0], c[1])
            pv = self._pivot
            a = math.degrees(math.atan2(sp.y() - pv[1], sp.x() - pv[0]))
            self._drag = {"kind": "rotate", "layer": layer, "old": layer.matrix.copy(), "a": a,
                          "total": 0.0, "pivot": pv, "cursor": QPointF(sp)}

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        sp = self._p2s(pos)
        self._emit_cursor(sp)
        d = self._drag
        if d is None:
            self._update_cursor(pos)
            e.accept()
            return
        k = d["kind"]
        if k == "sclick":
            if not d["panning"] and (abs(pos.x() - d["press"].x()) + abs(pos.y() - d["press"].y())) > 5:
                d["panning"] = True
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            if d["panning"]:
                last = d["last"]
                dx, dy = int(round(pos.x() - last.x())), int(round(pos.y() - last.y()))
                self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - dx)
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - dy)
                d["last"] = QPointF(pos)
            e.accept()
            return
        if k == "spt":
            self._spts[d["i"]] = self._scene_to_world(sp)
            self.straightenPointsChanged.emit(len(self._spts))
            self.viewport().update()
            e.accept()
            return
        if k == "pan":
            last = d["last"]
            dx, dy = int(round(pos.x() - last.x())), int(round(pos.y() - last.y()))
            if dx or dy:
                hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
                hb.setValue(hb.value() - dx)
                vb.setValue(vb.value() - dy)
                d["last"] = QPointF(last.x() + dx, last.y() + dy)
        elif k == "move":
            dx, dy = sp.x() - d["p0"].x(), sp.y() - d["p0"].y()
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if abs(dx) >= abs(dy):
                    dy = 0.0
                else:
                    dx = 0.0
            l = d["layer"]
            l.matrix = G.translate(dx, dy) @ d["old"]
            self._live_layer(l)
        elif k == "rotate":
            pv = d["pivot"]
            a = math.degrees(math.atan2(sp.y() - pv[1], sp.x() - pv[0]))
            f = 0.1 if (e.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1.0
            d["total"] += _wrap180(a - d["a"]) * f
            d["a"] = a
            d["cursor"] = QPointF(sp)
            l = d["layer"]
            l.matrix = G.rotate_about(d["total"], pv[0], pv[1]) @ d["old"]
            self._live_layer(l)
        elif k == "crop":
            if self.crop_overlay.drag(sp):
                en = self._items.get(d["layer"].id)
                if en is not None:
                    en.top.invalidate()
                self.liveChanged.emit()
        elif k == "frame":
            if self.crop_frame.drag(sp):
                self.liveChanged.emit()
                self.schedule_preview()
        elif k == "line":
            d["p1"] = QPointF(sp)
        e.accept()
        self.viewport().update()

    def _live_layer(self, l) -> None:
        en = self._items.get(l.id)
        if en is not None:
            self._place_entry(l, en)
        self.liveChanged.emit()

    def mouseReleaseEvent(self, e) -> None:
        d = self._drag
        if d is None:
            e.ignore()
            return
        self._drag = None
        k = d["kind"]
        if k in ("move", "rotate"):
            l = d["layer"]
            if not np.allclose(l.matrix, d["old"], atol=1e-12, rtol=0):
                self.transformEdited.emit(l.id, d["old"], l.matrix.copy())
            self._update_scene_rect()
        elif k == "crop":
            self.crop_overlay.end()
            l = d["layer"]
            if tuple(l.crop) != d["old"]:
                self.cropEdited.emit(l.id, d["old"], tuple(l.crop))
        elif k == "frame":
            self.crop_frame.end()
            new = self.project.output_crop
            old = d["old"]
            if new is not None and (old is None or tuple(new) != tuple(old)):
                self.outputCropEdited.emit(old, tuple(new))
            self._update_scene_rect()
            self.schedule_preview()
        elif k == "sclick":
            if not d["panning"]:
                if len(self._spts) >= 2:
                    self._spts = []
                self._spts.append(self._scene_to_world(d["sp"]))
                self.straightenPointsChanged.emit(len(self._spts))
        elif k == "spt":
            self.straightenPointsChanged.emit(len(self._spts))
        e.accept()
        self._update_cursor(e.position())
        self.viewport().update()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.project is not None:
            sp = self._p2s(e.position())
            empty = False
            if self._mode in ("import", "align"):
                empty = self._hit_layer(sp) is None
            elif self._mode == "crop":
                l = self._selected_layer()
                empty = l is None or (self._hit_layer(sp) is None
                                      and not rectf(l.full_rect()).contains(
                                          QPointF(*G.apply_point(G.invert(l.matrix), sp.x(), sp.y()))))
            elif self._mode == "finish":
                empty = not rectf(self.project.output_rect()).contains(sp)
            if empty:
                self.fit_all()
                e.accept()
                return
        e.accept()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta().y()
        if d == 0:
            d = e.pixelDelta().y() * 1.6
        if d == 0:
            e.ignore()
            return
        self._zoom_at(self._zoom * (1.0015 ** d), e.position())
        e.accept()

    def _emit_cursor(self, sp: QPointF) -> None:
        if self.project is None:
            return
        self.cursorMoved.emit(sp.x(), sp.y())
        if self._mode == "finish":
            r = self.project.output_rect()
            self.cursorMoved.emit(sp.x() - r[0], sp.y() - r[1])

    # --- keys ------------------------------------------------------------------------
    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Space:
            if not e.isAutoRepeat() and not self._space:
                self._space = True
                self._update_cursor(None)
            e.accept()
            return
        e.ignore()

    def keyReleaseEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Space:
            if not e.isAutoRepeat():
                self._space = False
                self._update_cursor(None)
            e.accept()
            return
        e.ignore()

    def focusOutEvent(self, e) -> None:
        self._space = False
        super().focusOutEvent(e)

    # --- cursor ----------------------------------------------------------------------
    def _update_cursor(self, pos: QPointF | None) -> None:
        if self._drag is not None:
            return
        vp = self.viewport()
        if pos is None:
            pos = QPointF(vp.mapFromGlobal(QCursor.pos()))
        C = Qt.CursorShape
        shape = C.ArrowCursor
        if self.project is None:
            pass
        elif self._hand_active():
            shape = C.OpenHandCursor
        elif self._mode == "crop":
            if self._selected_layer() is not None:
                h = self.crop_overlay.hit(pos)
                shape = _HANDLE_CURSORS.get(h, C.ArrowCursor)
                if h is None:
                    o = self._hit_layer(self._p2s(pos))
                    if o is not None and o.id != self._selected:
                        shape = C.PointingHandCursor
        elif self._mode == "import":
            if self._hit_layer(self._p2s(pos)) is not None:
                shape = C.PointingHandCursor
        elif self._mode == "align":
            if self._tool == "pivot":
                shape = C.CrossCursor
            else:
                hit = self._hit_layer(self._p2s(pos))
                if hit is not None and self._is_locked(hit.id):
                    shape = C.ForbiddenCursor
                elif self._tool == "move":
                    shape = C.SizeAllCursor if hit is not None else C.ArrowCursor
                elif self._tool == "rotate":
                    shape = C.CrossCursor
        elif self._mode == "finish":
            if self._tool == "straighten":
                shape = C.SizeAllCursor if self._spt_hit(pos) is not None else C.CrossCursor
            else:
                shape = _HANDLE_CURSORS.get(self.crop_frame.hit(pos), C.ArrowCursor)
        vp.setCursor(shape)

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)

    # =========================================================================== painting
    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, self._bg)
        z = self._zoom
        fade = min(max((z - 0.012) / 0.05, 0.0), 1.0)
        if fade <= 0:
            return
        step = 100.0
        while step * z < 30:
            step *= 2
        x0 = math.floor(rect.left() / step) * step
        y0 = math.floor(rect.top() / step) * step
        nx = int((rect.right() - x0) / step) + 2
        ny = int((rect.bottom() - y0) / step) + 2
        if nx * ny > 8000:
            return
        pts = QPolygonF()
        for i in range(nx):
            for j in range(ny):
                pts.append(QPointF(x0 + i * step, y0 + j * step))
        pen = QPen(_col("canvas_dot", int(_col("canvas_dot").alpha() * fade)), 2.0)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPoints(pts)

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        if self.project is None:
            return
        t = self.viewportTransform()
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            mode = self._mode
            if mode in ("import", "align"):
                self._paint_world_overlays(painter, t)
            elif mode == "crop":
                if self._selected_layer() is not None:
                    sl = self._selected_layer()
                    full = QPolygonF([t.map(QPointF(float(x), float(y))) for x, y in
                                      G.apply(sl.matrix, G.rect_corners(sl.full_rect()))])
                    painter.setPen(QPen(_col("outline_faint"), 1))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawPolygon(full)
                    self.crop_overlay.paint(painter)
            elif mode == "finish":
                if self._tool == "straighten":
                    self.crop_frame.paint(painter, handles=False)
                    self._paint_line(painter, t)
                else:
                    self.crop_frame.paint(painter, handles=self._tool == "crop", grid=True)
        finally:
            painter.restore()

    def _poly(self, t: QTransform, l) -> QPolygonF:
        return QPolygonF([t.map(QPointF(float(x), float(y))) for x, y in l.crop_corners_world()])

    def _paint_world_overlays(self, painter: QPainter, t: QTransform) -> None:
        p = self.project
        if self._mode == "align" and self._overlay == "color" and self._target is not None:
            tl = p.layer(self._target)
            if tl is not None and tl.visible and tl.id != self._selected:
                pen = QPen(_col("overlay_ref_cyan", 200), 1.2, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolygon(self._poly(t, tl))
        sl = self._selected_layer()
        if sl is not None and sl.visible:
            poly = self._poly(t, sl)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 110), 4.0))
            painter.drawPolygon(poly)
            painter.setPen(QPen(_col("accent_hover"), 2.0))
            painter.drawPolygon(poly)
        if self._mode != "align":
            return
        d = self._drag
        if self._pivot is not None:
            c = t.map(QPointF(*self._pivot))
            if d is not None and d["kind"] == "rotate":
                cur = t.map(d["cursor"])
                painter.setPen(QPen(_col("accent_hover"), 1.2, Qt.PenStyle.DashLine))
                painter.drawLine(c, cur)
                self._paint_angle_label(painter, cur, d["total"])
            self._paint_pivot(painter, c)

    @staticmethod
    def _paint_pivot(painter: QPainter, c: QPointF) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for color, w in ((QColor(0, 0, 0, 150), 4.0), (_col("accent_fg"), 1.8)):
            painter.setPen(QPen(color, w))
            painter.drawEllipse(c, 6.0, 6.0)
            painter.drawLine(QPointF(c.x() - 15, c.y()), QPointF(c.x() - 4, c.y()))
            painter.drawLine(QPointF(c.x() + 4, c.y()), QPointF(c.x() + 15, c.y()))
            painter.drawLine(QPointF(c.x(), c.y() - 15), QPointF(c.x(), c.y() - 4))
            painter.drawLine(QPointF(c.x(), c.y() + 4), QPointF(c.x(), c.y() + 15))

    def _paint_angle_label(self, painter: QPainter, at: QPointF, deg: float) -> None:
        txt = f"{signed(deg, 3)}°"
        fm = QFontMetrics(painter.font())
        w, h = fm.horizontalAdvance(txt) + 14, fm.height() + 6
        r = QRectF(at.x() + 16, at.y() + 16, w, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_col("label_bg"))
        painter.drawRoundedRect(r, 5, 5)
        painter.setPen(_col("label_text"))
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)

    # --- two-point straighten -----------------------------------------------------------
    def _scene_to_world(self, sp: QPointF) -> tuple:
        F = self.project.output_frame()
        return G.apply_point(G.invert(F), sp.x(), sp.y())

    def _world_to_scene(self, w) -> QPointF:
        x, y = G.apply_point(self.project.output_frame(), w[0], w[1])
        return QPointF(x, y)

    def _spt_hit(self, pos: QPointF):
        t = self.viewportTransform()
        for i, w in enumerate(self._spts):
            q = t.map(self._world_to_scene(w))
            if abs(q.x() - pos.x()) <= 9 and abs(q.y() - pos.y()) <= 9:
                return i
        return None

    def straighten_points(self) -> int:
        return len(self._spts)

    def straighten_angle(self):
        """Angle (deg, screen-clockwise) of the line through the two points in the current
        output frame, or None."""
        if len(self._spts) < 2 or self.project is None:
            return None
        a, b = self._world_to_scene(self._spts[0]), self._world_to_scene(self._spts[1])
        if math.hypot(b.x() - a.x(), b.y() - a.y()) < 1.0:
            return None
        return math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x()))

    def clear_straighten(self) -> None:
        self._spts = []
        self.straightenPointsChanged.emit(0)
        self.viewport().update()

    def _paint_line(self, painter: QPainter, t: QTransform) -> None:
        if not self._spts:
            return
        pts = [t.map(self._world_to_scene(w)) for w in self._spts]
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if len(pts) == 1:
            a = pts[0]
            painter.setPen(QPen(QColor(0, 0, 0, 130), 3.0))
            painter.drawLine(a + QPointF(-14, 0), a + QPointF(14, 0))
            painter.drawLine(a + QPointF(0, -14), a + QPointF(0, 14))
            painter.setPen(QPen(_col("accent_hover"), 1.5))
            painter.drawLine(a + QPointF(-14, 0), a + QPointF(14, 0))
            painter.drawLine(a + QPointF(0, -14), a + QPointF(0, 14))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.setBrush(_col("accent"))
            painter.drawEllipse(a, 4.5, 4.5)
            return
        a, b = pts[0], pts[1]
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 130), 4.0))
        painter.drawLine(a, b)
        painter.setPen(QPen(_col("accent_hover"), 2.0))
        painter.drawLine(a, b)
        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.setBrush(_col("accent"))
        for q in (a, b):
            painter.drawEllipse(q, 4.5, 4.5)
        ang = self.straighten_angle() or 0.0
        self._paint_angle_label(painter, b, ang)
