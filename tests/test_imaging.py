import os
import re
import time

import cv2
import numpy as np
import pytest
from PIL import Image

from tests.fixtures import make_drawing, write_tiff
from tiffmerger.core.imaging import (LoadedPage, auto_trim_border, build_pyramid, content_bbox,
                                     detect_negative, estimate_output_bytes, load_tiff, save_output)


@pytest.fixture(scope="module")
def drawing():
    return make_drawing(3000, 2100, seed=7)


# ---------------------------------------------------------------- loading
def test_g4_roundtrip_and_dpi(tmp_path, drawing):
    p = str(tmp_path / "a.tif")
    write_tiff(p, drawing, dpi=(400, 400))
    pages = load_tiff(p)
    assert len(pages) == 1
    pg = pages[0]
    assert isinstance(pg, LoadedPage)
    assert np.array_equal(pg.pixels, drawing) and pg.pixels.flags.c_contiguous
    assert pg.dpi == (400.0, 400.0) and pg.bilevel and pg.name == "a" and pg.n_pages == 1
    assert (pg.width, pg.height) == (3000, 2100)


def test_lzw_gray(tmp_path):
    g = (np.linspace(0, 255, 500 * 300).reshape(300, 500)).astype(np.uint8)
    p = str(tmp_path / "g.tif")
    write_tiff(p, g, dpi=(300, 600), bilevel=False)
    pg = load_tiff(p)[0]
    assert np.array_equal(pg.pixels, g) and not pg.bilevel and pg.dpi == (300.0, 600.0)


def test_multipage_and_progress(tmp_path, drawing):
    ims = [Image.fromarray(np.full((50, 60), v, np.uint8)) for v in (10, 100, 200)]
    p = str(tmp_path / "multi.tif")
    ims[0].save(p, save_all=True, append_images=ims[1:], compression="tiff_lzw")
    calls = []
    pages = load_tiff(p, calls.append)
    assert [pg.pixels[0, 0] for pg in pages] == [10, 100, 200]
    assert [pg.page for pg in pages] == [0, 1, 2] and pages[0].n_pages == 3
    assert pages[1].name == "multi \u00b7 p2"
    assert calls == pytest.approx([1 / 3, 2 / 3, 1.0])
    assert pages[0].dpi is None


def test_16bit_scaled_by_max(tmp_path):
    a = np.zeros((40, 50), np.uint16)
    a[:, 25:] = 2000
    a[0, 0] = 4000
    p = str(tmp_path / "s.tif")
    Image.fromarray(a).save(p)
    pg = load_tiff(p)[0]
    assert pg.pixels.dtype == np.uint8
    assert pg.pixels[0, 0] == 255 and pg.pixels[5, 5] == 0 and abs(int(pg.pixels[5, 30]) - 128) <= 1


def test_rgb_and_rgba(tmp_path):
    rgb = np.zeros((20, 20, 3), np.uint8)
    rgb[:, :10] = (255, 0, 0)
    rgb[:, 10:] = (255, 255, 255)
    p = str(tmp_path / "c.tif")
    Image.fromarray(rgb).save(p)
    pg = load_tiff(p)[0]
    assert abs(int(pg.pixels[0, 0]) - 76) <= 2 and pg.pixels[0, 15] == 255
    rgba = np.zeros((10, 10, 4), np.uint8)  # fully transparent black -> white on white
    q = str(tmp_path / "t.png")
    Image.fromarray(rgba).save(q)
    assert load_tiff(q)[0].pixels.min() == 255


def test_png_jpeg_bmp(tmp_path):
    g = np.tile(np.arange(0, 200, 2, dtype=np.uint8), (60, 1))
    for ext in ("png", "bmp"):
        p = str(tmp_path / f"x.{ext}")
        Image.fromarray(g).save(p)
        assert np.array_equal(load_tiff(p)[0].pixels, g)
    p = str(tmp_path / "x.jpg")
    Image.fromarray(g).save(p, quality=95)
    assert abs(load_tiff(p)[0].pixels.astype(int) - g).mean() < 3
    p = str(tmp_path / "d.png")
    Image.fromarray(g).save(p, dpi=(300, 300))
    d = load_tiff(p)[0].dpi
    assert d is not None and d[0] == pytest.approx(300, abs=0.5)


