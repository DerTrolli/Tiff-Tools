"""Batch conversion: many image files -> individual files (PDF/TIFF/PNG/JPEG) or one merged PDF.

Pixels are kept as they are (1-bit stays 1-bit, colour stays colour):
* PDF: 1-bit pages are embedded losslessly as CCITT G4, gray/colour pages as JPEG (``quality``).
* TIFF: "auto" = G4 for 1-bit, LZW otherwise; "lzw"; "none" (uncompressed). All pages kept.
* PNG / JPEG are single-page formats: multi-page inputs give one file per page (name_S1, _S2 ...).
Writes are atomic (temp file + os.replace). Merging appends page by page, so memory stays flat
even for hundreds of scans.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from typing import Callable

from . import imaging
from PIL import Image, ImageSequence

FORMATS = ("pdf", "tiff", "png", "jpeg")
EXT = {"pdf": ".pdf", "tiff": ".tif", "png": ".png", "jpeg": ".jpg"}
INPUT_EXT = (".tif", ".tiff", ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".gif")
DEFAULT_DPI = 200.0

Image.MAX_IMAGE_PIXELS = None   # large-format scans are legitimately huge


class Cancelled(Exception):
    pass


@dataclass
class Options:
    fmt: str = "pdf"
    quality: int = 85              # JPEG quality (PDF gray/colour pages, JPEG output)
    tiff_compression: str = "auto"  # auto | lzw | none
    overwrite: bool = False        # False: "name (2).pdf" instead of replacing


# ----------------------------------------------------------------------------- files / names
def is_input(path: str) -> bool:
    return os.path.isfile(path) and os.path.splitext(path)[1].lower() in INPUT_EXT


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def sort_files(paths: list[str], key: str = "name", reverse: bool = False) -> list[str]:
    """key: name (natural order: 2 < 10) | date (modified) | size."""
    def k(p):
        if key not in ("date", "size"):
            return (_natural_key(os.path.basename(p)), _natural_key(p))
        try:
            st = os.stat(p)
        except OSError:
            return (0, _natural_key(os.path.basename(p)))
        if key == "date":
            return (st.st_mtime, _natural_key(os.path.basename(p)))
        if key == "size":
            return (st.st_size, _natural_key(os.path.basename(p)))
        return (_natural_key(os.path.basename(p)), _natural_key(p))
    return sorted(paths, key=k, reverse=reverse)


def output_name(src: str, prefix: str, suffix: str, fmt: str) -> str:
    stem = os.path.splitext(os.path.basename(src))[0]
    return f"{prefix}{stem}{suffix}{EXT[fmt]}"


def _unique(path: str, taken: set[str]) -> str:
    stem, ext = os.path.splitext(path)
    cand, n = path, 2
    while cand.lower() in taken or os.path.exists(cand):
        cand = f"{stem} ({n}){ext}"
        n += 1
    return cand


def plan_individual(paths: list[str], prefix: str, suffix: str, fmt: str, out_dir: str | None,
                    overwrite: bool) -> list[tuple[str, str]]:
    """-> [(source, destination)]. out_dir None = next to each source. Never writes onto a source
    file, and two inputs never get the same destination (e.g. a.tif and a.png -> a.pdf, a (2).pdf)."""
    taken: set[str] = set()
    sources = {os.path.normcase(os.path.abspath(p)) for p in paths}
    plan = []
    for p in paths:
        folder = out_dir or os.path.dirname(os.path.abspath(p))
        dst = os.path.join(folder, output_name(p, prefix, suffix, fmt))
        key = os.path.normcase(os.path.abspath(dst))
        if key in sources or key.lower() in taken or (not overwrite and os.path.exists(dst)):
            dst = _unique(dst, taken | sources)
        taken.add(os.path.normcase(os.path.abspath(dst)).lower())
        plan.append((p, dst))
    return plan


def merged_default_name(paths: list[str]) -> str:
    if not paths:
        return "Zusammengefasst.pdf"
    stem = os.path.splitext(os.path.basename(paths[0]))[0]
    return f"{stem}_gesamt.pdf"


# ----------------------------------------------------------------------------- pixels
def _dpi(im: Image.Image) -> tuple[float, float]:
    d = im.info.get("dpi")
    try:
        x, y = float(d[0]), float(d[1])
        if x > 1 and y > 1:
            return x, y
    except (TypeError, ValueError, IndexError):
        pass
    return DEFAULT_DPI, DEFAULT_DPI


def _normalise(im: Image.Image, for_fmt: str) -> Image.Image:
    """Mode the target format can store. Keeps 1-bit / gray / colour where possible."""
    m = im.mode
    if m in ("RGBA", "LA", "PA") or (m == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im2 = Image.alpha_composite(bg, rgba).convert("RGB")
        im2.info["dpi"] = im.info.get("dpi")
        return im2
    out = im
    if m.startswith("I;16") or m in ("I", "F"):
        out = im.convert("L") if m != "F" else im.convert("L")
    elif m in ("CMYK", "YCbCr", "LAB", "HSV"):
        out = im.convert("RGB")
    elif m == "P":
        out = im.convert("RGB")
    if for_fmt == "jpeg" and out.mode == "1":
        out = out.convert("L")
    if out is not im:
        out.info["dpi"] = im.info.get("dpi")
    return out


def _pages(path: str):
    """Yield normalisable PIL pages of ``path`` (opened lazily, one at a time)."""
    if imaging.is_pdf(path):
        for pg in imaging.load_pdf(path):
            im = Image.fromarray(pg.pixels, "L")
            if pg.bilevel:
                im = im.convert("1", dither=Image.Dither.NONE)
            if pg.dpi:
                im.info["dpi"] = pg.dpi
            yield im
        return
    with Image.open(path) as im:
        for frame in ImageSequence.Iterator(im):
            frame.load()
            page = frame.copy()
            page.info["dpi"] = frame.info.get("dpi") or im.info.get("dpi")
            yield page


def _atomic(dst: str, write: Callable[[str], None]) -> None:
    folder = os.path.dirname(os.path.abspath(dst)) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=os.path.splitext(dst)[1], dir=folder)
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _save_pdf_page(page: Image.Image, target: str, append: bool, opts: Options) -> None:
    page = _normalise(page, "pdf")
    kw = {} if page.mode == "1" else {"quality": int(opts.quality)}   # 1-bit: lossless G4
    page.save(target, format="PDF", append=append, resolution=_dpi(page)[0], **kw)


# ----------------------------------------------------------------------------- conversion
def convert_file(src: str, dst: str, opts: Options) -> list[str]:
    """Convert one file. Returns the written paths."""
    fmt = opts.fmt
    if fmt == "pdf":
        def w(tmp):
            first = True
            for page in _pages(src):
                _save_pdf_page(page, tmp, not first, opts)
                first = False
            if first:
                raise ValueError("no pages")
        _atomic(dst, w)
        return [dst]
    if fmt == "tiff":
        def w(tmp):
            pages = [_normalise(p, "tiff") for p in _pages(src)]
            comp = []
            for p in pages:
                if opts.tiff_compression == "none":
                    comp.append("raw")
                elif opts.tiff_compression == "lzw" or p.mode != "1":
                    comp.append("tiff_lzw")
                else:
                    comp.append("group4")
            first = pages[0]
            if len(pages) == 1:
                first.save(tmp, format="TIFF", compression=comp[0], dpi=_dpi(first))
            else:
                # Pillow takes one compression for all pages: pick G4 only if every page is 1-bit
                c = "group4" if all(x == "group4" for x in comp) else ("raw" if comp[0] == "raw" else "tiff_lzw")
                first.save(tmp, format="TIFF", compression=c, dpi=_dpi(first), save_all=True,
                           append_images=pages[1:])
        _atomic(dst, w)
        return [dst]
    # single-page formats
    written = []
    pages = list(_pages(src))
    stem, ext = os.path.splitext(dst)
    for i, page in enumerate(pages):
        out = dst if len(pages) == 1 else f"{stem}_S{i + 1}{ext}"
        page = _normalise(page, fmt)
        if fmt == "png":
            _atomic(out, lambda tmp, p=page: p.save(tmp, format="PNG", dpi=_dpi(p), optimize=False))
        else:
            _atomic(out, lambda tmp, p=page: p.save(tmp, format="JPEG", dpi=_dpi(p),
                                                    quality=int(opts.quality), subsampling=0
                                                    if opts.quality >= 90 else 2))
        written.append(out)
    return written


def run_individual(plan: list[tuple[str, str]], opts: Options,
                   progress: Callable[[float], None] | None = None,
                   cancel: Callable[[], bool] | None = None) -> tuple[list[str], list[str]]:
    """-> (written paths, error messages "name: reason"). Continues after a bad file."""
    written, errors = [], []
    for i, (src, dst) in enumerate(plan):
        if cancel is not None and cancel():
            raise Cancelled()
        try:
            written += convert_file(src, dst, opts)
        except Exception as e:  # noqa: BLE001 - report and keep going
            errors.append(f"{os.path.basename(src)}: {e}")
        if progress:
            progress((i + 1) / max(1, len(plan)))
    return written, errors


def merge_to_pdf(paths: list[str], dst: str, opts: Options,
                 progress: Callable[[float], None] | None = None,
                 cancel: Callable[[], bool] | None = None) -> tuple[int, list[str]]:
    """All pages of all files, in the given order, into one PDF. -> (pages, errors)."""
    errors: list[str] = []
    count = 0

    def w(tmp):
        nonlocal count
        for i, src in enumerate(paths):
            if cancel is not None and cancel():
                raise Cancelled()
            try:
                for page in _pages(src):
                    _save_pdf_page(page, tmp, count > 0, opts)
                    count += 1
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                errors.append(f"{os.path.basename(src)}: {e}")
            if progress:
                progress((i + 1) / max(1, len(paths)))
        if count == 0:
            raise ValueError("none of the files could be read")
    _atomic(dst, w)
    return count, errors
