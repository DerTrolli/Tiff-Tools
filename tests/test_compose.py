"""Round-trip tests for the core model + compose renderer (no Qt)."""
import math

import cv2
import numpy as np
import pytest

from tiffmerger.core import geometry as G
from tiffmerger.core.compose import compose, output_size
from tiffmerger.core.model import Layer, Project, quarter_turn_matrix


def drawing(w=1200, h=800, seed=1):
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 255, np.uint8)
    cv2.rectangle(img, (5, 5), (w - 6, h - 6), 0, 3)
    for _ in range(120):
        x0, y0 = rng.integers(0, w), rng.integers(0, h)
        x1, y1 = x0 + rng.integers(-200, 200), y0 + rng.integers(-200, 200)
        cv2.line(img, (int(x0), int(y0)), (int(x1), int(y1)), 0, int(rng.integers(1, 4)))
    for _ in range(40):
        cv2.circle(img, (int(rng.integers(0, w)), int(rng.integers(0, h))),
                   int(rng.integers(5, 80)), 0, int(rng.integers(1, 3)))
    return img


def cut_section(D, A, w, h):
    """Section image S with S(q) = D(A q): A maps section coords -> drawing coords (Qt)."""
    M = G.qt_to_cv(G.invert(A))  # drawing -> section
    return cv2.warpAffine(D, M[:2], (w, h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=255)


def make_project(D, A_right, split=700, overlap_from=500):
    h, w = D.shape
    left = D[:, :split].copy()
    right = cut_section(D, A_right, w - overlap_from + 60, h + 40)
    p = Project()
    a = Layer(p.new_id(), "L", "", 0, left, (400, 400), True)
    b = Layer(p.new_id(), "R", "", 0, right, (400, 400), True)
    p.add_layer(a, place=False)
    p.add_layer(b, place=False)
    b.matrix = A_right.copy()
    return p


def mismatch(a, b, margin=8):
    a = a[margin:-margin, margin:-margin] < 128
    b = b[margin:-margin, margin:-margin] < 128
    return float(np.mean(a != b))


def A_right_example():
    # section coords -> drawing coords: rotate 0.9 deg about section centre, then place at x=500
    return G.translate(500, -10) @ G.rotate_about(0.9, 350, 420)


def test_roundtrip_exact_placement():
    D = drawing()
    A = A_right_example()
    p = make_project(D, A)
    out = compose(p, (0, 0, D.shape[1], D.shape[0]), 1.0, use_pyramid=False, bw=True)
    assert out.shape == D.shape
    assert mismatch(out, D) < 0.01


def test_seam_and_top_modes_choose_sensible_source():
    p = Project()
    a = Layer(p.new_id(), "A", "", 0, np.full((100, 200), 50, np.uint8), None, False)
    b = Layer(p.new_id(), "B", "", 0, np.full((100, 200), 200, np.uint8), None, False)
    p.add_layer(a, place=False)
    p.add_layer(b, place=False)
    b.matrix = G.translate(100, 0)      # overlap x in [100, 200]
    seam = compose(p, (0, 0, 300, 100), 1.0, overlap="seam", use_pyramid=False, bw=False)
    row = seam[50]
    assert row[60] == 50 and row[240] == 200
    assert row[140] == 50 and row[160] == 200      # seam at x = 150 (middle of overlap)
    top = compose(p, (0, 0, 300, 100), 1.0, overlap="top", use_pyramid=False, bw=False)
    assert top[50, 150] == 200 and top[50, 60] == 50
    dark = compose(p, (0, 0, 300, 100), 1.0, overlap="darken", use_pyramid=False, bw=False)
    assert dark[50, 150] == 50


def test_tiling_matches_single_tile():
    D = drawing()
    p = make_project(D, A_right_example())
    r = (0, 0, D.shape[1], D.shape[0])
    one = compose(p, r, 1.0, use_pyramid=False, bw=False)
    many = compose(p, r, 1.0, use_pyramid=False, bw=False, max_tile_pixels=40_000, max_tile_cols=257)
    diff = np.abs(one.astype(int) - many.astype(int))
    assert diff.max() <= 4 and diff.mean() < 0.05


def test_output_wider_than_opencv_limit():
    p = Project()
    a = Layer(p.new_id(), "wide", "", 0, np.full((20, 40000), 0, np.uint8), None, True)
    p.add_layer(a, place=False)
    out = compose(p, None, 1.0, use_pyramid=False)
    assert out.shape == (20, 40000)
    assert out.max() == 0


def test_crop_masks_layer():
    p = Project()
    a = Layer(p.new_id(), "a", "", 0, np.zeros((100, 100), np.uint8), None, True)
    a.crop = (10, 20, 60, 70)
    p.add_layer(a, place=False)
    out = compose(p, (0, 0, 100, 100), 1.0, use_pyramid=False, bw=True)
    ys, xs = np.nonzero(out == 0)
    assert xs.min() == 10 and xs.max() == 59 and ys.min() == 20 and ys.max() == 69
    assert p.fit_rect() == (10, 20, 60, 70)


@pytest.mark.parametrize("k", [1, 2, 3])
def test_quarter_turn_matrix_matches_rot90(k):
    img = np.full((30, 50), 255, np.uint8)
    img[7, 11] = 0
    rot = np.rot90(img, -k)
    x, y = G.apply_point(quarter_turn_matrix(k, 50, 30), 11.5, 7.5)
    assert rot[int(math.floor(y)), int(math.floor(x))] == 0


def test_rotate_layer_quarter_keeps_centre_and_points():
    p = Project()
    a = Layer(p.new_id(), "a", "", 0, np.full((300, 500), 255, np.uint8), None, True)
    p.add_layer(a, place=False)
    a.matrix = G.translate(1000, 50) @ G.rotate(0.5)
    a.crop = (10, 20, 400, 280)
    c0 = a.crop_center_world()
    p.rotate_layer_quarter(a, 1)
    assert a.quarter_turns == 1 and a.base_image().shape == (500, 300)
    c1 = a.crop_center_world()
    assert abs(c0[0] - c1[0]) < 1e-6 and abs(c0[1] - c1[1]) < 1e-6
    assert a.crop == (20.0, 10.0, 280.0, 400.0)


def test_output_angle_keeps_frame_centre_on_world_point():
    p = Project()
    a = Layer(p.new_id(), "a", "", 0, np.full((300, 500), 255, np.uint8), None, True)
    p.add_layer(a, place=False)
    p.output_crop = (100, 50, 300, 250)
    wc = G.apply_point(G.invert(p.output_frame()), 200, 150)
    p.set_output_angle(1.7)
    x0, y0, x1, y1 = p.output_crop
    assert abs((x1 - x0) - 200) < 1e-9
    wc2 = G.apply_point(G.invert(p.output_frame()), (x0 + x1) / 2, (y0 + y1) / 2)
    assert np.allclose(wc, wc2)


def test_output_rotation_render_is_consistent():
    """Rendering with an output angle equals rotating the unrotated render."""
    D = drawing(600, 400)
    p = Project()
    a = Layer(p.new_id(), "a", "", 0, D, None, True)
    p.add_layer(a, place=False)
    p.output_angle = 2.0
    r = p.fit_rect()
    out = compose(p, r, 1.0, use_pyramid=False, bw=True)
    # map back: output px o -> world = F^-1 (o + r0)
    M = G.qt_to_cv(G.invert(G.translate(-r[0], -r[1]) @ p.output_frame()))
    back = cv2.warpAffine(out, M[:2], (600, 400), flags=cv2.INTER_LINEAR, borderValue=255)
    assert mismatch(back, D, margin=12) < 0.02


def test_snapshot_restore():
    p = Project()
    a = Layer(p.new_id(), "a", "", 0, np.full((10, 10), 255, np.uint8), None, True)
    p.add_layer(a, place=False)
    s = p.snapshot()
    a.translate_world(5, 7)
    a.crop = (1, 1, 5, 5)
    p.output_angle = 3
    p.restore(s)
    assert np.allclose(a.matrix, np.eye(3)) and a.crop == (0, 0, 10, 10) and p.output_angle == 0


def test_output_size_rounding():
    assert output_size((0, 0, 100, 50), 1.0) == (100, 50)
    assert output_size((0, 0, 100, 50), 0.333) == (34, 17)


# ---------------------------------------------------------------- noise cleaning
def _two_overlapping(D):
    """Two layers showing the same drawing, overlapping in x 300..700 (identity placement)."""
    p = Project()
    a = Layer(p.new_id(), "A", "", 0, D[:, :700].copy(), (200, 200), True)
    b = Layer(p.new_id(), "B", "", 0, D[:, 300:].copy(), (200, 200), True)
    p.add_layer(a, place=False)
    p.add_layer(b, place=False)
    b.matrix = G.translate(300, 0)
    return p, a, b


def test_clean_specks_removes_unconfirmed_noise_only():
    D = drawing(1000, 600, seed=4)
    p, a, b = _two_overlapping(D)
    img = a.loaded
    img[100:102, 500:502] = 0          # speck in the overlap, only in A  -> removed
    img[300:302, 100:102] = 0          # speck outside the overlap        -> kept
    img[450:452, 400:460] = 0          # line fragment only in A (60 px)  -> kept (not a speck)
    D2 = D.copy()
    for (y, x) in ((100, 500), (300, 100)):
        D2[y:y + 2, x:x + 2] = 255
    for mode in ("seam", "darken"):
        out = compose(p, (0, 0, 1000, 600), 1.0, overlap=mode, use_pyramid=False, bw=True,
                      clean_specks=True)
        assert out[100:102, 500:502].min() == 255, mode
        assert out[300:302, 100:102].max() == 0, mode
        if mode == "darken":
            assert (out[450:452, 400:460] == 0).mean() > 0.9
        off = compose(p, (0, 0, 1000, 600), 1.0, overlap=mode, use_pyramid=False, bw=True,
                      clean_specks=False)
        assert off[100:102, 500:502].max() == 0, mode


def test_clean_specks_keeps_confirmed_content_and_is_tile_independent():
    D = drawing(1000, 600, seed=5)
    p, a, b = _two_overlapping(D)
    r = (0, 0, 1000, 600)
    on = compose(p, r, 1.0, use_pyramid=False, bw=True, clean_specks=True)
    off = compose(p, r, 1.0, use_pyramid=False, bw=True, clean_specks=False)
    assert (on != off).mean() < 0.002          # identical scans: (almost) nothing removed
    tiled = compose(p, r, 1.0, use_pyramid=False, bw=True, clean_specks=True,
                    max_tile_pixels=30_000, max_tile_cols=233)
    assert (tiled != on).mean() < 0.001


def test_despeckle_removes_tiny_dots_but_keeps_small_symbols():
    p = Project()
    img = np.full((200, 300), 255, np.uint8)
    img[50, 50] = 0                    # 1 px dot      -> removed
    img[100:103, 100:103] = 0          # 3x3 = 9 px    -> kept (dash-dot dots, decimal points)
    img[150:152, 200:260] = 0          # line          -> kept
    a = Layer(p.new_id(), "a", "", 0, img, (200, 200), True)
    p.add_layer(a, place=False)
    out = compose(p, None, 1.0, use_pyramid=False, bw=True, despeckle=True)
    assert out[50, 50] == 255 and out[101, 101] == 0 and out[151, 230] == 0


def _dotted_drawing(w=1000, h=600, seed=7):
    D = drawing(w, h, seed=seed)
    for x in range(320, 680, 12):          # dotted line inside the overlap (2x2 px dots)
        D[300:302, x:x + 2] = 0
    D[350:352, 520:522] = 0                # a lone decimal point
    return D


def test_clean_specks_keeps_marks_when_other_scan_is_blank():
    """Reviewer case: the other scan is faded/blank in the overlap -> nothing may vanish."""
    D = _dotted_drawing()
    p, a, b = _two_overlapping(D)
    b.loaded[:, :] = 255                   # B is blank (faded) everywhere
    out = compose(p, (0, 0, 1000, 600), 1.0, overlap="darken", use_pyramid=False, bw=True,
                  clean_specks=True)
    ref = compose(p, (0, 0, 1000, 600), 1.0, overlap="darken", use_pyramid=False, bw=True,
                  clean_specks=False)
    assert (out != ref).sum() == 0


def test_clean_specks_keeps_marks_when_misaligned():
    """Reviewer case: sheets 16 px off -> both copies of small marks must survive."""
    D = _dotted_drawing()
    p, a, b = _two_overlapping(D)
    b.matrix = G.translate(316, 0)         # 16 px misplacement
    out = compose(p, (0, 0, 1016, 600), 1.0, overlap="darken", use_pyramid=False, bw=True,
                  clean_specks=True)
    ref = compose(p, (0, 0, 1016, 600), 1.0, overlap="darken", use_pyramid=False, bw=True,
                  clean_specks=False)
    assert (out != ref).sum() < 20


def test_clean_specks_ignores_output_resolution_setting():
    D = _dotted_drawing()
    p, a, b = _two_overlapping(D)
    r = (0, 0, 1000, 600)
    o1 = compose(p, r, 1.0, overlap="darken", use_pyramid=False, bw=True, clean_specks=True)
    p.out_dpi = 400.0                      # user types 400 dpi in Export: cleaning must not change
    o2 = compose(p, r, 1.0, overlap="darken", use_pyramid=False, bw=True, clean_specks=True)
    assert (o1 != o2).sum() == 0


def test_fill_adds_missing_detail_without_thickening():
    import numpy as np
    from tiffmerger.core import compose as C
    H, W = 200, 400
    prim = np.full((H, W), 255, np.uint8)
    sec = np.full((H, W), 255, np.uint8)
    prim[100:102, 20:380] = 0            # a 2 px line ...
    prim[100:102, 180:220] = 255         # ... with a dropout
    sec[102:104, 20:380] = 0             # same line, 2 px offset (misregistration)
    sec[40:43, 50:120] = 0               # a detail only the second scan has
    ext = prim.copy()
    d_p = np.full((H, W), 10.0, np.float32)
    d_s = np.full((H, W), 5.0, np.float32)
    C._fill_missing(ext, [[prim, d_p], [sec, d_s]], 128, 2.0, 4.0)
    assert (ext[40:43, 50:120] == 0).all()                 # missing detail added
    assert (ext[102:104, 190:210] == 0).all()              # dropout filled
    thick = (ext[95:110, 30:170] < 128).sum(axis=0)
    assert thick.max() <= 2                                 # no thickened line next to it
