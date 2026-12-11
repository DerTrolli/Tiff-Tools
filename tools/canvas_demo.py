"""Offscreen canvas screenshots + repaint timing (not part of the app).

Run: python tools/canvas_demo.py   ->  assets/canvas_{import,crop,align,finish}.png
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QPointF, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.fixtures import make_drawing  # noqa: E402
from tiffmerger.core import geometry as G  # noqa: E402
from tiffmerger.core.model import Layer, Project  # noqa: E402
from tiffmerger.ui.canvas import CanvasView  # noqa: E402
from tiffmerger.ui.theme import apply_theme  # noqa: E402

app = QApplication.instance() or QApplication([])
apply_theme(app, "dark" if "dark" in sys.argv else "light")  # --theme dark|light


def load_project(folder: Path) -> Project:
    from tiffmerger.core.imaging import load_tiff
    p = Project()
    truth = json.loads((folder / "truth.json").read_text())
    for sec in truth["sections"]:
        page = load_tiff(str(folder / sec["file"]))[0]
        l = Layer(p.new_id(), page.name, page.path, page.page, page.pixels, page.dpi, page.bilevel)
        p.add_layer(l)
        l.matrix = G.from_list(sec["matrix"])
    return p


def synthetic_project(w=12500, h=9000) -> Project:
    p = Project()
    for i, (name, ox) in enumerate((("left", 0), ("right", w - 2500))):
        pix = make_drawing(w, h, seed=3 + i)
        l = Layer(p.new_id(), name, "", 0, pix, (400, 400), True)
        p.add_layer(l, place=False)
        l.matrix = G.translate(ox, 0)
    return p


def wait_preview(v):
    loop = QEventLoop()
    v.previewReady.connect(loop.quit)
    QTimer.singleShot(30000, loop.quit)
    v.start_preview()
    loop.exec()
    app.processEvents()


def shot(v, name):
    app.processEvents()
    out = ROOT / "assets" / f"canvas_{name}.png"
    v.grab().save(str(out))
    print("saved", out)


def time_repaint(v, n=5):
    v.viewport().repaint()  # warm caches
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        v.viewport().repaint()
        ts.append((time.perf_counter() - t) * 1000)
    return sum(ts) / len(ts), max(ts)


def main():
    folder = ROOT / "samples" / "two_halves"
    proj = load_project(folder) if (folder / "truth.json").exists() else synthetic_project(5500, 4000)
    l1, l2 = proj.layers
    v = CanvasView()
    v.resize(1200, 800)
    v.show()
    app.processEvents()
    v.set_project(proj)
    app.processEvents()

    # import
    v.set_mode("import")
    v.set_selected(l2.id)
    v.set_hint("<b>Click</b> a sheet to select it · <b>Wheel</b> zoom · <b>Space + drag</b> pan · "
               "<b>Double-click</b> empty area to fit")
    shot(v, "import")

    # crop, in the aligned context: sheet 2 (rotated ~0.9 deg in the truth data) is being cropped
    v.set_selected(l2.id)
    w2, h2 = l2.base_size()
    l2.crop = (170.0, 150.0, float(w2 - 150), float(h2 - 160))
    v.set_mode("crop")
    v.set_hint("<b>Drag</b> the handles to crop \u00b7 <b>Click</b> another sheet to crop it \u00b7 "
               "neighbours are shown faded")
    shot(v, "crop")
    w, h = l1.base_size()
    l2.crop = (0.0, 0.0, float(w2), float(h2))

    # align, colour overlay, second layer slightly rotated
    l1.crop = (0.0, 0.0, float(w), float(h))
    l2.matrix = G.rotate_about(0.35, *l2.crop_center_world()) @ l2.matrix
    v.set_selected(l2.id)
    v.set_target(l1.id)
    v.set_locked_ids({l1.id})
    v.set_overlay("color")
    v.set_mode("align")
    v.set_tool("rotate")
    v.set_pivot(*l2.crop_center_world())
    v.set_hint("<b>Drag</b> to rotate around the pivot · <b>Shift</b> fine · <b>Alt+click</b> sets the pivot")
    v.refresh_all()
    # zoom into the overlap seam to show the red/cyan fringes
    b1, b2 = l1.world_bounds(), l2.world_bounds()
    cx = (b2[0] + b1[2]) / 2
    v.center_on_world(cx, (b1[1] + b1[3]) / 2)
    v._set_view(QPointF(cx, (b1[1] + b1[3]) / 2), 0.5)
    shot(v, "align")
    v.fit_all()
    shot(v, "align_fit")

    # finish
    v.set_mode("finish")
    proj.set_output_angle(0.35)
    v.refresh_output()
    v.set_hint("<b>Drag</b> the frame to crop · pick <b>Straighten</b> and draw along an edge")
    wait_preview(v)
    shot(v, "finish")

    # ---------------------------------------------------------------- perf
    print("\nrepaint time (ms, mean / max) of the viewport, 1200x800:")
    big = synthetic_project()
    v.set_project(big)
    bl1, bl2 = big.layers
    app.processEvents()
    print(f"layers: {bl1.width}x{bl1.height} px each, total world width {big.world_bounds()[2]:.0f}")
    for mode, label in (("import", "import (SourceOver)"), ("align", "align colour overlay (Multiply+tint)")):
        v.set_mode(mode)
        if mode == "align":
            v.set_selected(bl2.id)
            v.set_target(bl1.id)
            v.set_overlay("color")
        v.fit_all()
        app.processEvents()
        a, m = time_repaint(v)
        print(f"  {label:42s} fit    : {a:6.1f} / {m:6.1f}  (zoom {v.zoom_factor():.4f})")
        c = bl2.crop_center_world()
        v._set_view(QPointF(*c), 1.0)
        app.processEvents()
        a, m = time_repaint(v)
        print(f"  {label:42s} 100 %  : {a:6.1f} / {m:6.1f}")
        v._set_view(QPointF(*c), 8.0)
        a, m = time_repaint(v)
        print(f"  {label:42s} 800 %  : {a:6.1f} / {m:6.1f}")
    v.set_mode("finish")
    v.fit_all()
    app.processEvents()
    a, m = time_repaint(v)
    print(f"  {'finish fallback (Darken, preview pending)':42s} fit    : {a:6.1f} / {m:6.1f}")
    t = time.perf_counter()
    wait_preview(v)
    print(f"  finish preview render at fit zoom took {(time.perf_counter() - t) * 1000:.0f} ms (background)")
    a, m = time_repaint(v)
    print(f"  {'finish with preview image':42s} fit    : {a:6.1f} / {m:6.1f}")
    v.shutdown()


if __name__ == "__main__":
    main()
