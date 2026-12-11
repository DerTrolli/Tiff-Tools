"""The single renderer used for the Finish-step preview, the export thumbnail and the export.

Renders an axis-aligned rect of the output frame at a given scale. Works tile by tile (so
output can exceed OpenCV's 32767 px limits, memory stays bounded, progress/cancel work) and
samples each layer from the pyramid level that is just finer than needed.
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

import cv2
import numpy as np

from . import geometry as G
from .model import Layer, Project, Rect


class Cancelled(Exception):
    pass


def output_size(rect: Rect, scale: float = 1.0) -> tuple[int, int]:
    x0, y0, x1, y1 = rect
    w = max(1, int(math.ceil((x1 - x0) * scale - 1e-6)))
    h = max(1, int(math.ceil((y1 - y0) * scale - 1e-6)))
    return w, h


class _Prepared:
    """Per-layer data for one compose call."""

    def __init__(self, layer: Layer, base_out: np.ndarray, use_pyramid: bool):
        self.layer = layer
        O_full = base_out @ layer.matrix
        s_eff = G.linear_scale(O_full, layer.crop_center_image())
        levels = layer.pyramid() if use_pyramid else [layer.image()]
        k = 0
        while k + 1 < len(levels) and (2 ** (k + 1)) * s_eff <= 1.0 + 1e-9:
            k += 1
        f = float(2 ** k)
        self.src = levels[k]
        self.O = O_full @ G.scale(f)                      # level-k coords -> output px
        self.affine = G.is_affine(self.O)
        x0, y0, x1, y1 = layer.crop
        self.crop = (x0 / f, y0 / f, x1 / f, y1 / f)       # level-k coords
        self.px_to_out = s_eff * f                          # level-k px -> output px (approx.)
        self.out_bounds = G.bounds(G.apply(self.O, G.rect_corners(self.crop)))
        h, w = self.src.shape[:2]
        cx0, cy0, cx1, cy1 = self.crop
        self.crop_int = (max(0, int(math.floor(cx0))), max(0, int(math.floor(cy0))),
                         min(w, int(math.ceil(cx1))), min(h, int(math.ceil(cy1))))


def _source_coords(Minv: np.ndarray, tw: int, th: int, affine: bool):
    """Source (level) coords of every tile pixel centre, float32 (th, tw)."""
    xs = np.arange(tw, dtype=np.float32) + 0.5
    ys = np.arange(th, dtype=np.float32) + 0.5
    X = xs[None, :]
    Y = ys[:, None]
    m = Minv.astype(np.float32)
    if affine:
        px = m[0, 0] * X + m[0, 1] * Y + m[0, 2]
        py = m[1, 0] * X + m[1, 1] * Y + m[1, 2]
    else:
        wv = m[2, 0] * X + m[2, 1] * Y + m[2, 2]
        px = (m[0, 0] * X + m[0, 1] * Y + m[0, 2]) / wv
        py = (m[1, 0] * X + m[1, 1] * Y + m[1, 2]) / wv
    return px, py


def compose(project: Project, rect: Rect | None = None, scale: float = 1.0, *,
            layers: Sequence[Layer] | None = None, overlap: str | None = None,
            bw: bool | None = None, threshold: int | None = None,
            clean_specks: bool | None = None, despeckle: bool | None = None,
            interp: int = cv2.INTER_LINEAR, use_pyramid: bool = True,
            max_tile_pixels: int = 8_000_000, max_tile_cols: int = 16384,
            progress: Callable[[float], None] | None = None,
            cancel: Callable[[], bool] | None = None) -> np.ndarray:
    """Render `rect` (output-frame coords; default project.output_rect()) at `scale` output
    pixels per unit. Returns uint8 HxW (0 = ink, 255 = paper).

    clean_specks: in overlaps, drop small isolated specks that the other scan(s) don't
    confirm (real lines appear in both scans, dust/scanner noise in only one).
    despeckle: additionally drop tiny isolated dots everywhere.
    Both default to the project settings; size limits scale with the scan DPI."""
    r = rect if rect is not None else project.output_rect()
    W, H = output_size(r, scale)
    out = np.full((H, W), 255, dtype=np.uint8)
    mode = overlap or project.overlap
    do_bw = project.effective_bw() if bw is None else bw
    t_ink = threshold if threshold is not None else project.threshold
    ls = list(layers) if layers is not None else project.visible_layers()
    base_out = G.scale(scale) @ G.translate(-r[0], -r[1]) @ project.output_frame()
    preps = [_Prepared(l, base_out, use_pyramid) for l in ls]

    # noise cleaning parameters (in output pixels), tuned at 200 dpi and scaled
    dpi_f = project.world_dpi_or_default() / 200.0
    f = dpi_f * scale
    clean = (project.clean_specks if clean_specks is None else clean_specks) and len(preps) > 1 and f >= 0.45
    desp = (project.despeckle if despeckle is None else despeckle)
    sp_area, sp_ext, sup_r = 30.0 * f * f, 10.0 * f, max(1, int(round(2.0 * f)))
    ctx_r, ctx_min = max(8, int(round(60.0 * f))), 40.0 * f * f
    dsp_area = 6.0 * f * f
    fill_r, fill_r2 = 2.0 * f, 4.0 * f          # "fill": tolerance for misregistered lines
    desp = bool(desp) and dsp_area >= 1.5
    halo = 0
    if clean:
        halo = int(math.ceil(sp_ext)) + sup_r + 2 + ctx_r
    if desp:
        halo = max(halo, int(math.ceil(math.sqrt(dsp_area))) + 3)
    if mode == "fill" and len(preps) > 1:
        halo = max(halo, int(math.ceil(fill_r2 * 4)) + 4)
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * sup_r + 1, 2 * sup_r + 1)) if clean else None

    cols = min(W, max_tile_cols)
    rows = max(16, min(2048, max_tile_pixels // max(1, cols)))
    tiles = [(tx, ty, min(W, tx + cols), min(H, ty + rows))
             for ty in range(0, H, rows) for tx in range(0, W, cols)]
    n = len(tiles)
    need_d = mode in ("seam", "top", "fill") or clean
    for i, (tx0, ty0, tx1, ty1) in enumerate(tiles):
        if cancel is not None and cancel():
            raise Cancelled()
        tw, th = tx1 - tx0, ty1 - ty0
        ex0, ey0, ew, eh = tx0 - halo, ty0 - halo, tw + 2 * halo, th + 2 * halo
        items = []   # [warped, d]
        for p in preps:
            b = p.out_bounds
            if b[2] <= ex0 or b[0] >= ex0 + ew or b[3] <= ey0 or b[1] >= ey0 + eh:
                continue
            warped, T = _warp_into_tile(p, ex0, ey0, ew, eh, interp)
            if warped is None:
                continue
            d = None
            if need_d:
                Tinv = G.invert(T)
                px, py = _source_coords(Tinv, ew, eh, G.is_affine(Tinv))
                cx0, cy0, cx1, cy1 = p.crop
                d = np.minimum(np.minimum(px - cx0, cx1 - px), np.minimum(py - cy0, cy1 - py))
                d *= p.px_to_out
            items.append([warped, d])
        if clean and len(items) > 1:
            _clean_unconfirmed(items, t_ink, kern, sup_r, sp_area, sp_ext, ctx_r, ctx_min)
        ext = np.full((eh, ew), 255, dtype=np.uint8)
        if mode == "darken":
            for w_, _ in items:
                np.minimum(ext, w_, out=ext)
        elif mode in ("seam", "fill"):
            best = np.full((eh, ew), -0.5, dtype=np.float32)
            for w_, d in items:
                take = d > best
                ext[take] = w_[take]
                np.maximum(best, d, out=best)
            if mode == "fill" and len(items) > 1:
                _fill_missing(ext, items, t_ink, fill_r, fill_r2)
        else:  # top
            acc = ext.astype(np.float32)
            for w_, d in items:
                a = np.clip(d + 0.5, 0.0, 1.0)
                acc += (w_.astype(np.float32) - acc) * a
            ext = np.clip(acc + 0.5, 0, 255).astype(np.uint8)
        if desp:
            lab, small, _ = _small_components(ext < t_ink, dsp_area, 3.0 * math.sqrt(dsp_area))
            if small.any():
                ext[small[lab]] = 255
        if do_bw:
            ext = np.where(ext < t_ink, 0, 255).astype(np.uint8)
        out[ty0:ty1, tx0:tx1] = ext[halo:halo + th, halo:halo + tw]
        if progress is not None:
            progress((i + 1) / n)
    return out


def _fill_missing(ext: np.ndarray, items, t_ink: int, r: float, r2: float) -> None:
    """In place: add details from the other scan(s) that the seam result lacks, without
    thickening lines.

    Ink of another scan is only added where the result has no ink within ``r`` px, and only as
    groups that reach further than ``r2`` px from the existing ink. A line present in both scans
    but slightly offset only yields thin slivers next to the existing line (never further than
    the offset) – those are dropped. Missing strokes, dropouts in lines and faded details
    lie further away and are filled in."""
    ink = ext < t_ink
    if not ink.any():
        dist = np.full(ext.shape, 1e6, np.float32)
    else:
        dist = cv2.distanceTransform((~ink).astype(np.uint8), cv2.DIST_L2, 3)
    for w_, d in items:
        sec = (w_ < t_ink) & (d > 0.5) & (dist > r)
        if not sec.any():
            continue
        n, lab = cv2.connectedComponents(sec.astype(np.uint8), connectivity=8)
        if n <= 1:
            continue
        far = np.zeros(n, bool)
        far[np.unique(lab[sec & (dist > r2)])] = True
        far[0] = False
        if far.any():
            m = far[lab]
            np.minimum(ext, np.where(m, w_, 255).astype(np.uint8), out=ext)


def _small_components(ink: np.ndarray, max_area: float, max_ext: float):
    """Labels + boolean per label: small blobs that don't touch the (tile) border."""
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    x, y, w, h, area = st[:, 0], st[:, 1], st[:, 2], st[:, 3], st[:, 4]
    Hh, Ww = ink.shape
    touches = (x == 0) | (y == 0) | (x + w >= Ww) | (y + h >= Hh)
    small = (area <= max_area) & (np.maximum(w, h) <= max_ext) & ~touches
    small[0] = False
    return lab, small, area


