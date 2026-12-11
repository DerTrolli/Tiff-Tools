import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from tiffmerger.core.model import Layer, Project
from tiffmerger.ui.sheets_panel import DropHost, DropZone, SheetsPanel, thumbnail_image
from tiffmerger.ui.theme import apply_theme


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    apply_theme(a)
    return a


def make_project(n=3):
    p = Project()
    for i in range(1, n + 1):
        img = np.full((600 + 10 * i, 400), 255, np.uint8)
        img[50:100, 50:300] = 0
        p.add_layer(Layer(i, f"s{i}.tif", f"C:/x/s{i}.tif", 0, img, (400.0, 400.0), True))
    return p


@pytest.fixture
def panel(app):
    pr = make_project()
    pn = SheetsPanel()
    pn.set_project(pr)
    pn.project = pr
    pn.show()
    return pn


def rec(sig):
    out = []
    sig.connect(lambda *a: out.append(a))
    return out


def test_order_top_is_last_layer(panel):
    assert panel.card_order() == [3, 2, 1]
    assert panel.count.text() == "3"
    # the stacking hint only matters in "top sheet covers" mode
    assert not panel.footer.isVisibleTo(panel)
    panel._project.overlap = "top"
    panel.refresh()
    assert panel.footer.isVisibleTo(panel)
    assert not panel.empty.isVisibleTo(panel)


def test_base_badge(panel):
    assert [i for i, c in panel._cards.items() if c.badge.isVisibleTo(c)] == [1]
    panel.project.base_id = 3
    panel.refresh()
    assert [i for i, c in panel._cards.items() if c.badge.isVisibleTo(c)] == [3]


def test_select_and_eye(panel):
    sel = rec(panel.selectedChanged)
    panel._cards[2].clicked.emit(2)
    assert sel == [(2,)]
    assert panel._cards[2].property("selected") == "true" and panel._cards[1].property("selected") == "false"
    panel.set_selected(1)
    assert panel._cards[1].property("selected") == "true"
    assert len(sel) == 1  # programmatic selection doesn't emit
    vis = rec(panel.visibilityToggled)
    panel._cards[3].eye.click()
    panel.project.layer(1).visible = False
    panel.refresh()
    panel._cards[1].eye.click()
    assert vis == [(3, False), (1, True)]


def test_menu_actions(panel):
    c = panel._cards[2]
    base, rot, inv, rm, zoom = (rec(panel.makeBaseRequested), rec(panel.rotateRequested),
                                rec(panel.invertRequested), rec(panel.removeRequested), rec(panel.zoomToRequested))
    c.act_base.trigger()
    c.act_left.trigger()
    c.act_right.trigger()
    c.act_invert.trigger()
    c.act_remove.trigger()
    c.doubleClicked.emit(2)
    assert base == [(2,)] and rot == [(2, -1), (2, 1)] and inv == [(2,)] and rm == [(2,)] and zoom == [(2,)]
    assert not panel._cards[1].act_base.isEnabled()  # already base


def test_chips_and_meta(panel):
    l = panel.project.layer(2)
    l.inverted = True
    l.quarter_turns = 1
    panel.refresh_layer(2)
    c = panel._cards[2]
    assert c.chip_neg.isVisibleTo(c) and c.chip_rot.text() == "Rotated 90°" and c.act_invert.isChecked()
    assert "400 dpi · B/W" in c.meta.text() and "px" in c.meta.text()
    assert not panel._cards[1].chips.isVisibleTo(panel._cards[1])


def test_reorder_emits_bottom_first(panel):
    got = rec(panel.reorderRequested)
    panel.move_card(1, 0)          # bottom sheet dropped on top
    assert got[-1] == ([2, 3, 1][::1],) or got[-1][0] == [2, 3, 1]
    got.clear()
    panel.move_card(3, 0)          # no-op (already top)
    panel.move_card(3, 1)          # no-op (just below itself)
    assert got == []
    panel.move_card(3, 3)          # top card to the bottom
    assert got[-1][0] == [3, 1, 2]


def test_refresh_after_remove(panel):
    panel.project.remove_layer(2)
    panel.refresh()
    assert panel.card_order() == [3, 1] and panel.count.text() == "2"
    panel.project.remove_layer(1)
    panel.project.remove_layer(3)
    panel.refresh()
    assert panel.card_order() == [] and panel.empty.isVisibleTo(panel) and not panel.footer.isVisibleTo(panel)
    add = rec(panel.addRequested)
    panel.empty_btn.click()
    panel.add_btn.click()
    assert len(add) == 2


def test_arrow_keys_not_consumed(panel):
    for k in (Qt.Key_Up, Qt.Key_Down):
        for w in (panel, panel._scroll):
            ev = QKeyEvent(QEvent.KeyPress, k, Qt.NoModifier)
            w.keyPressEvent(ev)
            assert not ev.isAccepted()
    assert all(c.focusPolicy() == Qt.NoFocus for c in panel._cards.values())


def test_thumbnail_respects_crop(app):
    l = make_project(1).layers[0]
    full = thumbnail_image(l)
    l.crop = (0.0, 0.0, 200.0, 300.0)
    part = thumbnail_image(l)
    assert part.width() < full.width() and part.format().name.endswith("Grayscale8")


def test_dimmed_and_drop_zone(app, panel):
    panel.set_dimmed_ids({1})
    assert panel._cards[1]._effect.opacity() < 1 and panel._cards[2]._effect.opacity() == 1
    dz = DropZone()
    br = rec(dz.browseRequested)
    dz.browse.click()
    dz.set_drag_active(True)
    assert dz.property("active") == "true" and br == [()] and dz.maximumWidth() == 520
    h = DropHost()
    h.set_drag_active(False)
    assert h.zone.property("active") == "false"
