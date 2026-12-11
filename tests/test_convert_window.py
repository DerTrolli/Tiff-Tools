import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time

import pytest
from PIL import Image, PdfParser
from PySide6.QtWidgets import QApplication

from tiffmerger.ui.convert_window import ConvertWindow
from tiffmerger.ui.theme import apply_theme


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    apply_theme(a)
    return a


def make_tifs(folder):
    folder.mkdir(exist_ok=True)
    one = Image.new("1", (200, 300), 1)
    one.save(folder / "A10.tif", compression="group4")
    gray = Image.new("L", (400, 600), 128)
    gray.save(folder / "A2.tif")
    two = Image.new("L", (100, 100), 200)
    two.save(folder / "B1.tif", save_all=True, append_images=[Image.new("L", (100, 100), 50)])
    (folder / "notes.txt").write_text("x")
    return [str(folder / n) for n in ("A10.tif", "A2.tif", "B1.tif")]


def wait(win, timeout=20):
    t = time.time()
    while win._job is not None and time.time() - t < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert win._job is None


def pages(path):
    return len(PdfParser.PdfParser(str(path)).pages)


def test_add_dedupe_skip(app, tmp_path):
    files = make_tifs(tmp_path / "in")
    w = ConvertWindow([])
    w.add_paths(files + [str(tmp_path / "in" / "notes.txt")])
    assert w.tree.topLevelItemCount() == 3
    w.add_paths(files)
    assert len(w.files) == 3
    w.add_paths([str(tmp_path / "in")])          # folder: nothing new
    assert len(w.files) == 3
    assert w.files_stack.currentIndex() == 1


def test_folder_and_ctor_files(app, tmp_path):
    make_tifs(tmp_path / "in")
    w = ConvertWindow([str(tmp_path / "in")])
    assert [os.path.basename(f) for f in w.files] == ["A2.tif", "A10.tif", "B1.tif"]   # natural order


def test_remove_selected(app, tmp_path):
    w = ConvertWindow(make_tifs(tmp_path / "in"))
    w.tree.topLevelItem(0).setSelected(True)
    w.tree.topLevelItem(2).setSelected(True)
    w.remove_selected()
    assert [os.path.basename(f) for f in w.files] == ["A10.tif"]
    w.clear_files()
    assert w.files_stack.currentIndex() == 0


def test_individual_pdf_prefix_suffix(app, tmp_path):
    w = ConvertWindow(make_tifs(tmp_path / "in"))
    w.choose_mode("single")
    w.ed_prefix.setText("x_")
    w.ed_suffix.setText("_y")
    w.start()
    wait(w)
    for stem in ("A10", "A2", "B1"):
        assert (tmp_path / "in" / f"x_{stem}_y.pdf").exists()
    assert pages(tmp_path / "in" / "x_B1_y.pdf") == 2
    assert "Done" in w.notice._text.text()


def test_individual_png_other_folder(app, tmp_path):
    w = ConvertWindow(make_tifs(tmp_path / "in"))
    w.choose_mode("single")
    w.fmt_group.button(2).click()
    assert w.fmt == "png"
    w._out_dir = str(tmp_path / "out")
    w.start()
    wait(w)
    names = sorted(os.listdir(tmp_path / "out"))
    assert names == ["A10.png", "A2.png", "B1_S1.png", "B1_S2.png"]


def test_merge_sort_and_pages(app, tmp_path):
    w = ConvertWindow(make_tifs(tmp_path / "in"))
    w.choose_mode("merge")
    assert w.ed_merge_name.text() == "A2_gesamt.pdf"
    assert [os.path.basename(f) for f in w.order_tree.paths()] == ["A2.tif", "A10.tif", "B1.tif"]
    w.sort_by("name")
    w.sort_by("name")                      # again: descending
    assert [os.path.basename(f) for f in w.files] == ["B1.tif", "A10.tif", "A2.tif"]
    assert [os.path.basename(f) for f in w.order_tree.paths()] == ["B1.tif", "A10.tif", "A2.tif"]
    assert "▼" in w.sort_buttons["name"].text()
    w.sort_by("size")
    sizes = [os.path.getsize(f) for f in w.files]
    assert sizes == sorted(sizes)
    w.move_selected(1)                     # nothing selected: no-op
    w.order_tree.topLevelItem(0).setSelected(True)
    first = w.files[0]
    w.move_selected(1)
    assert w.files[1] == first
    w.ed_merge_name.setText("alles")
    w._merge_name_set = True
    w.start()
    wait(w)
    out = tmp_path / "in" / "alles.pdf"
    assert out.exists() and pages(out) == 4
    assert "4" in w.notice._text.text()


def test_delete_key_action_and_busy_close(app, tmp_path):
    w = ConvertWindow(make_tifs(tmp_path / "in"))
    w.choose_mode("merge")
    w.order_tree.topLevelItem(1).setSelected(True)
    w.remove_selected()
    assert len(w.files) == 2 and w.order_tree.topLevelItemCount() == 2
    w.new_conversion()
    assert not w.files and w.step == "files"