def _clean_unconfirmed(items, t_ink, kern, sup_r, sp_area, sp_ext, ctx_r, ctx_min) -> None:
    """In place: remove small ink blobs of a layer that lie inside another layer's crop and have
    no ink of that layer within `sup_r` px – i.e. noise only one scan has.

    Safety: a blob is only removed where the two scans demonstrably agree around it (within
    `ctx_r` px at least 60 % of this scan's ink is confirmed by the other scan, and there is
    enough ink to judge). Where the other scan is faded/blank or the sheets are locally
    misaligned, nothing is removed."""
    inks = [w_ < t_ink for w_, _ in items]
    covs = [d > (sup_r + 1.5) for _, d in items]
    sups = [cv2.dilate(k.astype(np.uint8), kern).astype(bool) for k in inks]
    box = (2 * ctx_r + 1, 2 * ctx_r + 1)
    for i, (w_, _) in enumerate(items):
        other_cov = np.zeros_like(inks[i])
        other_sup = np.zeros_like(inks[i])
        for j in range(len(items)):
            if j != i:
                other_cov |= covs[j]
                other_sup |= sups[j] & covs[j]
        cand = inks[i] & other_cov
        if not cand.any():
            continue
        lab, small, area = _small_components(inks[i], sp_area, sp_ext)
        if not small.any():
            continue
        unsup = cand & ~other_sup
        cnt = np.bincount(lab[unsup], minlength=len(area))
        remove = small & (cnt == area)          # every pixel of the blob is unconfirmed
        if not remove.any():
            continue
        # local agreement between the scans around each blob
        n_ink = cv2.boxFilter(cand.astype(np.float32), -1, box, normalize=False)
        n_ok = cv2.boxFilter((cand & other_sup).astype(np.float32), -1, box, normalize=False)
        ctx_ok = (n_ink >= ctx_min) & (n_ok >= 0.6 * n_ink)
        ok_cnt = np.bincount(lab[ctx_ok & inks[i]], minlength=len(area))
        remove &= ok_cnt * 2 >= area            # most of the blob sits in a well-agreeing area
        if remove.any():
            m = remove[lab]
            m = cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            w_[m] = 255


