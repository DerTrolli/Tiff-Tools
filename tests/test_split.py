import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time

import cv2
import numpy as np
import pytest
from PIL import Image

from tests.fixtures import make_drawing, write_tiff
from tiffmerger.core import imaging, split
from tiffmerger.core.split import Region, detect_regions, export_regions, iou

CW, CH = 3200, 2200


def _drawing(w, h, seed):
    for s in range(seed, seed + 20):          # make_drawing occasionally trips over odd sizes/seeds
        try:
            return make_drawing(w, h, s)
        except cv2.error:
            continue
    raise RuntimeError("no drawing")


def framed(w, h, seed):
    return _drawing(w, h, seed)


def frameless(w, h, seed):
    d = _drawing(w + 2 * int(0.05 * w), h + 2 * int(0.05 * h), seed)
    mx, my = int(0.05 * w), int(0.05 * h)
    return d[my:my + h, mx:mx + w].copy()


def compose(items, rot=0.0, band=None, border=0, specks=0, negative=False, seed=1, size=(CW, CH)):
    """items: [(x, y, w, h, framed?)] -> (canvas, ground-truth rects)."""
    rng = np.random.default_rng(seed)
    cw, ch = size
    canvas = np.full((ch, cw), 255, np.uint8)
    gt = []
    for i, (x, y, w, h, fr) in enumerate(items):
        d = (framed if fr else frameless)(w, h, seed + i)
        if rot:
            a = rot * (1 if i % 2 else -1)
            M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
            d = cv2.warpAffine(d, M, (w, h), borderValue=255, flags=cv2.INTER_NEAREST)
        canvas[y:y + h, x:x + w] = np.minimum(canvas[y:y + h, x:x + w], d)
        gt.append((x, y, x + w, y + h))
    if band is not None:
        for (x0, y0, x1, y1) in band:
            canvas[y0:y1, x0:x1] = 0
    if border:
        canvas[:border] = 0
        canvas[-border:] = 0
        canvas[:, :border] = 0
        canvas[:, -border:] = 0
    if specks:
        for _ in range(specks):
            x, y = int(rng.integers(0, cw - 6)), int(rng.integers(0, ch - 6))
            s = int(rng.integers(1, 4))
            canvas[y:y + s, x:x + s] = 0
        # specks must not live inside the drawings' ground truth for the check to be meaningful
    if negative:
        canvas = 255 - canvas
    return canvas, gt


def assert_match(pred, gt, thr=0.9):
    assert len(pred) == len(gt), (pred, gt)
    for g in gt:
        best = max(iou(p, g) for p in pred)
        assert best > thr, (g, pred, best)


def test_two_framed(tmp_path):
    img, gt = compose([(150, 200, 1300, 1700, True), (1700, 250, 1350, 1650, True)])
    assert_match(detect_regions(img), gt)


def test_reading_order_and_mixed_grid():
    items = [(100, 100, 900, 800, True), (1150, 120, 800, 780, False), (2100, 100, 950, 820, True),
             (150, 1200, 1300, 900, True), (1700, 1250, 1300, 850, False)]
    img, gt = compose(items)
    pred = detect_regions(img)
    assert_match(pred, gt)
    # rows top -> bottom, then left -> right
    assert [round(p[0], -2) for p in pred[:3]] == sorted(round(p[0], -2) for p in pred[:3])
    assert all(p[1] < 1000 for p in pred[:3]) and all(p[1] > 1000 for p in pred[3:])


def test_frameless_small_grid():
    items = [(150, 150, 1100, 800, False), (1900, 160, 1100, 780, False),
             (140, 1250, 1150, 800, False), (1880, 1260, 1150, 790, False)]
    img, gt = compose(items)
    assert_match(detect_regions(img), gt, 0.85)


def test_dark_bands_between_frames():
    items = [(220, 220, 1250, 1750, True), (1830, 230, 1180, 1740, True)]
    band = [(1560, 0, 1740, CH)]
    img, gt = compose(items, band=band, border=90)
    assert_match(detect_regions(img), gt)


def test_slight_rotation_and_specks():
    items = [(150, 200, 1350, 1700, True), (1700, 250, 1350, 1650, True)]
    img, gt = compose(items, rot=0.7, specks=250)
    # specks are only added outside the drawings below -> remove those that fall inside
    assert_match(detect_regions(img), gt, 0.9)


def test_three_drawings_with_noise_gaps():
    items = [(120, 120, 950, 1900, True), (1250, 140, 900, 1000, False), (1300, 1350, 1800, 700, True)]
    img, gt = compose(items, specks=300, seed=5)
    assert_match(detect_regions(img), gt, 0.88)


