"""Batch support: sort many dropped scan files into drawings (sets of sections).

1. By file name: "AB123456T1.TIF" + "AB123456T2.TIF" -> drawing "AB123456". The trailing part
   token may be T1/T2, _1/_2, -a/-b, " Teil 1", "Part2", "p1", "S1", "Blatt 2"...
2. Files the names can't pair are compared by content (feature matching on small previews)
   and paired greedily with the strongest partner.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import cv2
import numpy as np

_PART = re.compile(
    r"^(?P<base>.*?)[\s_\-.]*(?:t|teil|part|p|s|seite|blatt|sec|section|abschnitt)?[\s_\-.]*"
    r"(?P<part>\d{1,2}|[a-d])$", re.IGNORECASE)


@dataclass
class Drawing:
    name: str
    files: list[str] = field(default_factory=list)
    by_content: bool = False


def _split(path: str) -> tuple[str, str]:
    stem = os.path.splitext(os.path.basename(path))[0].strip()
    m = _PART.match(stem)
    if m and m.group("base") and len(m.group("base")) >= 2:
        return m.group("base").rstrip(" _-."), m.group("part").lower()
    return stem, ""


def group_by_name(paths: list[str]) -> tuple[list[Drawing], list[str]]:
    """-> (drawings with >= 2 files, leftover single files). Keeps the input order."""
    groups: dict[str, Drawing] = {}
    order: list[str] = []
    for p in paths:
        base, part = _split(p)
        key = (os.path.dirname(p).lower(), base.lower()) if part else ("", "\0" + p)
        k = "|".join(key)
        if k not in groups:
            groups[k] = Drawing(base if part else os.path.splitext(os.path.basename(p))[0])
            order.append(k)
        groups[k].files.append(p)
    drawings, single = [], []
    for k in order:
        g = groups[k]
        if len(g.files) >= 2:
            g.files.sort(key=lambda f: _split(f)[1])
            drawings.append(g)
        else:
            single.extend(g.files)
    return drawings, single


def _features(path: str):
    from .imaging import auto_trim_border, load_tiff
    px = load_tiff(path)[0].pixels
    x0, y0, x1, y1 = auto_trim_border(px)
    px = px[y0:y1, x0:x1]
    h, w = px.shape
    f = 1000.0 / max(h, w)
    small = cv2.resize(px, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
    try:
        det = cv2.SIFT_create(3000)
    except Exception:
        det = cv2.ORB_create(4000)
    kp, des = det.detectAndCompute(small, None)
    return kp, des


def _match_score(a, b) -> int:
    kpa, da = a
    kpb, db = b
    if da is None or db is None or len(kpa) < 10 or len(kpb) < 10:
        return 0
    norm = cv2.NORM_L2 if da.dtype == np.float32 else cv2.NORM_HAMMING
    bf = cv2.BFMatcher(norm)
    good = []
    for m in bf.knnMatch(da, db, k=2):
        if len(m) == 2 and m[0].distance < 0.75 * m[1].distance:
            good.append(m[0])
    if len(good) < 12:
        return 0
    pa = np.float32([kpa[m.queryIdx].pt for m in good])
    pb = np.float32([kpb[m.trainIdx].pt for m in good])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None or inl is None:
        return 0
    s = float(np.sqrt(abs(np.linalg.det(M[:, :2]))))
    if not 0.9 < s < 1.1:
        return 0
    return int(inl.sum())


def group_by_content(paths: list[str], progress=None, cancel=None, min_inliers: int = 25
                     ) -> tuple[list[Drawing], list[str]]:
    """Pair files whose drawings overlap (greedy, strongest match first)."""
    feats = []
    n = len(paths)
    for i, p in enumerate(paths):
        if cancel is not None and cancel():
            break
        try:
            feats.append(_features(p))
        except Exception:
            feats.append((None, None))
        if progress:
            progress(0.6 * (i + 1) / max(1, n))
    scores = []
    for i in range(len(feats)):
        for j in range(i + 1, len(feats)):
            scores.append((_match_score(feats[i], feats[j]), i, j))
        if progress:
            progress(0.6 + 0.4 * (i + 1) / max(1, n))
    scores.sort(reverse=True)
    parent = list(range(len(feats)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for sc, i, j in scores:
        if sc < min_inliers:
            break
        parent[find(i)] = find(j)
    comps: dict[int, list[int]] = {}
    for i in range(len(feats)):
        comps.setdefault(find(i), []).append(i)
    drawings, single = [], []
    for idx in comps.values():
        if len(idx) >= 2:
            files = [paths[i] for i in sorted(idx)]
            drawings.append(Drawing(os.path.splitext(os.path.basename(files[0]))[0], files, True))
        else:
            single.append(paths[idx[0]])
    return drawings, single
