"""End-to-end tests of the merge tool's main window (offscreen, synthetic samples only)."""
from __future__ import annotations

import os
import shutil
import time

import pytest

SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "samples")


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    import tiffmerger.ui.main_window as mw
    monkeypatch.setattr(mw, "AUTOSAVE", str(tmp_path / "autosave.json"))
    monkeypatch.setattr(mw.MainWindow, "offer_restore", lambda self, ask=True: None)
    w = mw.MainWindow()
    w.show()
    yield w
    w.dirty = False
    w.batch = []
    w.close()
    w.deleteLater()
    _pump(50)


def _pump(ms: int = 20) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _busy(w) -> bool:
    return w._busy_job is not None or any(j.isRunning() for j in w._jobs)


def _wait(w, timeout: float = 120) -> None:
    """Wait until no job runs and none starts for a while: a finished job can queue the next one
    (e.g. batch loading -> automatic alignment via QTimer.singleShot)."""
    t = time.time()
    idle = 0
    while idle < 3 and time.time() - t < timeout:
        _pump(50)
        idle = 0 if _busy(w) else idle + 1
    assert not _busy(w), "job did not finish in time"


def _copy(tmp_path, sample: str, stem: str) -> list[str]:
    """Copy a sample's sections to tmp_path as <stem>_01.tif, <stem>_02.tif, …"""
    src = os.path.join(SAMPLES, sample)
    out = []
    for i, name in enumerate(sorted(f for f in os.listdir(src) if f.endswith(".tif")), 1):
        dst = tmp_path / f"{stem}_{i:02d}.tif"
        shutil.copy(os.path.join(src, name), dst)
        out.append(str(dst))
    return out


def test_merge_flow_load_align_export(win, tmp_path):
    from tiffmerger.core.imaging import load_tiff
    files = _copy(tmp_path, "two_halves", "drawing")
    win.load_paths(files)
    _wait(win)
    assert len(win.project.layers) == 2
    win.go_step("align")
    win.auto_align()
    _wait(win)
    for step in ("crop", "finish", "export"):
        win.go_step(step)
        _pump(50)
    assert win.step == "export"
    for fmt, ext in (("tiff", ".tif"), ("pdf", ".pdf")):
        win.export_fmt = fmt
        path = str(tmp_path / f"merged{ext}")
        win._export_to(path)
        _wait(win)
        assert os.path.getsize(path) > 0
        assert win.last_export == path
        assert not win.dirty
    merged = load_tiff(str(tmp_path / "merged.tif"))[0].pixels
    single = load_tiff(files[0])[0].pixels
    assert merged.shape[1] > single.shape[1]  # wider than one half


def test_autosave_written_and_restored(win, tmp_path):
    import tiffmerger.ui.main_window as mw
    win.load_paths(_copy(tmp_path, "two_halves", "drawing"))
    _wait(win)
    win.write_autosave()
    assert os.path.exists(mw.AUTOSAVE)
    import json
    with open(mw.AUTOSAVE, encoding="utf-8") as f:
        data = json.load(f)
    win._reset_project(mw.Project())
    assert not win.project.layers
    win._restore_from(data)
    _wait(win)
    assert len(win.project.layers) == 2
    assert win.dirty


def test_batch_mode_saves_each_drawing(win, tmp_path, monkeypatch):
    import tiffmerger.ui.main_window as mw
    from tiffmerger.core.batch import group_by_name
    files = _copy(tmp_path, "two_halves", "alpha") + _copy(tmp_path, "scale_diff", "beta")
    drawings, singles = group_by_name(files)
    assert [d.name for d in drawings] == ["alpha", "beta"] and not singles
    shown = []
    monkeypatch.setattr(mw.QMessageBox, "information", lambda *a, **k: shown.append(a[1]))

    win.start_batch(drawings)
    _wait(win)
    assert win.batch_idx == 0 and len(win.project.layers) == 2
    assert win.batch_default_path() == str(tmp_path / "alpha_merged.tif")
    win.quick_save()
    _wait(win)
    assert os.path.exists(tmp_path / "alpha_merged.tif")
    assert win.batch_saved == {0: str(tmp_path / "alpha_merged.tif")}

    win.batch_next()
    _wait(win)
    assert win.batch_idx == 1
    win.export_primary()  # quick save in batch mode, no dialog
    _wait(win)
    assert os.path.exists(tmp_path / "beta_merged.tif")

    win.batch_next()  # all saved -> batch ends
    _wait(win)
    assert shown and not win.batch and win.batch_idx == -1


def test_batch_switch_keeps_state(win, tmp_path):
    from tiffmerger.core.batch import group_by_name
    drawings, _ = group_by_name(_copy(tmp_path, "two_halves", "alpha") + _copy(tmp_path, "three_strips", "beta"))
    win.start_batch(drawings)
    _wait(win)
    win.open_batch(1)
    _wait(win)
    assert len(win.project.layers) == 3
    win.open_batch(0)  # restored from the stash, not reloaded from disk
    _wait(win)
    assert win.batch_idx == 0 and len(win.project.layers) == 2
    assert set(win.batch_states) == {0, 1}
    win.end_batch(ask=False)
    assert not win.batch and not win.project.layers


def test_match_mode_keeps_draft_points(win, tmp_path):
    win.load_paths(_copy(tmp_path, "two_halves", "drawing"))
    _wait(win)
    win.go_step("align")
    win.enter_match_mode()
    _pump(50)
    assert win.match_mode
    mov, tgt = win._match_layers()
    assert mov is not None and tgt is not None
    win.match_view.set_pairs([(10.0, 10.0), (50.0, 80.0)], [(20.0, 15.0), (60.0, 85.0)])
    win.update_fit()
    win.exit_match_mode(False)
    assert not win.match_mode
    assert (mov.id, tgt.id) in win._drafts  # unapplied points are kept for next time
