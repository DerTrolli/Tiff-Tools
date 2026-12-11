# TIFF Merger – UX & Architecture Spec (v2)

Purpose: stitch microfiche/microfilm scans of oversize technical drawings that were filmed
in 2+ overlapping sections (left/right, top/bottom, 2×2…). Inputs are usually large
(10k–25k px per side) bilevel CCITT G4 TIFFs with DPI tags, sometimes 8-bit grayscale,
sometimes negative polarity, often with black film borders, sometimes scanned sideways.
Sections are slightly rotated relative to each other, may differ in scale by ~0.3–1 %, and
may carry slight keystone / film distortion.

Deliverable: one Windows `.exe` (self-extracting launcher that caches the app in
%LOCALAPPDATA% so repeat starts are fast), dark modern UI, learnable without a manual.

Stack: Python 3.13, PySide6 (QtWidgets/QtGui/QtSvg), numpy, Pillow (TIFF/PDF I/O),
OpenCV headless (warp, resize, template matching, feature matching, remap).

---------------------------------------------------------------------------------------------
## 1. Workflow (UX)

Header stepper (non-linear, click any step): `① Import  ② Crop  ③ Align  ④ Finish  ⑤ Export`

### Window layout
```
┌ Header (52px): logo+name | stepper (centered) | Undo Redo | ? (shortcuts sheet)        ┐
├ Sheets panel (260px) ┬ Canvas (flex)                              ┬ Inspector (310px) ┤
│ thumbnail cards      │  floating tool palette (top-left, per step)│ step-specific     │
│ name, size, DPI      │  floating zoom bar (bottom-center)         │ controls          │
│ eye · ⋯ menu         │  hint strip (bottom-left, contextual)      │ primary "Next →"  │
│ "Base" badge         │                                            │ button at bottom  │
│ [+ Add sheets]       │                                            │                   │
├ Status bar: cursor x/y (px) · zoom % · transient messages                              ┤
```
* Drag & drop TIFFs anywhere → added as sheets; multi-page TIFF → one sheet per page.
  Ctrl+O and "+ Add sheets" also work. Loading in a background thread with progress.
* First sheet = **Base** (badge). Base does not move during alignment (other sheets are
  aligned to it). "Make base" in the card's ⋯ menu. Card ⋯ menu: Make base, Rotate 90°
  left/right, Invert (negative film), Remove.
* Stacking order is only relevant for overlap mode "Top sheet covers"; list order is shown
  but drag-reorder is the only stacking UI.
* Canvas: wheel = zoom at cursor, middle-drag / Space+drag / Hand tool = pan,
  zoom bar has −, %, +, Fit, 1:1. Every keyboard action also has a visible control.
* Undo/Redo covers every edit. Close with un-exported work → confirm.
* Contextual hint strip always says what mouse/keys do right now.
* **Autosave**: project state (paths + all parameters, JSON) autosaved to
  %LOCALAPPDATA%\TIFF Merger\autosave.json; on start, offer "Restore previous session?".
* Splash screen while starting.

### ① Import
* Empty state: big centered drop card (icon, "Drop TIFF scans here", "or Browse…",
  "TIFF · multi-page · CCITT G4 / LZW · black & white or grayscale").
