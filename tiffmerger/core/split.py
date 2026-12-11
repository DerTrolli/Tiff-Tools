"""Split a scan that contains SEVERAL drawings into one image per drawing (no Qt).

Detection (``detect_regions``) works on a ~1500 px copy of the scan:

1. Negative scans (light lines on dark) are inverted; the paper level is estimated.
2. Dark film (borders, bands between frames) is found as large *solid* dark areas (a morphological
   opening removes thin ink lines, so drawings with filled areas survive; only long bands or
   areas touching the image border count) and removed from the ink mask. Isolated specks are removed.
3. Rectangular drawing frames (long horizontal + vertical lines enclosing a box) are searched
   first; they take priority. A frame that contains two or more other frames, or that covers
   nearly the whole image (page border), is not a drawing itself.
4. All remaining ink is clustered: dilation by ``gap`` (fraction of the long side) joins ink that
   is closer than that, connected components give one box per drawing.
5. Overlapping boxes are merged (never two frames); small fragments (< ``min_area`` of the image)
   are attached to a big box when close, otherwise dropped.
6. Every box is padded by ~0.5 %, clipped, mapped to full resolution and put in reading order.

If nothing sensible is found the whole content box is returned as ONE region; a single region
that fills most of the image becomes the full image.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from . import imaging

Rect = tuple[int, int, int, int]
EXT = {"tiff": ".tif", "pdf": ".pdf"}
DEFAULT_PATTERN = "{name}_{n}"


@dataclass
class Region:
    """A drawing to cut out: ``rect`` = (x0, y0, x1, y1) in full-resolution pixels, ``turns`` =
    clockwise quarter turns applied to the cut-out (for drawings filmed sideways)."""
    rect: Rect
    turns: int = 0

    def copy(self) -> "Region":
        return Region(tuple(int(v) for v in self.rect), self.turns)  # type: ignore[arg-type]

    @property
    def size(self) -> tuple[int, int]:
        """Output size (w, h) after rotation."""
        w, h = self.rect[2] - self.rect[0], self.rect[3] - self.rect[1]
        return (h, w) if self.turns % 2 else (w, h)


def _check(cancel) -> None:
    if cancel is not None and cancel():
        from .compose import Cancelled      # lazy: keeps this module importable on its own
        raise Cancelled()


def _rect_of(item) -> Rect:
    return item.rect if isinstance(item, Region) else item


# --------------------------------------------------------------------------------------
# geometry helpers
# --------------------------------------------------------------------------------------
def reading_order(items: list, key: Callable = _rect_of) -> list:
    """Sort rects (or anything ``key`` maps to a rect) into reading order: rows top -> bottom
    (boxes belong to a row when they overlap vertically by > 50 % of the smaller height), then
    left -> right."""
    order = sorted(items, key=lambda it: (key(it)[1], key(it)[0]))
    rows: list[list] = []
    spans: list[list[float]] = []
    for it in order:
        x0, y0, x1, y1 = key(it)
        for row, sp in zip(rows, spans):
            ov = min(sp[1], y1) - max(sp[0], y0)
            if ov > 0.5 * min(sp[1] - sp[0], y1 - y0):
                row.append(it)
                sp[0], sp[1] = min(sp[0], y0), max(sp[1], y1)
                break
        else:
            rows.append([it])
            spans.append([y0, y1])
    out: list = []
    for row in rows:
        out += sorted(row, key=lambda it: key(it)[0])
    return out


def iou(a: Rect, b: Rect) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def _gap(a, b) -> float:
    """Distance between two boxes (0 if they overlap)."""
    dx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
    return float(max(dx, dy))


def _contains(outer, inner, tol: float = 2.0) -> bool:
    return (outer[0] - tol <= inner[0] and outer[1] - tol <= inner[1]
            and outer[2] + tol >= inner[2] and outer[3] + tol >= inner[3])


def _odd(v: float, lo: int = 3) -> int:
    n = max(lo, int(round(v)))
    return n if n % 2 else n + 1


# --------------------------------------------------------------------------------------
# detection pieces
# --------------------------------------------------------------------------------------
def _ink_mask(small: np.ndarray, min_speck: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """-> (ink, film) boolean masks of the (positive) small image. Film = large solid dark areas."""
    h, w = small.shape
    long_side = max(h, w)
    paper = float(np.percentile(small, 90))
    paper = max(paper, 120.0)
    ink = small < paper - 25
    dark = (small < 0.4 * paper).astype(np.uint8)
    op = _odd(0.012 * long_side, 5)
    solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (op, op)))
    film = np.zeros((h, w), np.uint8)
    if solid.any():
        n, lab, st, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
        for i in range(1, n):
            x, y, cw, ch, area = st[i]
            touches = x <= 1 or y <= 1 or x + cw >= w - 1 or y + ch >= h - 1
            if max(cw, ch) >= 0.2 * long_side or (touches and area >= 0.002 * h * w):
                film[lab == i] = 1
        if film.any():
            film = cv2.dilate(film, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))
    ink &= ~film.astype(bool)
    # drop specks: tiny blobs are kept only when a substantial blob is close by (text next to lines)
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    if n > 1:
        areas = st[:, cv2.CC_STAT_AREA]
        tiny = (areas < max(min_speck, 30))
        tiny[0] = False
        if tiny.any():
            solid_ink = ~np.isin(lab, np.nonzero(tiny)[0]) & ink
            r = _odd(0.01 * long_side, 5)
            near_solid = cv2.dilate(solid_ink.astype(np.uint8), np.ones((r, r), np.uint8)).astype(bool)
            drop = np.isin(lab, np.nonzero(tiny & (areas < min_speck))[0])
            drop |= np.isin(lab, np.nonzero(tiny)[0]) & ~near_solid
            ink &= ~drop
    return ink, film.astype(bool)


def _find_frames(ink: np.ndarray, min_area_px: float) -> list[Rect]:
    """Rectangular frames made of long straight lines (small-image coordinates)."""
    h, w = ink.shape
    long_side = max(h, w)
    k = max(15, int(0.045 * long_side))
    thick = cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8))
    hl = cv2.morphologyEx(thick, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, 1)))
    vl = cv2.morphologyEx(thick, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, k)))
    lines = (hl | vl).astype(np.uint8)
    if not lines.any():
        return []
    joined = cv2.dilate(lines, np.ones((3, 3), np.uint8))
    n, _lab, st, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    cand: list[Rect] = []
    for i in range(1, n):
        x, y, cw, ch, _a = st[i]
        x, y, cw, ch = x + 1, y + 1, cw - 2, ch - 2          # undo the 3x3 growth
        if cw < 0.08 * long_side or ch < 0.08 * long_side or cw * ch < min_area_px:
            continue
        t = max(4, int(0.03 * max(cw, ch)))
        cover = (
            lines[y:y + t, x:x + cw].any(axis=0).mean(),
            lines[max(0, y + ch - t):y + ch, x:x + cw].any(axis=0).mean(),
            lines[y:y + ch, x:x + t].any(axis=1).mean(),
            lines[y:y + ch, max(0, x + cw - t):x + cw].any(axis=1).mean(),
        )
        if min(cover) >= 0.6:
            cand.append((int(x), int(y), int(x + cw), int(y + ch)))
    # a frame that holds >= 2 other frames is a sheet border, not a drawing
    keep: list[Rect] = []
    for f in cand:
        inside = [g for g in cand if g is not f and _contains(f, g) and g != f]
        maximal = [g for g in inside if not any(o is not g and _contains(o, g) and o != g for o in inside)]
        if len(maximal) >= 2:
            continue
        keep.append(f)
    # nested frames: keep the outermost
    out = [f for f in keep if not any(g != f and _contains(g, f) for g in keep)]
    # near-duplicates
    uniq: list[Rect] = []
    for f in out:
        if not any(iou(f, g) > 0.9 for g in uniq):
            uniq.append(f)
    return uniq


def _spanning_lines(ink: np.ndarray, r: Rect, axis: int, band: int, min_cover: float) -> list[int]:
    """Positions of ruled lines that run across the whole rectangle ``r`` (axis 0: horizontal
    lines -> y positions, axis 1: vertical lines -> x positions). A slightly tilted or broken
    line still counts: ink anywhere in a ``band`` px strip, ``min_cover`` of the length."""
    x0, y0, x1, y1 = r
    sub = ink[y0:y1, x0:x1]
    if sub.size == 0:
        return []
    if axis == 0:
        prof = cv2.dilate(sub.astype(np.uint8), np.ones((2 * band + 1, 1), np.uint8)).mean(axis=1)
        lo, n = y0, y1 - y0
    else:
        prof = cv2.dilate(sub.astype(np.uint8), np.ones((1, 2 * band + 1), np.uint8)).mean(axis=0)
        lo, n = x0, x1 - x0
    edge = max(3 * band, int(0.04 * n))
    hits = np.nonzero(prof >= min_cover)[0]
    out, run = [], []
    for i in hits:
        if run and i - run[-1] > 1:
            out.append(run)
            run = []
        run.append(int(i))
    if run:
        out.append(run)
    pos = []
    for run in out:
        c = run[int(np.argmax(prof[run]))]
        if edge <= c <= n - edge:
            pos.append(lo + c)
    return pos


def _grid_cells(ink: np.ndarray, min_area_px: float, depth: int = 0, r: Rect | None = None,
                band: int = 2, min_cover: float = 0.9) -> list[Rect]:
    """Sheets ruled into a grid of drawings (several detail drawings on one sheet, each in its
    own field): recursively cut along lines that cross the WHOLE current field. A field with
    no such line is one drawing – e.g. a merged field with the parts list stays whole, because
    its internal table lines don't cross it completely."""
    h, w = ink.shape
    if r is None:
        r = (0, 0, w, h)
    x0, y0, x1, y1 = r
    if depth > 6 or (x1 - x0) * (y1 - y0) < min_area_px:
        return [r]
    for axis in (0, 1):
        cuts = _spanning_lines(ink, r, axis, band, min_cover)
        if not cuts:
            continue
        edges = ([y0] + cuts + [y1]) if axis == 0 else ([x0] + cuts + [x1])
        cells: list[Rect] = []
        for a, b in zip(edges[:-1], edges[1:]):
            sub = (x0, a, x1, b) if axis == 0 else (a, y0, b, y1)
            cells += _grid_cells(ink, min_area_px, depth + 1, sub, band, min_cover)
        return cells
    return [r]