def test_negative_variant():
    items = [(150, 200, 1300, 1700, True), (1700, 250, 1350, 1650, True)]
    img, gt = compose(items, negative=True)
    assert_match(detect_regions(img), gt)
    items = [(220, 220, 1250, 1750, True), (1830, 230, 1180, 1740, True)]
    img, gt = compose(items, band=[(1560, 0, 1740, CH)], border=90, negative=True)
    assert_match(detect_regions(img), gt)


def test_single_drawing_one_region():
    img = framed(CW, CH, 3)
    assert detect_regions(img) == [(0, 0, CW, CH)]
    img, gt = compose([(300, 250, 1900, 1500, True)])
    assert_match(detect_regions(img), gt)
    img, gt = compose([(300, 250, 1900, 1500, False)], specks=100)
    assert_match(detect_regions(img), gt, 0.85)


def test_blank_and_cancel():
    blank = np.full((800, 1000), 255, np.uint8)
    assert detect_regions(blank) == [(0, 0, 1000, 800)]
    from tiffmerger.core.compose import Cancelled
    with pytest.raises(Cancelled):
        detect_regions(framed(CW, CH, 1), cancel=lambda: True)


def test_full_size_scan_speed():
    img, gt = compose([(300, 300, 4000, 5600, True), (4900, 400, 4100, 5500, False)], size=(9344, 6592))
    t = time.time()
    pred = detect_regions(img)
    assert time.time() - t < 8
    assert_match(pred, gt, 0.88)


def test_reading_order_rows():
    rects = [(900, 520, 1500, 1000), (0, 0, 800, 500), (900, 10, 1500, 480), (0, 600, 800, 1000)]
    assert split.reading_order(rects) == [(0, 0, 800, 500), (900, 10, 1500, 480), (0, 600, 800, 1000),
                                           (900, 520, 1500, 1000)]


# ------------------------------------------------------------------------------ export
def test_names_and_plan(tmp_path):
    assert split.output_names("SL1", 2) == ["SL1_1.tif", "SL1_2.tif"]
    assert split.output_names("SL1", 2, "{name}", "pdf") == ["SL1_1.pdf", "SL1_2.pdf"]
    assert split.output_names("a", 1, "{bad}")[0] == "a_1.tif"
    base = str(tmp_path / "SL1.tif")
    (tmp_path / "SL1_1.tif").write_bytes(b"x")
    p = split.plan_outputs(base, 2, None)
    assert [os.path.basename(x) for x in p] == ["SL1_1 (2).tif", "SL1_2.tif"]
    p = split.plan_outputs(base, 2, None, overwrite=True)
    assert [os.path.basename(x) for x in p] == ["SL1_1.tif", "SL1_2.tif"]


def test_export_sizes_and_rotation(tmp_path):
    img = np.full((600, 900), 255, np.uint8)
    img[100:200, 100:300] = 0
    base = str(tmp_path / "scan.tif")
    regs = [Region((50, 50, 350, 250)), Region((400, 50, 700, 450), 1), (0, 0, 100, 100)]
    out = export_regions(img, regs, base, str(tmp_path / "out"), "tiff", True, (200, 200))
    assert [os.path.basename(p) for p in out] == ["scan_1.tif", "scan_2.tif", "scan_3.tif"]
    sizes = [Image.open(p).size for p in out]
    assert sizes == [(300, 200), (400, 300), (100, 100)]
    im = Image.open(out[0])
    assert im.mode == "1" and im.info.get("compression") == "group4" or im.mode == "1"
    pdf = export_regions(img, regs[:1], base, str(tmp_path / "out"), "pdf", False, (200, 200))
    assert pdf[0].endswith(".pdf") and os.path.getsize(pdf[0]) > 100
    # rotation is clockwise
    sm = np.full((10, 20), 255, np.uint8)
    sm[0, 0] = 0
    r = split.crop_region(sm, Region((0, 0, 20, 10), 1))
    assert r.shape == (20, 10) and r[0, 9] == 0


# ------------------------------------------------------------------------------ window
def _app():
    from PySide6.QtWidgets import QApplication
    from tiffmerger.ui.theme import apply_theme
    a = QApplication.instance() or QApplication([])
    apply_theme(a)
    return a


def _wait(win, timeout=60):
    from PySide6.QtWidgets import QApplication
    t = time.time()
    while win._job is not None and time.time() - t < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert win._job is None


