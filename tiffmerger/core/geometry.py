"""3x3 homogeneous matrix helpers.

Conventions (see DESIGN.md): matrices act on column vectors [x, y, 1]^T, coordinates are
continuous pixels in the Qt convention (pixel centre at +0.5), angles in degrees with
positive = clockwise on screen (y axis points down).
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1


def identity() -> np.ndarray:
    return np.eye(3, dtype=np.float64)


def translate(tx: float, ty: float) -> np.ndarray:
    m = identity()
    m[0, 2] = tx
    m[1, 2] = ty
    return m


def scale(sx: float, sy: float | None = None) -> np.ndarray:
    m = identity()
    m[0, 0] = sx
    m[1, 1] = sx if sy is None else sy
    return m


def rotate(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def rotate_about(deg: float, cx: float, cy: float) -> np.ndarray:
    return translate(cx, cy) @ rotate(deg) @ translate(-cx, -cy)


def invert(m: np.ndarray) -> np.ndarray:
    return np.linalg.inv(m)


def is_affine(m: np.ndarray, tol: float = 1e-12) -> bool:
    return abs(m[2, 0]) < tol and abs(m[2, 1]) < tol and abs(m[2, 2] - 1.0) < 1e-9


def normalize(m: np.ndarray) -> np.ndarray:
    """Scale a projective matrix so m[2,2] == 1 (when possible)."""
    if abs(m[2, 2]) > 1e-15:
        return m / m[2, 2]
    return m


def apply(m: np.ndarray, pts: np.ndarray | Sequence[Sequence[float]]) -> np.ndarray:
    """Map (N,2) points through m, with perspective divide."""
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    h = np.hstack([p, np.ones((p.shape[0], 1))]) @ m.T
    w = h[:, 2:3]
    w = np.where(np.abs(w) < 1e-15, 1e-15, w)
    return h[:, :2] / w


def apply_point(m: np.ndarray, x: float, y: float) -> tuple[float, float]:
    r = apply(m, [[x, y]])[0]
    return float(r[0]), float(r[1])


def qt_to_cv(m: np.ndarray) -> np.ndarray:
    """Convert a matrix mapping qt-coords -> qt-coords into OpenCV pixel-centre coords."""
    return translate(-0.5, -0.5) @ m @ translate(0.5, 0.5)


def cv_to_qt(m: np.ndarray) -> np.ndarray:
    return translate(0.5, 0.5) @ m @ translate(-0.5, -0.5)


def rect_corners(r: Rect) -> np.ndarray:
    x0, y0, x1, y1 = r
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)


def bounds(pts: np.ndarray) -> Rect:
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    return (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))


def transformed_bounds(m: np.ndarray, r: Rect) -> Rect:
    return bounds(apply(m, rect_corners(r)))


def union(rects: Iterable[Rect]) -> Rect | None:
    rs = list(rects)
    if not rs:
        return None
    return (min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs))


def intersect(a: Rect, b: Rect) -> Rect | None:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def rect_area(r: Rect | None) -> float:
    if r is None:
        return 0.0
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def linear_scale(m: np.ndarray, at: tuple[float, float] | None = None) -> float:
    """Approximate isotropic scale factor of m (sqrt |det| of the local Jacobian)."""
    if is_affine(m) or at is None:
        return math.sqrt(abs(np.linalg.det(m[:2, :2]))) if is_affine(m) else _proj_scale(m, (0.0, 0.0))
    return _proj_scale(m, at)


def _proj_scale(m: np.ndarray, at: tuple[float, float]) -> float:
    x, y = at
    e = 1.0
    p = apply(m, [[x, y], [x + e, y], [x, y + e]])
    j = np.array([p[1] - p[0], p[2] - p[0]]).T / e
    return math.sqrt(abs(np.linalg.det(j)))


def decompose(m: np.ndarray) -> dict:
    """Readable parameters of the (affine part of the) matrix: translation, angle, scale."""
    a, b = m[0, 0], m[0, 1]
    c, d = m[1, 0], m[1, 1]
    angle = math.degrees(math.atan2(c, a))
    sx = math.hypot(a, c)
    det = a * d - b * c
    sy = det / sx if sx > 1e-15 else 0.0
    return {
        "tx": float(m[0, 2] / (m[2, 2] if abs(m[2, 2]) > 1e-15 else 1.0)),
        "ty": float(m[1, 2] / (m[2, 2] if abs(m[2, 2]) > 1e-15 else 1.0)),
        "angle": float(angle),
        "scale": float(math.sqrt(abs(det))),
        "sx": float(sx),
        "sy": float(sy),
        "projective": not is_affine(m),
    }


def to_list(m: np.ndarray) -> list[list[float]]:
    return [[float(v) for v in row] for row in m]


def from_list(v) -> np.ndarray:
    return np.array(v, dtype=np.float64).reshape(3, 3)
