"""Write realistic sample input sets to <project>/samples/ (G4 TIFF @ 400 dpi + truth.json each).

Run:  .venv\\Scripts\\python.exe tests\\make_samples.py [name ...]
truth.json: per file the 3x3 matrix mapping section image coords -> drawing coords (Qt pixel
convention, see DESIGN.md), plus the generation parameters.
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tests.fixtures import make_drawing, make_sections, write_tiff  # noqa: E402

SAMPLES = {
    "two_halves": dict(size=(9000, 6000), seed=11, layout="lr", overlap=0.18, angles=(0.0, 0.9), border_px=120),
    "scale_diff": dict(size=(9000, 6000), seed=12, layout="lr", overlap=0.18, angles=(0.3, -0.6),
                       scales=(1.0, 1.006), border_px=100),
    "three_strips": dict(size=(12000, 5000), seed=13, layout="lr3", overlap=0.15, angles=(0.4, -0.5, 0.9),
                         border_px=100),
    "negative_sideways": dict(size=(9000, 6000), seed=14, layout="tb", overlap=0.18, angles=(0.2, -0.4),
                              negative=(True, False), quarter_turns=(0, 1), border_px=110),
    "big": dict(size=(18000, 12000), seed=15, layout="lr", overlap=0.15, angles=(0.0, 0.7), border_px=150),
}


def build(name: str) -> None:
    cfg = dict(SAMPLES[name])
    w, h = cfg.pop("size")
    seed = cfg.pop("seed")
    t0 = time.time()
    drawing = make_drawing(w, h, seed)
    secs = make_sections(drawing, seed=seed, **cfg)
    out = os.path.join(ROOT, "samples", name)
    os.makedirs(out, exist_ok=True)
    truth = {"drawing_size": [w, h], "dpi": [400, 400], "params": {k: v for k, v in cfg.items()},
             "convention": "matrix maps section image coords -> drawing coords, Qt pixel centres at +0.5",
             "sections": []}
    for i, s in enumerate(secs, 1):
        fn = f"section_{i}.tif"
        write_tiff(os.path.join(out, fn), s.image, dpi=(400, 400), bilevel=True)
        truth["sections"].append({
            "file": fn, "size": [int(s.image.shape[1]), int(s.image.shape[0])],
            "matrix": s.matrix.tolist(), "region": list(s.region), "angle_deg": s.angle, "scale": s.scale,
            "border_px": s.border_px, "negative": s.negative, "quarter_turns_ccw": s.quarter_turns,
        })
    with open(os.path.join(out, "truth.json"), "w") as f:
        json.dump(truth, f, indent=2)
    print(f"{name}: {len(secs)} files, drawing {w}x{h}, {time.time() - t0:.1f} s -> {out}")


if __name__ == "__main__":
    for n in (sys.argv[1:] or list(SAMPLES)):
        build(n)
