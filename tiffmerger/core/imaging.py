"""Image I/O and basic image analysis for TIFF Merger (Qt-free).

Conventions: arrays are ``img[y, x]`` uint8, 0 = black ink, 255 = white paper.
Rect results are (x0, y0, x1, y1) in full-resolution pixels, x1/y1 exclusive.
"""
from __future__ import annotations

import io
import math
import os
import tempfile
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None  # huge scans are legit


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------
@dataclass
class LoadedPage:
    path: str
    page: int  # 0-based
    n_pages: int
    name: str  # file stem, plus " · p{page+1}" if n_pages > 1
    pixels: np.ndarray  # uint8 HxW C-contiguous, 0 = black, 255 = white (as stored)
    dpi: tuple[float, float] | None
    bilevel: bool

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])


def _parse_dpi(info: dict) -> tuple[float, float] | None:
    d = info.get("dpi")
    if d is None:
        return None
    try:
        if isinstance(d, (int, float)) or hasattr(d, "numerator") and not isinstance(d, (tuple, list)):
            d = (d, d)
        x, y = float(d[0]), float(d[1])
    except Exception:
        return None
    if not (math.isfinite(x) and math.isfinite(y)) or x <= 1.0 or y <= 1.0:
        return None
    return (x, y)


def _scale_to_u8(arr: np.ndarray) -> np.ndarray:
    """Scale an integer / float array to uint8 by its maximum value (chunked)."""
    out = np.empty(arr.shape, np.uint8)
    if arr.dtype.kind == "f":
        mx = float(np.nanmax(arr)) if arr.size else 0.0
        if mx <= 0:
            out[:] = 0
            return out
        scale = 255.0 / (1.0 if mx <= 1.0 else mx)
        step = max(1, (1 << 24) // max(1, arr.shape[1]))
        for y in range(0, arr.shape[0], step):
            out[y:y + step] = np.clip(np.nan_to_num(arr[y:y + step]) * scale + 0.5, 0, 255).astype(np.uint8)
        return out
    mx = int(arr.max()) if arr.size else 0
    mn = int(arr.min()) if arr.size else 0
    if mx <= 0 or (mn >= 0 and mx == 255 and arr.dtype == np.uint8):
        out[:] = arr if mx > 0 else 0
        return out
    step = max(1, (1 << 24) // max(1, arr.shape[1]))
    for y in range(0, arr.shape[0], step):
        blk = np.clip(arr[y:y + step].astype(np.int64), 0, None)
        out[y:y + step] = ((blk * 255 + mx // 2) // mx).astype(np.uint8)
    return out


def _to_gray_u8(img: Image.Image) -> np.ndarray:
    mode = img.mode
    if mode == "1":
        arr = np.array(img.convert("L"))
    elif mode == "L":
        arr = np.array(img)
    elif mode in ("I;16", "I;16L", "I;16B", "I;16N", "I", "F"):
        if mode.startswith("I;16"):
            a = np.array(img)
            if a.dtype.kind != "u":
                a = a.astype(np.uint16)
        else:
            a = np.array(img)
        arr = _scale_to_u8(a)
    elif mode in ("LA", "La", "RGBA", "RGBa", "PA") or (mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        arr = np.array(Image.alpha_composite(bg, rgba).convert("L"))
    else:  # RGB, P, CMYK, YCbCr, LAB, HSV ...
        arr = np.array(img.convert("L"))
    return np.ascontiguousarray(arr, dtype=np.uint8)


# --------------------------------------------------------------------------------------
# PDF input (scanned drawings delivered as PDF)
# --------------------------------------------------------------------------------------
PDF_DEFAULT_DPI = 300          # vector pages / pages without a usable scan image
_PDF_MAX_PIXELS = 400_000_000  # safety cap per page

import threading as _threading
_pdf_lock = _threading.Lock()  # pdfium is not thread-safe


def is_pdf(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".pdf"


def _pdf_page_scan_info(page, pdfium) -> tuple[float | None, bool]:
    """-> (dpi of the largest embedded image, all embedded images are 1-bit)."""
    best_area, best_dpi, all_bw, any_img = 0, None, True, False
    try:
        objs = list(page.get_objects(max_depth=3))
    except Exception:
        return None, False
    for obj in objs:
        if obj.type != pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            continue
        try:
            m = obj.get_metadata()
        except Exception:
            continue
        any_img = True
        if m.bits_per_pixel != 1:
            all_bw = False
        area = int(m.width) * int(m.height)
        if area > best_area:
            best_area = area
            d = max(float(m.horizontal_dpi or 0), float(m.vertical_dpi or 0))
            best_dpi = d if d > 1 else None
    return best_dpi, (any_img and all_bw)


def _pdf_raw_scan(page, pdfium) -> np.ndarray | None:
    """The page's scan image, unresampled, if the page is exactly one upright image that fills
    it (the usual 'scanner -> PDF' case). None otherwise (then the page is rendered)."""
    try:
        if page.get_rotation() % 360:
            return None
        imgs, other = [], 0
        for obj in page.get_objects(max_depth=3):
            if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
                imgs.append(obj)
            elif obj.type != pdfium.raw.FPDF_PAGEOBJ_FORM:
                other += 1
        if len(imgs) != 1 or other:
            return None
        a, b, c, d, _e, _f = imgs[0].get_matrix().get()
        if abs(b) > 1e-6 or abs(c) > 1e-6 or a <= 0 or d <= 0:
            return None                               # rotated / mirrored placement
        x0, y0, x1, y1 = imgs[0].get_bounds()
        w_pt, h_pt = page.get_size()
        if (x1 - x0) * (y1 - y0) < 0.98 * w_pt * h_pt:
            return None
        arr = imgs[0].get_bitmap(render=False).to_numpy()
    except Exception:
        return None
    if arr.ndim == 3:
        if arr.shape[2] >= 3:
            arr = cv2.cvtColor(np.ascontiguousarray(arr[..., :3]), cv2.COLOR_BGR2GRAY)
        else:
            arr = arr[..., 0]
    if arr.dtype != np.uint8:
        arr = _scale_to_u8(arr)
    return np.ascontiguousarray(arr)


def load_pdf(path: str, progress: Callable[[float], None] | None = None,
             dpi: float | None = None) -> list[LoadedPage]:
    """Load every page of a PDF as 8-bit grayscale. A scanned page is rendered at the
    resolution of its scan image (so a 200 dpi G4 scan comes back pixel for pixel, black &
    white); vector pages at ``PDF_DEFAULT_DPI``."""
    import pypdfium2 as pdfium

    base = os.path.basename(path)
    stem = os.path.splitext(base)[0]
    pages: list[LoadedPage] = []
    with _pdf_lock:
        try:
            doc = pdfium.PdfDocument(path)
        except Exception as e:
            raise ValueError(f"'{base}' is not a readable PDF file ({e}).") from e
        try:
            n = len(doc)
            if n == 0:
                raise ValueError(f"'{base}' has no pages.")
            for i in range(n):
                page = doc[i]
                try:
                    w_pt, h_pt = page.get_size()
                    scan_dpi, bw = _pdf_page_scan_info(page, pdfium)
                    d = dpi or (min(600.0, max(100.0, round(scan_dpi))) if scan_dpi else PDF_DEFAULT_DPI)
                    scale = d / 72.0
                    px = (w_pt * scale) * (h_pt * scale)
                    if px > _PDF_MAX_PIXELS:
                        scale *= math.sqrt(_PDF_MAX_PIXELS / px)
                        d = scale * 72.0
                    raw = _pdf_raw_scan(page, pdfium) if dpi is None else None
                    if raw is not None:
                        pixels = raw
                        d = round(raw.shape[1] / (w_pt / 72.0), 1)
                        if bw:
                            pixels = np.where(pixels < 128, 0, 255).astype(np.uint8)
                        bilevel = bw or bool(np.all((pixels == 0) | (pixels == 255)))
                        name = stem if n == 1 else f"{stem} · p{i + 1}"
                        pages.append(LoadedPage(path, i, n, name, pixels, (d, d), bilevel))
                        if progress:
                            progress((i + 1) / n)
                        continue
                    bmp = page.render(scale=scale, grayscale=True, no_smoothimage=bw,
                                      no_smoothtext=bw, no_smoothpath=bw, fill_color=(255, 255, 255, 255))
                    arr = bmp.to_numpy()
                    if arr.ndim == 3:
                        arr = cv2.cvtColor(arr[..., :3], cv2.COLOR_BGR2GRAY) if arr.shape[2] >= 3 else arr[..., 0]
                    pixels = np.ascontiguousarray(arr, dtype=np.uint8)
                    if bw:
                        pixels = np.where(pixels < 128, 0, 255).astype(np.uint8)
                except ValueError:
                    raise
                except Exception as e:
                    raise ValueError(f"'{base}' could not be rendered"
                                     + (f" (page {i + 1})" if n > 1 else "") + f": {e}") from e
                finally:
                    page.close()
                bilevel = bw or (pixels.size <= 64_000_000 and bool(np.all((pixels == 0) | (pixels == 255))))
                name = stem if n == 1 else f"{stem} · p{i + 1}"
                pages.append(LoadedPage(path, i, n, name, pixels, (d, d), bilevel))
                if progress:
                    progress((i + 1) / n)
        finally:
            doc.close()
    return pages


def load_tiff(path: str, progress: Callable[[float], None] | None = None) -> list[LoadedPage]:
    """Load every page of an image file (TIFF, PNG, ..., or PDF) as 8-bit grayscale
    (see :class:`LoadedPage`)."""
    base = os.path.basename(path)
    stem = os.path.splitext(base)[0]
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {base}")
    if is_pdf(path):
        return load_pdf(path, progress)
    try:
        img = Image.open(path)
    except Exception as e:  # PIL.UnidentifiedImageError, OSError, ...
        raise ValueError(f"'{base}' is not a readable image file ({e}).") from e
    pages: list[LoadedPage] = []
    try:
        n = int(getattr(img, "n_frames", 1) or 1)
        for i in range(n):
            try:
                if n > 1:
                    img.seek(i)
                img.load()
                pixels = _to_gray_u8(img)
                src_mode = img.mode
                dpi = _parse_dpi(img.info)
            except Exception as e:
                raise ValueError(
                    f"'{base}' could not be decoded"
                    + (f" (page {i + 1})" if n > 1 else "")
                    + f": {e}"
                ) from e
            bilevel = src_mode == "1"
            if not bilevel and pixels.size <= 64_000_000:
                bilevel = bool(np.all((pixels == 0) | (pixels == 255)))
            name = stem if n == 1 else f"{stem} · p{i + 1}"
            pages.append(LoadedPage(path, i, n, name, pixels, dpi, bilevel))
            if progress:
                progress((i + 1) / n)
    finally:
        img.close()
    return pages


# --------------------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------------------
def build_pyramid(img: np.ndarray, min_size: int = 384) -> list[np.ndarray]:
    """Level 0 is ``img`` itself; each next level is a ceil(w/2) x ceil(h/2) INTER_AREA reduction."""
    levels = [img]
    cur = img
    while max(cur.shape[:2]) > min_size:
        h, w = cur.shape[:2]
        cur = cv2.resize(cur, ((w + 1) // 2, (h + 1) // 2), interpolation=cv2.INTER_AREA)
        levels.append(cur)
    return levels


def _small_copy(img: np.ndarray, max_side: int) -> tuple[np.ndarray, float, float]:
    """INTER_AREA downsample so the long side <= max_side. Returns (small, sx, sy) with
    full = small * s."""
    h, w = img.shape[:2]
    f = max(h, w) / float(max_side)
    if f <= 1.0:
        return img, 1.0, 1.0
    dw, dh = max(1, int(round(w / f))), max(1, int(round(h / f)))
    return cv2.resize(img, (dw, dh), interpolation=cv2.INTER_AREA), w / dw, h / dh


def detect_negative(img: np.ndarray) -> bool:
    """True if the image is light lines on a dark background. Only the central 60 % is
    analysed so a black film border around a positive scan does not fool it."""
    h, w = img.shape[:2]
    y0, y1 = int(h * 0.2), int(h * 0.8)
    x0, x1 = int(w * 0.2), int(w * 0.8)
    centre = img[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)]
    small, _, _ = _small_copy(centre, 600)
    return bool(np.median(small) < 110)


def _leading_runs(dark: np.ndarray) -> np.ndarray:
    """Per row: length of the dark run starting at column 0."""
    not_dark = ~dark
    first = np.argmax(not_dark, axis=1)
    first[~not_dark.any(axis=1)] = dark.shape[1]
    return first


def auto_trim_border(img: np.ndarray, dark_threshold: int = 100) -> tuple[int, int, int, int]:
    """Rect (x0, y0, x1, y1) excluding dark film borders along any edge (see module doc).

    Per edge, the length of the dark run entering from that edge is measured for every
    row/column (noise bridged by a small closing); a border exists if > 60 % of the
    lines have a run of at least ~0.6 % of the size; the crop is placed at the 97th
    percentile of the runs (innermost edge, robust against sprocket notches) plus a
    0.3 % safety margin. Rows/columns that are fully dark (a perpendicular border) are
    ignored for the run statistics.
    """
    h, w = img.shape[:2]
    full = (0, 0, w, h)
    small, sx, sy = _small_copy(img, 1500)
    dh, dw = small.shape[:2]
    if dh < 8 or dw < 8:
        return full
    dark = small < dark_threshold
    if dark.mean() > 0.85:  # (almost) all dark: negative or blank, nothing to trim
        return full
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    dark = cv2.morphologyEx(dark.astype(np.uint8), cv2.MORPH_CLOSE, k).astype(bool)

    def edge_depth(d: np.ndarray) -> float:
        # d: dark mask oriented so the edge in question is its left side
        runs = _leading_runs(d).astype(np.float64)
        width = d.shape[1]
        valid = runs < 0.45 * width  # ignore rows swallowed by a perpendicular border
        if valid.sum() < 0.25 * d.shape[0]:
            return 0.0
        r = runs[valid]
        min_run = max(3.0, 0.006 * width)
        if np.mean(r >= min_run) < 0.6:
            return 0.0
        return float(np.percentile(r, 97))

    def band_depth(d: np.ndarray) -> float:
        # Film bands that don't touch the edge (light speckle strip, then a dark band):
        # the innermost run within the outer 10 % that is mostly dark AND wide (≥ 1.5 % of
        # the size). Drawing frame lines are dark but narrow, so they are kept.
        width = d.shape[1]
        rows = d[int(d.shape[0] * 0.1):int(d.shape[0] * 0.9)]
        if rows.size == 0:
            return 0.0
        prof = np.convolve(rows.mean(axis=0), np.ones(3) / 3, mode="same")
        zone = prof[:max(1, int(0.10 * width))] > 0.5
        min_len = max(4, int(round(0.015 * width)))
        best, run = 0.0, 0
        for i, on in enumerate(zone):
            run = run + 1 if on else 0
            if run >= min_len:
                best = float(i + 1)
        return best

    left = max(edge_depth(dark), band_depth(dark))
    right = max(edge_depth(dark[:, ::-1]), band_depth(dark[:, ::-1]))
    top = max(edge_depth(dark.T), band_depth(dark.T))
    bottom = max(edge_depth(dark.T[:, ::-1]), band_depth(dark.T[:, ::-1]))

    def mapped(depth: float, scale: float, size: int) -> int:
        if depth <= 0:
            return 0
        return int(math.ceil(depth * scale + 0.003 * size))

    l, r_, t, b = mapped(left, sx, w), mapped(right, sx, w), mapped(top, sy, h), mapped(bottom, sy, h)
    x0, x1, y0, y1 = l, w - r_, t, h - b
    if x1 - x0 < 0.1 * w or y1 - y0 < 0.1 * h:
        return full
    return (int(x0), int(y0), int(x1), int(y1))


def content_bbox(img: np.ndarray, threshold: int = 128, min_blob_px: int = 4) -> tuple[int, int, int, int] | None:
    """Bounding box (x0, y0, x1, y1) of ink (< threshold), ignoring speckle.

    Ink is reduced to a ~2000 px grid (any ink in a block marks it, so 1 px lines survive),
    grouped into connected components, and a component is kept only if it holds at least
    ``min_blob_px**2`` ink pixels at full resolution. The box is mapped back block-outward
    (so it carries a margin of up to one block). None if blank.
    """
    h, w = img.shape[:2]
    _, ink = cv2.threshold(img, threshold - 1, 255, cv2.THRESH_BINARY_INV)  # ink = 255
    f = max(1.0, max(h, w) / 2000.0)
    if f > 1.0:
        dw, dh = max(1, int(math.ceil(w / f))), max(1, int(math.ceil(h / f)))
        small = cv2.resize(ink, (dw, dh), interpolation=cv2.INTER_AREA)
        sx, sy = w / dw, h / dh
    else:
        small, sx, sy = ink, 1.0, 1.0
    mask = (small > 0).astype(np.uint8)
    if not mask.any():
        return None
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    mass = np.bincount(labels.ravel(), weights=small.ravel().astype(np.float64) / 255.0, minlength=n) * (sx * sy)
    keep = np.nonzero(mass[1:] >= float(min_blob_px) ** 2)[0] + 1
    if keep.size == 0:
        return None
    L, T = stats[keep, cv2.CC_STAT_LEFT], stats[keep, cv2.CC_STAT_TOP]
    R, B = L + stats[keep, cv2.CC_STAT_WIDTH], T + stats[keep, cv2.CC_STAT_HEIGHT]
    x0, y0 = max(0, int(L.min() * sx)), max(0, int(T.min() * sy))
    x1, y1 = min(w, int(math.ceil(R.max() * sx))), min(h, int(math.ceil(B.max() * sy)))
    return (x0, y0, x1, y1)


# --------------------------------------------------------------------------------------
# Saving
# --------------------------------------------------------------------------------------
def _pack_bw(img: np.ndarray, threshold: int) -> Image.Image:
    """uint8 gray -> PIL mode '1' (pixel >= threshold = white). Uses packbits (fast)."""
    h, w = img.shape[:2]
    bits = np.packbits(img >= threshold, axis=1)
    return Image.frombytes("1", (w, h), bits.tobytes())


def save_output(img: np.ndarray, path: str, fmt: str, bw: bool, threshold: int = 128,
                dpi: tuple[float, float] | None = None) -> None:
    """Write ``img`` (uint8 gray) as 'tiff' or 'pdf'. Atomic (temp file + os.replace).

    * bw=True: pixel < threshold -> black, stored as 1-bit. TIFF uses CCITT G4; Pillow's
      mode-'1' PDF embeds the G4 stream directly (/CCITTFaxDecode), so it is compact.
    * bw=False: grayscale; TIFF uses LZW, PDF uses Pillow's JPEG (DCT) embedding.
    * TIFF has no 32767 px limit (verified with 33000 px wide). The PDF page size follows
      ``dpi[0]`` only (Pillow takes a single resolution value); a MediaBox above 14400 pt
      (200 in) is valid but some viewers clamp it.
    """
    fmt = fmt.lower().lstrip(".")
    if fmt in ("tif",):
        fmt = "tiff"
    if fmt not in ("tiff", "pdf"):
        raise ValueError(f"Unsupported output format: {fmt}")
    if img.dtype != np.uint8 or img.ndim != 2:
        raise ValueError("save_output expects a 2-D uint8 array")
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix="." + ("tif" if fmt == "tiff" else "pdf"), dir=folder)
    os.close(fd)
    try:
        if bw:
            pil = _pack_bw(img, threshold)
        else:
            pil = Image.fromarray(np.ascontiguousarray(img), "L")
        if fmt == "tiff":
            kw = {"compression": "group4" if bw else "tiff_lzw"}
            if dpi:
                kw["dpi"] = (float(dpi[0]), float(dpi[1]))
            pil.save(tmp, format="TIFF", **kw)
        else:
            pil.save(tmp, format="PDF", resolution=float(dpi[0]) if dpi else 72.0)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def estimate_output_bytes(img_sample: np.ndarray, full_shape: tuple[int, int], bw: bool, fmt: str) -> int:
    """Rough output size: encode the (downscaled) sample, scale to ``full_shape`` (h, w).

    Line art encodes (CCITT) roughly proportional to the *linear* size (exponent 0.5 on the
    area ratio); grayscale (LZW / JPEG) of line art sits in between (exponent 0.75), since a
    downscaled sample is blurrier / noisier per pixel than the full-resolution render.
    """
    sh, sw = img_sample.shape[:2]
    fh, fw = full_shape
    area_ratio = (fh * fw) / float(max(1, sh * sw))
    fmt = fmt.lower()
    if bw:
        # a downscaled gray sample loses thin lines under a 128 threshold: be generous
        pil = _pack_bw(img_sample, 200)
        buf = io.BytesIO()
        pil.save(buf, format="TIFF", compression="group4")
        size = len(buf.getvalue()) * math.sqrt(area_ratio)
    else:
        pil = Image.fromarray(np.ascontiguousarray(img_sample), "L")
        buf = io.BytesIO()
        if fmt == "pdf":
            pil.save(buf, format="JPEG", quality=75)
        else:
            pil.save(buf, format="TIFF", compression="tiff_lzw")
        size = len(buf.getvalue()) * area_ratio ** 0.75
    return int(size + 2000)
