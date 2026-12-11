"""Offscreen tests for the point-matching split view."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.fixtures import make_drawing, make_sections
from tiffmerger.core import align
from tiffmerger.core.model import Layer
from tiffmerger.ui.match_view import MatchView

NO = Qt.KeyboardModifier.NoModifier
ALT = Qt.KeyboardModifier.AltModifier
LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _layers(layout="lr"):
    drawing = make_drawing(2400, 1700, seed=3)
    secs = make_sections(drawing, layout, overlap=0.3, angles=(0.0, 0.8), shifts=[(0, 0), (0, 0)], border_px=0)
    layers = [Layer(i + 1, f"section_{i + 1}", "", 0, s.image, None, True) for i, s in enumerate(secs)]
    t, m = layers
    A = np.linalg.inv(secs[1].matrix) @ secs[0].matrix        # target image -> moving image
    return drawing, secs, t, m, A


@pytest.fixture(scope="module")
def data():
    return _layers("lr")


@pytest.fixture
def mv(qapp, data):
    drawing, secs, t, m, A = data
    w = MatchView()
    w.resize(1200, 700)
    w.set_layers(t, m)
    w.set_initial_relation(A)
    w.show()
    qapp.processEvents()
    yield w
    w.close()


def _features(data, n=4):
    """Well-localisable feature points in the overlap: [(target_pt, moving_pt)] (ground truth)."""
    drawing, secs, t, m, A = data
    x_lo, x_hi = secs[1].region[0] + 150, secs[0].region[2] - 150
    sub = drawing[250:1450, int(x_lo):int(x_hi)]
    corners = cv2.goodFeaturesToTrack(sub, 400, 0.05, 40, blockSize=9)
    out = []
    Mi0 = np.linalg.inv(secs[0].matrix)
    for c in corners.reshape(-1, 2):
        dp = np.array([c[0] + x_lo + 0.5, c[1] + 250 + 0.5, 1.0])
        tp = (Mi0 @ dp)[:2]
        mp = (A @ np.array([tp[0], tp[1], 1.0]))[:2]
        if any(np.hypot(*(tp - o[0])) < 250 for o in out):
            continue
        r = align.refine_point(t.image(), tp, m.base_image(), mp + (3, -2), ref_to_mov=A, search_radius=30)
        if r is None or np.hypot(*(np.array(r[0]) - mp)) > 0.4:
            continue
        out.append((tp, mp))
        if len(out) == n:
            break
    assert len(out) == n
    return out


def _mapto(A, p):
    return (A @ np.array([p[0], p[1], 1.0]))[:2]


def click(view, scene_pt, mod=NO, button=LEFT):
    """Click at a scene point; returns the actual scene point hit (viewport pixels are integers)."""
    pos = view.scene_to_view(QPointF(*scene_pt)).toPoint()
    QTest.mouseClick(view.viewport(), button, mod, pos)
    p = view.view_to_scene(QPointF(pos))
    return (p.x(), p.y())


def look(mv, side, pt, z=3.0):
    mv.pane(side).set_view(QPointF(*pt), z)


def place(mv, data, feat, off=(3.0, -2.0), mod=NO, first="target"):
    """Click the feature in both panes (moving click is `off` px away from the truth)."""
    A = data[4]
    tp, mp = feat
    tv, mvw = mv.pane("target"), mv.pane("moving")
    look(mv, "target", tp)
    look(mv, "moving", mp)
    if first == "target":
        actual_t = click(tv, tp)
        look(mv, "moving", mp)
        click(mvw, (mp[0] + off[0], mp[1] + off[1]), mod)
    else:
        click(mvw, (mp[0] + off[0], mp[1] + off[1]), mod)
        look(mv, "target", tp)
        actual_t = click(tv, tp)
    return actual_t


def test_snap_places_exact_point(mv, data):
    feats = _features(data)
    spy = []
    mv.pairsChanged.connect(lambda: spy.append(1))
    for f in feats[:3]:
        at = place(mv, data, f)
        src, dst = mv.pairs()
        assert np.hypot(*(np.array(dst[-1]) - at)) < 1e-6
        truth = _mapto(data[4], at)
        assert np.hypot(*(np.array(src[-1]) - truth)) < 0.5, (src[-1], truth)
    assert len(spy) == 3 and not mv.has_pending()


def test_moving_first_then_target_also_snaps(mv, data):
    f = _features(data)[0]
    at = place(mv, data, f, first="moving")
    src, _ = mv.pairs()
    assert np.hypot(*(np.array(src[0]) - _mapto(data[4], at))) < 0.5


def test_alt_click_does_not_snap(mv, data):
    f = _features(data)[0]
    place(mv, data, f, off=(3.0, -2.0), mod=ALT)
    src, _ = mv.pairs()
    truth = np.array(f[1])
    d = np.array(src[0]) - truth
    assert 3.0 < np.hypot(*d) < 4.2       # click position kept (3, -2) +- pixel quantisation


def test_snap_off(mv, data):
    mv.set_snap(False)
    f = _features(data)[0]
    place(mv, data, f)
    src, _ = mv.pairs()
    assert np.hypot(*(np.array(src[0]) - np.array(f[1]))) > 2.5


def test_drag_marker_updates_pairs(mv, data, qapp):
    f = _features(data)[0]
    place(mv, data, f)
    spy = []
    mv.pairsChanged.connect(lambda: spy.append(1))
    view = mv.pane("moving")
    before = np.array(mv.pairs()[0][0])
    p0 = view.marker_view_pos(0).toPoint()
    p1 = p0 + QPoint(30, 12)
    QTest.mousePress(view.viewport(), LEFT, NO, p0)
    QTest.mouseMove(view.viewport(), p0 + QPoint(15, 6))
    QTest.mouseMove(view.viewport(), p1)
    QTest.mouseRelease(view.viewport(), LEFT, NO, p1)
    after = np.array(mv.pairs()[0][0])
    z = view.zoom()
    assert np.allclose(after - before, np.array([30, 12]) / z, atol=0.6 / z + 0.01)   # no snap on drag
    assert len(spy) == 1
    assert len(mv.pairs()[1]) == 1 and not mv.has_pending()


def test_pan_by_left_drag_does_not_place(mv, data):
    view = mv.pane("target")
    c0 = view.center_scene()
    p0 = QPoint(300, 300)
    QTest.mousePress(view.viewport(), LEFT, NO, p0)
    QTest.mouseMove(view.viewport(), p0 + QPoint(20, 0))
    QTest.mouseMove(view.viewport(), p0 + QPoint(60, 10))
    QTest.mouseRelease(view.viewport(), LEFT, NO, p0 + QPoint(60, 10))
    c1 = view.center_scene()
    assert not mv.has_pending() and mv.pairs() == ([], [])
    assert abs((c0.x() - c1.x()) * view.zoom() - 60) < 1.5


def test_tiny_move_is_still_a_click(mv):
    view = mv.pane("target")
    p0 = QPoint(300, 300)
    QTest.mousePress(view.viewport(), LEFT, NO, p0)
    QTest.mouseMove(view.viewport(), p0 + QPoint(2, 1))
    QTest.mouseRelease(view.viewport(), LEFT, NO, p0 + QPoint(2, 1))
    assert mv.has_pending() and mv.pending_side() == "target"


def test_right_click_deletes_pair_and_pending(mv, data):
    feats = _features(data)
    for f in feats[:3]:
        place(mv, data, f)
    spy = []
    mv.pairsChanged.connect(lambda: spy.append(1))
    view = mv.pane("target")
    look(mv, "target", feats[1][0])
    pos = view.marker_view_pos(1).toPoint()
    QTest.mouseClick(view.viewport(), RIGHT, NO, pos)
    src, dst = mv.pairs()
    assert len(src) == 2 and len(spy) == 1
    assert np.hypot(*(np.array(dst[1]) - view.view_to_scene(QPointF(pos)).toTuple())) > 50   # pair 2 gone, 3 became 2
    # pending
    pend = []
    mv.pendingChanged.connect(lambda: pend.append(mv.has_pending()))
    click(view, feats[3][0])
    assert mv.has_pending()
    pos = view.marker_view_pos(-1).toPoint()
    QTest.mouseClick(view.viewport(), RIGHT, NO, pos)
    assert not mv.has_pending() and pend == [True, False] and len(mv.pairs()[0]) == 2


def test_cancel_pending(mv, data):
    click(mv.pane("target"), (1000.0, 800.0))
    assert mv.has_pending()
    mv.cancel_pending()
    assert not mv.has_pending()


def test_prediction_centres_other_pane(mv, data, qapp):
    feats = _features(data)
    place(mv, data, feats[0])
    place(mv, data, feats[1])
    tp, mp = feats[2]
    look(mv, "target", tp)
    z_before = mv.pane("moving").zoom()
    mv.pane("moving").set_view(QPointF(mp[0] + 400, mp[1] - 300), 1.5)
    at = click(mv.pane("target"), tp)
    QTest.qWait(400)
    c = mv.pane("moving").center_scene()
    truth = _mapto(data[4], at)
    assert np.hypot(c.x() - truth[0], c.y() - truth[1]) < 4.0, (c, truth)
    assert mv.pane("moving").zoom() == pytest.approx(1.5)            # zoom kept
    assert mv.pane("moving")._ghost_item is not None
    g = mv.pane("moving")._ghost_item.pos()
    assert np.hypot(g.x() - truth[0], g.y() - truth[1]) < 2.0
    del z_before


def test_prediction_with_one_pair_uses_translation(mv, data):
    feats = _features(data)
    place(mv, data, feats[0])
    pred = mv.predictor()
    assert pred is not None
    tp, mp = feats[1]
    # one-pair predictor keeps the initial relation's rotation/scale and maps pair 1 exactly
    src, dst = mv.pairs()
    got = _mapto(pred, dst[0])
    assert np.hypot(*(got - np.array(src[0]))) < 1e-6
    assert np.hypot(*(_mapto(pred, tp) - np.array(mp))) < 8.0


def test_set_pairs_roundtrip(mv):
    src = [(100.0, 200.0), (300.5, 400.25), (50.0, 60.0)]
    dst = [(1500.0, 210.0), (1700.5, 380.0), (1450.0, 70.0)]
    spy = []
    mv.pairsChanged.connect(lambda: spy.append(1))
    mv.set_pairs(src, dst)
    assert mv.pairs() == (src, dst) and not spy
    mv.set_residuals([0.2, 3.1, 0.4])
    assert [it.warn for it in mv.pane("moving")._pair_items] == [False, True, False]
    mv.clear()
    assert mv.pairs() == ([], []) and len(spy) == 1


def test_highlight_pair_centres_both(mv):
    mv.set_pairs([(500.0, 600.0), (700.0, 900.0)], [(1800.0, 650.0), (2000.0, 950.0)])
    mv.highlight_pair(1)
    QTest.qWait(300)
    c = mv.pane("moving").center_scene()
    assert np.hypot(c.x() - 700, c.y() - 900) < 3
    c = mv.pane("target").center_scene()
    assert np.hypot(c.x() - 2000, c.y() - 950) < 3
    mv.highlight_pair(None)


def test_zoom_to_overlap_picks_facing_edges(qapp, data):
    drawing, secs, t, m, A = data
    w = MatchView()
    w.resize(1200, 700)
    w.set_layers(t, m)
    w.set_initial_relation(A)
    w.show()
    qapp.processEvents()
    w.zoom_to_overlap()
    assert w.overlap_edges() == ("right", "left")
    tv, mvw = w.pane("target"), w.pane("moving")
    ct, cm = tv.center_scene(), mvw.center_scene()
    assert ct.x() > t.width * 0.7 and cm.x() < m.width * 0.3
    # swapped roles
    w.set_layers(m, t)
    w.set_initial_relation(np.linalg.inv(A))
    w.zoom_to_overlap()
    assert w.overlap_edges() == ("left", "right")
    # no relation -> fit fallback
    w.set_layers(t, m)
    w.set_initial_relation(None)
    w.zoom_to_overlap()
    assert w.overlap_edges() is None
    w.close()
    # top/bottom layout
    drawing, secs, t2, m2, A2 = _layers("tb")
    w = MatchView()
    w.resize(1200, 700)
    w.set_layers(t2, m2)
    w.set_initial_relation(A2)
    w.show()
    w.zoom_to_overlap()
    assert w.overlap_edges() == ("bottom", "top")
    w.close()


def test_loupe_follows_cursor_and_hides_while_panning(mv, data):
    view = mv.pane("target")
    look(mv, "target", (1500.0, 800.0), 2.0)
    QTest.mouseMove(view.viewport(), QPoint(400, 300))
    QTest.mouseMove(view.viewport(), QPoint(420, 310))
    assert view.loupe_visible()
    img = mv.grab()
    assert not img.isNull()
    QTest.mousePress(view.viewport(), LEFT, NO, QPoint(420, 310))
    QTest.mouseMove(view.viewport(), QPoint(470, 330))
    assert not view.loupe_visible()
    QTest.mouseRelease(view.viewport(), LEFT, NO, QPoint(470, 330))
    assert view.loupe_visible()
    view.set_loupe_enabled(False)
    assert not view.loupe_visible()


def test_wheel_zoom_keeps_point_under_cursor(mv):
    from PySide6.QtCore import QPointF as P
    from PySide6.QtGui import QWheelEvent
    view = mv.pane("target")
    view.set_view(P(1200.0, 800.0), 1.0)
    pos = P(250.0, 180.0)
    s0 = view.view_to_scene(pos)
    ev = QWheelEvent(pos, view.viewport().mapToGlobal(pos), QPoint(0, 0), QPoint(0, 240), LEFT, NO,
                     Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view.viewport(), ev)
    s1 = view.view_to_scene(pos)
    assert view.zoom() > 1.3
    assert np.hypot(s1.x() - s0.x(), s1.y() - s0.y()) * view.zoom() < 1.0


def test_double_click_fits_and_undoes_placement(mv):
    view = mv.pane("target")
    view.set_view(QPointF(1000.0, 800.0), 4.0)
    pos = QPoint(300, 250)
    QTest.mouseDClick(view.viewport(), LEFT, NO, pos)
    assert not mv.has_pending()
    assert view.zoom() < 1.0
