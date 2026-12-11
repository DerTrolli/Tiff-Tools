"""Project / layer model (Qt-free).

A *layer* is one scanned section. Its pixels go through a small, non-destructive pipeline:

    loaded page --quarter turns--> --invert--> base image --flex warp--> image

`crop` is a rect in `image` coords and `matrix` maps `image` coords -> world.
See DESIGN.md for all coordinate conventions.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import geometry as G

Rect = tuple[float, float, float, float]

OVERLAP_MODES = ("darken", "seam", "fill", "top")


@dataclass
class MatchSet:
    """Point pairs used to align a layer: src in the moving layer's *base* image coords,
    dst in the target layer's *image* coords."""
    target_id: int
    src: list[tuple[float, float]] = field(default_factory=list)
    dst: list[tuple[float, float]] = field(default_factory=list)
    model: str = "rigid"

    def to_json(self) -> dict:
        return {"target_id": self.target_id, "src": [list(p) for p in self.src],
                "dst": [list(p) for p in self.dst], "model": self.model}

    @staticmethod
    def from_json(d: dict) -> "MatchSet":
        return MatchSet(int(d["target_id"]), [tuple(p) for p in d["src"]],
                        [tuple(p) for p in d["dst"]], d.get("model", "rigid"))


@dataclass
class LayerState:
    """Everything about a layer that an undo step needs to restore (no pixels)."""
    name: str
    quarter_turns: int
    inverted: bool
    crop: Rect
    matrix: np.ndarray
    flex: object | None  # align.FlexWarp
    match: MatchSet | None
    visible: bool
    opacity: float