def _grid_drawings(ink: np.ndarray, min_area: float) -> list[Rect]:
    """Drawing fields of a ruled sheet (small-image coords); [] if the sheet isn't a grid."""
    h, w = ink.shape
    cells = _grid_cells(ink, 0.01 * h * w)
    out = []
    for (x0, y0, x1, y1) in cells:
        cw, ch = x1 - x0, y1 - y0
        if cw < 0.08 * w or ch < 0.08 * h or cw * ch < min_area * h * w:
            continue                      # margins, coordinate strips, thin leftovers
        m = max(3, int(0.03 * min(cw, ch)))
        inner = ink[y0 + m:y1 - m, x0 + m:x1 - m]
        if inner.size == 0 or inner.mean() < 0.004:
            continue                      # empty field
        out.append((x0, y0, x1, y1))
    if len(out) < 2:
        return []
    # every field must be shaped like a drawing sheet: long lines across a single drawing
    # (rails, revision rows, section strips) give wide strips -> not a grid of drawings
    for (x0, y0, x1, y1) in out:
        ar = (x1 - x0) / max(1, y1 - y0)
        if not (0.4 <= ar <= 2.5):
            return []
    if sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in out) < 0.6 * h * w:
        return []
    # a ruled sheet of drawings has standard fields: at least half of them (and >= 2) the same
    # size. A single drawing that happens to be crossed by long lines gives unequal pieces.
    def same(a, b, tol=0.04):
        return all(abs(p - q) <= tol * max(p, q) for p, q in ((a[2] - a[0], b[2] - b[0]), (a[3] - a[1], b[3] - b[1])))
    best = max(sum(same(c, o) for o in out) for c in out)
    if best < 2 or best < 0.5 * len(out):
        return []
    return out


