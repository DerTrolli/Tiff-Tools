import os

import pytest

from tiffmerger.core import batch
from tests.fixtures import make_drawing, make_sections, write_tiff


@pytest.mark.parametrize("name, base, part", [
    ("AB123456T1.TIF", "AB123456", "1"),
    ("AB123456T2.tif", "AB123456", "2"),
    ("Zeichnung_12_Teil 2.tif", "Zeichnung_12", "2"),
    ("plan-a.tif", "plan", "a"),
    ("A0 Blatt1.tif", "A0", "1"),
    ("scan.tif", "scan", ""),
])
def test_split(name, base, part):
    assert batch._split(os.path.join("x", name)) == (base, part)


def test_group_by_name_pairs_and_singles():
    files = [os.path.join("d", f) for f in
             ["Bx_T2.tif", "Ax T1.tif", "Bx_T1.tif", "Ax T2.tif", "lonely.tif", "C-1.tif"]]
    drawings, single = batch.group_by_name(files)
    assert [(d.name, [os.path.basename(f) for f in d.files]) for d in drawings] == [
        ("Bx", ["Bx_T1.tif", "Bx_T2.tif"]), ("Ax", ["Ax T1.tif", "Ax T2.tif"])]
    assert sorted(os.path.basename(f) for f in single) == ["C-1.tif", "lonely.tif"]


def test_group_by_name_respects_folders():
    drawings, single = batch.group_by_name([os.path.join("d1", "X1.tif"), os.path.join("d2", "X2.tif")])
    assert drawings == [] and len(single) == 2


def test_group_by_content_pairs_meaningless_names(tmp_path):
    paths, truth = [], {}
    for seed, tag in ((3, "p"), (11, "q")):
        secs = make_sections(make_drawing(1600, 1000, seed=seed), layout="lr", overlap=0.3,
                             angles=(0.0, 0.6), seed=seed)
        for k, s in enumerate(secs):
            p = str(tmp_path / f"scan_{tag}{k}_{seed * 7 + k}.tif")
            write_tiff(p, s.image)
            paths.append(p)
            truth[p] = tag
    # interleave so neighbours in the list are not partners
    paths = [paths[0], paths[2], paths[1], paths[3]]
    drawings, single = batch.group_by_content(paths)
    assert single == []
    assert len(drawings) == 2
    for d in drawings:
        assert d.by_content and len(d.files) == 2
        assert len({truth[f] for f in d.files}) == 1


def test_exec_choice_reports_clicked_button_with_theme():
    """Regression: with the theme's dialog-button fix active, box.clickedButton() no longer
    compared equal to the added buttons, so the batch dialog did nothing."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    from tiffmerger.ui.theme import apply_theme
    from tiffmerger.ui.widgets import exec_choice
    apply_theme(app, "light")
    for target in ("one", "two"):
        box = QMessageBox()
        b1 = box.addButton("One", QMessageBox.ButtonRole.AcceptRole)
        b2 = box.addButton("Two", QMessageBox.ButtonRole.NoRole)
        QTimer.singleShot(50, (b1 if target == "one" else b2).click)
        assert exec_choice(box, {"one": b1, "two": b2}) == target