def test_min_is_black_vs_white_is_zero(tmp_path):
    """A TIFF stored WhiteIsZero (photometric 0: raw data inverted) must load looking like it does
    in a viewer, same as the MinIsBlack file."""
    from PIL import TiffImagePlugin
    g = np.arange(0, 256, dtype=np.uint8)[None, :].repeat(4, 0)
    bw = np.full((30, 40), 255, np.uint8)
    bw[5:25, 10:12] = 0
    cases = [(g, "L"), ((g.astype(np.uint16) * 257), "I;16"), (bw, "1")]
    for arr, mode in cases:
        for photo in (0, 1):
            p = str(tmp_path / f"{mode.replace(';', '')}_{photo}.tif")
            info = TiffImagePlugin.ImageFileDirectory_v2()
            info[262] = photo
            pil = Image.fromarray(arr) if mode != "1" else Image.fromarray(arr).convert("1")
            pil.save(p, tiffinfo=info, compression="raw")
            with Image.open(p) as im:
                assert im.tag_v2.get(262) == photo
            got = load_tiff(p)[0].pixels
            expect = arr if mode == "1" or mode == "L" else (arr // 257).astype(np.uint8)
            assert np.array_equal(got, expect), (mode, photo)
    # the WhiteIsZero file really stores inverted bytes (so the test above is meaningful)
    with Image.open(tmp_path / "L_0.tif") as im:
        off, cnt = im.tag_v2[273][0], im.tag_v2[279][0]
    raw = np.frombuffer((tmp_path / "L_0.tif").read_bytes()[off:off + cnt], np.uint8)
    assert np.array_equal(raw[:256], 255 - g[0])


def test_dpi_missing_or_invalid(tmp_path):
    g = np.zeros((10, 10), np.uint8)
    p = str(tmp_path / "n.tif")
    Image.fromarray(g).save(p)
    assert load_tiff(p)[0].dpi is None
    p2 = str(tmp_path / "z.tif")
    Image.fromarray(g).save(p2, dpi=(0, 0))
    assert load_tiff(p2)[0].dpi is None


def test_unreadable(tmp_path):
    p = tmp_path / "bad.tif"
    p.write_bytes(b"this is not a tiff")
    with pytest.raises(ValueError, match="bad.tif"):
        load_tiff(str(p))
    with pytest.raises(ValueError):
        load_tiff(str(tmp_path / "missing.tif"))
    q = tmp_path / "trunc.tif"
    write_tiff(str(tmp_path / "ok.tif"), make_drawing(800, 600, 1))
    data = (tmp_path / "ok.tif").read_bytes()
    q.write_bytes(data[: len(data) // 2])
    with pytest.raises(ValueError):
        load_tiff(str(q))


def test_big_load_timing(tmp_path):
    big = np.full((10000, 15000), 255, np.uint8)
    big[::50, :] = 0
    p = str(tmp_path / "big.tif")
    write_tiff(p, big)
    t = time.time()
    pg = load_tiff(p)[0]
    assert time.time() - t < 3.0
    assert pg.pixels.shape == (10000, 15000)


# ---------------------------------------------------------------- pyramid
def test_pyramid_levels():
    img = np.random.default_rng(0).integers(0, 255, (1001, 1500), dtype=np.uint8)
    lv = build_pyramid(img, 384)
    assert lv[0] is img
    for k in range(1, len(lv)):
        h, w = lv[k - 1].shape
        assert lv[k].shape == ((h + 1) // 2, (w + 1) // 2)
    assert max(lv[-1].shape) <= 384 < max(lv[-2].shape)
    assert [l.shape for l in lv] == [(1001, 1500), (501, 750), (251, 375)]
    assert len(build_pyramid(np.zeros((100, 100), np.uint8))) == 1


def test_pyramid_speed():
    img = np.full((14000, 20000), 255, np.uint8)
    t = time.time()
    lv = build_pyramid(img)
    assert time.time() - t < 2.0
    assert lv[0] is img and max(lv[-1].shape) <= 384


# ---------------------------------------------------------------- polarity
def test_detect_negative(drawing):
    assert detect_negative(255 - drawing) is True
    assert detect_negative(drawing) is False
    framed = np.zeros((drawing.shape[0] + 600, drawing.shape[1] + 600), np.uint8)
    framed[300:-300, 300:-300] = drawing
    assert detect_negative(framed) is False  # thick black film border around a positive
    assert detect_negative(255 - framed) is True


# ---------------------------------------------------------------- auto trim
def _film(drawing, angle, border=250, noise=True, seed=0):
    """Positive drawing as a (slanted) white sheet on dark film; returns (img, valid_mask)."""
    h, w = drawing.shape
    H, W = h + 2 * border, w + 2 * border
    M = cv2.getRotationMatrix2D((W / 2, H / 2), angle, 1.0)
    M[0, 2] += 0
    canvas = np.zeros((H, W), np.uint8)
    canvas[border:border + h, border:border + w] = drawing
    img = cv2.warpAffine(canvas, M, (W, H), flags=cv2.INTER_NEAREST, borderValue=0)
    ones = np.zeros((H, W), np.uint8)
    ones[border:border + h, border:border + w] = 1
    valid = cv2.warpAffine(ones, M, (W, H), flags=cv2.INTER_NEAREST, borderValue=0)
    if noise:
        rng = np.random.default_rng(seed)
        img = img.copy()
        for _ in range(60):  # sprocket-ish light notches in the film border
            x, y = int(rng.integers(0, W - 30)), int(rng.integers(0, H - 30))
            if not valid[y:y + 30, x:x + 30].any():
                img[y:y + int(rng.integers(3, 25)), x:x + int(rng.integers(3, 25))] = 255
        img = np.where(valid > 0, img, np.minimum(img, 25))
        img[:, :40][img[:, :40] == 0] = 60  # dark gray, not black, on the left side
    return img, valid


@pytest.mark.parametrize("angle", [0.0, 1.5, -1.5, 1.0])
def test_auto_trim_slanted(drawing, angle):
    img, valid = _film(drawing, angle)
    H, W = img.shape
    x0, y0, x1, y1 = auto_trim_border(img)
    assert 0 < x0 < x1 < W and 0 < y0 < y1 < H
    crop_valid = valid[y0:y1, x0:x1]
    assert crop_valid.mean() > 0.9995  # no film band left inside
    # and it does not eat much more than the innermost edge + margin
    # tightness: measured against the sheet edges that bound the crop on each side
    sub_r = valid[y0:y1]
    sub_c = valid[:, x0:x1]
    lc = np.argmax(sub_r, axis=1).max()
    rc = W - np.argmax(sub_r[:, ::-1], axis=1).max()
    tr = np.argmax(sub_c, axis=0).max()
    br = H - np.argmax(sub_c[::-1], axis=0).max()
    slack = 0.02 * max(W, H)
    assert x0 - lc < slack and rc - x1 < slack and y0 - tr < slack and br - y1 < slack


def test_auto_trim_no_border(drawing):
    assert auto_trim_border(drawing) == (3000 - 3000, 0, 3000, 2100)


def test_auto_trim_frame_line_not_trimmed():
    img = np.full((2000, 3000), 255, np.uint8)
    cv2.rectangle(img, (20, 20), (2979, 1979), 0, 14)  # thick drawing frame close to the edge
    cv2.rectangle(img, (600, 500), (1500, 1200), 0, 3)
    assert auto_trim_border(img) == (0, 0, 3000, 2000)


def test_auto_trim_band_behind_light_speckle_strip(drawing):
    """Real microfilm: a light speckled strip at the very edge, then a wide dark band."""
    img = drawing.copy()
    rng = np.random.default_rng(3)
    img[:, :40] = np.where(rng.random((img.shape[0], 40)) < 0.3, 0, 255)   # light speckle
    img[:, 40:140] = np.where(rng.random((img.shape[0], 100)) < 0.75, 0, 255)  # dark band
    x0, y0, x1, y1 = auto_trim_border(img)
    assert 140 <= x0 < 200 and y0 == 0 and x1 == img.shape[1] and y1 == img.shape[0]


def test_auto_trim_one_side_only(drawing):
    img = drawing.copy()
    img[:, :300] = 20
    x0, y0, x1, y1 = auto_trim_border(img)
    assert 300 <= x0 < 330 and y0 == 0 and x1 == 3000 and y1 == 2100


def test_auto_trim_all_dark_is_untouched():
    img = np.zeros((500, 700), np.uint8)
    assert auto_trim_border(img) == (0, 0, 700, 500)


# ---------------------------------------------------------------- content bbox
def test_content_bbox_ignores_speckle():
    img = np.full((6000, 8000), 255, np.uint8)
    cv2.rectangle(img, (2000, 1500), (5500, 4200), 0, 3)
    for (x, y) in [(50, 60), (7900, 100), (100, 5900), (7800, 5800), (4000, 5900)]:
        img[y:y + 3, x:x + 3] = 0
    bb = content_bbox(img)
    assert bb is not None
    x0, y0, x1, y1 = bb
    assert 2000 - 8 <= x0 <= 2000 and 1500 - 8 <= y0 <= 1500
    assert 5501 <= x1 <= 5500 + 8 and 4201 <= y1 <= 4200 + 8


def test_content_bbox_thin_lines_and_blank():
    img = np.full((9000, 9000), 255, np.uint8)
    assert content_bbox(img) is None
    img[4000:4001, 1000:3000] = 0  # single 1 px line on a 4.5x reduction
    bb = content_bbox(img)
    assert bb is not None and bb[0] <= 1000 and bb[2] >= 3000 and bb[1] <= 4000 < bb[3]
    only_dust = np.full((500, 500), 255, np.uint8)
    only_dust[10:12, 10:12] = 0
    assert content_bbox(only_dust) is None


# ---------------------------------------------------------------- saving
def _mediabox(path):
    d = open(path, "rb").read()
    m = re.search(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", d)
    return float(m.group(3)), float(m.group(4))


def test_save_tiff_bw_and_gray(tmp_path):
    g = np.full((600, 800), 255, np.uint8)
    g[100:300, 100:400] = 40
    g[350:360, :] = 130
    p = str(tmp_path / "bw.tif")
    save_output(g, p, "tiff", True, threshold=128, dpi=(400, 400))
    with Image.open(p) as im:
        assert im.mode == "1" and im.info["compression"] == "group4" and round(im.info["dpi"][0]) == 400
    pg = load_tiff(p)[0]
    assert np.array_equal(pg.pixels, np.where(g < 128, 0, 255)) and pg.dpi == (400.0, 400.0)
    save_output(g, p, "tiff", True, threshold=100)  # 130 > 100 -> white
    assert load_tiff(p)[0].pixels[355, 5] == 255 and load_tiff(p)[0].dpi is None
    q = str(tmp_path / "gray.tif")
    save_output(g, q, "tiff", False, dpi=(300, 300))
    with Image.open(q) as im:
        assert im.mode == "L" and im.info["compression"] == "tiff_lzw"
    assert np.array_equal(load_tiff(q)[0].pixels, g)
    assert sorted(os.listdir(tmp_path)) == ["bw.tif", "gray.tif"]  # no temp files left


def test_pdf_compact_and_sized(tmp_path):
    big = np.full((10000, 15000), 255, np.uint8)
    d = make_drawing(3000, 2000, 2)
    big[:2000, :3000] = d
    cv2.rectangle(big, (50, 50), (14950, 9950), 0, 4)
    p = str(tmp_path / "o.pdf")
    save_output(big, p, "pdf", True, dpi=(400, 400))
    size = os.path.getsize(p)
    assert size < 3_000_000, size
    w, h = _mediabox(p)
    assert w == pytest.approx(15000 * 72 / 400, rel=0.01) and h == pytest.approx(10000 * 72 / 400, rel=0.01)
    data = open(p, "rb").read()
    assert b"CCITTFaxDecode" in data
    # grayscale PDF works too
    save_output(big[:500, :800], str(tmp_path / "g.pdf"), "pdf", False, dpi=(200, 200))
    assert _mediabox(str(tmp_path / "g.pdf"))[0] == pytest.approx(800 * 72 / 200, rel=0.01)


def test_save_wider_than_32767(tmp_path):
    w = 33000
    img = np.full((200, w), 255, np.uint8)
    img[50:60, 100:32900] = 0
    img[:, 32990:] = 0
    for bw, ext in ((True, "tif"), (False, "tif")):
        p = str(tmp_path / f"wide_{bw}.{ext}")
        save_output(img, p, "tiff", bw, dpi=(400, 400))
        pg = load_tiff(p)[0]
        assert pg.pixels.shape == (200, w) and np.array_equal(pg.pixels, img)
    save_output(img, str(tmp_path / "wide.pdf"), "pdf", True, dpi=(400, 400))
    assert os.path.getsize(tmp_path / "wide.pdf") < 100_000


def test_save_bad_format(tmp_path):
    with pytest.raises(ValueError):
        save_output(np.zeros((5, 5), np.uint8), str(tmp_path / "x.bmp"), "bmp", True)


def test_estimate_output_bytes(tmp_path):
    full = make_drawing(6000, 4200, 4)
    p = str(tmp_path / "e.tif")
    save_output(full, p, "tiff", True, dpi=(400, 400))
    actual = os.path.getsize(p)
    sample = cv2.resize(full, (1500, 1050), interpolation=cv2.INTER_AREA)
    est = estimate_output_bytes(sample, full.shape, True, "tiff")
    assert 0.5 * actual < est < 1.5 * actual, (est, actual)
    # grayscale
    gray = cv2.GaussianBlur(full, (0, 0), 1.0)
    q = str(tmp_path / "e2.tif")
    save_output(gray, q, "tiff", False)
    est2 = estimate_output_bytes(cv2.resize(gray, (1500, 1050), interpolation=cv2.INTER_AREA), gray.shape, False, "tiff")
    assert 0.5 * os.path.getsize(q) < est2 < 1.5 * os.path.getsize(q), (est2, os.path.getsize(q))