class Layer:
    def __init__(self, layer_id: int, name: str, path: str, page: int, pixels: np.ndarray,
                 dpi: tuple[float, float] | None, bilevel: bool):
        self.id = layer_id
        self.name = name
        self.path = path
        self.page = page
        self.loaded = pixels
        self.dpi = dpi
        self.bilevel = bilevel
        self.quarter_turns = 0
        self.inverted = False
        self.flex = None
        self.match: MatchSet | None = None
        self.visible = True
        self.opacity = 1.0
        h, w = pixels.shape[:2]
        self.crop: Rect = (0.0, 0.0, float(w), float(h))
        self.matrix = G.identity()
        # caches
        self._base_key = None
        self._base = None
        self._image_key = None
        self._image = None
        self._pyramid = None
        self._pyramid_key = None

    # ------------------------------------------------------------------ pixels
    def base_key(self):
        return (self.quarter_turns % 4, bool(self.inverted))

    def image_key(self):
        return self.base_key() + (id(self.flex),)

    @property
    def pixel_revision(self):
        """Changes whenever the effective image pixels change (for UI caches)."""
        return self.image_key()

    def base_image(self) -> np.ndarray:
        key = self.base_key()
        if self._base_key != key or self._base is None:
            img = self.loaded
            k = key[0]
            if k:
                img = np.ascontiguousarray(np.rot90(img, -k))  # clockwise quarter turns
            if key[1]:
                img = 255 - img
            self._base = img
            self._base_key = key
        return self._base

    def image(self) -> np.ndarray:
        key = self.image_key()
        if self._image_key != key or self._image is None:
            base = self.base_image()
            if self.flex is not None:
                cached = getattr(self.flex, "_tm_cache", None)
                if cached is not None and cached[0] == self.base_key():
                    self._image = cached[1]
                else:
                    from .align import apply_flex_warp
                    self._image = apply_flex_warp(base, self.flex)
            else:
                self._image = base
            self._image_key = key
        return self._image

    def install_image(self, image: np.ndarray, pyramid: list[np.ndarray]) -> None:
        """Install precomputed pixels for the current pipeline state (e.g. a flex warp computed
        in a worker thread)."""
        key = self.image_key()
        self._image, self._image_key = image, key
        self._pyramid, self._pyramid_key = pyramid, key
        if self.flex is not None:
            try:
                self.flex._tm_cache = (self.base_key(), image, pyramid)
            except AttributeError:
                pass

    def base_pyramid(self) -> list[np.ndarray]:
        """Pyramid of the base image (before the flexible warp) – used by point matching."""
        if self.flex is None:
            return self.pyramid()
        key = ("base",) + self.base_key()
        if getattr(self, "_bpyr_key", None) != key:
            from .imaging import build_pyramid
            self._bpyr = build_pyramid(self.base_image())
            self._bpyr_key = key
        return self._bpyr

    def pyramid(self) -> list[np.ndarray]:
        key = self.image_key()
        if (self._pyramid_key != key or self._pyramid is None) and self.flex is not None:
            cached = getattr(self.flex, "_tm_cache", None)
            if cached is not None and cached[0] == self.base_key() and len(cached) > 2:
                self._image, self._image_key = cached[1], key
                self._pyramid, self._pyramid_key = cached[2], key
        if self._pyramid_key != key or self._pyramid is None:
            from .imaging import build_pyramid
            self._pyramid = build_pyramid(self.image())
            self._pyramid_key = key
        return self._pyramid

    def base_size(self) -> tuple[int, int]:
        h, w = self.loaded.shape[:2]
        return (h, w) if self.quarter_turns % 2 else (w, h)

    @property
    def width(self) -> int:
        return self.base_size()[0]

    @property
    def height(self) -> int:
        return self.base_size()[1]

    # ------------------------------------------------------------------ geometry
    def full_rect(self) -> Rect:
        w, h = self.base_size()
        return (0.0, 0.0, float(w), float(h))

    def crop_corners_world(self) -> np.ndarray:
        return G.apply(self.matrix, G.rect_corners(self.crop))

    def world_bounds(self) -> Rect:
        return G.bounds(self.crop_corners_world())

    def crop_center_image(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.crop
        return ((x0 + x1) / 2, (y0 + y1) / 2)

    def crop_center_world(self) -> tuple[float, float]:
        return G.apply_point(self.matrix, *self.crop_center_image())

    def world_scale(self) -> float:
        return G.linear_scale(self.matrix, self.crop_center_image())

    def translate_world(self, dx: float, dy: float) -> None:
        self.matrix = G.translate(dx, dy) @ self.matrix

    def rotate_world(self, deg: float, pivot: tuple[float, float]) -> None:
        self.matrix = G.rotate_about(deg, pivot[0], pivot[1]) @ self.matrix

    def set_angle(self, deg: float, pivot: tuple[float, float]) -> None:
        cur = G.decompose(self.matrix)["angle"]
        self.rotate_world(deg - cur, pivot)

    def angle(self) -> float:
        return G.decompose(self.matrix)["angle"]

    # ------------------------------------------------------------------ state
    def snapshot(self) -> LayerState:
        return LayerState(self.name, self.quarter_turns, self.inverted, tuple(self.crop),
                          self.matrix.copy(), self.flex, copy.deepcopy(self.match),
                          self.visible, self.opacity)

    def restore(self, s: LayerState) -> None:
        self.name = s.name
        self.quarter_turns = s.quarter_turns
        self.inverted = s.inverted
        self.crop = tuple(s.crop)
        self.matrix = s.matrix.copy()
        self.flex = s.flex
        self.match = copy.deepcopy(s.match)
        self.visible = s.visible
        self.opacity = s.opacity

    def is_bilevel_output(self) -> bool:
        return self.bilevel


def quarter_turn_matrix(k: int, w: int, h: int) -> np.ndarray:
    """Matrix mapping image coords of a (w x h) image to coords after k clockwise quarter
    turns (np.rot90(img, -k))."""
    k %= 4
    if k == 0:
        return G.identity()
    if k == 1:   # (x, y) -> (h - y, x)
        return np.array([[0, -1, h], [1, 0, 0], [0, 0, 1]], dtype=np.float64)
    if k == 2:   # (x, y) -> (w - x, h - y)
        return np.array([[-1, 0, w], [0, -1, h], [0, 0, 1]], dtype=np.float64)
    # k == 3:   (x, y) -> (y, w - x)
    return np.array([[0, 1, 0], [-1, 0, w], [0, 0, 1]], dtype=np.float64)


@dataclass
class ProjectState:
    layers: list            # list[Layer] (references, stacking order)
    layer_states: dict      # id -> LayerState
    base_id: int | None
    output_angle: float
    output_crop: Rect | None
    overlap: str
    bw: bool | None
    threshold: int
    out_dpi: float | None
    world_dpi: float | None = None
    clean_specks: bool = True
    despeckle: bool = False


class Project:
    def __init__(self):
        self.layers: list[Layer] = []     # stacking order: index 0 = bottom
        self.base_id: int | None = None
        self.output_angle = 0.0
        self.output_crop: Rect | None = None   # None = fit to sheets
        self.overlap = "fill"
        self.bw: bool | None = None          # None = auto (B/W when all inputs bilevel)
        self.threshold = 128
        self.out_dpi: float | None = None    # None = base sheet DPI
        self.world_dpi: float | None = None   # DPI of world pixels (set by the first sheet)
        self.clean_specks = True             # drop specks only one scan has (in overlaps)
        self.despeckle = False               # drop tiny isolated dots everywhere
        self._next_id = 1

    # ------------------------------------------------------------------ layers
    def new_id(self) -> int:
        i = self._next_id
        self._next_id += 1
        return i

    def layer(self, layer_id: int | None) -> Layer | None:
        for l in self.layers:
            if l.id == layer_id:
                return l
        return None

    def base(self) -> Layer | None:
        b = self.layer(self.base_id)
        if b is None and self.layers:
            self.base_id = self.layers[0].id
            b = self.layers[0]
        return b

    def visible_layers(self) -> list[Layer]:
        return [l for l in self.layers if l.visible]

    def add_layer(self, layer: Layer, place: bool = True) -> None:
        if place:
            self._initial_placement(layer)
        self.layers.append(layer)
        if self.base_id is None:
            self.base_id = layer.id

    def _initial_placement(self, layer: Layer) -> None:
        if self.world_dpi is None and layer.dpi and layer.dpi[0] > 0:
            self.world_dpi = float(layer.dpi[0])
        s = 1.0
        if self.world_dpi and layer.dpi and layer.dpi[0] > 0:
            s = self.world_dpi / layer.dpi[0]
            if abs(s - 1.0) < 1e-6:
                s = 1.0
        x0, y0, x1, y1 = layer.crop
        if not self.layers:
            layer.matrix = G.scale(s) @ G.translate(-x0, -y0)
            return
        wb = self.world_bounds(visible_only=False)
        gap = 0.04 * max(wb[2] - wb[0], wb[3] - wb[1])
        layer.matrix = G.translate(wb[2] + gap, wb[1]) @ G.scale(s) @ G.translate(-x0, -y0)

    def remove_layer(self, layer_id: int) -> None:
        self.layers = [l for l in self.layers if l.id != layer_id]
        if self.base_id == layer_id:
            self.base_id = self.layers[0].id if self.layers else None
        for l in self.layers:
            if l.match is not None and l.match.target_id == layer_id:
                l.match = None

    def rotate_layer_quarter(self, layer: Layer, k: int) -> None:
        """Rotate a sheet's pixels by k clockwise quarter turns, keeping its crop, point
        pairs and world position consistent. Drops a flexible warp (must be re-applied)."""
        w, h = layer.base_size()
        R = quarter_turn_matrix(k, w, h)
        center_world = layer.crop_center_world()
        layer.crop = _rect_through(R, layer.crop)
        if layer.match is not None:
            layer.match.src = [tuple(p) for p in G.apply(R, layer.match.src)] if layer.match.src else []
        for other in self.layers:
            if other.match is not None and other.match.target_id == layer.id and other.match.dst:
                other.match.dst = [tuple(p) for p in G.apply(R, other.match.dst)]
        layer.quarter_turns = (layer.quarter_turns + k) % 4
        layer.flex = None
        # keep orientation of the world placement (so the sheet *appears* rotated), keep centre
        lin = layer.matrix.copy()
        lin[0, 2] = lin[1, 2] = 0.0
        c_img = layer.crop_center_image()
        c_lin = G.apply_point(lin, *c_img)
        layer.matrix = G.translate(center_world[0] - c_lin[0], center_world[1] - c_lin[1]) @ lin

    # ------------------------------------------------------------------ frames
    def output_frame(self) -> np.ndarray:
        """F: world -> output frame."""
        return G.rotate(self.output_angle)

    def world_bounds(self, visible_only: bool = True) -> Rect:
        ls = self.visible_layers() if visible_only else self.layers
        r = G.union(l.world_bounds() for l in ls)
        return r if r is not None else (0.0, 0.0, 1.0, 1.0)

    def fit_rect(self) -> Rect:
        """Bounds of all visible sheets in output-frame coords (integer-aligned)."""
        F = self.output_frame()
        rects = [G.bounds(G.apply(F, l.crop_corners_world())) for l in self.visible_layers()]
        r = G.union(rects)
        if r is None:
            return (0.0, 0.0, 1.0, 1.0)
        return (math.floor(r[0]), math.floor(r[1]), math.ceil(r[2]), math.ceil(r[3]))

    def output_rect(self) -> Rect:
        return self.output_crop if self.output_crop is not None else self.fit_rect()

    def set_output_angle(self, deg: float) -> None:
        """Rotate the drawing under the (fixed-size) crop frame, keeping the frame centred on
        the same world point."""
        if self.output_crop is not None:
            x0, y0, x1, y1 = self.output_crop
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            wc = G.apply_point(G.invert(self.output_frame()), cx, cy)
            self.output_angle = deg
            ncx, ncy = G.apply_point(self.output_frame(), *wc)
            hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
            self.output_crop = (ncx - hw, ncy - hh, ncx + hw, ncy + hh)
        else:
            self.output_angle = deg

    def effective_bw(self) -> bool:
        if self.bw is not None:
            return self.bw
        vis = self.visible_layers()
        return bool(vis) and all(l.bilevel for l in vis)

    def world_dpi_or_default(self) -> float:
        """DPI of world/output pixels at scale 1 (scan resolution); 200 if unknown."""
        if self.world_dpi:
            return float(self.world_dpi)
        b = self.base()
        if b is not None and b.dpi:
            return float(b.dpi[0])
        return 200.0

    def effective_dpi(self) -> float:
        """Resolution written to the exported file (user override or scan resolution)."""
        return float(self.out_dpi) if self.out_dpi else self.world_dpi_or_default()

    def layer_to_output(self, layer: Layer, rect: Rect | None = None) -> np.ndarray:
        r = rect if rect is not None else self.output_rect()
        return G.translate(-r[0], -r[1]) @ self.output_frame() @ layer.matrix

    # ------------------------------------------------------------------ undo support
    def snapshot(self) -> ProjectState:
        return ProjectState(list(self.layers), {l.id: l.snapshot() for l in self.layers},
                            self.base_id, self.output_angle,
                            None if self.output_crop is None else tuple(self.output_crop),
                            self.overlap, self.bw, self.threshold, self.out_dpi,
                            self.world_dpi, self.clean_specks, self.despeckle)

    def restore(self, s: ProjectState) -> None:
        self.layers = list(s.layers)
        for l in self.layers:
            st = s.layer_states.get(l.id)
            if st is not None:
                l.restore(st)
        self.base_id = s.base_id
        self.output_angle = s.output_angle
        self.output_crop = None if s.output_crop is None else tuple(s.output_crop)
        self.overlap = s.overlap
        self.bw = s.bw
        self.threshold = s.threshold
        self.out_dpi = s.out_dpi
        self.world_dpi = s.world_dpi
        self.clean_specks = s.clean_specks
        self.despeckle = s.despeckle

    # ------------------------------------------------------------------ persistence
    def to_json(self) -> dict:
        def flex_json(f):
            return None if f is None else f.to_json()
        return {
            "version": 1,
            "base_id": self.base_id,
            "output_angle": self.output_angle,
            "output_crop": None if self.output_crop is None else list(self.output_crop),
            "overlap": self.overlap,
            "bw": self.bw,
            "threshold": self.threshold,
            "out_dpi": self.out_dpi,
            "world_dpi": self.world_dpi,
            "clean_specks": self.clean_specks,
            "despeckle": self.despeckle,
            "layers": [{
                "id": l.id, "name": l.name, "path": l.path, "page": l.page,
                "quarter_turns": l.quarter_turns, "inverted": l.inverted,
                "crop": list(l.crop), "matrix": G.to_list(l.matrix),
                "flex": flex_json(l.flex),
                "match": None if l.match is None else l.match.to_json(),
                "visible": l.visible, "opacity": l.opacity,
            } for l in self.layers],
        }

    @staticmethod
    def from_json(d: dict, load_page: Callable[[str, int], tuple]) -> "Project":
        """load_page(path, page) -> (pixels, dpi, bilevel). Layers whose file can't be loaded
        are skipped (caller can report)."""
        p = Project()
        for ld in d.get("layers", []):
            pixels, dpi, bilevel = load_page(ld["path"], int(ld.get("page", 0)))
            l = Layer(int(ld["id"]), ld["name"], ld["path"], int(ld.get("page", 0)), pixels, dpi, bilevel)
            l.quarter_turns = int(ld.get("quarter_turns", 0))
            l.inverted = bool(ld.get("inverted", False))
            l.crop = tuple(float(v) for v in ld["crop"])
            l.matrix = G.from_list(ld["matrix"])
            if ld.get("flex"):
                from .align import FlexWarp
                l.flex = FlexWarp.from_json(ld["flex"])
            if ld.get("match"):
                l.match = MatchSet.from_json(ld["match"])
            l.visible = bool(ld.get("visible", True))
            l.opacity = float(ld.get("opacity", 1.0))
            p.layers.append(l)
            p._next_id = max(p._next_id, l.id + 1)
        p.base_id = d.get("base_id")
        if p.layer(p.base_id) is None:
            p.base_id = p.layers[0].id if p.layers else None
        p.output_angle = float(d.get("output_angle", 0.0))
        oc = d.get("output_crop")
        p.output_crop = None if oc is None else tuple(float(v) for v in oc)
        p.overlap = d.get("overlap", "seam")
        p.bw = d.get("bw")
        p.threshold = int(d.get("threshold", 128))
        p.out_dpi = d.get("out_dpi")
        p.world_dpi = d.get("world_dpi")
        p.clean_specks = bool(d.get("clean_specks", True))
        p.despeckle = bool(d.get("despeckle", False))
        return p


def _rect_through(m: np.ndarray, r: Rect) -> Rect:
    return G.bounds(G.apply(m, G.rect_corners(r)))
