"""Small Qt <-> numpy / matrix helpers shared by the UI."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QTransform


def qtransform(m: np.ndarray) -> QTransform:
    """Column-vector 3x3 matrix -> QTransform (which uses row vectors)."""
    return QTransform(float(m[0, 0]), float(m[1, 0]), float(m[2, 0]),
                      float(m[0, 1]), float(m[1, 1]), float(m[2, 1]),
                      float(m[0, 2]), float(m[1, 2]), float(m[2, 2]))


def matrix(t: QTransform) -> np.ndarray:
    return np.array([[t.m11(), t.m21(), t.m31()],
                     [t.m12(), t.m22(), t.m32()],
                     [t.m13(), t.m23(), t.m33()]], dtype=np.float64)


def gray_qimage(a: np.ndarray) -> QImage:
    """uint8 HxW (C-contiguous) -> QImage (copy-free; keep `a` alive while the image is used)."""
    a = np.ascontiguousarray(a)
    h, w = a.shape
    img = QImage(a.data, w, h, a.strides[0], QImage.Format.Format_Grayscale8)
    img._keep = a  # type: ignore[attr-defined]
    return img


def rgb_qimage(a: np.ndarray) -> QImage:
    a = np.ascontiguousarray(a)
    h, w, _ = a.shape
    img = QImage(a.data, w, h, a.strides[0], QImage.Format.Format_RGB888)
    img._keep = a  # type: ignore[attr-defined]
    return img


def tint_lut(color) -> np.ndarray:
    """LUT (256, 3): paper (255) stays white, ink (0) becomes `color` (QColor or rgb tuple)."""
    if hasattr(color, "red"):
        c = np.array([color.red(), color.green(), color.blue()], dtype=np.float32)
    else:
        c = np.array(color[:3], dtype=np.float32)
    g = np.arange(256, dtype=np.float32)[:, None] / 255.0
    lut = 255.0 - (1.0 - g) * (255.0 - c[None, :])
    return np.clip(lut + 0.5, 0, 255).astype(np.uint8)


def rectf(r) -> QRectF:
    x0, y0, x1, y1 = r
    return QRectF(QPointF(x0, y0), QPointF(x1, y1))


def rect_tuple(r: QRectF) -> tuple[float, float, float, float]:
    return (r.left(), r.top(), r.right(), r.bottom())
