"""Tests for the main canvas (offscreen Qt)."""
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from tests.fixtures import make_drawing
from tiffmerger.core import geometry as G
from tiffmerger.core.model import Layer, Project
from tiffmerger.ui import canvas as C
from tiffmerger.ui.canvas import CanvasView


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    from tiffmerger.ui.theme import apply_theme
    apply_theme(a)
    return a


def make_project():
    p = Project()
    for i in range(2):
        pix = make_drawing(1200, 800, seed=i + 1)
        l = Layer(p.new_id(), f"s{i + 1}", "", 0, pix, (400, 400), True)
        p.add_layer(l)
    return p


@pytest.fixture()
def view(app):
    v = CanvasView()
    v.resize(1000, 700)
    v.show()
    app.processEvents()
    p = make_project()
    v.set_project(p)
    app.processEvents()
    yield v
    v.shutdown()
    v.close()


# ------------------------------------------------------------------------------ helpers
def send_mouse(v, kind, scene_pt, button=Qt.MouseButton.LeftButton, buttons=None, mods=Qt.KeyboardModifier.NoModifier):
    vp = v.viewport()
    pos = QPointF(v.mapFromScene(QPointF(*scene_pt)))
    t = {"press": QMouseEvent.Type.MouseButtonPress, "move": QMouseEvent.Type.MouseMove,
         "release": QMouseEvent.Type.MouseButtonRelease}[kind]
    if buttons is None:
        buttons = Qt.MouseButton.NoButton if kind == "release" else button
    b = Qt.MouseButton.NoButton if kind == "move" else button
    ev = QMouseEvent(t, pos, QPointF(vp.mapToGlobal(pos.toPoint())), b, buttons, mods)
    QApplication.sendEvent(vp, ev)


def drag(v, a, b, steps=5, mods=Qt.KeyboardModifier.NoModifier, button=Qt.MouseButton.LeftButton):
    send_mouse(v, "press", a, button, mods=mods)
    for i in range(1, steps + 1):
        f = i / steps
        send_mouse(v, "move", (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), button, button, mods)
    send_mouse(v, "release", b, button, mods=mods)


def view_at(v, cx, cy, z=1.0):
    v._set_view(QPointF(cx, cy), z)
    QApplication.processEvents()


