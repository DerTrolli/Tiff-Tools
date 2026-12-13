# CLAUDE.md – notes for agents working on TIFF Tools

Read README.md first: it covers the three tools, project layout, build and versioning.
This file holds the rules and the knowledge that are not visible from the code alone.

## Who it is for

- The users are older German colleagues who scan and archive technical drawings from microfilm.
- German UI and the light theme are the defaults. Everything must be usable without a manual.
- The owner wants **full automation**: drop in files, and the app works out which files belong together,
  aligns them and saves them. Manual tools (match points, editing regions) are only for fixing what automation got wrong.

## Workflow

- Work directly on `main` and push there; there is no PR process.
- Before every push, run the full test suite. It must be green (GitHub Actions also runs it on Windows for every push):
  `QT_QPA_PLATFORM=offscreen python -m pytest -q` (Linux) or `.venv\Scripts\python -m pytest -q` (Windows).
- Keep commits focused and describe them in plain words.
- **Releases**: any change that ends up in a new exe bumps `__version__` in `tiffmerger/version.py`
  and gets a German entry at the top of `CHANGELOG.md`; `tests/test_version.py` checks that the two match.
  - bug fixes only → patch (1.0.0 → 1.0.1)
  - new features or medium changes → minor (→ 1.1.0)
  - several larger additions or reworks → major (→ 2.0.0)
  - If unsure whether something is medium or large, ask the owner.
- **The exe can only be built on Windows** (`build.ps1`: PyInstaller + the .NET Framework `csc.exe`).
  A cloud/Linux session changes code and tests only. The owner builds the exe locally.
  Modules imported dynamically (`tiffmerger.i18n.de_*`, the tool windows) must be listed as hidden imports
  in `build.ps1`; a new data file or package must be added there too (`--add-data`, `--collect-all`).

## Privacy: hard rules

- Never commit real scans, customer drawings, drawing numbers from real projects, network paths,
  or personal names/e-mails. Real test data stays outside the repository (`.gitignore` blocks `*.tif`/`*.pdf`
  outside `samples/`).
- Tests use synthetic drawings only (`tests/fixtures.py`, `tests/make_samples.py`).
  `test_real_scans_flexible` runs only when `TIFFTOOLS_REAL_SCANS` points to a local folder of real scans.
- The Troll-IT logo (`assets/trollit_logo.png`) belongs to the owner's business. Don't alter or reuse it elsewhere.

## Code conventions

- `tiffmerger/core/` stays Qt-free (numpy, OpenCV, Pillow, pypdfium2). UI lives in `tiffmerger/ui/` (PySide6).
- Images are `uint8` arrays `img[y, x]`, 0 = black ink, 255 = white paper. Rects are `(x0, y0, x1, y1)` with x1/y1 exclusive.
- All user-visible text goes through `tr("English text")`. The German translation goes into
  `tiffmerger/i18n/de_main.py` (or `de_views` / `de_convert` / `de_split` for those areas),
  appended before the final `}`. German text is longer: check that buttons and labels still fit.
- **Dialogs**: never compare `box.clickedButton()` to the buttons you added. With the theme's button-width
  fix active, PySide returns a different wrapper object and the comparison is always false
  (this broke the batch dialog once). Use `widgets.exec_choice(box, {...})`.
- `ui/start_window.Controller` owns one top-level window at a time. Tools emit `homeRequested` to return
  to the start screen.
- Long work runs in `ui/workers.Job` threads behind the busy overlay (`_run_busy`); never block the UI thread.
- PDF input goes through `core/imaging.load_tiff` (dispatches to `load_pdf`). A scanned PDF page
  (one full-page image) is taken unresampled; other pages render at 300 dpi.

## Domain knowledge (learned on real scans; don't regress these)

- **Merge tool**: real scans are 200 dpi, 1-bit, CCITT G4, about 9000 × 6600 px, filmed in 2–4 overlapping sections
  with names like `<drawing>_01.TIF … _04.TIF` or `<drawing>T1/T2.TIF`.
  - **Grouping**: `core/batch.group_by_name` is reliable. Content grouping wrongly merges near-identical
    variants of a drawing, so it is only a fallback for files whose names can't be paired.
  - **Alignment**: `align.auto_align` (NCC peaks → ECC → corner matching → RANSAC; line-based rotation fix),
    then a maximum spanning tree over all pairs (`workers.auto_align_chain_job`), then `refine_flexible`
    corrects film distortion at the joints.
  - **Overlap**: the default mode is "fill" (seam plus only *missing* ink from the other scan). The owner explicitly does
    not want overlapping lines or text to become thicker.
- **Split tool**:
  - Finds drawings by whitespace clusters and frames.
  - Sheets ruled into fields (several detail drawings, each with its own title block) are cut along lines
    that cross the whole field. Such a grid is accepted only when the fields are sheet-shaped (aspect 0.4–2.5)
    and mostly the same size; long lines across single drawings (rails, revision rows) caused false cuts before.
  - "Straighten" traces each frame side and remaps it to a rectangle (Coons patch). With fewer than 3 sides found,
    the drawing is cut unchanged.

## Ideas not done yet

From earlier research, roughly in order of value:
- shape-aware despeckling and gap bridging
- making lines meet cleanly at seams (1D profiles)
- dense DIS optical flow samples feeding the flexible warp
- a pose graph for 3–4 sections