* On load, per sheet automatically: **polarity check** (mostly-dark image → invert, with a
  notice), **auto-trim of dark film border** → proposed crop (notice "Film borders trimmed –
  review in Crop"). DPI mismatch → initial scale normalised to the base sheet's DPI (notice).
* Sheets laid out left→right in load order with a gap (order doesn't matter: point matching
  places them). Inspector: per-sheet size/DPI/bit-depth, notices, "Next: Crop →".

### ② Crop (per sheet)
* Canvas shows **only the selected sheet**, fit-to-view, Prev/Next sheet buttons.
* Crop rectangle with 8 handles, outside dimmed, drag inside to move. Size readout.
* Buttons: Auto-trim film border (this sheet / all sheets), Reset crop, Rotate 90° ⟲ ⟳,
  Invert. Hint: "Crop away film borders and markings – anything inside the crop can cover
  the other sheet where they overlap."

### ③ Align
Canvas shows all sheets placed. Entering Align, the inspector's **primary action is
"Match points"** (big button) and a secondary **"Try automatic"** button; manual
move/rotate is the "Fine-tune" section below.
* **Moving sheet** = selected sheet (cannot be Base). **Target** = the sheet it overlaps
  most (dropdown; default previous sheet if no overlap yet).
* View: **Color overlay** (Target cyan, Moving red, multiplied → aligned lines turn black,
  misalignment shows red/cyan fringes; other sheets grey) or **Normal**. Segmented control.
* Fine-tune tools (floating palette): Move (drag) · Rotate (drag around pivot) ·
  Set pivot (click) · Hand. Pivot default = centre of the moving sheet's overlap with the
  target (else its centre), shown as a crosshair.
  Inspector: X, Y (px), Rotation ° (3 decimals) with step buttons −0.1 −0.01 +0.01 +0.1,
  Reset. Keys: arrows 1 px (Shift 10 px), `[` `]` 0.01° (Shift 0.1°).
* **Try automatic**: feature matching on downsampled images (moving vs target), RANSAC.
  Honest verdict: "Aligned automatically – check the overlay" or "Couldn't find a reliable
  match – use Match points". Undoable.
* **Match points** – canvas becomes a split view:
  * Left pane = Target, right pane = Moving, each sheet-local (unrotated), independently
    zoom/pan. On open, both panes zoom to the likely overlap edge (the edges that face each
    other in the current layout).
  * Click left then right → pair 1 (numbered, colored markers; draggable; right-click
    deletes). After pair 1, when you click on one side the other pane **auto-centres on the
    predicted spot**.
  * **Loupe**: ~180 px circle, 6× from full-res pixels, crosshair, follows cursor.
  * **Snap** (default on): a click on the right is refined by template matching around the
    prediction; the marker shows a short line from the click to the snapped spot; hold Alt
    while clicking to place exactly (no snap). Low-confidence snaps are rejected silently
    (click position kept).
  * **Correction** dropdown (what the points are allowed to fix):
    `Standard (rotate + move)` 2+ pts · `+ Size` 2+ pts · `Distortion (perspective)` 4+ pts ·
    `Flexible (bend to fit)` 5+ pts – local correction that fades out away from the points.
  * Plain verdict after each pair: "Excellent fit (0.4 px)" / "Good fit" / "Points
    disagree – check pair 3" (worst residual) / "Sections differ in size by 0.6 % –
    switch to + Size?" (button). Details expander: table of pairs with residual px, RMS,
    rotation, scale. Tip text: "Spread points far apart along the overlap."
  * "Apply alignment" → back to canvas in Color overlay. Esc = leave without applying.

### ④ Finish
* Canvas shows the **actual export render** (same compose function, rendered for the
  visible area at screen resolution, incl. B/W threshold) rotated by the output angle, under
  an axis-aligned crop frame ("straighten" metaphor: image rotates under a fixed frame).
* Inspector: Rotate whole drawing (spinbox 0.01°, step buttons, ±90°), **Straighten**
  tool (draw a line along an edge that should be horizontal/vertical), crop size readout,
  "Fit to sheets", "Trim to content" (ignores speckle), Overlap:
  **Darken** (recommended – keeps all lines) · **Seam** (each pixel from the sheet whose
  crop it is deepest inside – cut runs down the middle of the overlap, no doubled lines) ·
  Top sheet covers (Advanced).

### ⑤ Export
* Preview thumbnail (compose pipeline). Format: **TIFF** (CCITT G4 when B/W, else LZW) ·
  **PDF**. Color: **Black & white** (threshold slider; default when all inputs bilevel) /
  Grayscale. DPI (pre-filled from Base). Output size px + mm + "≈ A0". Estimated file size.
* "Export…" → save dialog (default `<base name>_merged.tif` next to the source) → progress
  (background, cancellable) → toast "Saved · Open folder". Then "Start next drawing" button.

### Advanced (collapsed expander in relevant inspectors)
Lock/unlock base, Top-sheet-covers overlap mode, manual scale %.

---------------------------------------------------------------------------------------------
## 2. Architecture

```
tiffmerger/
  __main__.py            entry: python -m tiffmerger
  core/                  (Qt-free, unit-tested)
    geometry.py          3x3 homogeneous matrix helpers
    model.py             Layer, Project + transform math + JSON (de)serialisation
    imaging.py           load_tiff, build_pyramid, detect_negative, auto_trim_border,
                         content_bbox, save_output
    align.py             fit_transform (rigid/similarity/affine/perspective + residuals),
                         refine_point (template match), auto_align, flexible warp field
    compose.py           compose(...) – single renderer for Finish preview + export
  ui/
    theme.py, icons.py   QSS, palette, SVG icons, dark title bar
    canvas.py            CanvasView, LayerItem (LOD painting), CropOverlay, PivotItem,
                         LineTool, CompositePreviewItem
    match_view.py        split view + loupe for point pairs
    sheets_panel.py      sheet card list
    inspector.py         per-step inspector pages
    commands.py          QUndoCommands
    workers.py           QThread workers (load, export, auto-align, preview)
    main_window.py       wiring
launcher/                C# self-extracting cached launcher (compiled with csc.exe)
tests/
```

### Coordinate conventions (MUST be followed everywhere)
* All geometry is in **full-resolution pixels**, continuous coordinates, **Qt convention**:
  pixel (row i, col j) covers [j, j+1) × [i, i+1); its centre is (j+0.5, i+0.5).
  OpenCV calls convert at the boundary: `M_cv = T(-0.5) · M_qt · T(+0.5)` (for a matrix
  mapping qt-coords→qt-coords); a point p_cv = p_qt − 0.5.
* Points are (x, y). Arrays are `img[y, x]`, `uint8`, 0 = black ink, 255 = white paper.
* Matrices are 3×3 float64 numpy arrays acting on column vectors [x, y, 1]ᵀ (projective
  allowed; affine when last row = [0,0,1]).
* Layer `image` = effective source pixels (loaded page → quarter turns → invert → flexible
  warp). `crop` = (x0,y0,x1,y1) in `image` coords. `matrix` maps `image` coords → world.
  Crop never changes `matrix`.
* Rotation angles are degrees, positive = clockwise on screen (y down) = `QTransform.rotate`.
  `rot(a) = [[cos a, -sin a, 0], [sin a, cos a, 0], [0,0,1]]` (this is clockwise on screen
  because y points down).
* Output frame: `F = rot(output_angle)` maps world → output frame; `output_crop`
  (x0,y0,x1,y1) axis-aligned in output-frame coords. Output pixel o ↔ output-frame point
  o + (x0,y0). Source → output: `O = T(-x0,-y0) · F · layer.matrix`.
* UI canvas scene **is** the output frame: LayerItems are children of a world group whose
  transform is F.
* Pyramid level k has size ceil(W/2^k) × ceil(H/2^k); level-k pixel coords × 2^k = level-0
  coords (so `M_level_k = M · S(2^k)`).

### Compositing (compose.py)
* Background white. Layers warped with white border (`borderValue=255`), masked to crop.
* Modes: `darken` = per-pixel min · `seam` = per pixel choose the covering layer whose crop
  edge is farthest (distance computed analytically in source coords) · `top` = painter's
  order with coverage masks.
* Rendered in horizontal strips (≤ 2048 rows) → no 32767 px limits, progress + cancel.
* `scale < 1` renders use the pyramid level just finer than needed (no aliasing of thin lines).
* B/W output: threshold the grayscale render; saved as mode "1" with CCITT G4.
