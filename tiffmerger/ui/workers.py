"""Background jobs (QThread based) so the UI never freezes on huge scans."""
from __future__ import annotations

import os
import traceback

import cv2
import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

from ..core import align, compose, imaging
from ..core.model import Layer


class Job(QThread):
    """Run `fn(progress, cancel)` in a thread. Signals: progressed(float), succeeded(obj), failed(str)."""
    progressed = Signal(float)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent: QObject | None = None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def cancelled(self) -> bool:
        return self._cancel

    def run(self) -> None:  # noqa: D401 - Qt API
        # Cancellation is cooperative: a job aborts by raising compose.Cancelled. A job that
        # returns a result has completed (e.g. the file is already written) – report success.
        fn, self._fn = self._fn, None          # drop the closure (it may hold whole scans)
        try:
            res = fn(self.progressed.emit, self.cancelled)
        except compose.Cancelled:
            self.failed.emit("__cancelled__")
            return
        except Exception as e:  # report, never crash the app
            traceback.print_exc()
            self.failed.emit(str(e) or e.__class__.__name__)
            return
        finally:
            fn = None
        self.succeeded.emit(res)


# ---------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------
class LoadedSheet:
    """Result of loading one page: a ready Layer (id assigned later) plus notices."""

    def __init__(self, layer: Layer, inverted: bool, trimmed: bool):
        self.layer = layer
        self.inverted = inverted
        self.trimmed = trimmed


def load_files_job(paths: list[str]):
    def run(progress, cancel):
        sheets: list[LoadedSheet] = []
        errors: list[str] = []
        n = max(1, len(paths))
        for i, path in enumerate(paths):
            if cancel():
                raise compose.Cancelled()
            try:
                pages = imaging.load_tiff(path, lambda f, i=i: progress((i + 0.6 * f) / n))
            except Exception as e:
                errors.append(f"{os.path.basename(path)}: {e}")
                continue
            for pg in pages:
                layer = Layer(0, pg.name, pg.path, pg.page, pg.pixels, pg.dpi, pg.bilevel)
                neg = False
                try:
                    neg = imaging.detect_negative(pg.pixels)
                except Exception:
                    traceback.print_exc()
                layer.inverted = neg
                img = layer.base_image()
                trimmed = False
                try:
                    crop = imaging.auto_trim_border(img)
                    full = (0, 0, img.shape[1], img.shape[0])
                    if tuple(crop) != full and (crop[2] - crop[0]) > 32 and (crop[3] - crop[1]) > 32:
                        layer.crop = tuple(float(v) for v in crop)
                        trimmed = True
                except Exception:
                    traceback.print_exc()
                layer.pyramid()  # warm the cache off the UI thread
                sheets.append(LoadedSheet(layer, neg, trimmed))
            progress((i + 1) / n)
        return sheets, errors
    return run


def load_page(path: str, page: int):
    """For session restore: (pixels, dpi, bilevel) of one page."""
    pages = imaging.load_tiff(path)
    pg = pages[min(page, len(pages) - 1)]
    return pg.pixels, pg.dpi, pg.bilevel


# ---------------------------------------------------------------------------------------
# Pixels (flexible warp / orientation)
# ---------------------------------------------------------------------------------------
def flex_job(base: np.ndarray, warp):
    def run(progress, cancel):
        img = align.apply_flex_warp(base, warp, progress=lambda f: progress(0.8 * f), cancel=cancel)
        if cancel() or img is None:
            raise compose.Cancelled()
        pyr = imaging.build_pyramid(img)
        progress(1.0)
        return img, pyr
    return run


# ---------------------------------------------------------------------------------------
# Auto align
# ---------------------------------------------------------------------------------------
def auto_align_job(target: Layer, moving: Layer, guess):
    t_img, t_mat, t_crop = target.image(), target.matrix.copy(), tuple(target.crop)
    m_img, m_crop = moving.base_image(), tuple(moving.crop)

    def run(progress, cancel):
        r = align.auto_align(t_img, t_mat, t_crop, m_img, m_crop,
                             mov_matrix_guess=guess, progress=progress, cancel=cancel)
        if cancel():
            raise compose.Cancelled()
        return r
    return run


