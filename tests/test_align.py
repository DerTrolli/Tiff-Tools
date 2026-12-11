import os
import math
import time

import cv2
import numpy as np
import pytest

from tiffmerger.core import align as A


# ----------------------------------------------------------------------------- helpers
def T(tx, ty):
    return np.array([[1, 0, tx], [0, 1, ty], [0, 0, 1.0]])


def rot(deg):
    a = math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1.0]])


def S(s):
    return np.diag([s, s, 1.0])


def about(M, cx, cy):
    return T(cx, cy) @ M @ T(-cx, -cy)


def apply(M, p):
    p = np.asarray(p, float).reshape(-1, 2)
    h = np.hstack([p, np.ones((len(p), 1))]) @ M.T
    return h[:, :2] / h[:, 2:3]


def warp_qt(img, M, size, border=255):
    """Warp img with a qt->qt matrix (source coords -> output coords)."""
    Mcv = T(-0.5, -0.5) @ M @ T(0.5, 0.5)
    return cv2.warpAffine(img, Mcv[:2], size, flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=border)


def make_drawing(w, h, seed, n=None):
    """Random non-repetitive line drawing, uint8 0=ink 255=paper."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 255, np.uint8)
    n = n or int(w * h / 9000)
    for _ in range(n):
        k = rng.integers(0, 5)
        t = int(rng.integers(2, 4))
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        if k == 0:
            ang = rng.uniform(0, math.pi)
            L = rng.uniform(40, 400)
            cv2.line(img, (x, y), (int(x + L * math.cos(ang)), int(y + L * math.sin(ang))), 0, t)
        elif k == 1:
            cv2.circle(img, (x, y), int(rng.integers(8, 90)), 0, t)
        elif k == 2:
            cv2.rectangle(img, (x, y), (x + int(rng.integers(15, 250)), y + int(rng.integers(15, 250))), 0, t)
        elif k == 3:  # text-like strokes
            pts = [(x, y)]
            for _ in range(int(rng.integers(3, 8))):
                x += int(rng.integers(-18, 19))
                y += int(rng.integers(-18, 19))
                pts.append((x, y))
            cv2.polylines(img, [np.array(pts, np.int32)], False, 0, t)
        else:
            cv2.ellipse(img, (x, y), (int(rng.integers(10, 120)), int(rng.integers(5, 60))),
                        float(rng.uniform(0, 180)), 0, float(rng.uniform(90, 360)), 0, t)
    return img


@pytest.fixture(scope="module")
def drawing():
    return make_drawing(6000, 4000, 1)


# ------------------------------------------------------------------- half-pixel convention
def test_half_pixel_rot180():
    W, H = 200, 120
    img = np.full((H, W), 255, np.uint8)
    img[0, 0] = 0
    M = about(rot(180), W / 2, H / 2)
    assert np.allclose(apply(M, [0.5, 0.5]), [W - 0.5, H - 0.5])
    out = warp_qt(img, M, (W, H))
    assert out[H - 1, W - 1] == 0 and out[0, 0] == 255


# ----------------------------------------------------------------------------- fit models
def _pts(n=6, seed=3):
    rng = np.random.default_rng(seed)
    return rng.uniform([0, 0], [3000, 2000], (n, 2))


def test_models_recover_exact():
    src = _pts()
    rg = about(rot(0.7), 1500, 1000) @ T(120, -40)
    sim = about(rot(-0.4), 1500, 1000) @ S(1.006) @ T(10, 20)
    aff = np.array([[1.004, 0.003, 30], [-0.002, 0.997, -12], [0, 0, 1.0]])
    per = np.array([[1.002, 0.001, 10], [-0.001, 1.0, 5], [2e-7, -1e-7, 1.0]])
    for model, M in (("rigid", rg), ("similarity", sim), ("affine", aff), ("perspective", per), ("flexible", sim)):
        r = A.fit_transform(src, apply(M, src), model)
        assert r.rms < 1e-6, model
        assert r.well_conditioned
        assert np.allclose(apply(r.matrix, src), apply(M, src), atol=1e-5)
    r = A.fit_transform(src, apply(rg, src), "rigid")
    assert abs(r.angle_deg - 0.7) < 1e-6 and abs(r.scale - 1) < 1e-9
    assert "Excellent" in r.message
    r = A.fit_transform(src, apply(sim, src), "similarity")
    assert abs(r.scale - 1.006) < 1e-6 and abs(r.angle_deg + 0.4) < 1e-6


def test_min_points():
    p = _pts(5)
    for m, k in A.MIN_POINTS.items():
        with pytest.raises(ValueError):
            A.fit_transform(p[:k - 1], p[:k - 1], m)


def test_no_reflection():
    src = np.array([[0, 0], [1000, 0.], [0, 800.]])
    dst = src * [1, -1]  # mirrored: must still give a proper rotation
    r = A.fit_transform(src, dst, "rigid")
    assert np.linalg.det(r.matrix[:2, :2]) > 0


def test_noisy_rms():
    rng = np.random.default_rng(0)
    src = rng.uniform([0, 0], [4000, 3000], (40, 2))
    M = about(rot(0.5), 2000, 1500) @ T(30, 30)
    dst = apply(M, src) + rng.normal(0, 0.5, (40, 2))
    r = A.fit_transform(src, dst, "rigid")
    assert 0.3 < r.rms < 0.9
    assert r.max_residual <= 2.5


def test_rigid_suggests_size():
    rng = np.random.default_rng(1)
    src = rng.uniform([0, 0], [4000, 3000], (6, 2))
    M = about(rot(0.3), 2000, 1500) @ S(1.006)
    r = A.fit_transform(src, apply(M, src), "rigid")
    assert r.suggestion == "similarity" and "+ Size" in r.message
    r2 = A.fit_transform(src, apply(M, src), "similarity")
    assert r2.suggestion is None and "Excellent" in r2.message


def test_bad_pair_message():
    src = _pts(6)
    M = about(rot(0.3), 1500, 1000)
    dst = apply(M, src)
    dst[2] += [15, -9]
    r = A.fit_transform(src, dst, "similarity")
    assert "pair 3" in r.message and r.worst_index == 2


def test_distortion_suggestion():
    src = np.array([[100, 100], [3000, 120], [2900, 2000], [150, 1900], [1500, 1000.]])
    per = np.array([[1.0, 0.0, 0], [0, 1.0, 0], [4e-5, 3e-5, 1.0]])
    r = A.fit_transform(src, apply(per, src), "similarity")
    assert r.suggestion == "perspective" and "Distortion" in r.message


def test_perspective_exact_4():
    src = np.array([[0, 0], [2000, 30], [1900, 1500], [40, 1400.]])
    H = np.array([[1.01, 0.02, 5], [-0.01, 0.99, 7], [3e-6, 1e-6, 1.0]])
    r = A.fit_transform(src, apply(H, src), "perspective")
    assert r.rms < 1e-6 and r.well_conditioned


def test_degenerate():
    line = np.array([[0, 0], [500, 500], [1000, 1000], [1500, 1500.]])
    r = A.fit_transform(line, line + 10, "affine")
    assert not r.well_conditioned
    r = A.fit_transform(line, line + 10, "perspective")
    assert not r.well_conditioned
    close = np.array([[100, 100], [101, 100.5]])
    assert not A.fit_transform(close, close, "rigid").well_conditioned
    # 4 points, three collinear
    q = np.array([[0, 0], [500, 0], [1000, 0], [300, 800.]])
    assert not A.fit_transform(q, q, "perspective").well_conditioned


# ------------------------------------------------------------------------------ flexible
def _dot_image(pts, w, h, r=5):
    img = np.full((h, w), 255, np.uint8)
    for x, y in pts:
        cv2.circle(img, (int(x - 0.5), int(y - 0.5)), r, 0, -1)   # centre pixel index -> Qt +0.5
    return img


def _centroid(img, x, y, rad=14):
    ix, iy = int(x), int(y)
    sub = 255.0 - img[iy - rad:iy + rad + 1, ix - rad:ix + rad + 1].astype(float)
    ys, xs = np.mgrid[iy - rad:iy + rad + 1, ix - rad:ix + rad + 1]
    s = sub.sum()
    return (xs * sub).sum() / s + 0.5, (ys * sub).sum() / s + 0.5


def test_flexible_control_points_and_far_field():
    W, H = 1600, 1200
    rng = np.random.default_rng(5)
    src = np.array([[x + 0.5, y + 0.5] for x, y in
                    [(500, 400), (580, 420), (660, 380), (540, 500), (620, 520), (700, 470), (480, 470)]])
    img = _dot_image(src, W, H)
    M = about(rot(0.8), 800, 600) @ S(1.003) @ T(40, -25)
    dst = apply(M, src) + rng.uniform(-4, 4, src.shape)
    r = A.fit_transform(src, dst, "flexible")
    assert r.warp is not None and r.rms < 0.05
    assert r.global_residuals.max() > 1.0          # the correction is actually doing something
    warped = A.apply_flex_warp(img, r.warp)
    assert warped.shape == img.shape
    out = warp_qt(warped, r.matrix, (W + 200, H + 200))
    for d in dst:
        cx, cy = _centroid(out, *d)
        assert math.hypot(cx - d[0], cy - d[1]) < 0.5
    # far away: unchanged
    sig = r.warp.sigma
    xs, ys = np.meshgrid(np.arange(0, W, 40.0) + 0.5, np.arange(0, H, 40.0) + 0.5)
    dmin = np.sqrt(((xs[..., None] - r.warp.centers[:, 0]) ** 2 +
                    (ys[..., None] - r.warp.centers[:, 1]) ** 2)).min(-1)
    far = dmin > 3 * sig
    assert far.any()
    vx, vy = r.warp.displacement(xs[far], ys[far])
    assert np.abs(vx).max() < 0.05 and np.abs(vy).max() < 0.05
    x0, y0, x1, y1 = r.warp.roi(W, H)
    mask = np.ones((H, W), bool)
    mask[y0:y1, x0:x1] = False
    assert np.array_equal(warped[mask], img[mask])


def test_flexible_json_roundtrip():
    src = _pts(6)
    dst = apply(about(rot(0.3), 1500, 1000), src) + 2
    r = A.fit_transform(src, dst, "flexible")
    w2 = A.FlexWarp.from_json(r.warp.to_json())
    a = r.warp.displacement(np.array([500.0]), np.array([500.0]))
    b = w2.displacement(np.array([500.0]), np.array([500.0]))
    assert np.allclose(a, b)


def test_flex_warp_big_image_memory():
    import tracemalloc
    img = np.full((14000, 20000), 255, np.uint8)
    src = np.array([[9000, 6000], [9400, 6100], [9800, 6000], [9200, 6500], [9700, 6600.]])
    r = A.fit_transform(src, src + [[5, 3], [-4, 2], [3, -5], [0, 6], [-6, -2.]], "flexible")
    tracemalloc.start()
    out = A.apply_flex_warp(img, r.warp)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert out.shape == img.shape
    assert peak - img.nbytes < 120e6   # copy of the image + small tile buffers only


# ------------------------------------------------------------------------- refine_point
def test_refine_point_accuracy(drawing):
    ref = drawing[:2500, :3000].copy()
    Mq = about(rot(0.8), 1500, 1250) @ T(13.37, -7.21)
    mov = warp_qt(ref, Mq, (3000, 2500))
    rng = np.random.default_rng(2)
    errs, n_none, times = [], 0, []
    for _ in range(40):
        p = rng.uniform([200, 200], [2800, 2300])
        true = apply(Mq, p)[0]
        guess = true + rng.uniform(-8, 8, 2)
        t0 = time.perf_counter()
        r = A.refine_point(ref, tuple(p), mov, tuple(guess), ref_to_mov=Mq)
        times.append(time.perf_counter() - t0)
        if r is None:
            n_none += 1
            continue
        errs.append(np.hypot(*(np.array(r[0]) - true)))
    assert len(errs) >= 15
    assert np.median(errs) < 0.15 and max(errs) < 0.3, (max(errs), np.median(errs))
    assert np.median(times) < 0.03
    # identity orientation + pure shift
    mov2 = warp_qt(ref, T(5.4, -3.3), (3000, 2500))
    p = np.array([1500.0, 1200.0])
    for _ in range(20):
        p = rng.uniform([300, 300], [2700, 2200])
        r = A.refine_point(ref, tuple(p), mov2, tuple(p + [5.4 + 6, -3.3 - 5]))
        if r is not None:
            assert np.hypot(r[0][0] - p[0] - 5.4, r[0][1] - p[1] + 3.3) < 0.3
            break
    else:
        pytest.fail("no refine result")


def test_refine_point_rejections():
    blank = np.full((600, 600), 255, np.uint8)
    assert A.refine_point(blank, (300, 300), blank, (300, 300)) is None
    hatch = np.full((600, 600), 255, np.uint8)
    for x in range(0, 600, 12):
        cv2.line(hatch, (x, 0), (x, 599), 0, 3)
    assert A.refine_point(hatch, (300.5, 300.5), hatch, (300.5, 300.5)) is None
    # unrelated content: low score
    a, b = make_drawing(600, 600, 11), make_drawing(600, 600, 12)
    assert A.refine_point(a, (300, 300), b, (300, 300)) is None


# -------------------------------------------------------------------------- auto_align
def _sections(drawing, rot_deg=0.9, scale=1.004):
    ref = drawing[:, :3600].copy()
    G = T(-2800, 0) @ about(rot(rot_deg) @ S(scale), 3000, 2000) @ T(0, 0)   # drawing -> mov
    mov = warp_qt(drawing, G, (3200, 4000))
    return ref, mov, np.linalg.inv(G)


def test_auto_align_success(drawing):
    ref, mov, truth = _sections(drawing)
    t0 = time.perf_counter()
    prog = []
    res = A.auto_align(ref, np.eye(3), (0, 0, 3600, 4000), mov, (0, 0, 3200, 4000), progress=prog.append)
    dt = time.perf_counter() - t0
    print(f"auto_align {dt:.2f}s inliers={res.inliers} rms={res.rms:.3f}")
    assert res.ok, res.message
    assert res.message.startswith("Aligned automatically")
    corners = np.array([[0, 0], [3200, 0], [3200, 4000], [0, 4000.]])
    err = np.hypot(*(apply(res.matrix, corners) - apply(truth, corners)).T)
    print("corner err", err)
    assert err.max() < 1.0
    assert 4 <= len(res.pairs_src) <= 12
    assert np.allclose(apply(res.matrix, res.pairs_src), res.pairs_dst, atol=2.5)
    assert prog and prog[-1] == 1.0


def test_auto_align_with_guess_and_world_matrix(drawing):
    ref, mov, truth = _sections(drawing, rot_deg=-0.6, scale=0.997)
    refM = T(100, 50) @ S(1.0)
    guess = refM @ T(2750, 10)       # off by ~50 px
    res = A.auto_align(ref, refM, (0, 0, 3600, 4000), mov, (0, 0, 3200, 4000), mov_matrix_guess=guess)
    assert res.ok, res.message
    corners = np.array([[0, 0], [3200, 4000.]])
    err = np.hypot(*(apply(res.matrix, corners) - apply(refM @ truth, corners)).T)
    assert err.max() < 1.0


def test_auto_align_unrelated():
    a = make_drawing(3000, 2000, 21)
    b = make_drawing(3000, 2000, 22)
    res = A.auto_align(a, np.eye(3), (0, 0, 3000, 2000), b, (0, 0, 3000, 2000))
    assert not res.ok and res.matrix is None
    assert "Match points" in res.message


def test_auto_align_cancel(drawing):
    ref, mov, _ = _sections(drawing)
    res = A.auto_align(ref, np.eye(3), (0, 0, 3600, 4000), mov, (0, 0, 3200, 4000), cancel=lambda: True)
    assert not res.ok


# ------------------------------------------------------------------ grid warp / refine_flexible
def test_grid_warp_basics():
    rng = np.random.default_rng(0)
    q = rng.uniform([1000, 800], [2000, 1500], (400, 2))
    v = np.stack([3 * np.sin(q[:, 0] / 150.0), 0.5 * np.cos(q[:, 1] / 200.0)], 1)
    g = A.fit_grid_warp(q, v, 60, 0.05)
    dx, dy = g.displacement(q[:, 0], q[:, 1])
    assert np.hypot(dx - v[:, 0], dy - v[:, 1]).mean() < 0.3
    # zero far away, and ROI covers all non-zero area
    fx, fy = g.displacement(np.array([50.0, 5000.0, 1500.0]), np.array([50.0, 3000.0, 4000.0]))
    assert np.abs(fx).max() < 1e-6 and np.abs(fy).max() < 1e-6
    g2 = A.FlexWarp.from_json(g.to_json())
    assert isinstance(g2, A.GridWarp)
    a, b = g.displacement(np.array([1300.3]), np.array([1000.7])), g2.displacement(np.array([1300.3]), np.array([1000.7]))
    assert np.allclose(a, b, atol=1e-3)
    img = make_drawing(2600, 2000, 4)
    out = A.apply_flex_warp(img, g)
    x0, y0, x1, y1 = g.roi(2600, 2000)
    mask = np.ones(img.shape, bool)
    mask[y0:y1, x0:x1] = False
    assert np.array_equal(out[mask], img[mask]) and not np.array_equal(out, img)


def _tri(x, period=600.0, amp=4.0):
    return amp * (4 * np.abs(((x / period) % 1.0) - 0.5) - 1)


def test_refine_flexible_synthetic_sawtooth():
    D = make_drawing(5200, 3200, 5)
    ref = D[:, :3400].copy()
    # moving sheet: s = Gl(w) + (d(w.x), 0.4*sin(w.y/300)) ; Gl = rot 0.2 deg about centre, shift -1500
    Gl = T(-1500, 4) @ about(rot(0.2), 2600, 1600)
    Gi = np.linalg.inv(Gl)
    W, H = 3700, 3200
    sx, sy = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    w = apply(Gi, np.stack([sx.ravel(), sy.ravel()], 1))
    for _ in range(4):   # solve w = Gl^-1(s - d(w))
        d = np.stack([_tri(w[:, 0]), 0.4 * np.sin(w[:, 1] / 300.0)], 1)
        w = apply(Gi, np.stack([sx.ravel(), sy.ravel()], 1) - d)
    mov = cv2.remap(D, (w[:, 0] - 0.5).reshape(H, W).astype(np.float32),
                    (w[:, 1] - 0.5).reshape(H, W).astype(np.float32), cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    guess = np.linalg.inv(Gl)       # sheet -> world, no distortion model
    res = A.refine_flexible(ref, np.eye(3), (0, 0, 3400, 3200), mov, (0, 0, W, H), guess @ T(2, -1))
    print(res.message, res.before_rms, res.after_rms, res.n_points)
    assert res.ok and res.warp is not None
    assert res.before_rms > 1.5 and res.after_rms < 0.5
    assert len(res.pairs_src) <= 40
    # ground-truth check inside the overlap (away from the faded rim)
    rng = np.random.default_rng(1)
    wp = rng.uniform([1800, 300], [3200, 2900], (500, 2))
    s_true = apply(Gl, wp) + np.stack([_tri(wp[:, 0]), 0.4 * np.sin(wp[:, 1] / 300.0)], 1)
    q = apply(np.linalg.inv(res.matrix), wp)
    vx, vy = res.warp.displacement(q[:, 0], q[:, 1])
    err = np.hypot(*(q + np.stack([vx, vy], 1) - s_true).T)
    print("truth err rms", np.sqrt((err ** 2).mean()), "max", err.max())
    assert np.sqrt((err ** 2).mean()) < 0.5


def test_refine_flexible_no_overlap_fails():
    a = make_drawing(1500, 1000, 3)
    r = A.refine_flexible(a, np.eye(3), (0, 0, 1500, 1000), a, (0, 0, 1500, 1000), T(5000, 0))
    assert not r.ok and r.warp is None


# Optional check on real microfilm scans (not part of the repository): set TIFFTOOLS_REAL_SCANS to a
# folder holding the two sections SL070495T1.TIF / SL070495T2.TIF; skipped otherwise.
REAL = os.environ.get("TIFFTOOLS_REAL_SCANS", "")


def _load_real(name):
    import os
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    path = os.path.join(REAL, name)
    im = Image.open(path)
    a = np.array(im)
    return (a.astype(np.uint8) * 255) if a.dtype == bool else a.astype(np.uint8)


def test_real_scans_flexible():
    import os
    if not (os.path.exists(os.path.join(REAL, "SL070495T1.TIF")) and os.path.exists(os.path.join(REAL, "SL070495T2.TIF"))):
        pytest.skip("real scans not available")
    ref, mov = _load_real("SL070495T2.TIF"), _load_real("SL070495T1.TIF")
    rc, mc = (0, 85, 6592, 4451), (0, 76, 6348, 4455)
    t0 = time.perf_counter()
    au = A.auto_align(ref, np.eye(3), rc, mov, mc)
    t1 = time.perf_counter()
    assert au.ok
    fx = A.refine_flexible(ref, np.eye(3), rc, mov, mc, au.matrix)
    t2 = time.perf_counter()
    print(f"auto {t1 - t0:.1f}s flex {t2 - t1:.1f}s: {fx.message} n={fx.n_points} "
          f"before p90 {fx.before_p90:.2f} after p90 {fx.after_p90:.2f}")
    assert fx.ok and fx.after_rms < 0.7 and fx.before_rms > 2 * fx.after_rms
    # independent check on a shifted grid of fresh matches
    Mi = np.linalg.inv(fx.matrix)
    pr, pm = [], []
    for y in range(190, 4300, 90):
        for x in range(600, 6200, 90):
            q = apply(Mi, [[x, y]])[0]
            if not (80 < q[0] < 6260 and 150 < q[1] < 4380):
                continue
            r = A.refine_point(ref, (x, y), mov, tuple(q), ref_to_mov=Mi, search_radius=14, min_score=0.65)
            if r is not None:
                pr.append(q), pm.append(r[0])
    pr, pm = np.array(pr), np.array(pm)
    v0 = pm - pr
    vx, vy = fx.warp.displacement(pr[:, 0], pr[:, 1])
    v1 = pm - (pr + np.stack([vx, vy], 1))
    n0, n1 = np.hypot(*v0.T), np.hypot(*v1.T)
    thr = max(1.2, 3.5 * 1.4826 * np.median(n1))      # ignore false matches
    m = n1 < thr
    rms0, rms1 = np.sqrt((n0[m] ** 2).mean()), np.sqrt((n1[m] ** 2).mean())
    print(f"independent points {m.sum()}: rms {rms0:.2f} -> {rms1:.2f}, p90 "
          f"{np.percentile(n0[m], 90):.2f} -> {np.percentile(n1[m], 90):.2f}")
    assert rms1 < 0.8 and rms0 > 2 * rms1


def test_refine_flexible_distortion_grows_towards_edges():
    D = make_drawing(5200, 3200, 6)
    ref = D[:, :3400].copy()
    Gl = T(-1500, 4) @ about(rot(-0.15), 2600, 1600)
    Gi = np.linalg.inv(Gl)
    W, H = 3700, 3200

    def dist(wx, wy):    # +-20 px at the overlap sides (x 1500..3400) plus a sawtooth
        return np.stack([20 * ((wx - 2450) / 950.0) ** 3 + _tri(wx, 500.0, 3.0), 0.6 * np.sin(wy / 250.0)], -1)

    sx, sy = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    S_ = np.stack([sx.ravel(), sy.ravel()], 1)
    w = apply(Gi, S_)
    for _ in range(6):
        w = apply(Gi, S_ - dist(w[:, 0], w[:, 1]))
    mov = cv2.remap(D, (w[:, 0] - 0.5).reshape(H, W).astype(np.float32),
                    (w[:, 1] - 0.5).reshape(H, W).astype(np.float32), cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    res = A.refine_flexible(ref, np.eye(3), (0, 0, 3400, 3200), mov, (0, 0, W, H), Gi @ T(1.5, -2))
    print(res.message, res.before_rms, res.after_rms, res.n_points)
    assert res.ok and res.warp is not None
    rng = np.random.default_rng(3)
    side = np.concatenate([rng.uniform([1560, 250], [1800, 2900], (150, 2)),
                           rng.uniform([3100, 250], [3340, 2900], (150, 2))])
    s_true = apply(Gl, side) + dist(side[:, 0], side[:, 1])
    q = apply(np.linalg.inv(res.matrix), side)
    vx, vy = res.warp.displacement(q[:, 0], q[:, 1])
    err = np.hypot(*(q + np.stack([vx, vy], 1) - s_true).T)
    print("edge-band error: median %.2f p90 %.2f max %.2f" % (np.median(err), np.percentile(err, 90), err.max()))
    assert np.percentile(err, 90) < 1.0 and np.median(err) < 0.6
    # the field fades out outside the overlap (in the non-overlapping moving sheet)
    far = apply(np.linalg.inv(res.matrix), np.array([[4900.0, 1600.0], [4800.0, 300.0]]))
    fx, fy = res.warp.displacement(far[:, 0], far[:, 1])
    assert np.abs(fx).max() < 1e-6


# ------------------------------------------------- narrow overlaps with repeated elements
def _repetitive_drawing(w=5200, h=3000, seed=31):
    """make_drawing plus rows of identical rollers/bolts at a fixed pitch (periodic distractors)."""
    from tests.fixtures import make_drawing
    d = make_drawing(w, h, seed)
    for row_y in (h // 4, h // 2, 3 * h // 4):
        for x in range(150, w - 100, 260):
            cv2.circle(d, (x, row_y), 40, 0, 3)
            cv2.circle(d, (x, row_y), 12, 0, -1)
            cv2.line(d, (x - 60, row_y), (x + 60, row_y), 0, 2)
    return d


def _pair_error(drawing, layout, overlap, angles):
    from tests.fixtures import make_sections
    secs = make_sections(drawing, layout, overlap=overlap, angles=angles, seed=5)
    a, b = secs[0], secs[1]
    ha, wa = a.image.shape[:2]
    hb, wb = b.image.shape[:2]
    res = A.auto_align(a.image, np.eye(3), (0, 0, wa, ha), b.image, (0, 0, wb, hb))
    truth = np.linalg.inv(a.matrix) @ b.matrix
    return res, truth, np.array([[0, 0], [wb, 0], [wb, hb], [0, float(hb)]])


@pytest.mark.parametrize("layout,overlap", [("lr", 0.10), ("tb", 0.10)])
def test_auto_align_narrow_overlap_repeated_elements(layout, overlap):
    d = _repetitive_drawing()
    res, truth, corners = _pair_error(d, layout, overlap, (0.0, 0.3))
    assert res.ok, res.message
    err = np.hypot(*(apply(res.matrix, corners) - apply(truth, corners)).T)
    print("corner err", err, "inliers", res.inliers)
    assert err.max() < 4.0


def test_auto_align_narrow_overlap_swapped_roles():
    """The moving sheet may be on either side of the target."""
    from tests.fixtures import make_sections
    d = _repetitive_drawing()
    secs = make_sections(d, "lr", overlap=0.10, angles=(0.0, -0.3), seed=5)
    a, b = secs[1], secs[0]      # reference = right sheet, moving = left sheet
    ha, wa = a.image.shape[:2]
    hb, wb = b.image.shape[:2]
    res = A.auto_align(a.image, np.eye(3), (0, 0, wa, ha), b.image, (0, 0, wb, hb))
    assert res.ok, res.message
    truth = np.linalg.inv(a.matrix) @ b.matrix
    corners = np.array([[0, 0], [wb, float(hb)]])
    assert np.hypot(*(apply(res.matrix, corners) - apply(truth, corners)).T).max() < 4.0


def test_auto_align_rejects_non_overlapping_repetitive():
    """Two parts of the same repetitive drawing that do not overlap must not be 'aligned'."""
    d = _repetitive_drawing()
    left, right = d[:, :2200].copy(), d[:, 2900:].copy()
    res = A.auto_align(left, np.eye(3), (0, 0, left.shape[1], left.shape[0]),
                       right, (0, 0, right.shape[1], right.shape[0]))
    assert not res.ok and res.matrix is None
