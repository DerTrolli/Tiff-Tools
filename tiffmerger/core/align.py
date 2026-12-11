"""Point-pair alignment, flexible warp, snap refinement and automatic alignment.

Qt-free.  Conventions (see DESIGN.md): Qt pixel convention (pixel centre at +0.5),
3x3 float64 matrices on column vectors [x, y, 1], arrays img[y, x], uint8,
0 = ink, 255 = paper, angles in degrees (positive = clockwise on screen).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import cv2
import numpy as np

MODELS = ("rigid", "similarity", "affine", "perspective", "flexible")
MIN_POINTS = {"rigid": 2, "similarity": 2, "affine": 3, "perspective": 4, "flexible": 5}


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------
def _apply(M: np.ndarray, pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    h = np.hstack([pts, np.ones((len(pts), 1))]) @ np.asarray(M, dtype=np.float64).T
    return h[:, :2] / h[:, 2:3]


def _T(tx: float, ty: float) -> np.ndarray:
    return np.array([[1, 0, tx], [0, 1, ty], [0, 0, 1]], dtype=np.float64)


def _qt_to_cv(M: np.ndarray) -> np.ndarray:
    """Matrix qt->qt to matrix cv->cv:  T(-0.5) M T(+0.5)."""
    return _T(-0.5, -0.5) @ M @ _T(0.5, 0.5)


def _umeyama(src: np.ndarray, dst: np.ndarray, with_scale: bool) -> np.ndarray:
    n = len(src)
    mu_s, mu_d = src.mean(0), dst.mean(0)
    X, Y = src - mu_s, dst - mu_d
    var_s = (X ** 2).sum() / n
    if var_s < 1e-12:  # coincident points: translation only
        M = np.eye(3)
        M[:2, 2] = mu_d - mu_s
        return M
    cov = (Y.T @ X) / n
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(2)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[1, 1] = -1.0
    R = U @ S @ Vt
    c = float(np.trace(np.diag(D) @ S) / var_s) if with_scale else 1.0
    M = np.eye(3)
    M[:2, :2] = c * R
    M[:2, 2] = mu_d - c * R @ mu_s
    return M


def _fit_affine(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    n = len(src)
    A = np.zeros((2 * n, 6))
    A[0::2, 0:2] = src
    A[0::2, 2] = 1
    A[1::2, 3:5] = src
    A[1::2, 5] = 1
    b = dst.reshape(-1)
    p, *_ = np.linalg.lstsq(A, b, rcond=None)
    return np.array([[p[0], p[1], p[2]], [p[3], p[4], p[5]], [0, 0, 1.0]])


def _normalize_pts(p: np.ndarray):
    c = p.mean(0)
    d = np.sqrt(((p - c) ** 2).sum(1)).mean()
    s = math.sqrt(2) / d if d > 1e-12 else 1.0
    T = np.array([[s, 0, -s * c[0]], [0, s, -s * c[1]], [0, 0, 1.0]])
    return T


def _fit_perspective(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    Ts, Td = _normalize_pts(src), _normalize_pts(dst)
    a, b = _apply(Ts, src), _apply(Td, dst)
    n = len(a)
    A = np.zeros((2 * n, 9))
    for i in range(n):
        x, y = a[i]
        u, v = b[i]
        A[2 * i] = [-x, -y, -1, 0, 0, 0, u * x, u * y, u]
        A[2 * i + 1] = [0, 0, 0, -x, -y, -1, v * x, v * y, v]
    _, _, Vt = np.linalg.svd(A)
    H = Vt[-1].reshape(3, 3)
    H = np.linalg.inv(Td) @ H @ Ts
    if abs(H[2, 2]) > 1e-15:
        H = H / H[2, 2]
    return H


def _local_linear(M: np.ndarray, p: np.ndarray) -> np.ndarray:
    """2x2 Jacobian of the (projective) map M at point p."""
    A = M[:2, :2]
    h3 = M[2, :2]
    w = h3 @ p + M[2, 2]
    xp = (M[:2, :2] @ p + M[:2, 2]) / w
    return (A - np.outer(xp, h3)) / w


def _spread(p: np.ndarray):
    """Singular values (rms spread along principal axes) of a point cloud."""
    q = p - p.mean(0)
    s = np.linalg.svd(q / math.sqrt(len(p)), compute_uv=False)
    return float(s[0]), float(s[1]) if len(s) > 1 else 0.0


def _triple_min_area(p: np.ndarray) -> float:
    """Smallest normalised triangle area over all point triples (0 = three collinear)."""
    s1, _ = _spread(p)
    if s1 < 1e-9:
        return 0.0
    m = 1e9
    for i, j, k in itertools.combinations(range(len(p)), 3):
        a = abs((p[j, 0] - p[i, 0]) * (p[k, 1] - p[i, 1]) - (p[j, 1] - p[i, 1]) * (p[k, 0] - p[i, 0])) / 2
        m = min(m, a)
    return m / (s1 * s1)


# --------------------------------------------------------------------------------------
# Flexible warp
# --------------------------------------------------------------------------------------
@dataclass
class FlexWarp:
    centers: np.ndarray   # (N,2) q_i in warped moving-image coords
    weights: np.ndarray   # (N,2)
    sigma: float

    def displacement(self, x: np.ndarray, y: np.ndarray):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        vx = np.zeros(x.shape, dtype=np.float64)
        vy = np.zeros(x.shape, dtype=np.float64)
        inv = 1.0 / (self.sigma * self.sigma)
        for (cx, cy), (wx, wy) in zip(self.centers, self.weights):
            g = np.exp(-((x - cx) ** 2 + (y - cy) ** 2) * inv)
            vx += wx * g
            vy += wy * g
        return vx, vy

    def roi(self, width: int, height: int):
        m = 3.5 * self.sigma
        x0 = int(max(0, math.floor(self.centers[:, 0].min() - m)))
        y0 = int(max(0, math.floor(self.centers[:, 1].min() - m)))
        x1 = int(min(width, math.ceil(self.centers[:, 0].max() + m)))
        y1 = int(min(height, math.ceil(self.centers[:, 1].max() + m)))
        return x0, y0, max(x0, x1), max(y0, y1)

    def to_json(self) -> dict:
        return {"centers": np.asarray(self.centers).tolist(),
                "weights": np.asarray(self.weights).tolist(),
                "sigma": float(self.sigma)}

    @staticmethod
    def from_json(d: dict):
        if d.get("type") == "grid":
            return GridWarp.from_json(d)
        return FlexWarp(np.asarray(d["centers"], dtype=np.float64).reshape(-1, 2),
                        np.asarray(d["weights"], dtype=np.float64).reshape(-1, 2),
                        float(d["sigma"]))


def _fit_flex(q: np.ndarray, v: np.ndarray) -> FlexWarp:
    n = len(q)
    d = np.sqrt(((q[:, None, :] - q[None, :, :]) ** 2).sum(-1))
    np.fill_diagonal(d, np.inf)
    nn = d.min(1)
    nn = nn[np.isfinite(nn)]
    med = float(np.median(nn)) if len(nn) else 0.0
    sigma = float(np.clip(1.5 * med, 40.0, 4000.0))
    d2 = ((q[:, None, :] - q[None, :, :]) ** 2).sum(-1)
    K = np.exp(-d2 / sigma ** 2)
    lam = 1e-6
    W = np.linalg.solve(K + lam * np.eye(n), v)
    return FlexWarp(q.copy(), W, sigma)


# --------------------------------------------------------------------------------------
# Grid (mesh) warp: regularised displacement field on a regular node lattice
# --------------------------------------------------------------------------------------
@dataclass
class GridWarp:
    """Displacement field v(q) stored on a node lattice (bilinear interpolation).

    Node (i, j) sits at (x0 + i*step, y0 + j*step); the outermost ring is zero so the
    field is zero outside the matched area.  Same interface as FlexWarp.
    """
    x0: float
    y0: float
    step: float
    values: np.ndarray   # (ny, nx, 2)

    @property
    def sigma(self) -> float:          # used by apply_flex_warp to choose its evaluation step
        return float(self.step)

    @property
    def centers(self) -> np.ndarray:   # node positions carrying a non-zero value (for display)
        nz = np.abs(self.values).max(-1) > 0.02
        jj, ii = np.nonzero(nz)
        return np.stack([self.x0 + ii * self.step, self.y0 + jj * self.step], 1)

    def displacement(self, x: np.ndarray, y: np.ndarray):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        ny, nx = self.values.shape[:2]
        u = np.clip((x - self.x0) / self.step, 0, nx - 1 - 1e-9)
        w = np.clip((y - self.y0) / self.step, 0, ny - 1 - 1e-9)
        i, j = u.astype(np.intp), w.astype(np.intp)
        fu, fw = u - i, w - j
        V = self.values
        out = []
        for c in (0, 1):
            Vc = V[..., c]
            top = Vc[j, i] * (1 - fu) + Vc[j, i + 1] * fu
            bot = Vc[j + 1, i] * (1 - fu) + Vc[j + 1, i + 1] * fu
            out.append(top * (1 - fw) + bot * fw)
        return out[0], out[1]

    def roi(self, width: int, height: int):
        nz = np.abs(self.values).max(-1) > 0.02
        if not nz.any():
            return 0, 0, 0, 0
        jj, ii = np.nonzero(nz)
        x0 = int(max(0, math.floor(self.x0 + (ii.min() - 1) * self.step)))
        y0 = int(max(0, math.floor(self.y0 + (jj.min() - 1) * self.step)))
        x1 = int(min(width, math.ceil(self.x0 + (ii.max() + 1) * self.step)))
        y1 = int(min(height, math.ceil(self.y0 + (jj.max() + 1) * self.step)))
        return x0, y0, max(x0, x1), max(y0, y1)

    def to_json(self) -> dict:
        return {"type": "grid", "x0": float(self.x0), "y0": float(self.y0), "step": float(self.step),
                "values": np.round(self.values, 4).tolist()}

    @staticmethod
    def from_json(d: dict) -> "GridWarp":
        return GridWarp(float(d["x0"]), float(d["y0"]), float(d["step"]),
                        np.asarray(d["values"], dtype=np.float64).reshape(len(d["values"]), -1, 2))


_CG_ITERS = 300


class _GridSolver:
    """Least squares  min sum|B x - v|^2 + lam*sum_edges|dx|^2 + eps|x|^2  (ring fixed at 0)
    solved with Jacobi-preconditioned CG (numpy only)."""

    def __init__(self, q: np.ndarray, step: float, margin: int = 3, bounds=None, pad: float = 0.0,
                 fade: float = 0.0):
        """Lattice covering `bounds` (lo, hi; default: bbox of q) plus `pad` px (>= margin nodes);
        the outermost node ring is fixed at zero."""
        self.step = float(step)
        lo, hi = q.min(0), q.max(0)
        if bounds is not None:
            lo, hi = np.minimum(lo, bounds[0]), np.maximum(hi, bounds[1])
        self.fade = float(fade)
        if fade > 0:       # free (zero-normal-gradient) boundary; the fade-out is baked in afterwards
            margin, pad = 2, 0.0
        margin = max(margin, int(math.ceil(pad / step)) + 1) if fade <= 0 else margin
        self.x0 = float(lo[0] - margin * step)
        self.y0 = float(lo[1] - margin * step)
        self.nx = int(math.ceil((hi[0] - lo[0]) / step)) + 2 * margin + 1
        self.ny = int(math.ceil((hi[1] - lo[1]) / step)) + 2 * margin + 1
        self.free = np.ones((self.ny, self.nx, 1))
        if self.fade <= 0:
            self.free[0, :], self.free[-1, :], self.free[:, 0], self.free[:, -1] = 0, 0, 0, 0
        self.deg = np.zeros((self.ny, self.nx, 1))
        self.deg[:, 1:] += 1
        self.deg[:, :-1] += 1
        self.deg[1:, :] += 1
        self.deg[:-1, :] += 1

    def _idx(self, q):
        u = (q[:, 0] - self.x0) / self.step
        w = (q[:, 1] - self.y0) / self.step
        i = np.clip(np.floor(u).astype(int), 0, self.nx - 2)
        j = np.clip(np.floor(w).astype(int), 0, self.ny - 2)
        fu, fw = np.clip(u - i, 0, 1), np.clip(w - j, 0, 1)
        idx = np.stack([j * self.nx + i, j * self.nx + i + 1, (j + 1) * self.nx + i,
                        (j + 1) * self.nx + i + 1], 1)
        wt = np.stack([(1 - fu) * (1 - fw), fu * (1 - fw), (1 - fu) * fw, fu * fw], 1)
        return idx, wt

    def solve(self, q, v, lam, eps=1e-3, iters=_CG_ITERS, tol=1e-5, x_init=None, bend=0.0):
        idx, wt = self._idx(q)
        N = self.nx * self.ny
        ny, nx = self.ny, self.nx
        free = self.free

        def lap(X):
            L = np.zeros_like(X)
            dx = X[:, 1:] - X[:, :-1]
            L[:, 1:] += dx
            L[:, :-1] -= dx
            dy = X[1:, :] - X[:-1, :]
            L[1:, :] += dy
            L[:-1, :] -= dy
            return L

        def bi(X):
            L = np.zeros_like(X)
            if nx > 2:
                d = X[:, :-2] - 2 * X[:, 1:-1] + X[:, 2:]
                L[:, :-2] += d
                L[:, 1:-1] -= 2 * d
                L[:, 2:] += d
            if ny > 2:
                d = X[:-2, :] - 2 * X[1:-1, :] + X[2:, :]
                L[:-2, :] += d
                L[1:-1, :] -= 2 * d
                L[2:, :] += d
            return L

        def A(X):
            Xf = X.reshape(N, 2)
            pred = (Xf[idx] * wt[..., None]).sum(1)
            out = np.zeros((N, 2))
            for c in range(2):
                out[:, c] = sum(np.bincount(idx[:, k], weights=wt[:, k] * pred[:, c], minlength=N)
                                for k in range(4))
            return free * (out.reshape(ny, nx, 2) + lam * lap(X) + eps * X + (bend * bi(X) if bend else 0.0))

        b = np.zeros((N, 2))
        for c in range(2):
            b[:, c] = sum(np.bincount(idx[:, k], weights=wt[:, k] * v[:, c], minlength=N) for k in range(4))
        b = free * b.reshape(ny, nx, 2)
        diag = np.zeros(N)
        for k in range(4):
            diag += np.bincount(idx[:, k], weights=wt[:, k] ** 2, minlength=N)
        Minv = free / (diag.reshape(ny, nx, 1) + lam * self.deg + eps + 12.0 * bend)
        X = np.zeros((ny, nx, 2)) if x_init is None else free * x_init
        r = b - A(X)
        z = Minv * r
        p = z.copy()
        rz = float((r * z).sum())
        bn = math.sqrt(float((b * b).sum())) + 1e-12
        for _ in range(iters):
            Ap = A(p)
            alpha = rz / max(float((p * Ap).sum()), 1e-30)
            X += alpha * p
            r -= alpha * Ap
            if math.sqrt(float((r * r).sum())) < tol * bn:
                break
            z = Minv * r
            rz2 = float((r * z).sum())
            p = z + (rz2 / rz) * p
            rz = rz2
        if self.fade > 0:
            return self._with_fade(X)
        return GridWarp(self.x0, self.y0, self.step, X)

    def _with_fade(self, X):
        """Continue the edge values outward and fade them to zero over `fade` px."""
        P = int(math.ceil(self.fade / self.step)) + 1
        Xp = np.pad(X, ((P, P), (P, P), (0, 0)), mode='edge')
        ny, nx = Xp.shape[:2]
        ii = np.arange(nx)[None, :]
        jj = np.arange(ny)[:, None]
        dx = np.maximum(np.maximum(P - ii, ii - (nx - 1 - P)), 0)
        dy = np.maximum(np.maximum(P - jj, jj - (ny - 1 - P)), 0)
        d = np.hypot(dx, dy) * self.step
        w = np.where(d >= self.fade, 0.0, 0.5 * (1 + np.cos(np.pi * np.clip(d / self.fade, 0, 1))))
        Xp = Xp * w[..., None]
        Xp[0, :], Xp[-1, :], Xp[:, 0], Xp[:, -1] = 0, 0, 0, 0
        return GridWarp(self.x0 - P * self.step, self.y0 - P * self.step, self.step, Xp)


def fit_grid_warp(q: np.ndarray, v: np.ndarray, step: float, lam: float, bounds=None, pad: float = 0.0,
                  bend: float = 0.0, fade: float = 0.0) -> GridWarp:
    return _GridSolver(q, step, bounds=bounds, pad=pad, fade=fade).solve(q, v, lam, bend=bend)


def cross_validate_grid(q, v, step, lam, folds=5, seed=0, bounds=None, pad=0.0, bend=0.0, fade=0.0):
    """Held-out residuals (n,2) of a grid fit with random K-fold splitting."""
    n = len(q)
    perm = np.random.default_rng(seed).permutation(n)
    err = np.zeros((n, 2))
    for k in range(folds):
        te = perm[k::folds]
        tr = np.setdiff1d(perm, te)
        g = _GridSolver(q[tr], step, bounds=bounds, pad=pad, fade=fade).solve(q[tr], v[tr], lam, bend=bend)
        # held-out points outside the training lattice simply get ~0 displacement
        dx, dy = g.displacement(q[te, 0], q[te, 1])
        err[te] = v[te] - np.stack([dx, dy], 1)
    return err


# --------------------------------------------------------------------------------------
# fit_transform
# --------------------------------------------------------------------------------------
@dataclass
class FitResult:
    model: str
    matrix: np.ndarray
    warp: Optional[FlexWarp]
    residuals: np.ndarray
    global_residuals: np.ndarray
    rms: float
    max_residual: float
    worst_index: int
    angle_deg: float
    scale: float
    scale_xy: tuple
    well_conditioned: bool
    message: str
    suggestion: Optional[str] = None


def _basic_fit(src, dst, model):
    if model == "rigid":
        return _umeyama(src, dst, False)
    if model in ("similarity", "flexible"):
        return _umeyama(src, dst, True)
    if model == "affine":
        return _fit_affine(src, dst)
    if model == "perspective":
        return _fit_perspective(src, dst)
    raise ValueError(f"unknown model {model!r}")


def _verdict(max_res: float, worst: int) -> str:
    if max_res <= 1.0:
        return "Excellent fit"
    if max_res <= 2.5:
        return "Good fit"
    return f"Points disagree – check pair {worst + 1}"


def _stats(res: np.ndarray):
    rms = float(np.sqrt(np.mean(res ** 2)))
    worst = int(np.argmax(res))
    return rms, float(res[worst]), worst


def _conditioning(src, dst, model):
    s1, s2 = _spread(src)
    d1, d2 = _spread(dst)
    if min(s1, d1) < 10.0:
        return False, "Points are too close together – spread them out"
    if model in ("affine", "perspective"):
        if min(s2 / s1, d2 / d1) < 0.03:
            return False, "Points lie almost on a line – spread them out"
        if model == "perspective" and len(src) == 4:
            if min(_triple_min_area(src), _triple_min_area(dst)) < 0.02:
                return False, "Three points lie almost on a line – move one"
    if model == "flexible":
        d = np.sqrt(((src[:, None] - src[None]) ** 2).sum(-1))
        np.fill_diagonal(d, np.inf)
        if d.min() < 5.0:
            return False, "Two points are almost on the same spot"
    return True, ""


def fit_transform(src: np.ndarray, dst: np.ndarray, model: str) -> FitResult:
    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}")
    src = np.asarray(src, dtype=np.float64).reshape(-1, 2)
    dst = np.asarray(dst, dtype=np.float64).reshape(-1, 2)
    if len(src) != len(dst):
        raise ValueError("src and dst must have the same length")
    if len(src) < MIN_POINTS[model]:
        raise ValueError(f"model {model!r} needs at least {MIN_POINTS[model]} point pairs")

    M = _basic_fit(src, dst, model)
    global_res = np.sqrt(((_apply(M, src) - dst) ** 2).sum(1))
    warp = None
    res = global_res
    if model == "flexible":
        q = _apply(np.linalg.inv(M), dst)
        v = src - q
        warp = _fit_flex(q, v)
        vx, vy = warp.displacement(q[:, 0], q[:, 1])
        err = np.stack([vx, vy], 1) - v          # error in moving coords
        res = np.sqrt(((err @ M[:2, :2].T) ** 2).sum(1))
    rms, mx, worst = _stats(res)

    well, why = _conditioning(src, dst, model)
    J = _local_linear(M, src.mean(0))
    angle = math.degrees(math.atan2(J[1, 0], J[0, 0]))
    scale = math.sqrt(abs(np.linalg.det(J)))
    sxy = (float(np.hypot(J[0, 0], J[1, 0])), float(np.hypot(J[0, 1], J[1, 1])))

    suggestion = None
    if model == "flexible":
        g_rms, g_max, g_worst = _stats(global_res)
        msg = f"Bent to fit – local correction up to {g_max:.1f} px"
        if g_max > 60:
            msg += f" · large bend, check pair {g_worst + 1}"
    else:
        msg = _verdict(mx, worst)
        if model in ("rigid", "similarity"):
            if model == "rigid":
                sim = fit_transform(src, dst, "similarity")
                ds = abs(sim.scale - 1.0)
                excellent = mx <= 1.0
                if ds > 0.0015 and (sim.max_residual < 0.7 * mx or not excellent):
                    msg += f" · Sections differ in size by {ds * 100:.1f} % – try '+ Size'"
                    suggestion = "similarity"
            if suggestion is None and len(src) >= 4 and rms > 1.0:
                alt = None
                try:
                    alt = fit_transform(src, dst, "perspective")
                except Exception:
                    pass
                if alt is not None and alt.well_conditioned and alt.rms < 0.5 * rms:
                    msg += " · try 'Distortion'"
                    suggestion = "perspective"
        elif model in ("affine", "perspective") and len(src) >= 5 and mx > 2.5:
            msg += " · try 'Flexible'"
            suggestion = "flexible"
    if not well:
        msg = why + " · " + msg
    return FitResult(model, M, warp, res, global_res, rms, mx, worst, angle, scale, sxy,
                     well, msg, suggestion)


# --------------------------------------------------------------------------------------
# apply_flex_warp
# --------------------------------------------------------------------------------------
def apply_flex_warp(img: np.ndarray, warp: FlexWarp, progress=None, cancel=None) -> np.ndarray:
    """I'(q) = I(q + v(q)); only the ROI is remapped, the rest is copied."""
    h, w = img.shape[:2]
    out = img.copy()
    x0, y0, x1, y1 = warp.roi(w, h)
    rw, rh = x1 - x0, y1 - y0
    if rw <= 0 or rh <= 0:
        return out
    step = int(np.clip(warp.sigma / 10.0, 4, 16))
    max_pix = 4_000_000
    rows = int(max(16, min(1024, max_pix // max(rw, 1))))
    nx = -(-rw // step)
    gx = x0 + (np.arange(nx) + 0.5) * step                    # node positions (Qt coords)
    xs = np.arange(x0, x1, dtype=np.float32)[None, :]
    ntiles = -(-rh // rows)
    for t in range(ntiles):
        if cancel is not None and cancel():
            break
        ty0 = y0 + t * rows
        ty1 = min(y1, ty0 + rows)
        th = ty1 - ty0
        ny = -(-th // step)
        gy = ty0 + (np.arange(ny) + 0.5) * step
        GX, GY = np.meshgrid(gx, gy)
        vx, vy = warp.displacement(GX, GY)
        vx = cv2.resize(vx.astype(np.float32), (nx * step, ny * step), interpolation=cv2.INTER_LINEAR)[:th, :rw]
        vy = cv2.resize(vy.astype(np.float32), (nx * step, ny * step), interpolation=cv2.INTER_LINEAR)[:th, :rw]
        ys = np.arange(ty0, ty1, dtype=np.float32)[:, None]
        mapx = vx + xs        # q = (x+0.5, y+0.5); sample at q+v; cv index = that - 0.5
        mapy = vy + ys
        tile = cv2.remap(img, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        out[ty0:ty1, x0:x1] = tile
        if progress is not None:
            progress((t + 1) / ntiles)
    return out


# --------------------------------------------------------------------------------------
# refine_point (snap)
# --------------------------------------------------------------------------------------
def _gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def _crop_pad(img: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    """img[y0:y1, x0:x1] with 255 padding outside the image."""
    h, w = img.shape[:2]
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if cx0 == x0 and cy0 == y0 and cx1 == x1 and cy1 == y1:
        return img[y0:y1, x0:x1]
    out = np.full((y1 - y0, x1 - x0), 255, dtype=img.dtype)
    if cx1 > cx0 and cy1 > cy0:
        out[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0] = img[cy0:cy1, cx0:cx1]
    return out


def _template(ref_img, ref_pt, R, L):
    """Patch (2R+1)^2 of the reference centred on ref_pt in moving orientation (matrix L)."""
    m = R + 3                                    # extra margin for the blur
    size = 2 * m + 1
    px, py = float(ref_pt[0]), float(ref_pt[1])
    if L is None:
        # integer shift crop + sub-pixel translation via warpAffine
        ref_to_t = _T(m + 0.5, m + 0.5) @ _T(-px, -py)
    else:
        ref_to_t = _T(m + 0.5, m + 0.5) @ L @ _T(-px, -py)
    # restrict to a local region of the reference for speed
    rad = int(math.ceil(m * 1.6 + 4))
    ix, iy = int(math.floor(px)), int(math.floor(py))
    sub = _crop_pad(ref_img, ix - rad, iy - rad, ix + rad + 1, iy + rad + 1)
    shift = _T(ix - rad, iy - rad)               # sub coords -> ref coords (translation)
    A = ref_to_t @ shift
    Acv = _qt_to_cv(A)
    return cv2.warpAffine(sub, Acv[:2], (size, size), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=255)


_MIN_CURV = 0.02


def refine_point(ref_img: np.ndarray, ref_pt, mov_img: np.ndarray, guess_pt,
                 ref_to_mov: Optional[np.ndarray] = None,
                 patch_radius: int = 24, search_radius: int = 40,
                 min_score: float = 0.6):
    R, S = int(patch_radius), int(search_radius)
    ref_img, mov_img = _gray(ref_img), _gray(mov_img)
    L = None
    if ref_to_mov is not None:
        L = np.eye(3)
        L[:2, :2] = _local_linear(np.asarray(ref_to_mov, dtype=np.float64),
                                  np.asarray(ref_pt, dtype=np.float64))
    t = _template(ref_img, ref_pt, R, L)
    t = cv2.GaussianBlur(t, (0, 0), 1.0)
    m = R + 3
    tpl = t[m - R:m + R + 1, m - R:m + R + 1]
    if float(tpl.std()) < 12.0:
        return None
    gx, gy = float(guess_pt[0]), float(guess_pt[1])
    ix, iy = int(math.floor(gx)), int(math.floor(gy))   # pixel containing the guess
    pad = 3
    x0, y0 = ix - S - R - pad, iy - S - R - pad
    x1, y1 = ix + S + R + pad + 1, iy + S + R + pad + 1
    reg = _crop_pad(mov_img, x0, y0, x1, y1)
    regfull = cv2.GaussianBlur(reg, (0, 0), 1.0)
    reg = regfull[pad:-pad, pad:-pad]
    res = cv2.matchTemplate(reg, tpl, cv2.TM_CCOEFF_NORMED)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, best, _, (px, py) = cv2.minMaxLoc(res)
    if best < min_score:
        return None
    rh, rw = res.shape
    if px <= 0 or py <= 0 or px >= rw - 1 or py >= rh - 1:
        return None
    # ambiguity: strongest peak outside the main lobe
    r2 = res.copy()
    k = 5
    r2[max(0, py - k):py + k + 1, max(0, px - k):px + k + 1] = -1.0
    if float(r2.max()) > best - 0.05:
        return None

    def parab(a, b, c):
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-12 else float(np.clip(0.5 * (a - c) / d, -1, 1))

    # reject ridge-like peaks (a single long line): both principal curvatures must be strong
    c = res[py, px]
    hxx = res[py, px - 1] - 2 * c + res[py, px + 1]
    hyy = res[py - 1, px] - 2 * c + res[py + 1, px]
    hxy = 0.25 * (res[py + 1, px + 1] - res[py + 1, px - 1] - res[py - 1, px + 1] + res[py - 1, px - 1])
    tr, det = -(hxx + hyy), hxx * hyy - hxy * hxy
    lam_min = 0.5 * tr - math.sqrt(max(0.0, 0.25 * tr * tr - det))
    if lam_min < _MIN_CURV:
        return None

    dx = parab(res[py, px - 1], res[py, px], res[py, px + 1])
    dy = parab(res[py - 1, px], res[py, px], res[py + 1, px])
    # result (j,i) <-> template centre at mov pixel index (ix - S + j); Qt = index + 0.5
    # sharpen the sub-pixel estimate with an ECC translation fit around the integer peak
    mg = pad
    sub = regfull[py:py + 2 * R + 1 + 2 * mg, px:px + 2 * R + 1 + 2 * mg]   # template origin at (mg, mg)
    if sub.shape[0] == 2 * R + 1 + 2 * mg and sub.shape[1] == 2 * R + 1 + 2 * mg:
        try:
            W = np.array([[1, 0, mg], [0, 1, mg]], dtype=np.float32)
            _, W = cv2.findTransformECC(tpl.astype(np.float32), sub.astype(np.float32), W,
                                        cv2.MOTION_TRANSLATION,
                                        (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 1e-4),
                                        None, 1)
            ex, ey = float(W[0, 2]) - mg, float(W[1, 2]) - mg
            if abs(ex - dx) < 1.0 and abs(ey - dy) < 1.0:
                dx, dy = ex, ey
        except cv2.error:
            pass
    x = ix - S + px + dx + 0.5
    y = iy - S + py + dy + 0.5
    return (float(x), float(y)), float(best)


# --------------------------------------------------------------------------------------
# auto_align
# --------------------------------------------------------------------------------------
@dataclass
class AutoAlignResult:
    ok: bool
    matrix: Optional[np.ndarray]
    pairs_src: np.ndarray
    pairs_dst: np.ndarray
    inliers: int
    rms: float
    message: str
    overlap_ncc: float = 0.0       # independent agreement of the ink maps in the overlap


_DEBUG = False
_LINES = True
_OK_MSG = "Aligned automatically – check the overlay"
_FAIL_MSG = "Couldn't find a reliable match – use Match points"


def _fail(msg: str = _FAIL_MSG, inliers: int = 0) -> AutoAlignResult:
    return AutoAlignResult(False, None, np.zeros((0, 2)), np.zeros((0, 2)), inliers, float("inf"), msg)


def _clip_rect(c, w, h):
    x0, y0, x1, y1 = c
    return (int(max(0, min(w, round(x0)))), int(max(0, min(h, round(y0)))),
            int(max(0, min(w, round(x1)))), int(max(0, min(h, round(y1)))))


def _rect_corners(r):
    x0, y0, x1, y1 = r
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)


def _detect(small: np.ndarray, kind: str, mask=None):
    if kind == "sift":
        det = cv2.SIFT_create(nfeatures=6000, contrastThreshold=0.02, edgeThreshold=15)
    else:
        det = cv2.ORB_create(nfeatures=8000, scaleFactor=1.2, nlevels=8, edgeThreshold=15,
                             fastThreshold=8)
    return det.detectAndCompute(small, mask)


def _match_features(ra, rb, kind, cancel):
    """Return arrays of matched keypoint positions (cv coords of the small images)."""
    kpa, da = ra
    kpb, db = rb
    if da is None or db is None or len(kpa) < 10 or len(kpb) < 10:
        return None
    norm = cv2.NORM_L2 if kind == "sift" else cv2.NORM_HAMMING
    bf = cv2.BFMatcher(norm)
    ab = bf.knnMatch(da, db, k=2)
    ba = bf.knnMatch(db, da, k=2)
    ratio = 0.85
    best_ba = {}
    for m in ba:
        if len(m) == 2 and m[0].distance < ratio * m[1].distance:
            best_ba[m[0].queryIdx] = m[0].trainIdx
    pa, pb = [], []
    for m in ab:
        if len(m) == 2 and m[0].distance < ratio * m[1].distance:
            if best_ba.get(m[0].trainIdx, -1) == m[0].queryIdx:
                pa.append(kpa[m[0].queryIdx].pt)
                pb.append(kpb[m[0].trainIdx].pt)
    if len(pa) < 8:
        return None
    return np.array(pa, dtype=np.float64), np.array(pb, dtype=np.float64)


def _usable_small(small: np.ndarray, f: float, inset: float = 0.0) -> np.ndarray:
    """uint8 mask (255 = usable) on a downsampled image: excludes large dark film regions
    (bands, rounded corners, dense speckle) and an inset margin on every side."""
    k = max(9, int(round(120 * f))) | 1
    mean = cv2.blur(small, (k, k))
    ok = (mean >= 150).astype(np.uint8)
    ok = cv2.erode(ok, np.ones((k // 2 | 1, k // 2 | 1), np.uint8))
    h, w = small.shape[:2]
    mx, my = int(round(inset * w)), int(round(inset * h))
    if mx or my:
        ok[:my], ok[h - my:], ok[:, :mx], ok[:, w - mx:] = 0, 0, 0, 0
    return ok * 255


def _coarse_match(ref_img, ref_reg, mov_img, mov_reg, f, cancel, use_mask=False):
    """Estimate A (mov coords -> ref coords, full-res Qt) from the given regions."""
    rx0, ry0, rx1, ry1 = ref_reg
    mx0, my0, mx1, my1 = mov_reg
    if rx1 - rx0 < 64 or ry1 - ry0 < 64 or mx1 - mx0 < 64 or my1 - my0 < 64:
        return None, 0
    sr = cv2.resize(ref_img[ry0:ry1, rx0:rx1], None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    sm = cv2.resize(mov_img[my0:my1, mx0:mx1], None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    fr = (sr.shape[1] / (rx1 - rx0), sr.shape[0] / (ry1 - ry0))
    fm = (sm.shape[1] / (mx1 - mx0), sm.shape[0] / (my1 - my0))
    best = (None, 0)
    mask_r = mask_m = None
    if use_mask:
        mask_r, mask_m = _usable_small(sr, f, 0.05), _usable_small(sm, f, 0.05)
        if mask_r.mean() < 255 * 0.1 or mask_m.mean() < 255 * 0.1:
            return None, 0
    for kind in ("sift", "orb"):
        if cancel is not None and cancel():
            return None, 0
        try:
            ra, rb = _detect(sr, kind, mask_r), _detect(sm, kind, mask_m)
            mt = _match_features(ra, rb, kind, cancel)
        except cv2.error:
            mt = None
        if mt is None:
            continue
        pr, pm = mt
        # small cv coords -> full-res Qt coords
        pr_f = np.stack([(pr[:, 0] + 0.5) / fr[0] + rx0, (pr[:, 1] + 0.5) / fr[1] + ry0], 1)
        pm_f = np.stack([(pm[:, 0] + 0.5) / fm[0] + mx0, (pm[:, 1] + 0.5) / fm[1] + my0], 1)
        thr = 2.5 / f
        A, inl = cv2.estimateAffinePartial2D(pm_f, pr_f, method=cv2.RANSAC,
                                             ransacReprojThreshold=thr, maxIters=5000,
                                             confidence=0.999, refineIters=10)
        if A is None:
            continue
        n_in = int(inl.sum())
        M = np.vstack([A, [0, 0, 1.0]])
        s = math.sqrt(abs(np.linalg.det(M[:2, :2])))
        if not (0.8 < s < 1.25):
            continue
        if n_in > best[1]:
            best = (M, n_in)
        if n_in >= 40:
            break
    return best


_SCALE_LO, _SCALE_HI = 0.995, 1.005      # same-magnification prior (film sections of one drawing)


def _fit_sim(src, dst, prior=True):
    """Similarity fit.  With the magnification prior a scale outside the prior (film distortion
    absorbed by a narrow overlap) is replaced by a rigid fit."""
    M = _umeyama(src, dst, True)
    if not prior:
        return M
    s = math.sqrt(abs(np.linalg.det(M[:2, :2])))
    if not (_SCALE_LO < s < _SCALE_HI):
        M = _umeyama(src, dst, False)
    return M


def _ransac_similarity(p_mov, p_ref, thr, rng, iters=400, prior=False):
    """Robust mov->ref similarity; returns (M, inlier mask)."""
    n = len(p_mov)
    zm = p_mov[:, 0] + 1j * p_mov[:, 1]
    zr = p_ref[:, 0] + 1j * p_ref[:, 1]
    i = rng.integers(0, n, iters)
    j = rng.integers(0, n, iters)
    ok = (i != j) & (np.abs(zm[i] - zm[j]) > 20)
    i, j = i[ok], j[ok]
    if len(i) == 0:
        return None, np.zeros(n, bool)
    a = (zr[i] - zr[j]) / (zm[i] - zm[j])
    b = zr[i] - a * zm[i]
    err = np.abs(a[:, None] * zm[None, :] + b[:, None] - zr[None, :])
    # scale sanity
    lo, hi = (_SCALE_LO - 0.01, _SCALE_HI + 0.01) if prior else (0.8, 1.25)
    good = (np.abs(a) > lo) & (np.abs(a) < hi)
    cnt = (err < thr).sum(1) * good
    k = int(np.argmax(cnt))
    mask = err[k] < thr
    if mask.sum() < 3:
        return None, mask
    fit = (lambda a, b: _fit_sim(a, b)) if prior else (lambda a, b: _umeyama(a, b, True))
    for _ in range(5):
        M = fit(p_mov[mask], p_ref[mask])
        e = np.sqrt(((_apply(M, p_mov) - p_ref) ** 2).sum(1))
        new = e < thr
        if new.sum() < 3 or (new == mask).all():
            break
        mask = new
    M = fit(p_mov[mask], p_ref[mask])
    return M, mask


def _farthest_subset(pts: np.ndarray, k: int) -> np.ndarray:
    n = len(pts)
    if n <= k:
        return np.arange(n)
    c = pts.mean(0)
    idx = [int(np.argmax(((pts - c) ** 2).sum(1)))]
    d = ((pts - pts[idx[0]]) ** 2).sum(1)
    while len(idx) < k:
        j = int(np.argmax(d))
        idx.append(j)
        d = np.minimum(d, ((pts - pts[j]) ** 2).sum(1))
    return np.array(sorted(idx))


def _corner_candidates(ref_img, box, n):
    """Corner-like (unambiguous) template positions of the reference inside box (full-res Qt)."""
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    if x1 - x0 < 16 or y1 - y0 < 16:
        return np.zeros((0, 2))
    g = 0.5
    sm = cv2.resize(ref_img[y0:y1, x0:x1], None, fx=g, fy=g, interpolation=cv2.INTER_AREA)
    ink = cv2.GaussianBlur((255 - sm).astype(np.float32) / 255.0, (0, 0), 1.2)
    pts = cv2.goodFeaturesToTrack(ink, n, 0.02, 10, blockSize=7)
    if pts is None:
        return np.zeros((0, 2))
    pts = pts.reshape(-1, 2)
    return np.stack([(pts[:, 0] + 0.5) * (x1 - x0) / sm.shape[1] + x0,
                     (pts[:, 1] + 0.5) * (y1 - y0) / sm.shape[0] + y0], 1)


def _fine_pass(ref_img, ref_crop, mov_img, mov_crop, A, n_grid, n_max, R, S, rng, cancel, progress_cb=None,
               corners=False):
    """Refine points on a grid in the overlap.  Returns (p_ref (K,2), p_mov (K,2))."""
    Ainv = np.linalg.inv(A)
    rx0, ry0, rx1, ry1 = ref_crop
    mx0, my0, mx1, my1 = mov_crop
    poly = _apply(A, _rect_corners(mov_crop))
    bx0 = max(rx0, poly[:, 0].min()) + R + 6
    by0 = max(ry0, poly[:, 1].min()) + R + 6
    bx1 = min(rx1, poly[:, 0].max()) - R - 6
    by1 = min(ry1, poly[:, 1].max()) - R - 6
    if bx1 - bx0 < 8 or by1 - by0 < 8:
        return np.zeros((0, 2)), np.zeros((0, 2))
    if corners:
        cand = _corner_candidates(ref_img, (bx0, by0, bx1, by1), n_max * 3)
    else:
        xs = np.linspace(bx0, bx1, n_grid)
        ys = np.linspace(by0, by1, n_grid)
        jit = 0.3 * min((bx1 - bx0), (by1 - by0)) / n_grid
        cand = np.array([(x, y) for y in ys for x in xs]) + rng.uniform(-jit, jit, (n_grid * n_grid, 2))
    if len(cand) == 0:
        return np.zeros((0, 2)), np.zeros((0, 2))
    guess = _apply(Ainv, cand)
    m = R + S + 6
    inside = ((guess[:, 0] > mx0 + m) & (guess[:, 0] < mx1 - m) &
              (guess[:, 1] > my0 + m) & (guess[:, 1] < my1 - m) &
              (cand[:, 0] > rx0 + R + 4) & (cand[:, 0] < rx1 - R - 4) &
              (cand[:, 1] > ry0 + R + 4) & (cand[:, 1] < ry1 - R - 4))
    cand, guess = cand[inside], guess[inside]
    # structure ranking
    sc = np.zeros(len(cand))
    for i, (x, y) in enumerate(cand):
        ix, iy = int(x), int(y)
        patch = ref_img[iy - R:iy + R + 1:2, ix - R:ix + R + 1:2]
        sc[i] = patch.std() if patch.mean() > 150 else 0.0     # skip film borders / dark areas
    keep = np.where(sc > 25)[0]
    if corners:
        keep = keep[:n_max]
    elif len(keep) > n_max:
        keep = rng.choice(keep, n_max, replace=False)
    pr, pm = [], []
    for c, i in enumerate(keep):
        if cancel is not None and cancel():
            break
        r = refine_point(ref_img, cand[i], mov_img, guess[i], ref_to_mov=Ainv,
                         patch_radius=R, search_radius=S, min_score=0.6)
        if r is not None:
            pr.append(cand[i])
            pm.append(r[0])
    if not pr:
        return np.zeros((0, 2)), np.zeros((0, 2))
    return np.array(pr), np.array(pm)


# ---- translation search (narrow / repetitive overlaps) ------------------------------------
def _ink_small(img, crop, f):
    """Blurred ink map (float32, 1 = ink) and usable mask of a crop, downsampled by ~f.
    Large dark film regions are excluded from the mask.  Returns (ink, mask, (fx, fy))."""
    x0, y0, x1, y1 = crop
    s = cv2.resize(img[y0:y1, x0:x1], None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    fx, fy = s.shape[1] / (x1 - x0), s.shape[0] / (y1 - y0)
    ink = (255 - s).astype(np.float32) / 255.0
    k = max(5, int(round(120 * f))) | 1
    ok = (cv2.blur(ink, (k, k)) < 0.45).astype(np.uint8)
    ok = cv2.erode(ok, np.ones((3, 3), np.uint8))
    ink = cv2.GaussianBlur(np.minimum(1.0, 3.0 * ink), (0, 0), 1.0) * ok
    return ink.astype(np.float32), ok.astype(np.float32), (fx, fy)


def _xcorr_full(a, t):
    """Full cross-correlation of a with template t (zero padded); output index (iy, ix) means
    the template origin sits at (ix - (tw-1), iy - (th-1)) in a."""
    th, tw = t.shape
    pad = cv2.copyMakeBorder(a, th - 1, th - 1, tw - 1, tw - 1, cv2.BORDER_CONSTANT, value=0)
    return cv2.matchTemplate(pad, t, cv2.TM_CCORR)


def _translation_candidates(ref_img, ref_crop, mov_img, mov_crop, f=0.125, k=4, cancel=None):
    """Masked normalised cross-correlation of downsampled ink maps over all translations.
    Returns a list of (A, ncc) with A = pure translation mov -> ref (full-res), best first.
    Works for any overlap direction; the overlap must cover >= 2 % of the moving crop."""
    R, RM, (rfx, rfy) = _ink_small(ref_img, ref_crop, f)
    M, MM, (mfx, mfy) = _ink_small(mov_img, mov_crop, f)
    th, tw = M.shape
    if min(R.shape) < 16 or min(M.shape) < 16:
        return []
    P = _xcorr_full(R, M)
    S1 = _xcorr_full(R, MM)
    S2 = _xcorr_full(RM, M)
    Q1 = _xcorr_full(R * R, MM)
    Q2 = _xcorr_full(RM, M * M)
    W = _xcorr_full(RM, MM)
    if cancel is not None and cancel():
        return []
    Wc = np.maximum(W, 1.0)
    eps = 0.005
    num = P - S1 * S2 / Wc
    v1 = np.maximum(Q1 - S1 * S1 / Wc, 0) + eps * Wc
    v2 = np.maximum(Q2 - S2 * S2 / Wc, 0) + eps * Wc
    C = num / np.sqrt(v1 * v2)
    C = np.where(W >= 0.02 * M.size, C, -1.0).astype(np.float32)
    dil = cv2.dilate(C, np.ones((15, 15), np.uint8))
    pk = np.argwhere((C == dil) & (C > 0.15))
    if len(pk) == 0:
        return []
    vals = C[pk[:, 0], pk[:, 1]]
    out = []
    for o in np.argsort(-vals)[:k]:
        iy, ix = pk[o]
        tx = (ix - (tw - 1) + 0.0) / rfx + ref_crop[0] - mov_crop[0] * 1.0
        ty = (iy - (th - 1) + 0.0) / rfy + ref_crop[1] - mov_crop[1] * 1.0
        out.append((_T(tx, ty), float(vals[o])))
    return out


def _ecc_refine(maps, ref_crop, mov_crop, A):
    """Refine a mov -> ref candidate (rotation + translation) by ECC on the blurred ink maps in the
    overlap region, coarse to fine.  maps: [(ref_ink, mov_ink, mov_mask, (rfx,rfy), (mfx,mfy)), ...].
    Returns the refined full-res matrix (or A unchanged if ECC does not converge / drifts)."""
    cur = np.asarray(A, dtype=np.float64)
    for (Ri, Mi, Mm, (rfx, rfy), (mfx, mfy)) in maps:
        Sr = np.diag([rfx, rfy, 1.0]) @ _T(-ref_crop[0], -ref_crop[1])
        Sm = np.diag([mfx, mfy, 1.0]) @ _T(-mov_crop[0], -mov_crop[1])
        B = Sr @ cur @ np.linalg.inv(Sm)                       # mov small -> ref small (Qt)
        h, w = Ri.shape
        poly = _apply(B, _rect_corners((0, 0, Mi.shape[1], Mi.shape[0])))
        x0, y0 = int(max(0, np.floor(poly[:, 0].min()))), int(max(0, np.floor(poly[:, 1].min())))
        x1, y1 = int(min(w, np.ceil(poly[:, 0].max()))), int(min(h, np.ceil(poly[:, 1].max())))
        if x1 - x0 < 24 or y1 - y0 < 24:
            return cur
        tpl = np.ascontiguousarray(Ri[y0:y1, x0:x1])
        try:
            Wq = np.linalg.inv(B) @ _T(x0, y0)                  # box small -> mov small (Qt)
            Wcv = _qt_to_cv(Wq)[:2].astype(np.float32)
            inp_mask = (Mm > 0.5).astype(np.uint8) * 255
            _, Wcv = cv2.findTransformECC(tpl, Mi, Wcv, cv2.MOTION_EUCLIDEAN,
                                          (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 1e-5),
                                          inp_mask, 5)
        except cv2.error:
            return cur
        Wq = _T(0.5, 0.5) @ np.vstack([Wcv.astype(np.float64), [0, 0, 1.0]]) @ _T(-0.5, -0.5)
        Bn = np.linalg.inv(Wq @ _T(-x0, -y0))
        new = np.linalg.inv(Sr) @ Bn @ Sm
        if np.hypot(*(new[:2, 2] - A[:2, 2])) > 60 or abs(math.degrees(math.atan2(new[1, 0], new[0, 0]))) > 3:
            return cur
        cur = new
    return cur


def _lsd_segments(gray, min_len):
    """Long straight segments (x1, y1, x2, y2, length) of a grayscale image (LSD)."""
    try:
        det = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
        lines = det.detect(gray)[0]
    except (cv2.error, AttributeError):
        return np.zeros((0, 5))
    if lines is None:
        return np.zeros((0, 5))
    l = lines.reshape(-1, 4).astype(np.float64)
    ln = np.hypot(l[:, 2] - l[:, 0], l[:, 3] - l[:, 1])
    keep = ln >= min_len
    return np.hstack([l[keep], ln[keep, None]])


def _line_check(ref_img, ref_crop, mov_img, mov_crop, M, g=0.5):
    """Straight-line continuity across the seam.  Long segments are detected in the overlap of
    both sheets (the moving one warped by M); segments that continue each other (same direction,
    close perpendicular offset) give (a) a precise relative-rotation correction, (b) a score:
    fraction of the reference line length that has a partner.
    Returns (dtheta_deg, n_pairs, matched_fraction, median_offset_px_fullres); dtheta is the rotation
    to apply to the moving sheet (about the overlap centre) so the paired lines become parallel."""
    poly = _apply(M, _rect_corners(mov_crop))
    x0 = max(ref_crop[0], poly[:, 0].min()); y0 = max(ref_crop[1], poly[:, 1].min())
    x1 = min(ref_crop[2], poly[:, 0].max()); y1 = min(ref_crop[3], poly[:, 1].max())
    if x1 - x0 < 60 or y1 - y0 < 60:
        return 0.0, 0, 0.0, 0.0
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    w, h = int((x1 - x0) * g), int((y1 - y0) * g)
    rs = cv2.resize(ref_img[y0:y1, x0:x1], (w, h), interpolation=cv2.INTER_AREA)
    Mb = np.diag([w / (x1 - x0), h / (y1 - y0), 1.0]) @ _T(-x0, -y0) @ M
    Acv = _qt_to_cv(Mb)
    mw = cv2.warpAffine(mov_img, Acv[:2], (w, h), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_CONSTANT,
                        borderValue=255) if False else None
    mx0, my0, mx1, my1 = mov_crop
    ms = cv2.resize(mov_img[my0:my1, mx0:mx1], None, fx=g, fy=g, interpolation=cv2.INTER_AREA)
    fxm, fym = ms.shape[1] / (mx1 - mx0), ms.shape[0] / (my1 - my0)
    Ms = _qt_to_cv(Mb @ _T(mx0, my0) @ np.diag([1 / fxm, 1 / fym, 1.0]))
    mw = cv2.warpAffine(ms, Ms[:2], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                        borderValue=255)
    min_len = max(40.0, 0.12 * max(w, h))
    a, b = _lsd_segments(rs, min_len), _lsd_segments(mw, min_len)
    if len(a) == 0 or len(b) == 0:
        return 0.0, 0, 0.0, 0.0
    ta = np.arctan2(a[:, 3] - a[:, 1], a[:, 2] - a[:, 0])
    tb = np.arctan2(b[:, 3] - b[:, 1], b[:, 2] - b[:, 0])
    ca = np.stack([(a[:, 0] + a[:, 2]) / 2, (a[:, 1] + a[:, 3]) / 2], 1)
    cb = np.stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2], 1)
    dth, offs, wts, matched = [], [], [], 0.0
    for i in range(len(a)):
        d = (tb - ta[i] + np.pi / 2) % np.pi - np.pi / 2            # direction difference
        n = np.array([-math.sin(ta[i]), math.cos(ta[i])])           # normal of ref line
        u = np.array([math.cos(ta[i]), math.sin(ta[i])])
        rel = cb - ca[i]
        perp, along = rel @ n, rel @ u
        ok = (np.abs(d) < math.radians(1.5)) & (np.abs(perp) < 6.0) & (np.abs(along) < 0.5 * (a[i, 4] + b[:, 4]))
        if ok.any():
            j = np.where(ok)[0][np.argmax(b[ok, 4])]
            dth.append(d[j]); offs.append(perp[j]); wts.append(min(a[i, 4], b[j, 4])); matched += a[i, 4]
    if len(dth) == 0:
        return 0.0, 0, 0.0, 0.0
    dth, offs, wts = np.array(dth), np.array(offs), np.array(wts)
    order = np.argsort(dth)
    cw = np.cumsum(wts[order])
    med = float(dth[order][np.searchsorted(cw, 0.5 * cw[-1])])    # length-weighted median
    frac = matched / float(a[:, 4].sum())
    return -math.degrees(med), len(dth), float(frac), float(np.median(offs)) / g


def _rotate_about(M, deg, centre):
    c = np.asarray(centre, dtype=np.float64)
    return _T(*c) @ np.array([[math.cos(math.radians(deg)), -math.sin(math.radians(deg)), 0],
                              [math.sin(math.radians(deg)), math.cos(math.radians(deg)), 0],
                              [0, 0, 1.0]]) @ _T(*(-c)) @ M


def _line_rotation_fix(ref_img, ref_crop, mov_img, mov_crop, M, Pr, Pm):
    """Long straight lines crossing the seam give a much more precise relative rotation than point
    matches (which absorb film distortion).  Rotate the moving sheet about the overlap centre so
    the paired lines become parallel -- only with enough line pairs, a small correction and
    without hurting the point agreement."""
    try:
        d, n, frac, off = _line_check(ref_img, ref_crop, mov_img, mov_crop, M)
        if n < 5 or frac < 0.5 or abs(d) < 0.02 or abs(d) > 0.6:
            return M, "lines: n=%d frac=%.2f (no correction)" % (n, frac)
        poly = _apply(M, _rect_corners(mov_crop))
        c = [0.5 * (max(ref_crop[0], poly[:, 0].min()) + min(ref_crop[2], poly[:, 0].max())),
             0.5 * (max(ref_crop[1], poly[:, 1].min()) + min(ref_crop[3], poly[:, 1].max()))]
        M2 = _rotate_about(M, d, c)
        d2, n2, frac2, off2 = _line_check(ref_img, ref_crop, mov_img, mov_crop, M2)
        e1 = np.median(np.hypot(*(_apply(M, Pm) - Pr).T))
        e2 = np.median(np.hypot(*(_apply(M2, Pm) - Pr).T))
        if abs(d2) < abs(d) and frac2 >= frac - 0.05 and e2 < e1 + 1.5:
            return M2, "lines: n=%d rot %.3f deg applied (pt err %.2f->%.2f px)" % (n, d, e1, e2)
        return M, "lines: n=%d rot %.3f rejected" % (n, d)
    except Exception:
        return M, ""


def _overlap_ncc(ref_img, ref_crop, mov_img, mov_crop, M, g=0.25):
    """Independent agreement measure: NCC of the blurred ink maps over the overlap of the
    moving crop (mapped with M) and the reference crop.  Returns (ncc, overlap fraction)."""
    poly = _apply(M, _rect_corners(mov_crop))
    x0 = max(ref_crop[0], poly[:, 0].min()); y0 = max(ref_crop[1], poly[:, 1].min())
    x1 = min(ref_crop[2], poly[:, 0].max()); y1 = min(ref_crop[3], poly[:, 1].max())
    if x1 - x0 < 40 or y1 - y0 < 40:
        return 0.0, 0.0
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    w, h = max(1, int(round((x1 - x0) * g))), max(1, int(round((y1 - y0) * g)))
    rs = cv2.resize(ref_img[y0:y1, x0:x1], (w, h), interpolation=cv2.INTER_AREA)
    # moving image -> overlap-box small coordinates
    Mb = np.diag([w / (x1 - x0), h / (y1 - y0), 1.0]) @ _T(-x0, -y0) @ M
    # sample the moving image through a pre-shrunk copy for speed/anti-aliasing
    gm = g * 0.9
    mx0, my0, mx1, my1 = mov_crop
    ms = cv2.resize(mov_img[my0:my1, mx0:mx1], None, fx=gm, fy=gm, interpolation=cv2.INTER_AREA)
    fxm, fym = ms.shape[1] / (mx1 - mx0), ms.shape[0] / (my1 - my0)
    Ms = Mb @ _T(mx0, my0) @ np.diag([1 / fxm, 1 / fym, 1.0])
    Acv = _qt_to_cv(Ms)
    mw = cv2.warpAffine(ms, Acv[:2], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                        borderValue=255)
    valid = cv2.warpAffine(np.full(ms.shape, 255, np.uint8), Acv[:2], (w, h), flags=cv2.INTER_NEAREST,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0) > 0
    a = cv2.GaussianBlur(np.minimum(1.0, 3 * (255 - rs).astype(np.float32) / 255), (0, 0), 1.0)
    b = cv2.GaussianBlur(np.minimum(1.0, 3 * (255 - mw).astype(np.float32) / 255), (0, 0), 1.0)
    k = 15
    dens = cv2.blur((255 - rs).astype(np.float32) / 255, (k, k))
    valid &= dens < 0.45
    n = int(valid.sum())
    if n < 200:
        return 0.0, 0.0
    av, bv = a[valid], b[valid]
    av, bv = av - av.mean(), bv - bv.mean()
    den = math.sqrt(float((av * av).sum() * (bv * bv).sum())) + 1e-9
    return float((av * bv).sum() / den), n / max(1.0, w * h)


def _fine_pass_both(ref_img, ref_crop, mov_img, mov_crop, A, n_max, R, S, rng, cancel):
    """Corner-based fine pass in both directions (reference corners -> moving image and moving
    corners -> reference image), so the evidence does not depend on which sheet is the reference."""
    pr, pm = _fine_pass(ref_img, ref_crop, mov_img, mov_crop, A, 20, n_max, R, S, rng, cancel, corners=True)
    try:
        Ai = np.linalg.inv(A)
    except np.linalg.LinAlgError:
        return pr, pm
    qm, qr = _fine_pass(mov_img, mov_crop, ref_img, ref_crop, Ai, 20, n_max, R, S, rng, cancel, corners=True)
    if len(qr):
        pr = np.vstack([pr, qr]) if len(pr) else qr
        pm = np.vstack([pm, qm]) if len(pm) else qm
    return pr, pm


def auto_align(ref_img, ref_matrix, ref_crop, mov_img, mov_crop, mov_matrix_guess=None,
               progress=None, cancel=None) -> AutoAlignResult:
    try:
        return _auto_align(ref_img, ref_matrix, ref_crop, mov_img, mov_crop,
                           mov_matrix_guess, progress, cancel)
    except Exception as e:  # never raise into the UI
        r = _fail()
        r.message = _FAIL_MSG
        r.__dict__["error"] = repr(e)
        return r


def _auto_align(ref_img, ref_matrix, ref_crop, mov_img, mov_crop, mov_matrix_guess, progress, cancel):
    prog = progress or (lambda f: None)
    cancelled = (lambda: bool(cancel and cancel()))
    ref_img, mov_img = _gray(ref_img), _gray(mov_img)
    ref_matrix = np.asarray(ref_matrix, dtype=np.float64)
    rh, rw = ref_img.shape[:2]
    mh, mw = mov_img.shape[:2]
    ref_crop = _clip_rect(ref_crop, rw, rh)
    mov_crop = _clip_rect(mov_crop, mw, mh)
    rng = np.random.default_rng(12345)
    prog(0.0)

    # ---------------- stage 1: coarse -------------------------------------------------
    regions = []
    if mov_matrix_guess is not None:
        try:
            G = np.asarray(mov_matrix_guess, dtype=np.float64)
            wr = _apply(ref_matrix, _rect_corners(ref_crop))
            wm = _apply(G, _rect_corners(mov_crop))
            ox0, oy0 = max(wr[:, 0].min(), wm[:, 0].min()), max(wr[:, 1].min(), wm[:, 1].min())
            ox1, oy1 = min(wr[:, 0].max(), wm[:, 0].max()), min(wr[:, 1].max(), wm[:, 1].max())
            if ox1 - ox0 > 50 and oy1 - oy0 > 50:
                px, py = 0.25 * (ox1 - ox0) + 50, 0.25 * (oy1 - oy0) + 50
                wc = _rect_corners((ox0 - px, oy0 - py, ox1 + px, oy1 + py))
                rc = _apply(np.linalg.inv(ref_matrix), wc)
                mc = _apply(np.linalg.inv(G), wc)

                def bb(c, crop, w, h):
                    r = (c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max())
                    r = (max(r[0], crop[0]), max(r[1], crop[1]), min(r[2], crop[2]), min(r[3], crop[3]))
                    return _clip_rect(r, w, h)
                regions.append((bb(rc, ref_crop, rw, rh), bb(mc, mov_crop, mw, mh)))
        except np.linalg.LinAlgError:
            pass
    regions.append((ref_crop, mov_crop))

    R = 24
    maps = []
    for fe in (0.125, 0.25):
        Ri, _, rf = _ink_small(ref_img, ref_crop, fe)
        Mi, Mm, mf = _ink_small(mov_img, mov_crop, fe)
        maps.append((Ri, Mi, Mm, rf, mf))
    centre = np.array([[0.5 * (mov_crop[0] + mov_crop[2]), 0.5 * (mov_crop[1] + mov_crop[3])]])
    evals = []                       # (score, pr, pm, M1, mask, centre, agreement)

    def evaluate(cands):
        """Pass 1 for every hypothesis; scores = inliers * global ink agreement of the overlap."""
        for Ac in cands:
            Ac = _ecc_refine(maps, ref_crop, mov_crop, Ac)
            pr_c, pm_c = _fine_pass_both(ref_img, ref_crop, mov_img, mov_crop, Ac, 250, R, 30, rng, cancel)
            if cancelled() or len(pr_c) < 8:
                continue
            M1c, mask_c = _ransac_similarity(pm_c, pr_c, 4.0, rng, prior=True)
            if M1c is None or mask_c.sum() < 8:
                continue
            if abs(math.degrees(math.atan2(M1c[1, 0], M1c[0, 0]))) > 2.5:
                continue             # prior: sections of one sheet are (almost) pure translations
            cpos = _apply(M1c, centre)[0]
            dup = [e for e in evals if np.hypot(*(e[5] - cpos)) < 40]
            # global ink agreement over the whole implied overlap: a hypothesis that only matches a
            # repeated element (roller, bolt row) but disagrees elsewhere scores low here
            agree = max(0.0, _overlap_ncc(ref_img, ref_crop, mov_img, mov_crop, M1c)[0])
            score = float(mask_c.sum()) * agree
            if dup:                  # same hypothesis reached twice: keep the better one
                if dup[0][0] >= score:
                    continue
                evals.remove(dup[0])
            evals.append((score, pr_c, pm_c, M1c, mask_c, cpos, agree))
        evals.sort(key=lambda e: -e[0])

    def decided():
        if not evals:
            return False
        n_second = evals[1][0] if len(evals) > 1 else 0.0
        # enough evidence, plausible global agreement, and no competing hypothesis of similar
        # strength (repeated structures): otherwise don't guess
        return evals[0][4].sum() >= 10 and evals[0][6] >= 0.3 and evals[0][0] >= 1.5 * n_second

    # direct translation search first (works for narrow and repetitive overlaps) ...
    try:
        tc = [At for At, _c in _translation_candidates(ref_img, ref_crop, mov_img, mov_crop, cancel=cancel)]
    except cv2.error:
        tc = []
    prog(0.3)
    evaluate(tc)
    if cancelled():
        return _fail("Cancelled")
    n_in = 0
    if not decided():
        # ... feature matching as an additional hypothesis source (e.g. when the overlap is large
        # and contains rotated / unusual content)
        A = None
        for k, (rr, mr) in enumerate(regions):
            side = max(rr[2] - rr[0], rr[3] - rr[1], mr[2] - mr[0], mr[3] - mr[1], 1)
            f = min(1.0, 2400.0 / side)
            A, n_in = _coarse_match(ref_img, rr, mov_img, mr, f, cancel, use_mask=True)
            if cancelled():
                return _fail("Cancelled")
            if A is None or n_in < 20:
                A, n_in = _coarse_match(ref_img, rr, mov_img, mr, f, cancel, use_mask=False)
            if cancelled():
                return _fail("Cancelled")
            if A is not None and n_in >= 20:
                break
        if A is not None and n_in >= 20:
            evaluate([A])
        if cancelled():
            return _fail("Cancelled")
    prog(0.5)
    if _DEBUG:
        print('EVALS', [(round(e[0], 1), int(e[4].sum()), round(e[6], 2), np.round(e[5])) for e in evals])
    if not evals:
        return _fail(inliers=n_in)
    if not decided():
        return _fail(inliers=int(evals[0][4].sum()))
    _, pr, pm, M1, mask, _c, _a = evals[0]
    prog(0.6)
    # pass 2: tighter search around the improved estimate
    pr2, pm2 = _fine_pass(ref_img, ref_crop, mov_img, mov_crop, M1, 24, 120, R, 12, rng, cancel)
    pr3, pm3 = _fine_pass_both(ref_img, ref_crop, mov_img, mov_crop, M1, 250, R, 12, rng, cancel)
    if len(pr3):
        pr2 = np.vstack([pr2, pr3]) if len(pr2) else pr3
        pm2 = np.vstack([pm2, pm3]) if len(pm2) else pm3
    if cancelled():
        return _fail("Cancelled")
    P_ref = np.vstack([pr[mask], pr2]) if len(pr2) else pr[mask]
    P_mov = np.vstack([pm[mask], pm2]) if len(pr2) else pm[mask]
    M = M1
    inl = np.ones(len(P_ref), bool)
    for thr in (3.0, 2.0, 1.5, 1.5):
        M = _fit_sim(P_mov[inl], P_ref[inl])
        e = np.sqrt(((_apply(M, P_mov) - P_ref) ** 2).sum(1))
        new = e < thr
        if new.sum() < 8:
            break
        inl = new
    M = _fit_sim(P_mov[inl], P_ref[inl])
    e = np.sqrt(((_apply(M, P_mov[inl]) - P_ref[inl]) ** 2).sum(1))
    rms = float(np.sqrt(np.mean(e ** 2)))
    n_inl = int(inl.sum())
    prog(0.9)

    Pr, Pm = P_ref[inl], P_mov[inl]
    sel = _farthest_subset(Pr, 12)
    pairs_src = Pm[sel]
    pairs_dst = _apply(ref_matrix, Pr[sel])
    world_M = ref_matrix @ M
    ok = n_inl >= 8 and rms < 2.0
    line_info = ""
    if ok and _LINES:
        M, line_info = _line_rotation_fix(ref_img, ref_crop, mov_img, mov_crop, M, Pr, Pm)
        world_M = ref_matrix @ M
    ncc, _ov = _overlap_ncc(ref_img, ref_crop, mov_img, mov_crop, M) if ok else (0.0, 0.0)
    prog(1.0)
    if not ok:
        return AutoAlignResult(False, None, pairs_src, pairs_dst, n_inl, rms, _FAIL_MSG)
    res = AutoAlignResult(True, world_M, pairs_src, pairs_dst, n_inl, rms, _OK_MSG, ncc)
    res.__dict__["lines"] = line_info
    return res


# --------------------------------------------------------------------------------------
# refine_flexible: dense matching + smooth displacement field
# --------------------------------------------------------------------------------------
@dataclass
class FlexRefineResult:
    ok: bool
    matrix: Optional[np.ndarray]       # global similarity, moving -> world
    warp: Optional[object]             # GridWarp (accepted by apply_flex_warp)
    pairs_src: np.ndarray
    pairs_dst: np.ndarray
    n_points: int
    before_rms: float                  # rms of the matched points' misfit after the global similarity
    after_rms: float                   # cross-validated (held-out) rms after the field
    message: str
    before_p90: float = 0.0
    after_p90: float = 0.0


def _flex_fail(msg, n=0):
    return FlexRefineResult(False, None, None, np.zeros((0, 2)), np.zeros((0, 2)), n,
                            float("nan"), float("nan"), msg)


class _Usable:
    """Per-image lookup of 'not film border' (see _usable_small) at arbitrary full-res points."""

    def __init__(self, img, crop, inset=0.03):
        x0, y0, x1, y1 = crop
        f = min(1.0, 1400.0 / max(x1 - x0, y1 - y0, 1))
        small = cv2.resize(img[y0:y1, x0:x1], None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        self.m = _usable_small(small, f, inset) > 0
        self.x0, self.y0 = x0, y0
        self.fx, self.fy = small.shape[1] / (x1 - x0), small.shape[0] / (y1 - y0)

    def test(self, pts):
        h, w = self.m.shape
        i = np.clip(((pts[:, 0] - self.x0) * self.fx).astype(int), 0, w - 1)
        j = np.clip(((pts[:, 1] - self.y0) * self.fy).astype(int), 0, h - 1)
        return self.m[j, i]


def refine_flexible(ref_img, ref_matrix, ref_crop, mov_img, mov_crop, matrix,
                    progress=None, cancel=None) -> FlexRefineResult:
    try:
        return _refine_flexible(ref_img, ref_matrix, ref_crop, mov_img, mov_crop, matrix, progress, cancel)
    except Exception:
        return _flex_fail("Couldn't measure the distortion \u2013 keep the current alignment")


def _local_consistency(p: np.ndarray, v: np.ndarray, thr: float, k: int = 8, rounds: int = 3) -> np.ndarray:
    """Keep-mask: a vector must agree with a local plane fitted through its k nearest
    (still accepted) neighbours.  Steep but consistent regions pass; isolated wild matches fail."""
    n = len(p)
    keep = np.ones(n, bool)
    d2 = ((p[:, None, :] - p[None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(d2, np.inf)
    for _ in range(rounds):
        D = np.where(keep[None, :], d2, np.inf)
        nb = np.argsort(D, axis=1)[:, :k]
        res = np.zeros(n)
        for i in range(n):
            j = nb[i][np.isfinite(D[i, nb[i]])]
            if len(j) < 4:
                res[i] = np.inf
                continue
            X = np.hstack([np.ones((len(j), 1)), p[j] - p[i]])
            if np.linalg.cond(X) > 1e4:                 # nearly collinear neighbours: use the median
                pred = np.median(v[j], 0)
            else:
                # plane through neighbours, robustified once by dropping the worst neighbour
                coef = np.linalg.lstsq(X, v[j], rcond=None)[0]
                r = np.hypot(*(X @ coef - v[j]).T)
                if len(j) > 5:
                    g = r < np.sort(r)[-2]
                    coef = np.linalg.lstsq(X[g], v[j][g], rcond=None)[0]
                pred = coef[0]
            res[i] = np.hypot(*(v[i] - pred))
        new = res < thr
        if new.sum() < 8 or (new == keep).all():
            break
        keep = new
    return keep


def _match_points(ref_img, mov_img, cand, guess, A0inv, R, S, min_score, cancel, prog, lo, hi, skip_check=True):
    pr, pm = [], []
    n = len(cand)
    for i in range(n):
        if cancel is not None and cancel():
            return None, None
        if i % 100 == 0:
            prog(lo + (hi - lo) * i / max(n, 1))
        x, y = int(cand[i, 0]), int(cand[i, 1])
        patch = ref_img[y - R:y + R + 1:3, x - R:x + R + 1:3]
        if patch.size == 0 or patch.mean() < 150 or patch.std() < _B_STD:
            continue
        r = refine_point(ref_img, cand[i], mov_img, guess[i], ref_to_mov=A0inv,
                         patch_radius=R, search_radius=S, min_score=min_score)
        if r is not None:
            pr.append(cand[i])
            pm.append(r[0])
    return np.array(pr).reshape(-1, 2), np.array(pm).reshape(-1, 2)


_FADE = 400.0     # px over which the field fades to zero outside the overlap
_B_R, _B_S = 20, 10
_BEND = 0.0
_B_STD = 25.0
_B_M0 = 6
_LOCAL_THR = 1.5


def _refine_flexible(ref_img, ref_matrix, ref_crop, mov_img, mov_crop, matrix, progress, cancel):
    prog = progress or (lambda f: None)
    ref_img, mov_img = _gray(ref_img), _gray(mov_img)
    ref_matrix = np.asarray(ref_matrix, dtype=np.float64)
    rh, rw = ref_img.shape[:2]
    mh, mw = mov_img.shape[:2]
    ref_crop, mov_crop = _clip_rect(ref_crop, rw, rh), _clip_rect(mov_crop, mw, mh)
    A0 = np.linalg.inv(ref_matrix) @ np.asarray(matrix, dtype=np.float64)   # mov -> ref
    A0inv = np.linalg.inv(A0)
    rng = np.random.default_rng(7)
    prog(0.0)

    poly = _apply(A0, _rect_corners(mov_crop))
    bx0, by0 = max(ref_crop[0], poly[:, 0].min()), max(ref_crop[1], poly[:, 1].min())
    bx1, by1 = min(ref_crop[2], poly[:, 0].max()), min(ref_crop[3], poly[:, 1].max())
    if bx1 - bx0 < 200 or by1 - by0 < 200:
        return _flex_fail("The sheets don't overlap enough to measure distortion")
    use_ref, use_mov = _Usable(ref_img, ref_crop, 0.01), _Usable(mov_img, mov_crop, 0.01)

    def candidates(sp, m0, mm, field=None, Ms_inv=None):
        xs = np.arange(bx0 + m0, bx1 - m0, sp)
        ys = np.arange(by0 + m0, by1 - m0, sp)
        cand = np.array([(x, y) for y in ys for x in xs]).reshape(-1, 2)
        if len(cand) == 0:
            return cand, cand
        q = _apply(A0inv if Ms_inv is None else Ms_inv, cand)
        g = q.copy()
        if field is not None:
            dx, dy = field.displacement(q[:, 0], q[:, 1])
            g = q + np.stack([dx, dy], 1)
        ok = ((g[:, 0] > mov_crop[0] + mm) & (g[:, 0] < mov_crop[2] - mm) &
              (g[:, 1] > mov_crop[1] + mm) & (g[:, 1] < mov_crop[3] - mm))
        cand, g = cand[ok], g[ok]
        ok = use_ref.test(cand) & use_mov.test(g)
        return cand[ok], g[ok]

    # ---------------- stage A: coarse, wide search on half-resolution images ----------------
    Ms = A0.copy()
    coarse = None
    sa = max(90.0, math.sqrt((bx1 - bx0) * (by1 - by0) / 1500.0))
    cand, guess = candidates(sa, 50, 90)
    if len(cand) >= 30:
        rs = cv2.resize(ref_img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        ms = cv2.resize(mov_img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        pr, pm = [], []
        for i in range(len(cand)):
            if cancel is not None and cancel():
                return _flex_fail("Cancelled")
            x, y = int(cand[i, 0] / 2), int(cand[i, 1] / 2)
            patch = rs[y - 24:y + 25:3, x - 24:x + 25:3]
            if patch.size == 0 or patch.mean() < 150 or patch.std() < 25:
                continue
            r = refine_point(rs, cand[i] / 2, ms, guess[i] / 2, ref_to_mov=A0inv,
                             patch_radius=24, search_radius=40, min_score=0.6)
            if r is not None:
                pr.append(cand[i])
                pm.append(np.array(r[0]) * 2)
        prog(0.2)
        if len(pr) >= 20:
            pr, pm = np.array(pr), np.array(pm)
            Msa, mask = _ransac_similarity(pm, pr, 30.0, rng, iters=600)
            if Msa is not None and mask.sum() >= 15:
                pr, pm = pr[mask], pm[mask]
                Msa = _umeyama(pm, pr, True)
                q = _apply(np.linalg.inv(Msa), pr)
                v = pm - q
                keep = _local_consistency(q, v, 4.0)
                if keep.sum() >= 15:
                    Ms = _umeyama(pm[keep], pr[keep], True)
                    q = _apply(np.linalg.inv(Ms), pr[keep])
                    v = pm[keep] - q
                    coarse = fit_grid_warp(q, v, 200.0, 0.1, bounds=_mov_bounds(Ms, bx0, by0, bx1, by1, mov_crop),
                                           fade=_FADE)
    prog(0.3)

    # ---------------- stage B: dense matching around similarity + coarse field --------------
    R, S = _B_R, _B_S
    Ms_inv = np.linalg.inv(Ms)
    sp = max(36.0, math.sqrt((bx1 - bx0) * (by1 - by0) / 7000.0))
    cand, guess = candidates(sp, R + _B_M0, R + S + 6, coarse, Ms_inv)
    if len(cand) < 30:
        return _flex_fail("Not enough drawing detail in the overlap to measure distortion")
    S_eff = S if coarse is not None else 14
    pr, pm = _match_points(ref_img, mov_img, cand, guess, A0inv, R, S_eff, 0.65, cancel, prog, 0.3, 0.85)
    if pr is None:
        return _flex_fail("Cancelled")
    if len(pr) < 30:
        return _flex_fail("Couldn't find enough matching detail to measure distortion", len(pr))
    q = _apply(Ms_inv, pr)
    v = pm - q
    bounds = _mov_bounds(Ms, bx0, by0, bx1, by1, mov_crop)
    before = np.hypot(v[:, 0], v[:, 1])
    keep = np.ones(len(q), bool)

    def safe_step(step):
        lo = np.minimum(q.min(0), bounds[0])
        hi = np.maximum(q.max(0), bounds[1])
        while ((math.ceil((hi[0] - lo[0] + 2 * _FADE) / step) + 9) *
               (math.ceil((hi[1] - lo[1] + 2 * _FADE) / step) + 9)) > 9000:
            step *= 1.25
        return step

    kw = dict(bounds=bounds, fade=_FADE, bend=_BEND)
    # outliers: a vector must agree with a plane through its nearest neighbours (so steep but
    # consistent regions near the overlap edges survive), then a loose check against the field
    keep = _local_consistency(q, v, _LOCAL_THR, k=8, rounds=3)
    if keep.sum() < 30:
        keep = np.ones(len(q), bool)
    for it in range(2):
        step = safe_step(100.0)
        e = cross_validate_grid(q[keep], v[keep], step, 0.1, **kw)
        mad = 1.4826 * float(np.median(np.hypot(e[:, 0], e[:, 1])))
        g = fit_grid_warp(q[keep], v[keep], step, 0.1, **kw)
        dx, dy = g.displacement(q[:, 0], q[:, 1])
        full = np.hypot(v[:, 0] - dx, v[:, 1] - dy)
        new = full < max(3.0, 6 * mad)
        if new.sum() < 30 or (new == keep).all():
            break
        keep = new
        if cancel is not None and cancel():
            return _flex_fail("Cancelled")
    prog(0.9)
    qk, vk = q[keep], v[keep]
    best = None
    for st in (80.0, 120.0):
        for lam in (0.05, 0.15):
            st_ = safe_step(st)
            e = cross_validate_grid(qk, vk, st_, lam, **kw)
            nrm = np.hypot(e[:, 0], e[:, 1])
            sc = float(np.sqrt((nrm ** 2).mean()))
            if best is None or sc < best[0]:
                best = (sc, st_, lam, nrm)
    after, st_, lam, nrm = best
    warp = fit_grid_warp(qk, vk, st_, lam, **kw)
    b_rms = float(np.sqrt((before[keep] ** 2).mean()))
    b_p90 = float(np.percentile(before[keep], 90))
    a_p90 = float(np.percentile(nrm, 90))
    sel = _farthest_subset(pr[keep], 40)
    pairs_src = pm[keep][sel]
    pairs_dst = _apply(ref_matrix, pr[keep][sel])
    Mw = ref_matrix @ Ms
    prog(1.0)
    n_pts = int(keep.sum())
    if b_rms < 0.7 or after > 0.85 * b_rms:
        return FlexRefineResult(False, Mw, None, pairs_src, pairs_dst, n_pts, b_rms, after,
                                f"No significant distortion found ({b_rms:.1f} px) \u2013 nothing to correct",
                                b_p90, a_p90)
    return FlexRefineResult(True, Mw, warp, pairs_src, pairs_dst, n_pts, b_rms, after,
                            f"Corrected distortion: {b_rms:.1f} px \u2192 {after:.1f} px", b_p90, a_p90)


def _mov_bounds(Ms, bx0, by0, bx1, by1, mov_crop):
    """Overlap region expressed in moving-sheet coords (bbox), clipped to the moving crop."""
    c = _apply(np.linalg.inv(Ms), _rect_corners((bx0, by0, bx1, by1)))
    lo = np.maximum(c.min(0), [mov_crop[0], mov_crop[1]])
    hi = np.minimum(c.max(0), [mov_crop[2], mov_crop[3]])
    return lo, np.maximum(hi, lo + 1)