def auto_align_chain_job(layers, correct: bool = True):
    """Fully automatic alignment of all sheets of one drawing.

    1. Every pair of sheets is compared (feature landmarks); a pair counts as overlapping when
       the matcher finds a reliable match. Score = number of agreeing landmarks.
    2. Starting from the first sheet (the base) the strongest connections form a tree
       (maximum spanning tree), so each sheet is aligned onto the neighbour it shares the most
       landmarks with – no manual choice of "moving" and "target" sheet.
    3. Optionally each joint's film distortion is measured and corrected.
    Returns (results, unplaced_ids); results: list of dict(mov, tgt, matrix, warp, image, pyramid,
    inliers, before, after, src, dst) in placement order."""
    data = {l.id: (l.base_image(), tuple(l.crop)) for l in layers}
    ids = [l.id for l in layers]
    base_id = ids[0]
    base_m = layers[0].matrix.copy()
    eye = np.eye(3)

    def run(progress, cancel):
        n = len(ids)
        pairs = [(a, b) for k, a in enumerate(ids) for b in ids[k + 1:]]
        steps = len(pairs) + (n - 1 if correct else 0)
        done = 0
        rel = {}   # (ref, mov) -> (inliers, matrix mov->ref image coords)
        for a, b in pairs:
            if cancel():
                raise compose.Cancelled()
            (ai, ac), (bi, bc) = data[a], data[b]
            r = align.auto_align(ai, eye, ac, bi, bc, cancel=cancel)
            if r.ok and r.matrix is not None:
                m = np.array(r.matrix, dtype=np.float64)
                rel[(a, b)] = (int(r.inliers), m)
                rel[(b, a)] = (int(r.inliers), np.linalg.inv(m))
            done += 1
            progress(0.8 * done / steps if correct else done / steps)
        # maximum spanning tree from the base (Prim)
        placed = {base_id: base_m}
        order = []
        while True:
            best = None
            for (ref, mov), (inl, m) in rel.items():
                if ref in placed and mov not in placed and (best is None or inl > best[0]):
                    best = (inl, ref, mov, m)
            if best is None:
                break
            inl, ref, mov, m = best
            placed[mov] = placed[ref] @ m
            order.append(dict(mov=mov, tgt=ref, rel=m, matrix=placed[mov], warp=None, image=None, pyramid=None,
                              inliers=inl, before=0.0, after=0.0, src=[], dst=[]))
        if correct:
            for k, res in enumerate(order):
                if cancel():
                    raise compose.Cancelled()
                (ti, tc), (mi, mc) = data[res["tgt"]], data[res["mov"]]
                res["matrix"] = placed[res["tgt"]] @ res["rel"]   # parent may have moved slightly
                placed[res["mov"]] = res["matrix"]
                fr = align.refine_flexible(ti, placed[res["tgt"]], tc, mi, mc, res["matrix"], cancel=cancel)
                b, a = getattr(fr, "before_rms", 0.0), getattr(fr, "after_rms", 0.0)
                if getattr(fr, "ok", False) and b > 0.9 and a < b * 0.75:
                    img = align.apply_flex_warp(mi, fr.warp, cancel=cancel)
                    if img is None or cancel():
                        raise compose.Cancelled()
                    res.update(matrix=np.array(fr.matrix, dtype=np.float64), warp=fr.warp, image=img,
                               pyramid=imaging.build_pyramid(img), before=b, after=a,
                               src=[tuple(p) for p in fr.pairs_src], dst=[tuple(p) for p in fr.pairs_dst])
                    # later joints refer to this sheet's rigid placement; keep them consistent
                    placed[res["mov"]] = res["matrix"]
                else:
                    res["before"] = b
                progress(0.8 + 0.2 * (k + 1) / max(1, len(order)))
        unplaced = [i for i in ids if i not in placed]
        return order, unplaced
    return run


# ---------------------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------------------
def export_job(project, path: str, fmt: str, bw: bool, threshold: int, dpi):
    rect = project.output_rect()

    def run(progress, cancel):
        img = compose.compose(project, rect, 1.0, bw=False,
                              interp=cv2.INTER_LINEAR if bw else cv2.INTER_CUBIC,
                              progress=lambda f: progress(0.85 * f), cancel=cancel)
        if cancel():
            raise compose.Cancelled()
        progress(-1.0)  # signals "saving – no longer cancellable"
        imaging.save_output(img, path, fmt, bw, threshold, (dpi, dpi) if dpi else None)
        progress(1.0)
        return path
    return run


def preview_job(project, max_side: int, bw: bool, fmt: str):
    def run(progress, cancel):
        # grayscale thumbnail: thin lines vanish when a downscaled render is thresholded
        img, s = compose.render_preview(project, max_side, bw=False)
        rect = project.output_rect()
        W, H = compose.output_size(rect, 1.0)
        try:
            est = imaging.estimate_output_bytes(img, (H, W), bw, fmt)
        except Exception:
            est = None
        return img, s, est
    return run
