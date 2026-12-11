"""Offscreen screenshot of the point-matching split view.  Run: python tools/match_demo.py"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tiffmerger.core import align  # noqa: E402
from tiffmerger.core.imaging import load_tiff  # noqa: E402
from tiffmerger.core.model import Layer  # noqa: E402
from tiffmerger.ui.match_view import MatchView  # noqa: E402
from tiffmerger.ui.theme import apply_theme  # noqa: E402


def _layers():
    d = ROOT / "samples" / "two_halves"
    if (d / "section_1.tif").exists() and (d / "truth.json").exists():
        truth = json.loads((d / "truth.json").read_text())
        ls = []
        for i, name in enumerate(("section_1.tif", "section_2.tif")):
            page = load_tiff(str(d / name))[0]
            ls.append(Layer(i + 1, name, str(d / name), 0, page.pixels, None, True))
        Ms = [np.array(s["matrix"]) for s in truth["sections"]]
        return ls[0], ls[1], np.linalg.inv(Ms[1]) @ Ms[0], truth
    from tests.fixtures import make_drawing, make_sections
    dr = make_drawing(3000, 2000, seed=3)
    secs = make_sections(dr, "lr", overlap=0.25, angles=(0.0, 0.8), shifts=[(0, 0), (0, 0)], border_px=60)
    ls = [Layer(i + 1, f"section_{i + 1}", "", 0, s.image, None, True) for i, s in enumerate(secs)]
    return ls[0], ls[1], np.linalg.inv(secs[1].matrix) @ secs[0].matrix, None


def main():
    app = QApplication.instance() or QApplication([])
    apply_theme(app, "dark" if "dark" in sys.argv else "light")  # --theme dark|light
    t, m, A, _ = _layers()
    w = MatchView()
    w.resize(1200, 760)
    w.set_layers(t, m)
    rough = A.copy()
    rough[:2, 2] += (14, -9)                      # a rough placement, like the canvas would give
    w.set_initial_relation(rough)
    w.show()
    app.processEvents()
    w.zoom_to_overlap()
    app.processEvents()
    tv, mvw = w.pane("target"), w.pane("moving")
    # candidate features: strongest corners in the target's overlap strip
    import cv2
    x0, y0, x1, y1 = t.crop
    strip = t.image()[int(y0):int(y1), int(x1 - 0.18 * (x1 - x0)):int(x1) - 100]
    cs = cv2.goodFeaturesToTrack(255 - strip, 300, 0.05, 60, blockSize=9).reshape(-1, 2)
    cs[:, 0] += int(x1 - 0.18 * (x1 - x0))
    cs[:, 1] += int(y0)
    picks = []
    for c in cs[np.argsort(cs[:, 1])]:
        tp = np.array([c[0] + 0.5, c[1] + 0.5])
        mp = (A @ np.array([tp[0], tp[1], 1.0]))[:2]
        r = align.refine_point(t.image(), tp, m.base_image(), mp + (2, 2), ref_to_mov=A, search_radius=20)
        if r is None or np.hypot(*(np.array(r[0]) - mp)) > 0.5:
            continue
        if all(np.hypot(*(tp - q[0])) > 0.10 * (y1 - y0) for q in picks):
            picks.append((tp, mp))
        if len(picks) == 3:
            break
    z = 3.0
    for tp, mp in picks[:2]:
        tv.set_view(QPointF(*tp), z)
        mvw.set_view(QPointF(*mp), z)
        for view, p, off in ((tv, tp, (0, 0)), (mvw, mp, (2, -2))):
            pos = view.scene_to_view(QPointF(p[0] + off[0], p[1] + off[1])).toPoint()
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
    # third pair: pending on the target, moving pane auto-centred on the prediction (ghost shown)
    tp, mp = picks[2]
    tv.set_view(QPointF(*tp), z)
    pos = tv.scene_to_view(QPointF(*tp)).toPoint()
    QTest.mouseClick(tv.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
    QTest.qWait(300)
    mid_t = np.mean([p[0] for p in picks], axis=0)
    mid_m = np.mean([p[1] for p in picks], axis=0)
    zz = 0.45
    tv.set_view(QPointF(*mid_t), zz)
    mvw.set_view(QPointF(*mid_m), zz)
    QApplication.sendEvent(tv.viewport(), QEvent(QEvent.Type.Leave))
    # loupe in the moving pane, just beside the predicted spot of pair 3
    c = mvw.scene_to_view(QPointF(*(mp + np.array([-5.0, 4.0])))).toPoint()
    QTest.mouseMove(mvw.viewport(), c + QPoint(-30, 24))
    QTest.mouseMove(mvw.viewport(), c)
    app.processEvents()
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    w.grab().save(str(out / "match_view.png"))
    print("saved", out / "match_view.png", "pairs", len(w.pairs()[0]), "pending", w.has_pending())


if __name__ == "__main__":
    main()