def wheel(v, pos, delta):
    vp = v.viewport()
    ev = QWheelEvent(QPointF(pos), QPointF(vp.mapToGlobal(QPoint(int(pos.x()), int(pos.y())))), QPoint(0, 0),
                     QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                     Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(vp, ev)


def wait_for(signal, trigger=None, timeout=15000):
    loop = QEventLoop()
    got = []
    signal.connect(lambda *a: (got.append(a), loop.quit()))
    QTimer.singleShot(timeout, loop.quit)
    if trigger:
        trigger()
    loop.exec()
    return bool(got)


# ------------------------------------------------------------------------------ tests
def test_mode_switching(view, app):
    p = view.project
    view.set_selected(p.layers[1].id)
    view.set_target(p.layers[0].id)
    view.set_locked_ids({p.layers[0].id})
    for mode in ("import", "crop", "align", "finish", "align", "crop", "import", "finish", "import"):
        view.set_mode(mode)
        app.processEvents()
        assert view.mode() == mode
        view.grab()
    view.set_overlay("normal")
    view.set_mode("align")
    view.grab()
    view.set_hint("<b>Drag</b> to move")
    view.rebuild()
    view.refresh_all()
    view.refresh_output()
    view.fit_layer(p.layers[0].id)
    view.set_pivot(10, 20)
    assert view.pivot() == (10.0, 20.0)
    assert view.palette.isVisibleTo(view.viewport())
    view.set_mode("import")
    assert not view.palette.isVisibleTo(view.viewport())


def test_import_click_selects(view, app):
    got = []
    view.layerClicked.connect(got.append)
    view.set_mode("import")
    p = view.project
    view_at(view, 1100, 400, 0.5)
    l2 = p.layers[1]
    c = l2.crop_center_world()
    send_mouse(view, "press", c)
    send_mouse(view, "release", c)
    assert got == [l2.id]


def test_move_drag(view, app):
    p = view.project
    l1, l2 = p.layers
    view.set_mode("align")
    view.set_tool("move")
    view.set_selected(l2.id)
    view.set_locked_ids({l1.id})
    view_at(view, 1100, 400, 1.0)
    edits = []
    view.transformEdited.connect(lambda i, o, n: edits.append((i, o, n)))
    old = l2.matrix.copy()
    c = l2.crop_center_world()
    drag(view, c, (c[0] + 60, c[1] - 40))
    assert len(edits) == 1
    i, o, n = edits[0]
    assert i == l2.id
    assert np.allclose(o, old)
    assert np.allclose(n, l2.matrix)
    assert np.allclose(l2.matrix, G.translate(60, -40) @ old, atol=1e-6)


def test_move_shift_constrains(view, app):
    l2 = view.project.layers[1]
    view.set_mode("align")
    view.set_selected(l2.id)
    view_at(view, 1100, 400, 1.0)
    old = l2.matrix.copy()
    c = l2.crop_center_world()
    drag(view, c, (c[0] + 60, c[1] + 20), mods=Qt.KeyboardModifier.ShiftModifier)
    assert np.allclose(l2.matrix, G.translate(60, 0) @ old, atol=1e-6)


def test_locked_layer_does_not_move(view, app):
    l1, l2 = view.project.layers
    view.set_mode("align")
    view.set_tool("move")
    view.set_locked_ids({l1.id})
    view.set_selected(l1.id)
    view_at(view, 600, 400, 1.0)
    edits = []
    view.transformEdited.connect(lambda *a: edits.append(a))
    old = l1.matrix.copy()
    c = l1.crop_center_world()
    drag(view, c, (c[0] + 50, c[1] + 50))
    assert not edits
    assert np.allclose(l1.matrix, old)


def test_rotate_about_pivot(view, app):
    l2 = view.project.layers[1]
    view.set_mode("align")
    view.set_tool("rotate")
    view.set_selected(l2.id)
    c = l2.crop_center_world()
    piv = (c[0] - 200.0, c[1])
    view.set_pivot(*piv)
    view_at(view, c[0], c[1], 1.0)
    edits = []
    view.transformEdited.connect(lambda i, o, n: edits.append((i, o, n)))
    old = l2.matrix.copy()
    # start 300 px right of the pivot, end rotated by 3 degrees (clockwise on screen)
    r = 300.0
    a0 = (piv[0] + r, piv[1])
    a1 = (piv[0] + r * math.cos(math.radians(3)), piv[1] + r * math.sin(math.radians(3)))
    drag(view, a0, a1, steps=6)
    assert len(edits) == 1
    assert abs(l2.angle() - old_angle(old) - 3.0) < 0.2   # cursor positions are whole pixels
    # pivot (as a point of the sheet) stays fixed
    img_pt = G.apply_point(G.invert(old), *piv)
    assert np.allclose(G.apply_point(l2.matrix, *img_pt), piv, atol=1e-6)


def old_angle(m):
    return G.decompose(m)["angle"]


def test_alt_click_sets_pivot(view, app):
    got = []
    view.pivotChanged.connect(lambda x, y: got.append((x, y)))
    view.set_mode("align")
    view.set_tool("move")
    view_at(view, 600, 400, 1.0)
    send_mouse(view, "press", (500, 300), mods=Qt.KeyboardModifier.AltModifier)
    send_mouse(view, "release", (500, 300))
    assert len(got) == 1 and abs(got[0][0] - 500) < 1 and abs(got[0][1] - 300) < 1
    assert view.pivot() is not None


def test_crop_handle_drag(view, app):
    l1 = view.project.layers[0]
    view.set_selected(l1.id)
    view.set_mode("crop")
    app.processEvents()
    view_at(view, 600, 400, 0.6)
    edits = []
    live = []
    view.cropEdited.connect(lambda i, o, n: edits.append((i, o, n)))
    view.liveChanged.connect(lambda: live.append(1))
    x0, y0, x1, y1 = l1.crop
    drag(view, (x1, y1), (x1 - 100, y1 - 50))        # south-east handle
    assert len(edits) == 1 and live
    i, o, n = edits[0]
    assert o == (x0, y0, x1, y1)
    assert n == l1.crop
    assert abs(n[2] - (x1 - 100)) <= 2 and abs(n[3] - (y1 - 50)) <= 2
    assert all(float(v).is_integer() for v in n)
    # move: drag inside
    c = ((n[0] + n[2]) / 2, (n[1] + n[3]) / 2)
    drag(view, c, (c[0] - 20, c[1] - 20))
    assert l1.crop[0] == 0 or l1.crop[0] >= 0          # clamped to image
    # clamp: pull north-west far outside
    drag(view, (l1.crop[0], l1.crop[1]), (l1.crop[0] - 500, l1.crop[1] - 500))
    assert l1.crop[0] >= 0 and l1.crop[1] >= 0
    # min size
    drag(view, (l1.crop[2], l1.crop[3]), (l1.crop[0] - 900, l1.crop[1] - 900))
    assert l1.crop[2] - l1.crop[0] >= 16 and l1.crop[3] - l1.crop[1] >= 16


def test_finish_preview_and_frame(view, app):
    p = view.project
    view.set_mode("finish")
    app.processEvents()
    assert view.preview_item.image is None or True
    assert wait_for(view.previewReady, trigger=view.start_preview), view.last_preview_error
    img = view.preview_item.image
    assert img is not None and img.width() > 0 and img.height() > 0
    assert img.format().name.endswith("Grayscale8")
    # frame drag initialises output_crop from fit_rect
    assert p.output_crop is None
    fr = p.fit_rect()
    edits = []
    view.outputCropEdited.connect(lambda o, n: edits.append((o, n)))
    z = view.zoom_factor()
    drag(view, (fr[2], fr[3]), (fr[2] - 100 / z, fr[3] - 60 / z))
    assert len(edits) == 1
    o, n = edits[0]
    assert o is None
    assert abs(n[2] - (fr[2] - 100 / z)) < 2 / z + 1
    assert p.output_crop == n


def test_straighten_line(view, app):
    view.set_mode("finish")
    view.set_tool("straighten")
    view_at(view, 600, 400, 0.5)
    # two clicks place the points (a drag pans instead), the angle is read back for "Apply"
    for pt in ((300, 300), (700, 310)):
        send_mouse(view, "press", pt, Qt.MouseButton.LeftButton)
        send_mouse(view, "release", pt, Qt.MouseButton.LeftButton)
    assert view.straighten_points() == 2
    assert abs(view.straighten_angle() - math.degrees(math.atan2(10, 400))) < 0.2
    view.clear_straighten()
    assert view.straighten_points() == 0


def test_straighten_drag_pans_without_points(view, app):
    view.set_mode("finish")
    view.set_tool("straighten")
    view_at(view, 600, 400, 0.5)
    drag(view, (300, 300), (500, 300))
    assert view.straighten_points() == 0


def test_zoom_at_cursor_keeps_point(view, app):
    view_at(view, 600, 400, 0.4)
    anchor = QPointF(700, 200)
    before = view._p2s(anchor)
    wheel(view, anchor, 240)
    z = view.zoom_factor()
    assert z > 0.4
    after = view._p2s(anchor)
    assert abs(after.x() - before.x()) < 1.0 / z + 0.01
    assert abs(after.y() - before.y()) < 1.0 / z + 0.01


def test_wheel_clamps(view, app):
    for _ in range(80):
        wheel(view, QPointF(500, 350), 600)
    assert view.zoom_factor() == pytest.approx(C.MAX_ZOOM)
    for _ in range(200):
        wheel(view, QPointF(500, 350), -600)
    assert view.zoom_factor() == pytest.approx(C.MIN_ZOOM)


def test_pan_with_middle_button(view, app):
    view_at(view, 600, 400, 1.0)
    c0 = view.mapToScene(view.viewport().rect().center())
    B = Qt.MouseButton.MiddleButton
    vp = view.viewport()

    def ev(kind, x, buttons):
        t = {"p": QMouseEvent.Type.MouseButtonPress, "m": QMouseEvent.Type.MouseMove,
             "r": QMouseEvent.Type.MouseButtonRelease}[kind]
        pos = QPointF(x, 300)
        QApplication.sendEvent(vp, QMouseEvent(t, pos, QPointF(vp.mapToGlobal(pos.toPoint())),
                                               B if kind != "m" else Qt.MouseButton.NoButton, buttons,
                                               Qt.KeyboardModifier.NoModifier))
    ev("p", 400, B)
    for x in (420, 440, 450):
        ev("m", x, B)
    ev("r", 450, Qt.MouseButton.NoButton)
    c1 = view.mapToScene(view.viewport().rect().center())
    assert c1.x() == pytest.approx(c0.x() - 50, abs=1.0)


def test_arrow_keys_not_consumed(view, app):
    from PySide6.QtGui import QKeyEvent
    for k in (Qt.Key.Key_Left, Qt.Key.Key_BracketLeft, Qt.Key.Key_Delete, Qt.Key.Key_Escape):
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier)
        ev.accept()
        view.keyPressEvent(ev)
        assert not ev.isAccepted()