def _boxes_of(mask: np.ndarray, gap: int) -> list[Rect]:
    """Boxes of the ink clusters (ink closer than ``gap`` px is joined)."""
    if not mask.any():
        return []
    k = max(3, gap)
    grown = cv2.dilate(mask.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(grown, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, cw, ch = (int(v) for v in st[i, :4])
        sub = (lab[y:y + ch, x:x + cw] == i) & mask[y:y + ch, x:x + cw]
        if not sub.any():
            continue
        ys, xs = np.nonzero(sub)
        out.append((x + int(xs.min()), y + int(ys.min()), x + int(xs.max()) + 1, y + int(ys.max()) + 1))
    return out


def _union(a, b) -> Rect:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _merge(frames: list[Rect], clusters: list[Rect], min_area: float, near: float) -> list[Rect]:
    """Frames are final. Overlapping clusters are merged; a small fragment joins the closest big
    cluster when it is within ``near`` (frame numbers / stray text near a frame are dropped)."""
    cl = list(clusters)
    changed = True
    while changed:
        changed = False
        for i in range(len(cl)):
            for j in range(i + 1, len(cl)):
                if _gap(cl[i], cl[j]) == 0:
                    cl[i] = _union(cl[i], cl[j])
                    del cl[j]
                    changed = True
                    break
            if changed:
                break
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    big = [c for c in cl if area(c) >= min_area]
    for s in (c for c in cl if area(c) < min_area):
        close = [i for i, b in enumerate(big) if _gap(s, b) <= near]
        if close:
            i = min(close, key=lambda i: _gap(s, big[i]))
            big[i] = _union(big[i], s)
    return list(frames) + big


def detect_regions(img: np.ndarray, dpi=None, progress: Callable[[float], None] | None = None,
                   cancel: Callable[[], bool] | None = None, *, min_area: float = 0.03,
                   gap: float = 0.025, use_frames: bool = True, max_side: int = 1500) -> list[Rect]:
    """Find the drawings on a scan. Returns [(x0, y0, x1, y1)] in full-resolution pixels,
    in reading order. ``min_area`` = smallest drawing as fraction of the image, ``gap`` = blank
    distance (fraction of the long side) that separates two drawings."""
    H, W = img.shape[:2]
    full = (0, 0, W, H)
    if H < 8 or W < 8:
        return [full]
    _check(cancel)
    small, sx, sy = imaging._small_copy(img, max_side)
    if imaging.detect_negative(img):
        small = 255 - small
    if progress:
        progress(0.2)
    _check(cancel)
    h, w = small.shape
    long_side = max(h, w)
    ink, _film = _ink_mask(small)
    if progress:
        progress(0.45)
    _check(cancel)
    area = float(h * w)
    if use_frames and ink.any():
        grid = _grid_drawings(ink, min_area)
        if grid:
            if progress:
                progress(0.9)
            regions = []
            for (x0, y0, x1, y1) in grid:
                regions.append((int(max(0, np.floor(x0 * sx))), int(max(0, np.floor(y0 * sy))),
                                int(min(W, np.ceil(x1 * sx))), int(min(H, np.ceil(y1 * sy)))))
            return reading_order(regions)
    frames: list[Rect] = []
    if use_frames and ink.any():
        frames = _find_frames(ink, min_area * area)
        borders = [f for f in frames if (f[2] - f[0]) * (f[3] - f[1]) >= 0.85 * area]
        for f in borders:          # page border: erase its lines, it is not a drawing
            t = max(4, int(0.03 * max(f[2] - f[0], f[3] - f[1])))
            ink[f[1]:f[1] + t, f[0]:f[2]] = False
            ink[f[3] - t:f[3], f[0]:f[2]] = False
            ink[f[1]:f[3], f[0]:f[0] + t] = False
            ink[f[1]:f[3], f[2] - t:f[2]] = False
            frames.remove(f)
    if progress:
        progress(0.65)
    _check(cancel)
    rest = ink.copy()
    for (x0, y0, x1, y1) in frames:
        rest[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = False
    near = gap * long_side
    clusters = _boxes_of(rest, int(round(near)))
    boxes = _merge(frames, clusters, min_area * area, near * 1.5)
    if progress:
        progress(0.9)

    pad_x, pad_y = 0.005 * W, 0.005 * H
    regions: list[Rect] = []
    for (x0, y0, x1, y1) in boxes:
        r = (int(max(0, np.floor(x0 * sx - pad_x))), int(max(0, np.floor(y0 * sy - pad_y))),
             int(min(W, np.ceil(x1 * sx + pad_x))), int(min(H, np.ceil(y1 * sy + pad_y))))
        if r[2] - r[0] > 4 and r[3] - r[1] > 4:
            regions.append(r)
    if not regions:
        bb = imaging.content_bbox(img)
        return [bb if bb else full]
    if len(regions) == 1:
        r = regions[0]
        if (r[2] - r[0]) * (r[3] - r[1]) >= 0.8 * W * H:
            return [full]
        return regions
    return reading_order(regions)


# --------------------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------------------
# --------------------------------------------------------------------------------------
# straightening: pull a drawing's frame lines onto a true rectangle
# --------------------------------------------------------------------------------------
SIDES = ("top", "bottom", "left", "right")


def _side_points(img: np.ndarray, rect: Rect, side: str, win: int, step: int,
                 strip: int = 15, min_fill: float = 0.6) -> list[tuple[float, float]]:
    """Candidate (t, position) points of dark lines running along one side of ``rect``:
    t = coordinate along the side, position = across it (full-res pixels)."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in rect)
    horiz = side in ("top", "bottom")
    pos = {"top": y0, "bottom": y1, "left": x0, "right": x1}[side]
    lim = H if horiz else W
    lo, hi = max(0, pos - win), min(lim, pos + win)
    a0, a1 = (max(0, x0), min(W, x1)) if horiz else (max(0, y0), min(H, y1))
    if hi - lo < 3 or a1 - a0 < 4 * strip:
        return []
    band = img[lo:hi, a0:a1] if horiz else img[a0:a1, lo:hi].T      # rows = across, cols = along
    ink = (band < 128).astype(np.float32)
    ink = cv2.blur(ink, (strip, 1))                                   # average along the line
    pts = []
    for t in range(strip, ink.shape[1] - strip, step):
        col = ink[:, t] >= min_fill
        if not col.any():
            continue
        idx = np.nonzero(col)[0]
        runs = np.split(idx, np.nonzero(np.diff(idx) > 1)[0] + 1)
        for r in runs:
            if len(r) <= 12:                                         # a line, not a filled area
                pts.append((float(a0 + t), float(lo + r.mean())))
    return pts


def _fit_side(pts: list[tuple[float, float]], length: float, edge: float, step: int,
              rng: np.random.Generator) -> np.ndarray | None:
    """Pick the straight-ish line with the most support (ties: nearest the region edge) and fit
    it with a polynomial (quadratic if it spans most of the side). None if nothing reliable."""
    if len(pts) < 8:
        return None
    P = np.array(pts)
    t, p = P[:, 0], P[:, 1]
    n_samples = max(1, int(length / step))
    best: list[tuple[int, float, np.ndarray]] = []
    for _ in range(300):
        i, j = rng.choice(len(P), 2, replace=False)
        if abs(t[i] - t[j]) < 0.1 * length:
            continue
        a = (p[j] - p[i]) / (t[j] - t[i])
        if abs(a) > 0.03:
            continue
        b = p[i] - a * t[i]
        inl = np.abs(p - (a * t + b)) < 3.0
        score = len(np.unique(t[inl]))
        best.append((score, abs(np.median(p[inl]) - edge), inl))
    if not best:
        return None
    top = max(b[0] for b in best)
    score, _d, inl = min((b for b in best if b[0] >= 0.85 * top), key=lambda b: b[1])
    if score < 0.35 * n_samples:
        return None
    ti, pi = t[inl], p[inl]
    span = ti.max() - ti.min()
    if span < 0.5 * length:
        return None
    deg = 2 if span >= 0.7 * length else 1
    c = np.polyfit(ti, pi, deg)
    res = np.abs(pi - np.polyval(c, ti))
    keep = res < max(1.5, 3 * float(np.median(res)))
    if keep.sum() >= deg + 3:
        c = np.polyfit(ti[keep], pi[keep], deg)
    return c


def trace_frame(img: np.ndarray, rect: Rect) -> dict[str, np.ndarray | None]:
    """Find the frame line along each side of ``rect``. Returns side -> polynomial (position as
    a function of the coordinate along the side) or None where no clear line was found."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    rng = np.random.default_rng(0)
    out: dict[str, np.ndarray | None] = {}
    for side in SIDES:
        horiz = side in ("top", "bottom")
        length = w if horiz else h
        win = int(max(30, 0.03 * (h if horiz else w)))
        step = max(10, int(length / 80))
        pts = _side_points(img, rect, side, win, step)
        edge = {"top": y0, "bottom": y1, "left": x0, "right": x1}[side]
        out[side] = _fit_side(pts, length, edge, step, rng)
    return out


def _complete(frame: dict, rect: Rect) -> dict[str, np.ndarray]:
    """Fill sides without a line: copy the opposite side's shape through the region edge."""
    x0, y0, x1, y1 = rect
    f = dict(frame)
    for side, opp, edge, mid in (("top", "bottom", y0, (x0 + x1) / 2), ("bottom", "top", y1, (x0 + x1) / 2),
                                 ("left", "right", x0, (y0 + y1) / 2), ("right", "left", x1, (y0 + y1) / 2)):
        if f.get(side) is None:
            o = frame.get(opp)
            if o is not None:
                c = np.array(o, float).copy()
                c[-1] += edge - np.polyval(o, mid)
                f[side] = c
            else:
                f[side] = np.array([float(edge)])
    return f


def _corner(fh: np.ndarray, fv: np.ndarray, x: float, y: float) -> tuple[float, float]:
    """Intersection of a horizontal curve y = fh(x) and a vertical curve x = fv(y)."""
    for _ in range(20):
        y = float(np.polyval(fh, x))
        x = float(np.polyval(fv, y))
    return x, float(np.polyval(fh, x))


def straighten_maps(frame: dict, rect: Rect, margin: int | None = None):
    """Coons-patch remap that turns the (completed) frame into an axis-aligned rectangle.
    Returns (map_x, map_y) for cv2.remap; the frame ends up ``margin`` px inside the output."""
    f = _complete(frame, rect)
    x0, y0, x1, y1 = rect
    P00 = _corner(f["top"], f["left"], x0, y0)
    P10 = _corner(f["top"], f["right"], x1, y0)
    P01 = _corner(f["bottom"], f["left"], x0, y1)
    P11 = _corner(f["bottom"], f["right"], x1, y1)
    Wf = 0.5 * ((P10[0] - P00[0]) + (P11[0] - P01[0]))
    Hf = 0.5 * ((P01[1] - P00[1]) + (P11[1] - P10[1]))
    if Wf < 8 or Hf < 8:
        raise ValueError("frame too small")
    if margin is None:
        margin = int(max(8, 0.006 * max(Wf, Hf)))
    Wo, Ho = int(round(Wf)) + 2 * margin, int(round(Hf)) + 2 * margin
    u = ((np.arange(Wo, dtype=np.float64) - margin) / Wf)[None, :]
    v = ((np.arange(Ho, dtype=np.float64) - margin) / Hf)[:, None]
    # boundary curves, parametrised linearly between their corners (extrapolated in the margin)
    tx = P00[0] + u * (P10[0] - P00[0]); T = (tx, np.polyval(f["top"], tx))
    bx = P01[0] + u * (P11[0] - P01[0]); B = (bx, np.polyval(f["bottom"], bx))
    ly = P00[1] + v * (P01[1] - P00[1]); L = (np.polyval(f["left"], ly), ly)
    ry = P10[1] + v * (P11[1] - P10[1]); R = (np.polyval(f["right"], ry), ry)
    maps = []
    for k in (0, 1):
        m = ((1 - v) * T[k] + v * B[k] + (1 - u) * L[k] + u * R[k]
             - ((1 - u) * (1 - v) * P00[k] + u * (1 - v) * P10[k] + (1 - u) * v * P01[k] + u * v * P11[k]))
        maps.append(m.astype(np.float32))
    return maps[0], maps[1]


def straighten_region(img: np.ndarray, rect: Rect, min_sides: int = 3) -> np.ndarray | None:
    """Cut ``rect`` out and straighten it along its frame lines. None when fewer than
    ``min_sides`` frame lines were found (then a plain cut is the honest result)."""
    frame = trace_frame(img, rect)
    if sum(c is not None for c in frame.values()) < min_sides:
        return None
    mx, my = straighten_maps(frame, rect)
    out = cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    if img.dtype == np.uint8 and out.size and np.all((img[::97, ::97] == 0) | (img[::97, ::97] == 255)):
        out = np.where(out < 128, 0, 255).astype(np.uint8)       # keep black & white scans crisp
    return np.ascontiguousarray(out)


def crop_region(img: np.ndarray, region, straighten: bool = False) -> np.ndarray:
    """Cut a region (Region or rect) out of ``img``; applies the quarter turns (clockwise).
    ``straighten``: pull the drawing's frame lines straight (falls back to a plain cut)."""
    reg = region if isinstance(region, Region) else Region(tuple(region))
    H, W = img.shape[:2]
    x0, y0, x1, y1 = reg.rect
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x1)), min(H, int(y1))
    if x1 <= x0 or y1 <= y0:
        raise ValueError("Empty region")
    c = straighten_region(img, (x0, y0, x1, y1)) if straighten else None
    if c is None:
        c = img[y0:y1, x0:x1]
    if reg.turns % 4:
        c = np.rot90(c, k=-(reg.turns % 4))
    return np.ascontiguousarray(c)


def _clean(s: str) -> str:
    return "".join("_" if c in '<>:"/\\|?*' else c for c in s)


def output_names(name: str, count: int, pattern: str = DEFAULT_PATTERN, fmt: str = "tiff") -> list[str]:
    """File names (no folder) for ``count`` regions of the scan called ``name``. A pattern
    without ``{n}`` gets ``_{n}`` appended; an invalid pattern falls back to the default."""
    pattern = (pattern or "").strip() or DEFAULT_PATTERN
    if "{n}" not in pattern:
        pattern += "_{n}"
    out = []
    for i in range(1, count + 1):
        try:
            s = pattern.format(name=name, n=i)
        except (KeyError, IndexError, ValueError):
            s = DEFAULT_PATTERN.format(name=name, n=i)
        out.append(_clean(s).strip() + EXT[fmt])
    return out


def _unique(path: str, taken: set[str]) -> str:
    stem, ext = os.path.splitext(path)
    cand, n = path, 2
    while os.path.normcase(cand) in taken or os.path.exists(cand):
        cand = f"{stem} ({n}){ext}"
        n += 1
    return cand


def plan_outputs(base_path: str, count: int, out_dir: str | None, fmt: str = "tiff",
                 pattern: str = DEFAULT_PATTERN, overwrite: bool = False, name: str | None = None,
                 taken: set[str] | None = None) -> list[str]:
    """Destination paths for ``count`` regions. Existing files are kept (" (2)") unless
    ``overwrite``; the source scan itself is never overwritten. ``taken`` (normcased paths) lets
    several scans share one folder without clashing."""
    folder = out_dir or os.path.dirname(os.path.abspath(base_path))
    stem = name or os.path.splitext(os.path.basename(base_path))[0]
    taken = taken if taken is not None else set()
    src = os.path.normcase(os.path.abspath(base_path))
    paths = []
    for fn in output_names(stem, count, pattern, fmt):
        p = os.path.join(folder, fn)
        key = os.path.normcase(os.path.abspath(p))
        if key in taken or key == src or (not overwrite and os.path.exists(p)):
            p = _unique(p, taken | {src})
        taken.add(os.path.normcase(os.path.abspath(p)))
        paths.append(p)
    return paths


def export_regions(img: np.ndarray, regions: list, base_path: str, out_dir: str | None = None,
                   fmt: str = "tiff", bw: bool = True, dpi=None, prefix_pattern: str = DEFAULT_PATTERN,
                   overwrite: bool = False, name: str | None = None, threshold: int = 128,
                   progress: Callable[[float], None] | None = None,
                   cancel: Callable[[], bool] | None = None, taken: set[str] | None = None,
                   straighten: bool = False) -> list[str]:
    """Write every region as ``<name>_1.tif``, ``<name>_2.tif`` ... (see ``plan_outputs``).
    Returns the written paths."""
    paths = plan_outputs(base_path, len(regions), out_dir, fmt, prefix_pattern, overwrite, name, taken)
    written = []
    for i, (reg, p) in enumerate(zip(regions, paths)):
        _check(cancel)
        imaging.save_output(crop_region(img, reg, straighten), p, fmt, bw, threshold, dpi)
        written.append(p)
        if progress:
            progress((i + 1) / max(1, len(paths)))
    return written
