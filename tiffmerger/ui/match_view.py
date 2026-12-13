"""Point-matching split view: Target (left) | Moving (right), each in its own sheet-local coords.

The user clicks the same feature in both panes (>= 2 pairs).  Features:

* pending / completed numbered pairs, draggable markers, right-click deletes
* prediction (other pane auto-centres on the predicted spot, ghost marker, hover ghost)
* snap (template matching via ``align.refine_point``; Alt disables it for one click)
* loupe (circular magnifier sampling level-0 pixels, nearest neighbour)

Coordinates: pairs are ``src`` = moving *base* image coords, ``dst`` = target *image* coords
(see DESIGN.md).  Everything is continuous Qt-convention pixel coordinates.
"""
from __future__ import annotations

import logging
import math
import time

import numpy as np
from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QTransform)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsItem, QGraphicsLineItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

from ..core import align
from ..core.model import Layer
from ..i18n import num, tr
from . import icons
from .imageitem import LayerImageItem
from .qtutil import gray_qimage, rectf
from .theme import COLORS, add_shadow, qcolor

log = logging.getLogger("tiffmerger.match_view")

# Eight pair colours that read on white paper and are neither pure red nor cyan.
PAIR_COLORS = ["#e8590c", "#9c36b5", "#2b8a3e", "#e64980", "#1971c2", "#b08900", "#8d5524", "#5f3dc4"]
WARN_RESIDUAL = 2.5          # px
CLICK_SLOP = 4.0             # px of movement that turns a click into a pan
HIT_RADIUS = 11.0            # px, marker grab radius
LOUPE_DIAMETER = 180
Pt = tuple[float, float]


def pair_color(i: int) -> str:
    return PAIR_COLORS[i % len(PAIR_COLORS)]


# ---------------------------------------------------------------------------------------------
# marker painting (shared by scene items and the loupe)
# ---------------------------------------------------------------------------------------------
_RING = 9.0
_font_cache: dict[int, QFont] = {}