def test_zoom_bar_and_palette(view, app):
    view.set_mode("align")
    assert [t[0] for t in view.palette.tools()] == ["move", "rotate", "pivot", "hand"]
    got = []
    view.toolChanged.connect(got.append)
    view.palette._buttons["rotate"].click()
    assert view.tool() == "rotate" and got == ["rotate"]
    view.zoom_100()
    assert view.zoombar.label.text() == "100 %"
    view.zoom_in()
    assert view.zoom_factor() == pytest.approx(1.25)


def test_crop_mode_in_world_context(view, app):
    p = view.project
    l1, l2 = p.layers
    l2.matrix = G.translate(900, 40) @ G.rotate(1.5)         # overlaps l1, slightly rotated
    view.set_mode("crop")
    view.set_selected(l2.id)
    view.refresh_all()
    app.processEvents()
    assert view._items[l1.id].image.opacity() == pytest.approx(0.5)
    assert view._items[l2.id].image.zValue() > view._items[l1.id].image.zValue()
    assert not view._items[l2.id].image.clip_to_crop
    sel = view._items[l2.id]
    assert sel.image.opacity() == pytest.approx(C.CROP_OUTSIDE_OPACITY)     # outside the crop: see-through
    assert sel.top.isVisible() and sel.top.clip_to_crop and sel.top.opacity() == 1.0   # inside: opaque
    assert sel.top.zValue() > sel.image.zValue()
    assert not view._items[l1.id].top.isVisible()
    # fit_layer fits the world bounds of the full image
    view.fit_layer(l2.id)
    wb = G.transformed_bounds(l2.matrix, l2.full_rect())
    c = view._p2s(QPointF(view.viewport().rect().center()))
    assert abs(c.x() - (wb[0] + wb[2]) / 2) < 3 / view.zoom_factor()
    edits = []
    live = []
    view.cropEdited.connect(lambda i, o, n: edits.append((i, o, n)))
    view.liveChanged.connect(lambda: live.append(1))
    x0, y0, x1, y1 = l2.crop
    cy = (y0 + y1) / 2
    start = G.apply_point(l2.matrix, x1, cy)                  # right-edge handle in world coords
    view_at(view, start[0] - 200, start[1], 1.0)
    # drag 100 screen px along the screen x axis; in image coords that is R(-1.5deg) (100, 0)
    drag(view, start, (start[0] - 100, start[1]))
    assert len(edits) == 1 and live
    i, o, n = edits[0]
    assert i == l2.id and o == (x0, y0, x1, y1) and n == l2.crop
    assert n[0] == x0 and n[1] == y0 and n[3] == y1
    assert abs((x1 - n[2]) - 100 * math.cos(math.radians(1.5))) <= 1.01
    # clicking on the other sheet (outside the active frame) asks to switch the selection
    got = []
    view.layerClicked.connect(got.append)
    pt = l1.crop_center_world()
    view_at(view, pt[0], pt[1], 0.5)
    send_mouse(view, "press", pt)
    send_mouse(view, "release", pt)
    assert got == [l1.id]
