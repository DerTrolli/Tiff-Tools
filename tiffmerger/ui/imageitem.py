"""Level-of-detail image item for huge scans.

`LayerImageItem` draws a layer's pixels in *layer image coordinates* (the owner positions
it, e.g. `item.setTransform(qtransform(layer.matrix))`). On every paint it picks the pyramid
level that matches the current zoom, extracts only the visible part, optionally tints it
(ink -> color, paper stays white) and draws it. Memory stays bounded and full-resolution
detail is available when zoomed in.

`PaperItem` paints the white paper (crop rect) of a layer; put paper items *below* all image
items when images are drawn with Darken/Multiply composition so blending happens against
white paper instead of the dark canvas.
"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem, QStyleOptionGraphicsItem, QWidget

from ..core.model import Layer
from .qtutil import gray_qimage, rect_tuple, rectf, rgb_qimage, tint_lut

_LUT_CACHE: dict[tuple, np.ndarray] = {}


def _lut(color: QColor) -> np.ndarray:
    key = (color.red(), color.green(), color.blue())
    lut = _LUT_CACHE.get(key)
    if lut is None:
        lut = tint_lut(color)
        _LUT_CACHE[key] = lut
    return lut


def device_scale(painter: QPainter, widget: QWidget | None, at: tuple[float, float] = (0.0, 0.0)) -> float:
    """Device pixels per item unit (isotropic approximation, projective-safe)."""
    t = painter.worldTransform()
    x, y = at
    p0 = t.map(QRectF(x, y, 0, 0).topLeft())
    px = t.map(QRectF(x + 1, y, 0, 0).topLeft())
    py = t.map(QRectF(x, y + 1, 0, 0).topLeft())
    jx = (px.x() - p0.x(), px.y() - p0.y())
    jy = (py.x() - p0.x(), py.y() - p0.y())
    s = math.sqrt(abs(jx[0] * jy[1] - jx[1] * jy[0]))
    dpr = widget.devicePixelRatioF() if widget is not None else 1.0
    return max(1e-9, s * dpr)


class LayerImageItem(QGraphicsItem):
    def __init__(self, layer: Layer, *, use_base: bool = False, clip_to_crop: bool = True,
                 parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.layer = layer
        self.use_base = use_base
        self.clip_to_crop = clip_to_crop
        self.tint: QColor | None = None
        self.composition = QPainter.CompositionMode.CompositionMode_SourceOver
        self.smooth = True
        self._cache = None  # (key, level_rect(x0,y0,x1,y1 ints), QImage)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)

    # ------------------------------------------------------------------ api
    def set_tint(self, color: QColor | None) -> None:
        if (color is None) != (self.tint is None) or (color is not None and color != self.tint):
            self.tint = QColor(color) if color is not None else None
            self._cache = None
            self.update()

    def set_composition(self, mode: QPainter.CompositionMode) -> None:
        if mode != self.composition:
            self.composition = mode
            self.update()

    def set_clip_to_crop(self, on: bool) -> None:
        if on != self.clip_to_crop:
            self.prepareGeometryChange()
            self.clip_to_crop = on
            self.update()

    def invalidate(self) -> None:
        """Call after the layer's pixels or crop changed."""
        self.prepareGeometryChange()
        self._cache = None
        self.update()

    # ------------------------------------------------------------------ QGraphicsItem
    def _rect(self) -> tuple[float, float, float, float]:
        return tuple(self.layer.crop) if self.clip_to_crop else self.layer.full_rect()

    def boundingRect(self) -> QRectF:
        return rectf(self._rect())

    def _levels(self):
        return self.layer.base_pyramid() if self.use_base else self.layer.pyramid()

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None) -> None:
        bounds = self._rect()
        ex = option.exposedRect if option is not None else self.boundingRect()
        vis = rectf(bounds).intersected(ex)
        if vis.isEmpty():
            return
        levels = self._levels()
        s = device_scale(painter, widget, (vis.center().x(), vis.center().y()))
        k = 0
        while k + 1 < len(levels) and (2 ** (k + 1)) * s <= 1.0:
            k += 1
        f = 2 ** k
        src = levels[k]
        h, w = src.shape[:2]
        vx0, vy0, vx1, vy1 = rect_tuple(vis)
        need = (max(0, int(math.floor(vx0 / f))), max(0, int(math.floor(vy0 / f))),
                min(w, int(math.ceil(vx1 / f))), min(h, int(math.ceil(vy1 / f))))
        if need[2] <= need[0] or need[3] <= need[1]:
            return
        key = (k, self.layer.pixel_revision, self.use_base, None if self.tint is None else self.tint.rgb())
        c = self._cache
        if c is None or c[0] != key or not _contains(c[1], need):
            # extract with a margin so small pans/rotations reuse the cache
            mw, mh = (need[2] - need[0]) // 4 + 8, (need[3] - need[1]) // 4 + 8
            lb = _clip_bounds(bounds, f, w, h)
            ext = (max(lb[0], need[0] - mw), max(lb[1], need[1] - mh),
                   min(lb[2], need[2] + mw), min(lb[3], need[3] + mh))
            if ext[2] <= ext[0] or ext[3] <= ext[1]:
                return
            sub = src[ext[1]:ext[3], ext[0]:ext[2]]
            if self.tint is not None:
                img = rgb_qimage(_lut(self.tint)[sub])
            else:
                img = gray_qimage(sub)
            c = (key, ext, img)
            self._cache = c
        _, ext, img = c
        painter.save()
        painter.setCompositionMode(self.composition)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.smooth and k == 0 and s < 4)
        painter.setOpacity(painter.opacity() * self.layer.opacity)
        painter.setClipRect(rectf(bounds), Qt.ClipOperation.IntersectClip)
        target = QRectF(ext[0] * f, ext[1] * f, (ext[2] - ext[0]) * f, (ext[3] - ext[1]) * f)
        painter.drawImage(target, img, QRectF(0, 0, img.width(), img.height()))
        painter.restore()


class PaperItem(QGraphicsItem):
    """White paper under a layer's crop rect (same coordinate system as LayerImageItem)."""

    def __init__(self, layer: Layer, parent: QGraphicsItem | None = None, color: QColor | None = None):
        super().__init__(parent)
        self.layer = layer
        self.color = color or QColor(255, 255, 255)

    def boundingRect(self) -> QRectF:
        return rectf(self.layer.crop)

    def invalidate(self) -> None:
        self.prepareGeometryChange()
        self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.fillRect(self.boundingRect(), self.color)
        from .theme import qcolor  # theme-aware hairline edge so white paper stands out on a light canvas
        pen = QPen(qcolor("paper_edge"), 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.boundingRect())


def _contains(outer, inner) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _clip_bounds(bounds, f, w, h):
    x0, y0, x1, y1 = bounds
    return (max(0, int(math.floor(x0 / f))), max(0, int(math.floor(y0 / f))),
            min(w, int(math.ceil(x1 / f))), min(h, int(math.ceil(y1 / f))))
