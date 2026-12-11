"""Synthetic test data: technical drawings and scanner-like sections with ground truth.

Section.matrix maps *section image coords -> drawing coords* (Qt pixel convention, pixel
centre at +0.5, see DESIGN.md), already accounting for film-border padding and quarter turns.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image


# --------------------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------------------
_WORDS = ["SECTION", "A-A", "DETAIL", "R12", "M8x1.25", "TYP", "NOTE 3", "REV C", "Ra 1.6", "SCALE 1:2",
          "FLANGE", "BORE", "0.05", "45 DEG", "DIA 40", "SEE B", "HOLE", "SLOT", "PART 17", "MAT AISI"]


def make_drawing(w: int, h: int, seed: int = 0) -> np.ndarray:
    """Synthetic technical drawing, uint8 {0, 255} (0 = ink)."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 255, np.uint8)
    m = min(w, h)
    sw_base = max(1, int(round(m / 3000)))  # base stroke width (px)

    def sw():
        return int(np.clip(sw_base * rng.integers(1, 3), 1, 4))

    def rint(a, b):
        return int(rng.integers(a, max(a + 1, b)))

    # frame
    fm = max(8, int(m * 0.012))
    cv2.rectangle(img, (fm, fm), (w - fm - 1, h - fm - 1), 0, max(2, sw_base * 2))

    # title block (bottom right)
    tw, th = int(w * 0.22), int(h * 0.12)
    tx0, ty0 = w - fm - tw, h - fm - th
    cv2.rectangle(img, (tx0, ty0), (w - fm - 1, h - fm - 1), 0, max(2, sw_base))
    for r in range(1, 5):
        yy = ty0 + r * th // 5
        cv2.line(img, (tx0, yy), (w - fm - 1, yy), 0, sw_base)
    for c in range(1, 4):
        xx = tx0 + c * tw // 4 + rint(-8, 8)
        cv2.line(img, (xx, ty0), (xx, h - fm - 1), 0, sw_base)
    for r in range(5):
        x = tx0 + 10
        y = ty0 + r * th // 5 + th // 12
        while x < w - fm - 30:
            ww = rint(max(6, th // 40), max(12, th // 8))
            hh = max(4, th // 20)
            cv2.rectangle(img, (x, y), (x + ww, y + hh), 0, -1 if rng.random() < 0.6 else 1)
            x += ww + rint(4, 14)

    # object grid: one random feature per jittered cell so structure is everywhere
    cell = max(120, int(m / 14))
    nx, ny = w // cell + 1, h // cell + 1
    for gy in range(ny):
        for gx in range(nx):
            cx = gx * cell + rint(cell // 5, cell * 4 // 5)
            cy = gy * cell + rint(cell // 5, cell * 4 // 5)
            if not (fm * 2 < cx < w - fm * 2 and fm * 2 < cy < h - fm * 2):
                continue
            if cx > tx0 - cell // 2 and cy > ty0 - cell // 2:
                continue
            kind = rng.integers(0, 9)
            s = rint(cell // 4, cell * 3 // 4)
            t = sw()
            if kind == 0:  # rectangle outline
                cv2.rectangle(img, (cx - s, cy - s // 2), (cx + s, cy + s // 2), 0, t)
                if rng.random() < 0.5:
                    cv2.circle(img, (cx, cy), max(3, s // 4), 0, t)
            elif kind == 1:  # circle with centre lines
                cv2.circle(img, (cx, cy), s // 2 + 3, 0, t)
                _dashdot(img, (cx - s, cy), (cx + s, cy), t)
                _dashdot(img, (cx, cy - s), (cx, cy + s), t)
            elif kind == 2:  # arc
                a0 = rint(0, 180)
                cv2.ellipse(img, (cx, cy), (s // 2 + 5, s // 3 + 3), rint(0, 90), a0, a0 + rint(90, 250), 0, t)
            elif kind == 3:  # polyline
                pts = np.array([[cx + rint(-s, s), cy + rint(-s, s)] for _ in range(rint(4, 7))], np.int32)
                cv2.polylines(img, [pts], bool(rng.integers(0, 2)), 0, t)
            elif kind == 4:  # hatched rectangle
                x0, y0, x1, y1 = cx - s // 2, cy - s // 3, cx + s // 2, cy + s // 3
                cv2.rectangle(img, (x0, y0), (x1, y1), 0, t)
                step = rint(6, 12)
                roi = img[y0 + 1:y1, x0 + 1:x1]
                rh, rw = roi.shape
                for d in range(-rh, rw, step):
                    cv2.line(roi, (d, 0), (d + rh, rh), 0, 1)
            elif kind == 5:  # hatched circle
                r = s // 2 + 4
                y0, y1, x0, x1 = cy - r, cy + r + 1, cx - r, cx + r + 1
                roi = img[y0:y1, x0:x1]
                tmp = roi.copy()
                step = rint(6, 11)
                for d in range(-2 * r, 2 * r + 2, step):
                    cv2.line(tmp, (d, 2 * r), (d + 2 * r, 0), 0, 1)
                mask = np.zeros(roi.shape, np.uint8)
                cv2.circle(mask, (r, r), r - 1, 255, -1)
                roi[mask > 0] = tmp[mask > 0]
                cv2.circle(img, (cx, cy), r, 0, t)
            elif kind == 6:  # dimension line with arrows and text
                x0, x1 = cx - s, cx + s
                cv2.arrowedLine(img, (cx, cy), (x0, cy), 0, 1, tipLength=0.12)
                cv2.arrowedLine(img, (cx, cy), (x1, cy), 0, 1, tipLength=0.12)
                cv2.line(img, (x0, cy - s // 3), (x0, cy + s // 4), 0, 1)
                cv2.line(img, (x1, cy - s // 3), (x1, cy + s // 4), 0, 1)
                _text(img, f"{rint(10, 999)}.{rint(0, 9)}", (cx - 18, cy - 6), rng)
            elif kind == 7:  # label
                _text(img, _WORDS[rint(0, len(_WORDS))], (cx - s // 2, cy), rng)
                cv2.rectangle(img, (cx - s // 2 - 6, cy - 22), (cx + s // 2 + 40, cy + 8), 0, 1)
            else:  # centre-line cross + small circles
                _dashdot(img, (cx - s, cy), (cx + s, cy), 1)
                for k in range(rint(2, 5)):
                    cv2.circle(img, (cx + rint(-s, s), cy + rint(-s // 2, s // 2)), rint(4, 12), 0, t)

    # sparse labels grid
    for _ in range(max(10, (w * h) // 600_000)):
        _text(img, _WORDS[rint(0, len(_WORDS))], (rint(fm * 3, w - fm * 6), rint(fm * 3, h - fm * 4)), rng)

    # speckle
    for _ in range(max(5, (w * h) // 2_000_000)):
        cv2.circle(img, (rint(fm * 2, w - fm * 2), rint(fm * 2, h - fm * 2)), rint(0, 2), 0, -1)

    return np.where(img < 128, 0, 255).astype(np.uint8)


def _text(img, s, org, rng):
    cv2.putText(img, s, (int(org[0]), int(org[1])), cv2.FONT_HERSHEY_SIMPLEX,
                float(rng.uniform(0.5, 1.0)), 0, 1, cv2.LINE_8)


def _dashdot(img, p0, p1, t):
    p0 = np.array(p0, float)
    p1 = np.array(p1, float)
    L = float(np.linalg.norm(p1 - p0))
    if L < 1:
        return
    d = (p1 - p0) / L
    pos, i = 0.0, 0
    pat = [18, 5, 4, 5]
    while pos < L:
        seg = pat[i % 4]
        if i % 2 == 0:
            a, b = p0 + d * pos, p0 + d * min(L, pos + seg)
            cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), 0, max(1, t))
        pos += seg
        i += 1


# --------------------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------------------
@dataclass
class Section:
    image: np.ndarray  # uint8 as the scanner produced it
    matrix: np.ndarray  # 3x3 float64: section image coords -> drawing coords (Qt convention)
    region: tuple[float, float, float, float] = (0, 0, 0, 0)  # nominal drawing rect covered
    angle: float = 0.0
    scale: float = 1.0
    border_px: int = 0
    negative: bool = False
    quarter_turns: int = 0
    info: dict = field(default_factory=dict)


def _T(tx, ty):
    return np.array([[1, 0, tx], [0, 1, ty], [0, 0, 1]], np.float64)


def _R(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], np.float64)


def _S(sx, sy=None):
    sy = sx if sy is None else sy
    return np.array([[sx, 0, 0], [0, sy, 0], [0, 0, 1]], np.float64)


def _grid_for(layout):
    if isinstance(layout, tuple):
        return layout
    return {"lr": (2, 1), "lr3": (3, 1), "tb": (1, 2), "tb3": (1, 3), "grid2x2": (2, 2)}[layout]


def _spans(total: float, n: int, overlap: float):
    """n spans along an axis, each overlapping its neighbour by overlap*total."""
    if n == 1:
        return [(0.0, total)]
    ws = total * (1 + (n - 1) * overlap) / n
    step = (total - ws) / (n - 1)
    return [(i * step, i * step + ws) for i in range(n)]


def _per(v, n, default):
    if v is None:
        return [default] * n
    if np.isscalar(v):
        return [v] * n
    v = list(v)
    return [v[i % len(v)] for i in range(n)]


def make_sections(drawing: np.ndarray, layout="lr", overlap: float = 0.15, angles=(0.0, 0.8), scales=(1.0,),
                  shifts=None, perspective: float = 0.0, border_px: int = 0, negative=False, seed: int = 0,
                  quarter_turns=None) -> list[Section]:
    """Simulate scanning ``drawing`` in several overlapping sections.

    angles   degrees per section (positive = clockwise), cycled if shorter.
    scales   section pixels per drawing pixel (film magnification); the section image has
             size region*scale. Cycled.
    shifts   per-section (dx, dy) drawing-px offset of the region centre; None = small random.
    perspective  keystone strength (0.02 ~ 1 % size change across the section).
    border_px  black film border added around each section (uneven, with speckle).
    negative bool or per-section sequence: invert the whole scan (incl. border).
    quarter_turns  per-section number of CCW 90-degree turns applied to the scanned image
                   (sideways scan); matrix accounts for it.
    layout   'lr' | 'lr3' | 'tb' | 'tb3' | 'grid2x2' | (cols, rows); order is row-major.
    """
    rng = np.random.default_rng(seed)
    dh, dw = drawing.shape[:2]
    cols, rows = _grid_for(layout)
    xs, ys = _spans(dw, cols, overlap), _spans(dh, rows, overlap)
    regions = [(x0, y0, x1, y1) for (y0, y1) in ys for (x0, x1) in xs]
    n = len(regions)
    angs = _per(angles, n, 0.0)
    scls = _per(scales, n, 1.0)
    negs = _per(negative, n, False)
    qts = _per(quarter_turns, n, 0)
    if shifts is None:
        shf = [(float(rng.uniform(-1, 1)) * 0.003 * dw, float(rng.uniform(-1, 1)) * 0.003 * dh) for _ in range(n)]
        shf[0] = (0.0, 0.0)
    else:
        if len(shifts) == 2 and np.isscalar(shifts[0]):
            shifts = [shifts]
        shf = _per(shifts, n, (0.0, 0.0))
        shf = [tuple(map(float, s)) for s in shf]

    out = []
    for i, (x0, y0, x1, y1) in enumerate(regions):
        sc = float(scls[i])
        ws, hs = int(round((x1 - x0) * sc)), int(round((y1 - y0) * sc))
        cs = np.array([ws / 2.0, hs / 2.0])
        cd = np.array([(x0 + x1) / 2.0 + shf[i][0], (y0 + y1) / 2.0 + shf[i][1]])
        A = _R(angs[i]) @ _S(1.0 / sc)
        if perspective:
            P = np.eye(3)
            P[2, 0] = perspective / ws
            P[2, 1] = 0.5 * perspective / hs
            A = A @ P  # keystone applied in section space (centred)
        M = _T(cd[0], cd[1]) @ A @ _T(-cs[0], -cs[1])
        # warp: dst = section, src = drawing; WARP_INVERSE_MAP wants dst->src (= M) in cv coords
        Mcv = _T(-0.5, -0.5) @ M @ _T(0.5, 0.5)
        warped = cv2.warpPerspective(drawing, Mcv, (ws, hs), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                     borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        img = np.where(warped < 192, 0, 255).astype(np.uint8)
        b = int(border_px)
        if b > 0:
            img, M = _add_border(img, M, b, rng)
        if negs[i]:
            img = (255 - img).astype(np.uint8)
        k = int(qts[i]) % 4
        for _ in range(k):  # one CCW quarter turn: (x, y) in old -> (y, W - x) in new
            Wc = img.shape[1]
            img = np.ascontiguousarray(np.rot90(img, 1))
            Pm = np.array([[0, -1, Wc], [1, 0, 0], [0, 0, 1]], np.float64)  # new -> old
            M = M @ Pm
        out.append(Section(img, M.astype(np.float64), (x0, y0, x1, y1), float(angs[i]), sc, b, bool(negs[i]), k))
    return out


def _add_border(img, M, b, rng):
    h, w = img.shape
    big = np.zeros((h + 2 * b, w + 2 * b), np.uint8)
    big[b:b + h, b:b + w] = img
    # uneven inner edge: eat up to ~12 % of the border width into the picture, ramping along each side
    e = max(1, int(b * 0.12))
    for side in range(4):
        ramp = np.linspace(rng.uniform(0, e), rng.uniform(0, e), h if side < 2 else w).astype(int)
        for j, r in enumerate(ramp):
            if r <= 0:
                continue
            if side == 0:
                big[b + j, b:b + r] = 0
            elif side == 1:
                big[b + j, b + w - r:b + w] = 0
            elif side == 2:
                big[b:b + r, b + j] = 0
            else:
                big[b + h - r:b + h, b + j] = 0
    # sprocket-like white notches / speckle in the outer part of the border
    for _ in range(max(6, (h + w) // 400)):
        side = int(rng.integers(0, 4))
        nw, nh = int(rng.integers(3, max(4, b // 3))), int(rng.integers(3, max(4, b // 3)))
        if side == 0:
            x, y = int(rng.integers(0, max(1, b // 3))), int(rng.integers(0, h + 2 * b - nh))
        elif side == 1:
            x, y = int(w + 2 * b - nw - rng.integers(0, max(1, b // 3))), int(rng.integers(0, h + 2 * b - nh))
        elif side == 2:
            x, y = int(rng.integers(0, w + 2 * b - nw)), int(rng.integers(0, max(1, b // 3)))
        else:
            x, y = int(rng.integers(0, w + 2 * b - nw)), int(h + 2 * b - nh - rng.integers(0, max(1, b // 3)))
        big[y:y + nh, x:x + nw] = 255
    return big, M @ _T(-b, -b)  # new coords -> section coords -> drawing


def write_tiff(path, img, dpi=(400, 400), bilevel=True):
    """G4 (bilevel) or LZW (gray) TIFF with DPI tags."""
    if bilevel:
        h, w = img.shape
        pil = Image.frombytes("1", (w, h), np.packbits(img >= 128, axis=1).tobytes())
        pil.save(path, format="TIFF", compression="group4", dpi=dpi)
    else:
        Image.fromarray(np.ascontiguousarray(img), "L").save(path, format="TIFF", compression="tiff_lzw", dpi=dpi)
