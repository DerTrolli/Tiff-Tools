"""Offscreen render of SheetsPanel + DropZone. Run: python tools/panel_demo.py"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget  # noqa: E402

from tiffmerger.core.model import Layer, Project  # noqa: E402
from tiffmerger.ui.sheets_panel import DropHost, SheetsPanel  # noqa: E402
from tiffmerger.ui.theme import COLORS, apply_theme  # noqa: E402


def drawing(w, h, seed):
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 255, np.uint8)
    cv2.rectangle(img, (w // 12, h // 12), (w - w // 12, h - h // 12), 0, max(2, w // 200))
    for _ in range(14):
        p = rng.integers(0, [w, h], 2)
        q = rng.integers(0, [w, h], 2)
        cv2.line(img, tuple(int(v) for v in p), tuple(int(v) for v in q), 0, max(1, w // 300))
    return img


def make_project():
    p = Project()
    specs = [("drawing_A.tif", 4200, 3000, True), ("drawing_B_section_with_a_long_name.tif", 3000, 4200, True),
             ("drawing_C.tif", 3600, 2400, False)]
    for i, (n, w, h, bl) in enumerate(specs, 1):
        p.add_layer(Layer(i, n, f"C:/scans/{n}", 0, drawing(w, h, i), (400.0, 400.0), bl))
    p.layer(2).visible = False
    p.layer(3).inverted = True
    p.layer(3).quarter_turns = 1
    return p


def main():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    out = ROOT / "assets"
    proj = make_project()

    host = QWidget()
    host.setObjectName("H"); host.setStyleSheet(f"QWidget#H{{background:{COLORS['bg']};}}")
    host.resize(300, 520)
    lay = QHBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    panel = SheetsPanel()
    panel.set_project(proj)
    panel.set_selected(1)
    lay.addWidget(panel)
    host.show()
    app.processEvents()
    host.grab().save(str(out / "sheets_panel.png"))

    dh = DropHost()
    dh.setObjectName("H"); dh.setStyleSheet(f"QWidget#H{{background:{COLORS['canvas_bg']};}}")
    dh.resize(900, 560)
    dh.set_drag_active(True)
    dh.show()
    app.processEvents()
    dh.grab().save(str(out / "drop_zone.png"))
    print("saved")


if __name__ == "__main__":
    main()