def paint_marker(p: QPainter, color: QColor, label: str = "", kind: str = "pair", warn: bool = False,
                 highlight: bool = False, pulse: float = 0.0) -> None:
    """Draw a marker centred on the painter origin.  kind: pair | pending | ghost | hover."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    halo = QColor(0, 0, 0, 120)
    col = QColor(color)
    if kind == "ghost":
        col.setAlphaF(0.85)
    if kind == "hover":
        arms = [(2.5, 8.5)]
        for w, c in ((3.2, halo), (1.2, col)):
            p.setPen(QPen(c, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                p.drawLine(QPointF(dx * arms[0][0], dy * arms[0][0]), QPointF(dx * arms[0][1], dy * arms[0][1]))
        p.restore()
        return
    r = _RING
    if highlight:
        r = _RING * (1.0 + 0.35 * pulse)
        glow = QColor(col)
        glow.setAlpha(60)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(0, 0), r + 7, r + 7)
        p.setBrush(Qt.BrushStyle.NoBrush)
    if warn:
        p.setPen(QPen(QColor(0, 0, 0, 120), 4.0))
        p.drawEllipse(QPointF(0, 0), r + 5, r + 5)
        p.setPen(QPen(QColor(COLORS["warning"]), 2.0))
        p.drawEllipse(QPointF(0, 0), r + 5, r + 5)
    ring_style = {"pair": Qt.PenStyle.SolidLine, "pending": Qt.PenStyle.CustomDashLine,
                  "ghost": Qt.PenStyle.CustomDashLine}[kind]
    for w, c, halo_pass in ((3.4, halo, True), (1.5 if kind == "pair" else 1.4, col, False)):
        pen = QPen(c, w, Qt.PenStyle.SolidLine if halo_pass else ring_style, Qt.PenCapStyle.FlatCap)
        if kind == "ghost" and not halo_pass:
            pen.setDashPattern([1.2, 2.2])
        elif kind == "pending" and not halo_pass:
            pen.setDashPattern([2.6, 1.8])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(0, 0), r, r)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if halo_pass:
                pen2 = QPen(c, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
            else:
                pen2 = QPen(c, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
            p.setPen(pen2)
            p.drawLine(QPointF(dx * 3.0, dy * 3.0), QPointF(dx * (r + 6), dy * (r + 6)))
    if label and kind != "ghost":
        f = _font_cache.get(0)
        if f is None:
            f = QFont(p.font())
            f.setPixelSize(10)
            f.setBold(True)
            _font_cache[0] = f
        p.setFont(f)
        tw = QFontMetricsF(f).horizontalAdvance(label)
        w, h = max(15.0, tw + 9.0), 15.0
        cx, cy = r * 0.72 + w / 2 + 1.5, -(r * 0.72 + h / 2 + 1.5)
        rect = QRectF(cx - w / 2, cy - h / 2, w, h)
        fill = QColor(col)
        if kind == "pending":
            fill.setAlpha(215)
        p.setPen(QPen(QColor(0, 0, 0, 130), 1.0))
        p.setBrush(fill)
        p.drawRoundedRect(rect, h / 2, h / 2)
        p.setPen(QColor("#ffffff"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
    p.restore()


class MarkerItem(QGraphicsItem):
    """Constant-screen-size marker; the item origin is the exact point."""

    def __init__(self, color: str, label: str = "", kind: str = "pair", index: int = -1):
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.color = QColor(color)
        self.label = label
        self.kind = kind
        self.index = index          # pair index, -1 = pending, -2 = ghost / hover
        self.warn = False
        self.highlight = False
        self.pulse = 0.0

    def boundingRect(self) -> QRectF:
        return QRectF(-36, -40, 84, 84)

    def paint(self, painter, option, widget=None) -> None:
        paint_marker(painter, self.color, self.label, self.kind, self.warn, self.highlight, self.pulse)


class DimItem(QGraphicsItem):
    """Dims the sheet outside its crop and outlines the sheet."""

    def __init__(self, layer: Layer, base_coords: bool):
        super().__init__()
        self.layer = layer
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:
        return rectf(self.layer.full_rect()).adjusted(-2, -2, 2, 2)

    def paint(self, painter, option, widget=None) -> None:
        full = rectf(self.layer.full_rect())
        crop = rectf(self.layer.crop).intersected(full)
        if crop != full:
            path = QPainterPath()
            path.addRect(full)
            path.addRect(crop)
            path.setFillRule(Qt.FillRule.OddEvenFill)
            painter.fillPath(path, qcolor("pane_dim"))
            pen = QPen(qcolor("guide_line"), 1.0, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(crop)
        pen = QPen(qcolor("outline_faint"), 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(full)


# ---------------------------------------------------------------------------------------------
# one pane's view
# ---------------------------------------------------------------------------------------------
class PaneView(QGraphicsView):
    clicked = Signal(QPointF, bool)          # scene point, alt held
    markerMoved = Signal(int, QPointF)       # index (-1 = pending), new scene point
    markerReleased = Signal(int, bool)       # index, moved?
    markerDeleted = Signal(int)
    hovered = Signal(object)                 # QPointF | None
    doubleClicked = Signal(QPointF)
    escapePressed = Signal()
    viewChanged = Signal()

    def __init__(self, side: str, color: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.side = side
        self.accent = QColor(color)
        self.layer: Layer | None = None
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setObjectName("Canvas")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setBackgroundBrush(QColor(COLORS["canvas_bg"]))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.setMinimumSize(120, 120)
        # items
        self._image: LayerImageItem | None = None
        self._dim: DimItem | None = None
        self._pair_items: list[MarkerItem] = []
        self._pending_item: MarkerItem | None = None
        self._ghost_item: MarkerItem | None = None
        self._hover_item: MarkerItem | None = None
        self._fx: list = []        # (animation, item)
        # interaction state
        self._mode: str | None = None      # None | click | pan | drag
        self._space = False
        self._press = QPointF()
        self._last = QPointF()
        self._press_alt = False
        self._drag_item: MarkerItem | None = None
        self._drag_off = QPointF()
        self._drag_moved = False
        self._anim: QVariantAnimation | None = None
        self._auto_rect: tuple | None = None
        self._fit_zoom = 1.0
        # loupe
        self._loupe_on = True
        self._cursor: QPointF | None = None
        self._loupe_patch = None
        self._loupe_bbox = QRect()
        # zoom readout
        self._bar = QFrame(self.viewport())
        self._bar.setObjectName("FloatingBar")
        self._bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(self._bar)
        lay.setContentsMargins(8, 3, 8, 3)
        self._zoom_label = QLabel("100 %")
        self._zoom_label.setObjectName("ZoomLabel")
        lay.addWidget(self._zoom_label)
        add_shadow(self._bar, blur=16, dy=2, alpha=120)
        self._bar.show()

    # ------------------------------------------------------------------ content
    def set_layer(self, layer: Layer | None, use_base: bool) -> None:
        self._stop_anim()
        self._clear_fx()
        self._scene.clear()
        self._pair_items, self._pending_item, self._ghost_item, self._hover_item = [], None, None, None
        self._image = self._dim = None
        self.layer = layer
        self._loupe_patch = None
        if layer is None:
            return
        full = layer.full_rect()
        m = 4 * max(full[2], full[3])
        self._scene.setSceneRect(full[0] - m, full[1] - m, full[2] - full[0] + 2 * m, full[3] - full[1] + 2 * m)
        self._image = LayerImageItem(layer, use_base=use_base, clip_to_crop=False)
        self._image.setZValue(0)
        self._scene.addItem(self._image)
        self._dim = DimItem(layer, use_base)
        self._dim.setZValue(1)
        self._scene.addItem(self._dim)
        self.fit(auto=True)

    def _level0(self) -> np.ndarray | None:
        if self.layer is None or self._image is None:
            return None
        return self.layer.base_image() if self._image.use_base else self.layer.image()

    # ------------------------------------------------------------------ view helpers
    def zoom(self) -> float:
        """Logical view px per scene unit."""
        return self.transform().m11()

    def zoom_device(self) -> float:
        return self.zoom() * self.devicePixelRatioF()

    def center_scene(self) -> QPointF:
        vp = self.viewport()
        return self.mapToScene(QPoint(vp.width() // 2, vp.height() // 2)) + \
            QPointF((vp.width() % 2) / 2.0, (vp.height() % 2) / 2.0)

    def scene_to_view(self, pt) -> QPointF:
        return self.viewportTransform().map(QPointF(pt[0], pt[1]) if not isinstance(pt, QPointF) else pt)

    def view_to_scene(self, pos) -> QPointF:
        inv, ok = self.viewportTransform().inverted()
        return inv.map(QPointF(pos))

    def _zoom_limits(self) -> tuple[float, float]:
        dpr = self.devicePixelRatioF()
        return self._fit_zoom * 0.35, max(64.0 / dpr, self._fit_zoom)

    def _compute_fit_zoom(self) -> None:
        if self.layer is None:
            return
        x0, y0, x1, y1 = self.layer.full_rect()
        vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
        self._fit_zoom = min(vw / max(1.0, x1 - x0), vh / max(1.0, y1 - y0)) * 0.96

    def set_view(self, center: QPointF, zoom: float, auto: bool = False) -> None:
        zmin, zmax = self._zoom_limits()
        zoom = min(max(zoom, zmin), zmax)
        self._stop_anim()
        if not auto:
            self._auto_rect = None
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self.centerOn(center)
        self._after_view_change()

    def _after_view_change(self) -> None:
        self._zoom_label.setText(f"{num(self.zoom_device() * 100, 0)} %")
        self._bar.adjustSize()
        self._place_bar()
        self._update_loupe()
        self.viewChanged.emit()

    def _place_bar(self) -> None:
        vp = self.viewport()
        self._bar.move(vp.width() - self._bar.width() - 10, vp.height() - self._bar.height() - 10)

    def fit_rect(self, rect: tuple, margin: float = 0.95, auto: bool = True) -> None:
        """Show `rect` (x0, y0, x1, y1) fully; kept fitted across resizes until the user interacts."""
        self._stop_anim()
        self._auto_rect = (tuple(rect), margin) if auto else None
        self._apply_auto()

    def _apply_auto(self) -> None:
        if self._auto_rect is None or self.layer is None:
            return
        (x0, y0, x1, y1), margin = self._auto_rect
        self._compute_fit_zoom()
        vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
        z = min(vw / max(1.0, x1 - x0), vh / max(1.0, y1 - y0)) * margin
        keep = self._auto_rect
        self.set_view(QPointF((x0 + x1) / 2, (y0 + y1) / 2), z, auto=True)
        self._auto_rect = keep

    def fit(self, auto: bool = True) -> None:
        if self.layer is not None:
            self.fit_rect(self.layer.full_rect(), 0.96, auto)

    def animate_center(self, pt: QPointF, ms: int = 150) -> None:
        """Smoothly move the view centre to `pt`, keeping the zoom."""
        self._stop_anim()
        self._auto_rect = None
        start = self.center_scene()
        if not self.isVisible() or ms <= 0 or (start - pt).manhattanLength() * self.zoom() < 0.5:
            self.centerOn(pt)
            self._after_view_change()
            return
        a = QVariantAnimation(self)
        a.setDuration(ms)
        a.setStartValue(start)
        a.setEndValue(QPointF(pt))
        a.setEasingCurve(QEasingCurve.Type.OutCubic)
        a.valueChanged.connect(self._anim_step)
        a.finished.connect(self._anim_done)
        self._anim = a
        a.start()

    def _anim_step(self, v) -> None:
        self.centerOn(v)
        self._after_view_change()

    def _anim_done(self) -> None:
        self._anim = None

    def _stop_anim(self) -> None:
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

    def finish_animations(self) -> None:
        if self._anim is not None:
            end = self._anim.endValue()
            self._stop_anim()
            self.centerOn(end)
            self._after_view_change()

    def resizeEvent(self, e) -> None:
        keep = self.center_scene() if self._auto_rect is None else None
        super().resizeEvent(e)
        self._compute_fit_zoom()
        if self._auto_rect is not None:
            self._apply_auto()
        elif keep is not None and self.layer is not None:
            self.centerOn(keep)
            self._after_view_change()
        self._place_bar()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._compute_fit_zoom()
        self._apply_auto()

    # ------------------------------------------------------------------ markers
    def set_markers(self, pairs: list, pending, ghost, highlight: int | None, residuals) -> None:
        """pairs: [(pt, color, label)], pending/ghost: (pt, color, label) | None."""
        for it in self._pair_items:
            self._scene.removeItem(it)
        for it in (self._pending_item, self._ghost_item):
            if it is not None:
                self._scene.removeItem(it)
        self._pair_items, self._pending_item, self._ghost_item = [], None, None
        for i, (pt, color, label) in enumerate(pairs):
            it = MarkerItem(color, label, "pair", i)
            it.setPos(pt[0], pt[1])
            it.setZValue(10 + i)
            it.highlight = highlight == i
            it.warn = bool(residuals is not None and i < len(residuals) and residuals[i] > WARN_RESIDUAL)
            self._scene.addItem(it)
            self._pair_items.append(it)
        if pending is not None:
            pt, color, label = pending
            it = MarkerItem(color, label, "pending", -1)
            it.setPos(pt[0], pt[1])
            it.setZValue(50)
            self._scene.addItem(it)
            self._pending_item = it
        if ghost is not None:
            pt, color, label = ghost
            it = MarkerItem(color, label, "ghost", -2)
            it.setPos(pt[0], pt[1])
            it.setZValue(40)
            self._scene.addItem(it)
            self._ghost_item = it
        self.viewport().update()

    def set_hover_ghost(self, pt: Pt | None) -> None:
        if pt is None:
            if self._hover_item is not None:
                self._scene.removeItem(self._hover_item)
                self._hover_item = None
                self.viewport().update()
            return
        if self._hover_item is None:
            self._hover_item = MarkerItem("#f2f4f8", "", "hover", -2)
            self._hover_item.setZValue(45)
            self._scene.addItem(self._hover_item)
        self._hover_item.setPos(pt[0], pt[1])
        self.viewport().update()

    def set_pulse(self, v: float) -> None:
        for it in self._pair_items:
            if it.highlight:
                it.pulse = v
                it.update()
        self._update_loupe()

    def marker_view_pos(self, index: int) -> QPointF:
        it = self._pending_item if index < 0 else self._pair_items[index]
        return self.scene_to_view(it.pos())

    def show_snap_line(self, p0: Pt, p1: Pt, color: str) -> None:
        line = QGraphicsLineItem(p0[0], p0[1], p1[0], p1[1])
        pen = QPen(QColor(color), 2.0)
        pen.setCosmetic(True)
        line.setPen(pen)
        line.setZValue(30)
        self._scene.addItem(line)
        a = QVariantAnimation(self)
        a.setDuration(1500)
        a.setStartValue(0.0)
        a.setEndValue(1.0)

        def step(t, line=line):
            line.setOpacity(1.0 if t < 0.35 else max(0.0, 1.0 - (t - 0.35) / 0.65))

        def done(a=a, line=line):
            self._fx[:] = [f for f in self._fx if f[0] is not a]
            if line.scene() is not None:
                self._scene.removeItem(line)
            a.deleteLater()

        a.valueChanged.connect(step)
        a.finished.connect(done)
        self._fx.append((a, line))
        a.start()

    def _clear_fx(self) -> None:
        for a, _line in self._fx:
            a.stop()
            a.deleteLater()
        self._fx.clear()

    # ------------------------------------------------------------------ input
    def _hit(self, pos: QPointF) -> MarkerItem | None:
        best, bd = None, HIT_RADIUS
        cands = list(self._pair_items) + ([self._pending_item] if self._pending_item else [])
        for it in cands:
            vp = self.scene_to_view(it.pos())
            d = math.hypot(vp.x() - pos.x(), vp.y() - pos.y())
            if d <= bd:
                best, bd = it, d
        return best

    def _update_cursor(self, pos: QPointF | None = None) -> None:
        c = Qt.CursorShape.CrossCursor
        if self._mode == "pan":
            c = Qt.CursorShape.ClosedHandCursor
        elif self._mode == "drag":
            c = Qt.CursorShape.SizeAllCursor
        elif self._space:
            c = Qt.CursorShape.OpenHandCursor
        elif pos is not None and self._hit(pos) is not None:
            c = Qt.CursorShape.SizeAllCursor
        self.viewport().setCursor(c)

    def mousePressEvent(self, e) -> None:
        if self.layer is None:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._stop_anim()
        pos = e.position()
        self._press, self._last = QPointF(pos), QPointF(pos)
        self._press_alt = bool(e.modifiers() & Qt.KeyboardModifier.AltModifier)
        b = e.button()
        if b == Qt.MouseButton.MiddleButton or (b == Qt.MouseButton.LeftButton and self._space):
            self._begin_pan()
        elif b == Qt.MouseButton.LeftButton:
            hit = self._hit(pos)
            if hit is not None:
                self._mode = "drag"
                self._drag_item = hit
                self._drag_off = hit.pos() - self.view_to_scene(pos)
                self._drag_moved = False
                self.hovered.emit(None)
            else:
                self._mode = "click"
        elif b == Qt.MouseButton.RightButton:
            hit = self._hit(pos)
            if hit is not None:
                self.markerDeleted.emit(hit.index)
        self._update_cursor(pos)
        self._update_loupe()
        e.accept()

    def _begin_pan(self) -> None:
        self._mode = "pan"
        self._auto_rect = None
        self.hovered.emit(None)

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        self._cursor = QPointF(pos)
        if self._mode == "click" and math.hypot(pos.x() - self._press.x(), pos.y() - self._press.y()) >= CLICK_SLOP:
            self._begin_pan()
            self._last = QPointF(self._press)
        if self._mode == "pan":
            d = pos - self._last
            self._last = QPointF(pos)
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(h.value() - int(round(d.x())))
            v.setValue(v.value() - int(round(d.y())))
            self._after_view_change()
        elif self._mode == "drag" and self._drag_item is not None:
            pt = self.view_to_scene(pos) + self._drag_off
            if self.layer is not None:
                x0, y0, x1, y1 = self.layer.full_rect()
                pt = QPointF(min(max(pt.x(), x0), x1), min(max(pt.y(), y0), y1))
            self._drag_item.setPos(pt)
            self._drag_moved = True
            self.markerMoved.emit(self._drag_item.index, pt)
            self._update_loupe()
        elif self._mode is None:
            self.hovered.emit(self.view_to_scene(pos))
            self._update_loupe()
        self._update_cursor(pos)
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        mode = self._mode
        self._mode = None
        if mode == "click" and e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.view_to_scene(self._press), self._press_alt)
        elif mode == "drag" and self._drag_item is not None:
            idx, moved = self._drag_item.index, self._drag_moved
            self._drag_item = None
            self.markerReleased.emit(idx, moved)
        self._cursor = QPointF(e.position())
        self._update_cursor(e.position())
        self._update_loupe()
        if mode is not None:
            self.hovered.emit(self.view_to_scene(e.position()))
        e.accept()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.layer is not None and self._hit(e.position()) is None:
            self.doubleClicked.emit(self.view_to_scene(e.position()))
        e.accept()

    def wheelEvent(self, e) -> None:
        if self.layer is None:
            return
        steps = e.angleDelta().y() / 120.0
        if steps == 0:
            return
        self._stop_anim()
        self._auto_rect = None
        pos = e.position()
        p1 = self.view_to_scene(pos)
        zmin, zmax = self._zoom_limits()
        z = min(max(self.zoom() * (1.2 ** steps), zmin), zmax)
        self.setTransform(QTransform.fromScale(z, z))
        p2 = self.view_to_scene(pos)
        self.centerOn(self.center_scene() + (p1 - p2))
        self._cursor = QPointF(pos)
        self._after_view_change()
        if self._mode is None:
            self.hovered.emit(self.view_to_scene(pos))
        e.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._space = True
            self._update_cursor(self._cursor)
            e.accept()
        elif e.key() == Qt.Key.Key_Escape:
            self.escapePressed.emit()
            e.ignore()
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._space = False
            self._update_cursor(self._cursor)
            e.accept()
        else:
            super().keyReleaseEvent(e)

    def enterEvent(self, e) -> None:
        super().enterEvent(e)

    def viewportEvent(self, e) -> bool:
        t = e.type()
        if t == QEvent.Type.Leave:
            self._cursor = None
            self._update_loupe()
            self.hovered.emit(None)
        elif t == QEvent.Type.Enter and self._cursor is None:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        return super().viewportEvent(e)

    # ------------------------------------------------------------------ loupe
    def set_loupe_enabled(self, on: bool) -> None:
        self._loupe_on = on
        self._update_loupe()

    def loupe_enabled(self) -> bool:
        return self._loupe_on

    def loupe_visible(self) -> bool:
        return self._loupe_patch is not None

    def _loupe_center(self, cur: QPointF) -> QPointF:
        d = LOUPE_DIAMETER
        off = d / 2 + 18
        vp = self.viewport()
        cx, cy = cur.x() + off, cur.y() - off
        if cx + d / 2 + 4 > vp.width():
            cx = cur.x() - off
        if cy - d / 2 - 4 < 0:
            cy = cur.y() + off
        cx = min(max(cx, d / 2 + 4), max(d / 2 + 4, vp.width() - d / 2 - 4))
        cy = min(max(cy, d / 2 + 4), max(d / 2 + 4, vp.height() - d / 2 - 4))
        return QPointF(cx, cy)

    def _update_loupe(self) -> None:
        old = self._loupe_bbox
        img = self._level0()
        show = (self._loupe_on and self._cursor is not None and img is not None and self._mode in (None, "drag")
                and self.viewport().rect().contains(self._cursor.toPoint()))
        if not show:
            self._loupe_patch = None
            self._loupe_bbox = QRect()
            if not old.isNull():
                self.viewport().update(old)
            return
        dpr = self.devicePixelRatioF()
        z = self.zoom()
        mag = min(max(6.0 * z, 1.0 / dpr), max(48.0, z))        # logical px per source px
        half = (LOUPE_DIAMETER / 2) / mag
        s = self.view_to_scene(self._cursor)
        h, w = img.shape[:2]
        x0, y0 = int(math.floor(s.x() - half)) - 1, int(math.floor(s.y() - half)) - 1
        x1, y1 = int(math.ceil(s.x() + half)) + 1, int(math.ceil(s.y() + half)) + 1
        arr = np.full((y1 - y0, x1 - x0), 13, np.uint8)
        sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if sx1 > sx0 and sy1 > sy0:
            arr[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = img[sy0:sy1, sx0:sx1]
        self._loupe_patch = (gray_qimage(arr), x0, y0, s, mag)
        c = self._loupe_center(self._cursor)
        r = LOUPE_DIAMETER / 2 + 14
        self._loupe_bbox = QRect(int(c.x() - r), int(c.y() - r), int(2 * r), int(2 * r))
        self.viewport().update(old.united(self._loupe_bbox) if not old.isNull() else self._loupe_bbox)

    def drawForeground(self, painter: QPainter, rect) -> None:
        patch = self._loupe_patch
        if patch is None or self._cursor is None:
            return
        qimg, x0, y0, s, mag = patch
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._loupe_center(self._cursor)
        R = LOUPE_DIAMETER / 2
        # soft shadow
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(8, 0, -1):
            painter.setBrush(QColor(0, 0, 0, 14))
            painter.drawEllipse(c + QPointF(0, 3), R + i * 1.6, R + i * 1.6)
        path = QPainterPath()
        path.addEllipse(c, R, R)
        painter.save()
        painter.setClipPath(path, Qt.ClipOperation.IntersectClip)
        painter.fillRect(QRectF(c.x() - R, c.y() - R, 2 * R, 2 * R), QColor(COLORS["canvas_bg"]))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(QRectF(c.x() + (x0 - s.x()) * mag, c.y() + (y0 - s.y()) * mag,
                                 qimg.width() * mag, qimg.height() * mag), qimg)
        # markers inside the loupe
        items = list(self._pair_items) + [i for i in (self._pending_item, self._ghost_item, self._hover_item) if i]
        for it in sorted(items, key=lambda i: i.zValue()):
            lp = c + (it.pos() - s) * mag
            if (lp - c).manhattanLength() > R + 40:
                continue
            painter.save()
            painter.translate(lp)
            paint_marker(painter, it.color, it.label, it.kind, it.warn, it.highlight, it.pulse)
            painter.restore()
        # crosshair
        for w_, col in ((3.0, QColor(0, 0, 0, 130)), (1.0, QColor(self.accent))):
            painter.setPen(QPen(col, w_, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                painter.drawLine(c + QPointF(dx * 7, dy * 7), c + QPointF(dx * (R - 4), dy * (R - 4)))
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 160), 5.0))
        painter.drawEllipse(c, R, R)
        painter.setPen(QPen(self.accent, 2.0))
        painter.drawEllipse(c, R, R)
        painter.restore()


# ---------------------------------------------------------------------------------------------
# header / pane container
# ---------------------------------------------------------------------------------------------
class _Dot(QWidget):
    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._c = QColor(color)
        self.setFixedSize(10, 10)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._c)
        p.drawEllipse(QRectF(1, 1, 8, 8))


class _Pane(QWidget):
    def __init__(self, side: str, color: str, title: str, parent=None):
        super().__init__(parent)
        self.side, self._title = side, title
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QFrame()
        head.setObjectName("MatchPaneHeader")
        head.setFixedHeight(34)
        head.setStyleSheet(f"QFrame#MatchPaneHeader {{ background: {COLORS['panel']}; "
                           f"border-bottom: 1px solid {COLORS['border']}; }}")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 0, 6, 0)
        hl.setSpacing(8)
        hl.addWidget(_Dot(color))
        self.label = QLabel(title)
        self.label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 9.5pt; background: transparent;")
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hl.addWidget(self.label, 1)
        self.loupe_btn = QToolButton()
        self.loupe_btn.setIcon(icons.icon("target", COLORS["text_muted"], 16))
        self.loupe_btn.setIconSize(QSize(16, 16))
        self.loupe_btn.setCheckable(True)
        self.loupe_btn.setChecked(True)
        self.loupe_btn.setAutoRaise(True)
        self.loupe_btn.setToolTip(tr("Magnifier on/off"))
        self.loupe_btn.setFixedSize(26, 26)
        self.loupe_btn.setStyleSheet(
            f"QToolButton {{ border: none; border-radius: 6px; background: transparent; }}"
            f"QToolButton:hover {{ background: {COLORS['panel_hover']}; }}"
            f"QToolButton:checked {{ background: {COLORS['accent_soft']}; }}")
        hl.addWidget(self.loupe_btn)
        lay.addWidget(head)
        self.view = PaneView(side, color)
        lay.addWidget(self.view, 1)
        self.loupe_btn.toggled.connect(self.view.set_loupe_enabled)

    def set_name(self, name: str) -> None:
        text = f"{self._title} · {name}"
        self.label.setText(text)
        self.label.setToolTip(text)


# ---------------------------------------------------------------------------------------------
# the widget
# ---------------------------------------------------------------------------------------------
class MatchView(QWidget):
    pairsChanged = Signal()
    pendingChanged = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("MatchView")
        self.setStyleSheet(f"QWidget#MatchView {{ background: {COLORS['bg']}; }}")
        self._target: Layer | None = None
        self._moving: Layer | None = None
        self._src: list[Pt] = []
        self._dst: list[Pt] = []
        self._pending: tuple[str, Pt] | None = None
        self._snap = True
        self._initial: np.ndarray | None = None
        self._residuals: list[float] | None = None
        self._highlight: int | None = None
        self._overlap_edges: tuple[str, str] | None = None
        self._prev_state = None
        self._prev_time = 0.0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._tp = _Pane("target", COLORS["overlay_ref_cyan"], tr("Target"))
        self._mp = _Pane("moving", COLORS["overlay_mov_red"], tr("Moving"))
        div = QFrame()
        div.setProperty("role", "separator")
        div.setFixedWidth(1)
        div.setStyleSheet(f"background: {COLORS['border_strong']};")
        lay.addWidget(self._tp, 1)
        lay.addWidget(div)
        lay.addWidget(self._mp, 1)
        self._views = {"target": self._tp.view, "moving": self._mp.view}
        for side, v in self._views.items():
            v.clicked.connect(lambda pt, alt, s=side: self._on_click(s, pt, alt))
            v.markerMoved.connect(lambda i, pt, s=side: self._on_marker_moved(s, i, pt))
            v.markerReleased.connect(lambda i, moved, s=side: self._on_marker_released(s, i, moved))
            v.markerDeleted.connect(self._on_marker_deleted)
            v.hovered.connect(lambda pt, s=side: self._on_hover(s, pt))
            v.doubleClicked.connect(lambda pt, s=side: self._on_double_click(s))
            v.escapePressed.connect(self._on_escape)
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(800)
        self._pulse.setStartValue(0.0)
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setLoopCount(-1)
        self._pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse.valueChanged.connect(self._on_pulse)

    # ------------------------------------------------------------------ public api
    def pane(self, side: str) -> PaneView:
        """Access a pane's QGraphicsView ('target' | 'moving')."""
        return self._views[side]

    def set_layers(self, target: Layer, moving: Layer) -> None:
        self._target, self._moving = target, moving
        self._src, self._dst, self._pending, self._residuals = [], [], None, None
        self._highlight = None
        self._pulse.stop()
        self._overlap_edges = None
        self._tp.set_name(target.name)
        self._mp.set_name(moving.name)
        self._views["target"].set_layer(target, use_base=False)
        self._views["moving"].set_layer(moving, use_base=True)
        self._sync()

    def set_pairs(self, src: list[Pt], dst: list[Pt]) -> None:
        """Replace all pairs (no signals are emitted).  src = moving base coords, dst = target coords."""
        n = min(len(src), len(dst))
        self._src = [(float(x), float(y)) for x, y in src[:n]]
        self._dst = [(float(x), float(y)) for x, y in dst[:n]]
        self._pending = None
        self._residuals = None
        self._highlight = None
        self._pulse.stop()
        self._sync()

    def pairs(self) -> tuple[list[Pt], list[Pt]]:
        return list(self._src), list(self._dst)

    def pair_count(self) -> int:
        return len(self._src)

    def set_snap(self, on: bool) -> None:
        self._snap = bool(on)

    def snap_enabled(self) -> bool:
        return self._snap

    def set_initial_relation(self, target_to_moving: np.ndarray | None) -> None:
        self._initial = None if target_to_moving is None else np.asarray(target_to_moving, dtype=np.float64).copy()
        self._sync()

    def set_residuals(self, residuals: list[float] | None) -> None:
        self._residuals = None if residuals is None else [float(r) for r in residuals]
        self._sync()

    def clear(self) -> None:
        had_pairs, had_pending = bool(self._src), self._pending is not None
        self._src, self._dst, self._pending, self._residuals = [], [], None, None
        self._highlight = None
        self._pulse.stop()
        self._sync()
        if had_pending:
            self.pendingChanged.emit()
        if had_pairs:
            self.pairsChanged.emit()

    def has_pending(self) -> bool:
        return self._pending is not None

    def pending_side(self) -> str | None:
        return None if self._pending is None else self._pending[0]

    def cancel_pending(self) -> None:
        if self._pending is None:
            return
        import time as _t
        self._last_cancel = _t.monotonic()
        self._pending = None
        self._sync()
        self.pendingChanged.emit()

    def highlight_pair(self, index: int | None) -> None:
        if index is not None and not (0 <= index < len(self._src)):
            index = None
        self._highlight = index
        if index is None:
            self._pulse.stop()
            self._on_pulse(0.0)
        else:
            self._pulse.start()
            self._views["target"].animate_center(QPointF(*self._dst[index]))
            self._views["moving"].animate_center(QPointF(*self._src[index]))
        self._sync()

    def zoom_to_overlap(self) -> None:
        t, m = self._target, self._moving
        if t is None or m is None:
            return
        self._overlap_edges = None
        M = self._initial
        if M is not None:
            try:
                Mi = np.linalg.inv(M)
                tc = np.array([(t.crop[0] + t.crop[2]) / 2, (t.crop[1] + t.crop[3]) / 2])
                mc = np.array([(m.crop[0] + m.crop[2]) / 2, (m.crop[1] + m.crop[3]) / 2])
                mc_t = _apply(Mi, mc)
                d = mc_t - tc
                tw, th = t.crop[2] - t.crop[0], t.crop[3] - t.crop[1]
                mw, mh = m.crop[2] - m.crop[0], m.crop[3] - m.crop[1]
                nx, ny = abs(d[0]) / ((tw + mw) / 2), abs(d[1]) / ((th + mh) / 2)
                if max(nx, ny) >= 0.12 and np.all(np.isfinite(d)):
                    t_edge = _edge(d, nx >= ny)
                    dm = M[:2, :2] @ d
                    m_edge = _edge(-dm, abs(dm[0]) / ((mw + tw) / 2) >= abs(dm[1]) / ((mh + th) / 2))
                    self._overlap_edges = (t_edge, m_edge)
            except np.linalg.LinAlgError:
                pass
        if self._overlap_edges is None:
            self._views["target"].fit()
            self._views["moving"].fit()
            return
        for layer, side, edge in ((t, "target", self._overlap_edges[0]), (m, "moving", self._overlap_edges[1])):
            self._views[side].fit_rect(_strip(layer.crop, edge), 0.95)

    def overlap_edges(self) -> tuple[str, str] | None:
        """(target edge, moving edge) chosen by the last zoom_to_overlap(), or None (fit fallback)."""
        return self._overlap_edges

    # ------------------------------------------------------------------ prediction
    def predictor(self) -> np.ndarray | None:
        """3x3 target image coords -> moving base coords from the current pairs (or initial relation)."""
        n = len(self._src)
        if n >= 2:
            try:
                return align.fit_transform(np.array(self._dst), np.array(self._src), "similarity").matrix
            except Exception:
                log.debug("similarity prediction failed, using the first pair only", exc_info=True)
        if n >= 1:
            L = np.eye(3)
            if self._initial is not None:
                L[:2, :2] = self._initial[:2, :2]
            d, s = np.array(self._dst[0]), np.array(self._src[0])
            L[:2, 2] = s - L[:2, :2] @ d
            return L
        return None if self._initial is None else self._initial.copy()

    def _predict(self, side: str, pt: Pt, M: np.ndarray | None = None) -> Pt | None:
        """Predicted location in the *other* pane of a point on `side`."""
        M = self.predictor() if M is None else M
        if M is None:
            return None
        try:
            if side == "target":
                r = _apply(M, np.array(pt))
            else:
                r = _apply(np.linalg.inv(M), np.array(pt))
        except np.linalg.LinAlgError:
            return None
        if not np.all(np.isfinite(r)):
            return None
        return (float(r[0]), float(r[1]))

    # ------------------------------------------------------------------ state -> items
    def _sync(self) -> None:
        n = len(self._src)
        res = self._residuals
        tp = [(self._dst[i], pair_color(i), str(i + 1)) for i in range(n)]
        mp = [(self._src[i], pair_color(i), str(i + 1)) for i in range(n)]
        pend_t = pend_m = ghost_t = ghost_m = None
        if self._pending is not None:
            side, pt = self._pending
            item = (pt, pair_color(n), str(n + 1))
            g = self._predict(side, pt)
            gitem = None if g is None else (g, pair_color(n), str(n + 1))
            if side == "target":
                pend_t, ghost_m = item, gitem
            else:
                pend_m, ghost_t = item, gitem
        self._views["target"].set_markers(tp, pend_t, ghost_t, self._highlight, res)
        self._views["moving"].set_markers(mp, pend_m, ghost_m, self._highlight, res)

    def _center_on_prediction(self) -> None:
        if self._pending is None:
            return
        side, pt = self._pending
        g = self._predict(side, pt)
        if g is not None:
            other = "moving" if side == "target" else "target"
            self._views[other].animate_center(QPointF(*g))

    # ------------------------------------------------------------------ interaction
    def _remember(self) -> None:
        self._prev_state = (list(self._src), list(self._dst), self._pending)
        self._prev_time = time.monotonic()

    def _on_click(self, side: str, pt: QPointF, alt: bool) -> None:
        if self._target is None or self._moving is None:
            return
        layer = self._target if side == "target" else self._moving
        x0, y0, x1, y1 = layer.full_rect()
        if not (x0 <= pt.x() <= x1 and y0 <= pt.y() <= y1):
            return
        self._remember()
        p = (pt.x(), pt.y())
        if self._pending is None or self._pending[0] == side:
            had = self._pending is not None
            self._pending = (side, p)
            self._residuals = None
            self._sync()
            if not had:
                self.pendingChanged.emit()
            self._center_on_prediction()
            return
        # complete a pair
        other_pt = self._pending[1]
        dst, mov = (p, other_pt) if side == "target" else (other_pt, p)
        click_mov = mov
        snapped = None
        if self._snap and not alt:
            snapped = self._refine(dst, mov)
        if snapped is not None:
            mov = snapped
        self._dst.append(dst)
        self._src.append(mov)
        self._pending = None
        self._residuals = None
        self._sync()
        if snapped is not None and math.hypot(snapped[0] - click_mov[0], snapped[1] - click_mov[1]) > 0.3:
            self._views["moving"].show_snap_line(click_mov, snapped, pair_color(len(self._src) - 1))
        self.pendingChanged.emit()
        self.pairsChanged.emit()

    def _refine(self, dst: Pt, guess: Pt) -> Pt | None:
        try:
            zoom_dev = max(1e-3, self._views["moving"].zoom_device())
            radius = int(min(300, max(30, 25.0 / zoom_dev)))
            r = align.refine_point(self._target.image(), dst, self._moving.base_image(), guess,
                                   ref_to_mov=self.predictor(), search_radius=radius)
        except Exception:
            log.warning("snapping a match point failed; keeping the clicked position", exc_info=True)
            return None
        return None if r is None else (float(r[0][0]), float(r[0][1]))

    def _on_marker_moved(self, side: str, index: int, pt: QPointF) -> None:
        p = (pt.x(), pt.y())
        if index < 0:
            if self._pending is not None:
                self._pending = (self._pending[0], p)
        elif index < len(self._src):
            if side == "target":
                self._dst[index] = p
            else:
                self._src[index] = p

    def _on_marker_released(self, side: str, index: int, moved: bool) -> None:
        if not moved:
            return
        self._residuals = None
        self._sync()
        if index < 0:
            self._center_on_prediction()
        else:
            self.pairsChanged.emit()

    def _on_marker_deleted(self, index: int) -> None:
        if index < 0:
            self.cancel_pending()
            return
        if 0 <= index < len(self._src):
            del self._src[index], self._dst[index]
            self._residuals = None
            if self._highlight is not None:
                self._highlight = None
                self._pulse.stop()
            self._sync()
            self.pairsChanged.emit()

    def _on_hover(self, side: str, pt) -> None:
        other = "moving" if side == "target" else "target"
        if pt is None or self._pending is not None or not self._src:
            self._views[other].set_hover_ghost(None)
            return
        g = self._predict(side, (pt.x(), pt.y()))
        self._views[other].set_hover_ghost(g)

    def _on_double_click(self, side: str) -> None:
        # the first click of the double click placed a point: take it back, then fit the sheet
        if self._prev_state is not None and time.monotonic() - self._prev_time < \
                (QApplication.doubleClickInterval() + 250) / 1000.0:
            src, dst, pending = self._prev_state
            pairs_changed = src != self._src
            pend_changed = (pending is None) != (self._pending is None)
            self._src, self._dst, self._pending = src, dst, pending
            self._prev_state = None
            self._sync()
            if pend_changed:
                self.pendingChanged.emit()
            if pairs_changed:
                self.pairsChanged.emit()
        self._views[side].fit(auto=True)

    def _on_escape(self) -> None:
        self.cancel_pending()

    def _on_pulse(self, v) -> None:
        for view in self._views.values():
            view.set_pulse(float(v))


# ---------------------------------------------------------------------------------------------
def _apply(M: np.ndarray, p: np.ndarray) -> np.ndarray:
    v = M @ np.array([p[0], p[1], 1.0])
    return v[:2] / (v[2] if abs(v[2]) > 1e-15 else 1e-15)


def _edge(d: np.ndarray, horizontal: bool) -> str:
    if horizontal:
        return "right" if d[0] > 0 else "left"
    return "bottom" if d[1] > 0 else "top"


def _strip(crop, edge: str, frac: float = 0.30) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = crop
    w, h = x1 - x0, y1 - y0
    if edge == "right":
        return (x1 - frac * w, y0, x1, y1)
    if edge == "left":
        return (x0, y0, x0 + frac * w, y1)
    if edge == "bottom":
        return (x0, y1 - frac * h, x1, y1)
    return (x0, y0, x1, y0 + frac * h)