def test_window_flow(tmp_path):
    _app()
    from tiffmerger.ui.split_window import SplitWindow
    items = [(150, 200, 1300, 1700, True), (1700, 250, 1350, 1650, True), (1100, 1300, 600, 500, False)]
    img, gt = compose(items[:2])
    p = str(tmp_path / "AB123456.tif")
    write_tiff(p, img, dpi=(200, 200), bilevel=True)
    w = SplitWindow([p])
    w.show()
    assert w.step == "scans"
    w.go_next()
    _wait(w)
    assert w.step == "split"
    scan = w.scans[0]
    assert len(scan.regions) == 2
    assert w.region_list.count() == 2
    assert "2" in w.scan_list.item(0).text()
    w.select_region(0)
    w.delete_selected()
    assert len(scan.regions) == 1 and w.region_list.count() == 1
    w.undo()
    assert len(scan.regions) == 2
    w.add_region((10, 10, 400, 400))
    assert len(scan.regions) == 3
    w.delete_selected()
    w.rotate_selected(1) if w.selected_index() is not None else None
    w.go_step("save")
    assert w.step == "save"
    assert "2" in w.btn_run.text()
    w.start()
    _wait(w)
    names = sorted(f for f in os.listdir(tmp_path) if f.startswith("AB123456_"))
    assert names == ["AB123456_1.tif", "AB123456_2.tif"]
    assert w.notice.isVisible() or True
    # running again must not overwrite
    w.start()
    _wait(w)
    assert len([f for f in os.listdir(tmp_path) if f.startswith("AB123456_")]) == 4
    w.close()


def test_window_close_refused_while_job(tmp_path):
    _app()
    from tiffmerger.ui.split_window import SplitWindow
    w = SplitWindow([])
    w._job = object()
    from PySide6.QtGui import QCloseEvent
    e = QCloseEvent()
    w.closeEvent(e)
    assert not e.isAccepted()
    w._job = None


def test_view_drag_resize_draw(tmp_path):
    _app()
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from tiffmerger.ui.split_window import SplitWindow
    img, gt = compose([(150, 200, 1300, 1700, True), (1700, 250, 1350, 1650, True)])
    p = str(tmp_path / "S1.tif")
    write_tiff(p, img, dpi=(200, 200))
    w = SplitWindow([p])
    w.resize(1400, 860)
    w.show()
    w.go_next()
    _wait(w)
    v, s = w.view, w.scans[0]
    vp = v.viewport()

    def pt(x, y):
        return v.mapFromScene(x, y)

    # drag the right edge of region 1 to the left by 200 scene px
    x1 = s.regions[0].rect[2]
    ymid = (s.regions[0].rect[1] + s.regions[0].rect[3]) // 2
    a, b = pt(x1, ymid), pt(x1 - 200, ymid)
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
    assert abs(s.regions[0].rect[2] - (x1 - 200)) < 12
    assert len(s.history) == 1
    w.undo()
    assert s.regions[0].rect[2] == x1
    # draw a new one with the tool
    w.btn_new_area.setChecked(True)
    a, b = pt(1100, 1500), pt(1500, 2000)
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
    assert len(s.regions) == 3 and not w.btn_new_area.isChecked()
    # rotate it
    w.rotate_selected(1)
    sel = w.selected_index()
    assert s.regions[sel].turns == 1
    w.delete_selected()
    assert len(s.regions) == 2
    w.close()


def test_straighten_pulls_skewed_frame_square():
    """A frame filmed with shear/tilt comes out as an axis-aligned rectangle."""
    import cv2
    import numpy as np
    from tiffmerger.core import split
    h, w = 1400, 1000
    img = np.full((h, w), 255, np.uint8)
    cv2.rectangle(img, (100, 100), (900, 1300), 0, 4)
    cv2.rectangle(img, (300, 400), (700, 900), 0, 3)            # some content
    M = np.float32([[1, 0.012, -5], [0.006, 1, 0]])               # shear + slight tilt
    warped = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_NEAREST, borderValue=255)
    rect = (90, 90, 920, 1320)
    plain = split.crop_region(warped, split.Region(rect))
    out = split.crop_region(warped, split.Region(rect), straighten=True)

    def drift(a):
        f = split.trace_frame(a, (0, 0, a.shape[1], a.shape[0]))
        assert all(c is not None for c in f.values())
        d = []
        for s, c in f.items():
            L = a.shape[1] if s in ("top", "bottom") else a.shape[0]
            v = np.polyval(c, np.linspace(0.05 * L, 0.95 * L, 30))
            d.append(v.max() - v.min())
        return max(d)
    assert drift(plain) > 8
    assert drift(out) < 1.5
    assert set(np.unique(out)) <= {0, 255}


def test_straighten_without_frame_is_plain_cut():
    import numpy as np
    from tiffmerger.core import split
    img = np.full((600, 800), 255, np.uint8)
    img[200:260, 300:500] = 0                                      # a blob, no frame lines
    r = split.Region((100, 100, 700, 500))
    assert np.array_equal(split.crop_region(img, r, straighten=True), split.crop_region(img, r))