def _warp_into_tile(p: _Prepared, tx0: int, ty0: int, tw: int, th: int, interp: int):
    T = G.translate(-tx0, -ty0) @ p.O                     # level coords -> tile px
    Tinv = G.invert(T)
    corners = np.array([[0, 0], [tw, 0], [tw, th], [0, th]], dtype=np.float64)
    sb = G.bounds(G.apply(Tinv, corners))
    cx0, cy0, cx1, cy1 = p.crop_int
    sx0 = max(cx0, int(math.floor(sb[0])) - 2)
    sy0 = max(cy0, int(math.floor(sb[1])) - 2)
    sx1 = min(cx1, int(math.ceil(sb[2])) + 2)
    sy1 = min(cy1, int(math.ceil(sb[3])) + 2)
    if sx1 <= sx0 or sy1 <= sy0:
        return None, T
    sub = p.src[sy0:sy1, sx0:sx1]
    M = G.qt_to_cv(T @ G.translate(sx0, sy0))
    if p.affine:
        warped = cv2.warpAffine(sub, M[:2], (tw, th), flags=interp,
                                borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    else:
        warped = cv2.warpPerspective(sub, M, (tw, th), flags=interp,
                                     borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return warped, T


def preview_scale(rect: Rect, max_side: int) -> float:
    x0, y0, x1, y1 = rect
    side = max(x1 - x0, y1 - y0, 1.0)
    return min(1.0, max_side / side)


def render_preview(project: Project, max_side: int = 1600, **kw) -> tuple[np.ndarray, float]:
    r = project.output_rect()
    s = preview_scale(r, max_side)
    return compose(project, r, s, **kw), s


def trim_to_content(project: Project, max_side: int = 2500) -> Rect | None:
    """Output-frame rect around the ink of the current composite (speckle ignored)."""
    from .imaging import content_bbox
    r = project.fit_rect()
    s = preview_scale(r, max_side)
    img = compose(project, r, s, bw=False)
    bb = content_bbox(img)
    if bb is None:
        return None
    bx0, by0, bx1, by1 = bb
    return (math.floor(r[0] + bx0 / s), math.floor(r[1] + by0 / s),
            math.ceil(r[0] + bx1 / s), math.ceil(r[1] + by1 / s))
