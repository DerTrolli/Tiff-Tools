import time

import cv2
import numpy as np
import pytest

from tests.fixtures import Section, _T, make_drawing, make_sections, write_tiff

W, H = 2400, 1700


@pytest.fixture(scope="module")
def drawing():
    return make_drawing(W, H, seed=3)


def _back_warp(sec: Section):
    """Section image warped into drawing space with the ground-truth matrix (+ validity mask)."""
    Mf = _T(-0.5, -0.5) @ sec.matrix @ _T(0.5, 0.5)
    img = sec.image if not sec.negative else 255 - sec.image
    back = cv2.warpPerspective(img, Mf, (W, H), flags=cv2.INTER_LINEAR, borderValue=0)
    valid = cv2.warpPerspective(np.ones(img.shape, np.uint8), Mf, (W, H), flags=cv2.INTER_NEAREST, borderValue=0)
    return back, valid


def _score(sec, drawing, matrix=None, extra_erode=0):
    if matrix is not None:
        sec = Section(sec.image, matrix, negative=sec.negative)
    back, valid = _back_warp(sec)
    k = 2 * (sec.border_px if hasattr(sec, "border_px") else 0) + 2 * extra_erode + 41
    inner = cv2.erode(valid, np.ones((k, k), np.uint8)) > 0
    inner[:16], inner[-16:], inner[:, :16], inner[:, -16:] = False, False, False, False  # eaten border edge
    assert inner.sum() > 100_000
    a = cv2.GaussianBlur(back, (0, 0), 1.5).astype(np.float32)
    b = cv2.GaussianBlur(drawing, (0, 0), 1.5).astype(np.float32)
    return float(np.abs(a[inner] - b[inner]).mean())


def test_drawing_properties(drawing):
    assert drawing.shape == (H, W) and drawing.dtype == np.uint8
    assert set(np.unique(drawing)) <= {0, 255}
    assert 0.005 < (drawing == 0).mean() < 0.1
    # structure in the middle third (needed for matching)
    mid = drawing[H // 3: 2 * H // 3, W // 3: 2 * W // 3]
    assert (mid == 0).mean() > 0.004


def test_drawing_speed():
    t = time.time()
    make_drawing(8000, 5600, 1)
    assert time.time() - t < 5


def test_drawing_deterministic():
    assert np.array_equal(make_drawing(800, 600, 5), make_drawing(800, 600, 5))
    assert not np.array_equal(make_drawing(800, 600, 5), make_drawing(800, 600, 6))


@pytest.mark.parametrize("layout,n", [("lr", 2), ("tb", 2), ("grid2x2", 4), ("lr3", 3)])
def test_layout_counts_and_overlap(drawing, layout, n):
    secs = make_sections(drawing, layout, overlap=0.2, angles=(0,), shifts=(0, 0))
    assert len(secs) == n
    if layout == "lr":
        a, b = secs[0].region, secs[1].region
        assert a[2] - b[0] == pytest.approx(0.2 * W, abs=1)
    if layout == "tb":
        a, b = secs[0].region, secs[1].region
        assert a[3] - b[1] == pytest.approx(0.2 * H, abs=1)


@pytest.mark.parametrize("kw", [
    dict(layout="lr", angles=(0.0, 0.8)),
    dict(layout="tb", angles=(-0.5, 0.6)),
    dict(layout="grid2x2", angles=(0.0, 0.5, -0.7, 0.3)),
    dict(layout="lr", angles=(0.3, -0.6), scales=(1.0, 1.006)),
    dict(layout="lr", angles=(0.0, 0.8), border_px=60),
    dict(layout="lr", angles=(0.2, 0.8), perspective=0.02),
    dict(layout="tb", angles=(0.0, 0.5), negative=(False, True), quarter_turns=(0, 1)),
    dict(layout="lr3", angles=(0.4, -0.3, 0.9), border_px=40),
])
def test_ground_truth_matrix(drawing, kw):
    secs = make_sections(drawing, seed=1, **kw)
    for s in secs:
        good = _score(s, drawing)
        bad = _score(s, drawing, matrix=s.matrix @ _T(3, -3))
        assert good < 0.5 * bad and good < 7.0, (good, bad)
        assert s.matrix.dtype == np.float64 and s.matrix.shape == (3, 3)


def test_wrong_matrix_scores_worse(drawing):
    s = make_sections(drawing, "lr", angles=(0.0, 0.8), shifts=(0, 0))[1]
    good = _score(s, drawing)
    bad = _score(s, drawing, matrix=s.matrix @ _T(4, 3))
    assert bad > 2.5 * good


def test_feature_points_map_into_section(drawing):
    secs = make_sections(drawing, "lr", angles=(0.0, 0.8), border_px=50, seed=2)
    ys, xs = np.nonzero(drawing == 0)
    rng = np.random.default_rng(0)
    for s in secs:
        Minv = np.linalg.inv(s.matrix)
        idx = rng.choice(len(xs), 4000, replace=False)
        hits = total = 0
        for i in idx:
            p = Minv @ np.array([xs[i] + 0.5, ys[i] + 0.5, 1.0])
            px, py = int(p[0] / p[2]), int(p[1] / p[2])
            b = s.border_px + 8
            if not (b + 3 < px < s.image.shape[1] - b - 3 and b + 3 < py < s.image.shape[0] - b - 3):
                continue
            total += 1
            hits += (s.image[py - 2:py + 3, px - 2:px + 3] < 128).any()
        assert total > 200 and hits / total > 0.95


def test_border_and_negative(drawing):
    s = make_sections(drawing, "lr", border_px=80, seed=0)[0]
    assert s.image.shape[1] > 0.5 * W and s.image[:, :60].mean() < 40  # black border
    n = make_sections(drawing, "lr", negative=True, seed=0)[0]
    assert n.image.mean() < 60  # mostly black


def test_quarter_turn_shape(drawing):
    a, b = make_sections(drawing, "tb", quarter_turns=(0, 1))
    assert b.image.shape == a.image.shape[::-1]
    assert b.quarter_turns == 1


def test_write_tiff(tmp_path, drawing):
    from PIL import Image
    p = tmp_path / "a.tif"
    write_tiff(str(p), drawing, dpi=(400, 400))
    with Image.open(p) as im:
        assert im.mode == "1" and im.info["compression"] == "group4"
        assert round(im.info["dpi"][0]) == 400
    q = tmp_path / "b.tif"
    write_tiff(str(q), drawing, bilevel=False)
    with Image.open(q) as im:
        assert im.mode == "L" and im.info["compression"] == "tiff_lzw"
