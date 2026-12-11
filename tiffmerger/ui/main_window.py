"""Main window: wires the canvas, match view, sheets panel and inspector to the project."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback

import numpy as np
import time

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QKeySequence, QUndoStack
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit, QApplication, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QMainWindow, QMessageBox, QStackedLayout, QStackedWidget,
                               QToolButton, QVBoxLayout, QWidget)

from ..core import align, compose
from ..core import geometry as G
from ..core import batch as batchmod
from ..core.model import MatchSet, Project
from .batch_bar import BatchBar
from .canvas import CanvasView
from .commands import SnapshotCommand
from .icons import app_icon, icon, logo_pixmap, pixmap
from .inspector import AlignPage, CropPage, ExportPage, FinishPage, ImportPage, MatchPage
from .match_view import MatchView
from .qtutil import gray_qimage
from .sheets_panel import DropHost, SheetsPanel
from .theme import COLORS, make_step_button, set_dark_titlebar, set_step_state
from ..i18n import num, signed, tr, tr_core
from .widgets import BusyOverlay, Toast, exec_choice, fmt_int
from .workers import (Job, auto_align_chain_job, auto_align_job, export_job, flex_job, load_files_job, load_page,
                      preview_job)

STEPS = ["import", "align", "crop", "finish", "export"]
_NUDGE_KEYS = {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
               Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight, Qt.Key.Key_BraceLeft, Qt.Key.Key_BraceRight}
STEP_TITLES = {"import": "Import", "crop": "Crop", "align": "Align", "finish": "Finish", "export": "Export"}


def file_filter() -> str:
    return (tr("Scans (TIFF, PDF)") + " (*.tif *.tiff *.pdf);;" + tr("Images") + " (*.tif *.tiff *.png *.jpg *.jpeg *.bmp);;"
            + tr("All files") + " (*)")


def _pl(n: int, one: str, many: str) -> str:
    """Pick the singular/plural template and fill in {n}."""
    return tr(one if n == 1 else many, n=n)


def app_data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "TIFF Tools")
    os.makedirs(d, exist_ok=True)
    return d


AUTOSAVE = os.path.join(app_data_dir(), "autosave.json")


class MainWindow(QMainWindow):
    homeRequested = Signal()

    def __init__(self, files: list[str] | None = None, restore: bool = False):
        super().__init__()
        self.setWindowTitle("TIFF Tools")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1100, 700)
        self.resize(1480, 920)
        self.setAcceptDrops(True)

        self.project = Project()
        self.undo = QUndoStack(self)
        self.step = "import"
        self.selected_id: int | None = None
        self.target_id: int | None = None
        self.overlay = "color"
        self.tool = "move"
        self.lock_base = True
        self.match_mode = False
        self.dirty = False
        self.export_fmt = "tiff"
        self.last_export: str | None = None
        self._jobs: set[Job] = set()
        self._busy_job: Job | None = None
        self._drafts: dict[tuple[int, int], tuple[list, list, str]] = {}
        self._align_action = None
        self._pending_refine = None
        # batch mode: several drawings processed one after the other
        self.batch: list = []
        self.batch_idx = -1
        self.batch_states: dict[int, dict] = {}
        self.batch_saved: dict[int, str] = {}
        self._batch_autoalign = False

        self._build_ui()
        self._build_actions()
        QApplication.instance().installEventFilter(self)
        for combo in (self.page_align.moving, self.page_align.target):
            combo.activated.connect(lambda _=0: QTimer.singleShot(0, self.canvas.setFocus))
        self.undo.cleanChanged.connect(lambda _: self._update_undo_buttons())
        self.undo.indexChanged.connect(lambda _: self._update_undo_buttons())

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self.write_autosave)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._run_export_preview)

        self.go_step("import")
        if files:
            QTimer.singleShot(0, lambda: self.load_paths(files))
        else:
            QTimer.singleShot(300, lambda: self.offer_restore(ask=not restore))

    # =====================================================================================
    # UI construction
    # =====================================================================================
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Transparent")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.header = self._build_header()
        v.addWidget(self.header)
        self.batch_bar = BatchBar()
        self.batch_bar.switchRequested.connect(self.open_batch)
        self.batch_bar.endRequested.connect(self.end_batch)
        v.addWidget(self.batch_bar)

        body = QWidget()
        hb = QHBoxLayout(body)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(0)
        self.sheets = SheetsPanel()
        self.sheets.set_project(self.project)
        hb.addWidget(self.sheets)
        hb.addWidget(self._sep())

        self.center = QWidget()
        self.center.setObjectName("CanvasHost")
        self.center_stack = QStackedLayout(self.center)
        self.drop_host = DropHost()
        self.drop_host.browseRequested.connect(self.open_files)
        self.canvas = CanvasView()
        self.canvas.set_project(self.project)
        self.match_view = MatchView()
        self.center_stack.addWidget(self.drop_host)
        self.center_stack.addWidget(self.canvas)
        self.center_stack.addWidget(self.match_view)
        hb.addWidget(self.center, 1)
        hb.addWidget(self._sep())

        self.inspector = QFrame()
        self.inspector.setObjectName("SidePanel")
        self.inspector.setFixedWidth(320)
        il = QVBoxLayout(self.inspector)
        il.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        self.page_import = ImportPage(self)
        self.page_crop = CropPage(self)
        self.page_align = AlignPage(self)
        self.page_match = MatchPage(self)
        self.page_finish = FinishPage(self)
        self.page_export = ExportPage(self)
        for p in (self.page_import, self.page_crop, self.page_align, self.page_match,
                  self.page_finish, self.page_export):
            self.pages.addWidget(p)
        il.addWidget(self.pages)
        hb.addWidget(self.inspector)
        self.body = body
        v.addWidget(body, 1)
        self.setCentralWidget(root)

        self.toast = Toast(self.center)
        self.busy = BusyOverlay(root)   # outside the disabled body so Cancel stays usable
        self.busy.cancelled.connect(self._cancel_busy)

        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.st_cursor = QLabel("")
        self.st_cursor.setObjectName("StatusLabel")
        self.st_zoom = QLabel("")
        self.st_zoom.setObjectName("StatusLabel")
        self.st_msg = QLabel("")
        self.st_msg.setObjectName("StatusLabel")
        sb.addWidget(self.st_cursor)
        sb.addPermanentWidget(self.st_msg)

        # canvas signals
        c = self.canvas
        c.layerClicked.connect(self._on_canvas_click)
        c.transformEdited.connect(self._on_transform_edited)
        c.cropEdited.connect(self._on_crop_edited)
        c.outputCropEdited.connect(self._on_output_crop_edited)
        c.straightenRequested.connect(self.straighten)
        c.straightenPointsChanged.connect(lambda n: self.page_finish.update_straighten())
        c.pivotChanged.connect(lambda x, y: None)
        c.cursorMoved.connect(lambda x, y: self.st_cursor.setText(f"x {fmt_int(x)}   y {fmt_int(y)} px"))
        c.liveChanged.connect(self._on_live)
        c.toolChanged.connect(self._on_tool_changed)
        # match view
        self.match_view.pairsChanged.connect(self.update_fit)
        self.match_view.pendingChanged.connect(self._update_match_hint)
        # sheets panel
        s = self.sheets
        s.selectedChanged.connect(self.select)
        s.visibilityToggled.connect(self.set_visible)
        s.makeBaseRequested.connect(self.make_base)
        s.rotateRequested.connect(self.rotate_quarter)
        s.invertRequested.connect(lambda lid: self.set_inverted(lid, not self.project.layer(lid).inverted))
        s.removeRequested.connect(self.remove_layer)
        s.reorderRequested.connect(self.reorder)
        s.addRequested.connect(self.open_files)
        s.zoomToRequested.connect(self._zoom_to_layer)

    def _sep(self) -> QFrame:
        f = QFrame()
        f.setProperty("role", "separator")
        f.setFixedWidth(1)
        return f

    def _build_header(self) -> QFrame:
        h = QFrame()
        h.setObjectName("Header")
        h.setFixedHeight(52)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(16, 0, 12, 0)
        lay.setSpacing(8)
        lay.addWidget(self._header_button("home", tr("Back to tool selection"), self._go_home))
        logo = QLabel()
        logo.setPixmap(logo_pixmap(28))
        title = QLabel(tr("Merge drawings"))
        title.setObjectName("AppTitle")
        lay.addWidget(logo)
        lay.addWidget(title)
        lay.addStretch(1)
        self.step_buttons = {}
        for i, s in enumerate(STEPS):
            if i:
                chev = QLabel()
                chev.setPixmap(pixmap("chevron_right", COLORS["text_disabled"], 14))
                lay.addWidget(chev)
            b = make_step_button(i + 1, tr(STEP_TITLES[s]))
            b.clicked.connect(lambda _=False, s=s: self.go_step(s))
            self.step_buttons[s] = b
            lay.addWidget(b)
        lay.addStretch(1)
        self.btn_undo = self._header_button("undo", tr("Undo (Ctrl+Z)"), self.undo.undo)
        self.btn_redo = self._header_button("redo", tr("Redo (Ctrl+Y)"), self.undo.redo)
        lay.addWidget(self.btn_undo)
        lay.addWidget(self.btn_redo)
        sep = QFrame()
        sep.setProperty("role", "separator")
        sep.setFixedSize(1, 22)
        lay.addWidget(sep)
        lay.addWidget(self._header_button("help", tr("Keyboard shortcuts (F1)"), self.show_help))
        self.btn_menu = self._header_button("more", tr("Settings"), lambda: None)
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_menu.setMenu(self._build_settings_menu())
        lay.addWidget(self.btn_menu)
        return h

    def _build_settings_menu(self):
        from PySide6.QtGui import QActionGroup
        from PySide6.QtWidgets import QMenu
        from .. import settings
        from ..i18n import LANGUAGES
        m = QMenu(self)
        lang_m = m.addMenu("Language / Sprache")  # intentionally bilingual
        g1 = QActionGroup(lang_m)
        for code, name in LANGUAGES.items():
            a = lang_m.addAction(name)
            a.setCheckable(True)
            a.setChecked(settings.get("language") == code)
            g1.addAction(a)
            a.triggered.connect(lambda _=False, c=code: self._change_setting("language", c))
        theme_m = m.addMenu(tr("Appearance"))
        g2 = QActionGroup(theme_m)
        for code, name in (("light", tr("Light")), ("dark", tr("Dark"))):
            a = theme_m.addAction(name)
            a.setCheckable(True)
            a.setChecked(settings.get("theme") == code)
            g2.addAction(a)
            a.triggered.connect(lambda _=False, c=code: self._change_setting("theme", c))
        m.addSeparator()
        m.addAction(tr("Keyboard shortcuts"), self.show_help)
        from .about import add_about_actions
        add_about_actions(m, self)
        return m

    def _change_setting(self, key: str, value: str) -> None:
        from .. import settings
        if settings.get(key) == value:
            return
        settings.put(key, value)
        r = QMessageBox.question(self, tr("Restart TIFF Tools?") if key != "language" else "TIFF Tools – Neustart / Restart",
                                 tr("The change takes effect after a restart. Your current work is "
                                    "kept.\n\nRestart now?"),
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r == QMessageBox.StandardButton.Yes:
            self.restart()

    def restart(self) -> None:
        self.write_autosave()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--restore"]
        else:
            cmd = [sys.executable, "-m", "tiffmerger", "--restore"]
        try:
            subprocess.Popen(cmd, close_fds=True)
        except Exception as e:
            self.toast.show_message(tr("Couldn't restart: {e}", e=e), "danger")
            return
        self._restarting = True
        self.close()

    def _header_button(self, name, tip, fn) -> QToolButton:
        b = QToolButton()
        b.setObjectName("HeaderButton")
        b.setIcon(icon(name))
        b.setIconSize(QSize(20, 20))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(fn)
        return b

    def _build_actions(self) -> None:
        def act(keys, fn, ctx=Qt.ShortcutContext.WindowShortcut):
            a = QAction(self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setShortcutContext(ctx)
            a.triggered.connect(fn)
            self.addAction(a)
            return a
        act(["Ctrl+O"], self.open_files)
        act(["Ctrl+Z"], self.undo.undo)
        act(["Ctrl+Y", "Ctrl+Shift+Z"], self.undo.redo)
        act(["Ctrl+0", "F"], self._fit)
        act(["Ctrl+1"], lambda: self._view().zoom_100() if hasattr(self._view(), "zoom_100") else None)
        act(["Ctrl++", "Ctrl+="], lambda: self.canvas.zoom_in())
        act(["Ctrl+-"], lambda: self.canvas.zoom_out())
        act(["Ctrl+E"], lambda: self.go_step("export") if self.step != "export" else self.export_primary())
        act(["F1"], self.show_help)
        act(["Del", "Backspace"], self.delete_selected_sheets)
        act(["V"], lambda: self._tool_key("move"))
        act(["R"], lambda: self._tool_key("rotate"))
        act(["H"], lambda: self._tool_key("hand"))
        act(["P"], lambda: self.enter_match_mode() if self.step == "align" and not self.match_mode else None)
        act(["O"], lambda: self.set_overlay("normal" if self.overlay == "color" else "color")
            if self.step == "align" else None)

    # =====================================================================================
    # helpers
    # =====================================================================================
    def _view(self):
        return self.match_view if self.match_mode else self.canvas

    def _fit(self) -> None:
        if self.match_mode:
            for side in ("target", "moving"):
                try:
                    self.match_view.pane(side).fit()
                except Exception:
                    pass
        elif self.step == "crop" and self.selected_id is not None:
            self.canvas.fit_layer(self.selected_id)
        else:
            self.canvas.fit_all()

    def _update_undo_buttons(self) -> None:
        try:
            self._update_undo_buttons_()
        except RuntimeError:  # window being torn down
            pass

    def _update_undo_buttons_(self) -> None:
        self.btn_undo.setEnabled(self.undo.canUndo())
        self.btn_redo.setEnabled(self.undo.canRedo())
        self.btn_undo.setToolTip(tr("Undo {step} (Ctrl+Z)", step=self.undo.undoText()) if self.undo.canUndo()
                                 else tr("Undo (Ctrl+Z)"))
        self.btn_redo.setToolTip(tr("Redo {step} (Ctrl+Y)", step=self.undo.redoText()) if self.undo.canRedo()
                                 else tr("Redo (Ctrl+Y)"))

    def edit(self, label: str, fn, merge_key=None, pixels: bool = False) -> None:
        """Apply `fn` to the model as one undoable step."""
        label = tr(label)   # undo-step names are English keys (or already translated)
        before = self.project.snapshot()
        try:
            fn()
        except Exception as e:
            traceback.print_exc()
            self.toast.show_message(tr("Action failed ({label}): {e}", label=label, e=tr_core(str(e))), "danger")
            self.project.restore(before)
            return
        after = self.project.snapshot()
        self.undo.push(SnapshotCommand(self.project, before, after, label, self.on_restored, merge_key))
        self.after_edit(pixels)

    def push_done(self, label: str, before, merge_key=None) -> None:
        """Push a change that was already applied (e.g. by a canvas drag)."""
        label = tr(label)
        after = self.project.snapshot()
        self.undo.push(SnapshotCommand(self.project, before, after, label, self.on_restored, merge_key))
        self.after_edit(False, canvas=False)

    def after_edit(self, pixels: bool = False, canvas: bool = True) -> None:
        self.dirty = True
        sig = tuple((l.id, l.visible) for l in self.project.layers)
        if sig != getattr(self, "_canvas_sig", None):
            self._canvas_sig = sig
            canvas, pixels = True, True
        if canvas:
            if pixels:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    self.canvas.rebuild()
                finally:
                    QApplication.restoreOverrideCursor()
            else:
                self.canvas.refresh_all()
            self.canvas.refresh_output()
        self.sheets.refresh()
        self.sheets.set_selected(self.selected_id)
        self.refresh_inspector()
        self._schedule_autosave()
        if self.step == "export":
            self._schedule_export_preview()

    def on_restored(self) -> None:
        self.exit_match_mode(False)
        self._pending_refine = None
        if self.project.layer(self.selected_id) is None:
            self.selected_id = self.project.layers[0].id if self.project.layers else None
        if self.project.layer(self.target_id) is None:
            self.target_id = None
        if not self.project.layers and self.step != "import":
            self.go_step("import")
        self.canvas.rebuild()
        self.canvas.set_selected(self.selected_id)
        self._ensure_align_pair()
        self.canvas.refresh_output()
        self._update_center()
        self.sheets.refresh()
        self.sheets.set_selected(self.selected_id)
        self._apply_locks()
        self.refresh_inspector()
        self.dirty = True
        self._schedule_autosave()
        self._schedule_export_preview()

    def refresh_inspector(self) -> None:
        page = self.pages.currentWidget()
        if hasattr(page, "refresh"):
            page.refresh()
        self._update_steps()

    def _update_steps(self) -> None:
        has = bool(self.project.layers)
        cur = STEPS.index(self.step)
        for i, s in enumerate(STEPS):
            b = self.step_buttons[s]
            state = "current" if i == cur else ("done" if i < cur else "upcoming")
            set_step_state(b, i + 1, state)
            b.setEnabled(has or s == "import")

    def _update_center(self) -> None:
        if not self.project.layers:
            self.center_stack.setCurrentWidget(self.drop_host)
        elif self.match_mode:
            self.center_stack.setCurrentWidget(self.match_view)
        else:
            self.center_stack.setCurrentWidget(self.canvas)

    def _schedule_autosave(self) -> None:
        self._autosave_timer.start(1500)

    # =====================================================================================
    # steps
    # =====================================================================================
    def go_step(self, step: str) -> None:
        if step != "import" and not self.project.layers:
            return
        self.toast.hide()
        if self.step == "align" and step != "align" and self._pending_refine is not None:
            r = QMessageBox.question(
                self, tr("Correct film distortion?"),
                tr("The two sections are slightly distorted relative to each other, so some lines "
                   "won't meet exactly at the seam.\n\nCorrect the distortion now?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r == QMessageBox.StandardButton.Yes:
                self.apply_pending_refine()
                return
            self._pending_refine = None
        if self.match_mode:
            self.exit_match_mode(False)
        self.step = step
        p = self.project
        if self.project.layers and self.project.layer(self.selected_id) is None:
            self.selected_id = self.project.layers[0].id
        self.canvas.set_selected(self.selected_id)
        if step == "import":
            self.pages.setCurrentWidget(self.page_import)
            self.canvas.set_mode("import")
            self.canvas.set_hint(tr("<b>Click</b> a sheet to select it · <b>Wheel</b> zoom · "
                                    "<b>Drag</b> to pan"))
            self.sheets.set_dimmed_ids(set())
            if p.layers:
                self.canvas.fit_all()
        elif step == "crop":
            self.pages.setCurrentWidget(self.page_crop)
            self.canvas.set_mode("crop")
            self.canvas.set_selected(self.selected_id)
            self.canvas.fit_layer(self.selected_id)
            self.canvas.set_hint(tr("<b>Drag</b> the frame edges to crop the highlighted sheet · "
                                    "<b>Click</b> another sheet to crop it"))
            self.sheets.set_dimmed_ids(set())
        elif step == "align":
            self.pages.setCurrentWidget(self.page_align)
            self._ensure_align_pair()
            self.canvas.set_mode("align")
            self.canvas.set_overlay(self.overlay)
            self._apply_locks()
            self._reset_pivot()
            self.set_tool("move")
            self.sheets.set_dimmed_ids(set())
            self.canvas.fit_all()
        elif step == "finish":
            self.pages.setCurrentWidget(self.page_finish)
            self.canvas.set_mode("finish")
            self.set_tool("crop")
            self.sheets.set_dimmed_ids(set())
        elif step == "export":
            self.pages.setCurrentWidget(self.page_export)
            self.canvas.set_mode("finish")
            self.canvas.palette.set_tools([("hand", "hand", tr("Pan"))])
            self.set_tool("hand")
            self.canvas.set_hint(tr("This is exactly what will be exported · <b>Wheel</b> zoom · "
                                    "<b>Drag</b> to pan"))
            self.page_export.result.set("", "success")
            self._schedule_export_preview(0)
        self._update_center()
        self.sheets.set_selected(self.selected_id)
        self.refresh_inspector()

    # =====================================================================================
    # loading
    # =====================================================================================
    def open_files(self) -> None:
        start = os.path.dirname(self.project.layers[-1].path) if self.project.layers else ""
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Add sheets"), start, file_filter())
        if paths:
            self.load_paths(paths)

    def load_paths(self, paths: list[str]) -> None:
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            return
        if not self.project.layers and not self.batch and len(paths) >= 3:
            self._detect_batch(paths)
            return
        n = len(paths)
        self._run_busy(load_files_job(paths), _pl(n, "Loading {n} file…", "Loading {n} files…"),
                       self._on_loaded)

    def _on_loaded(self, result) -> None:
        sheets, errors = result
        if errors:
            self.toast.show_message(tr("Couldn't open: ") + "; ".join(tr_core(e) for e in errors), "danger", ms=9000)
        if not sheets:
            self._batch_autoalign = False
            return
        first_load = not self.project.layers
        notices = []
        p = self.project

        def add():
            for sh in sheets:
                sh.layer.id = p.new_id()
                p.add_layer(sh.layer)
        self.edit(_pl(len(sheets), "Add {n} sheet", "Add {n} sheets"), add)
        trimmed = [sh.layer.name for sh in sheets if sh.trimmed]
        inverted = [sh.layer.name for sh in sheets if sh.inverted]
        if trimmed:
            notices.append((_pl(len(trimmed), "Black film borders were trimmed on {n} sheet. "
                                "After aligning, check the frames in <b>Crop</b> and pull them tighter "
                                "if black border remains.", "Black film borders were trimmed on {n} sheets. "
                                "After aligning, check the frames in <b>Crop</b> and pull them tighter "
                                "if black border remains."), "info"))
        if inverted:
            notices.append((tr("Inverted (looked like negative film): ") + ", ".join(inverted), "warning"))
        base = p.base()
        if base is not None and base.dpi:
            odd = [l.name for l in p.layers if l.dpi and abs(l.dpi[0] - base.dpi[0]) > 0.5]
            if odd:
                notices.append((tr("Different resolution than the base sheet ({dpi} dpi): {names} – scaled to match.",
                                   dpi=f"{base.dpi[0]:.0f}", names=", ".join(odd)), "warning"))
        self.page_import.set_notices(notices)
        if first_load:
            self.selected_id = p.layers[0].id
        self._update_center()
        self.go_step(self.step)
        self.canvas.fit_all()
        if self._batch_autoalign:
            self._batch_autoalign = False
            self.go_step("align")
            if len(p.layers) >= 2:
                QTimer.singleShot(0, self.auto_align_all)
            return
        self.toast.show_message(_pl(len(sheets), "Added {n} sheet.", "Added {n} sheets."),
                                "success", tr("Next: Align"), lambda: self.go_step("align"), ms=4000)

    # drag & drop -------------------------------------------------------------------------
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self.drop_host.set_drag_active(True)

    def dragLeaveEvent(self, e) -> None:
        self.drop_host.set_drag_active(False)

    def dropEvent(self, e) -> None:
        self.drop_host.set_drag_active(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            self.load_paths(paths)

    # =====================================================================================
    # sheets
    # =====================================================================================
    def select(self, layer_id: int) -> None:
        if self.project.layer(layer_id) is None:
            return
        if self.match_mode:
            self.exit_match_mode(False)
        if self.step == "align" and not self.match_mode:
            base = self.project.base()
            if base is not None and layer_id == base.id and self.lock_base and len(self.project.layers) > 1:
                # the base sheet is the reference: make it the target instead
                if self.selected_id is not None and self.selected_id != layer_id:
                    self.set_target(layer_id)
                    # canvas and list already highlighted the clicked base: put them back
                    self.canvas.set_selected(self.selected_id)
                    self.sheets.set_selected(self.selected_id)
                    return
        self.selected_id = layer_id
        self.canvas.set_selected(layer_id)
        self.sheets.set_selected(layer_id)
        if self.step == "crop":
            self.canvas.set_selected(layer_id)   # keep the view: the sheets are shown in place
        if self.step == "align":
            if self.target_id == layer_id:
                self.target_id = None
            self._ensure_align_pair(keep_selected=True)
            self._reset_pivot()
        self.refresh_inspector()

    def cycle_selection(self, d: int) -> None:
        ls = self.project.layers
        if not ls:
            return
        ids = [l.id for l in ls]
        i = ids.index(self.selected_id) if self.selected_id in ids else 0
        self.select(ids[(i + d) % len(ids)])

    def _on_canvas_click(self, layer_id: int) -> None:
        self.select(layer_id)

    def _zoom_to_layer(self, layer_id: int) -> None:
        self.select(layer_id)
        if not self.match_mode:
            self.canvas.fit_layer(layer_id)

    def set_visible(self, layer_id: int, on: bool) -> None:
        l = self.project.layer(layer_id)
        if l is not None:
            self.edit("Show sheet" if on else "Hide sheet", lambda: setattr(l, "visible", on))
            self.canvas.rebuild()

    def make_base(self, layer_id: int) -> None:
        self.edit("Make base sheet", lambda: setattr(self.project, "base_id", layer_id))
        self._apply_locks()
        if self.step == "align":
            self._ensure_align_pair()

    def remove_layer(self, layer_id: int) -> None:
        l = self.project.layer(layer_id)
        if l is None:
            return
        self.exit_match_mode(False)
        self.edit(tr("Remove {name}", name=l.name), lambda: self.project.remove_layer(layer_id))
        if self.selected_id == layer_id:
            self.selected_id = self.project.layers[0].id if self.project.layers else None
        if self.target_id == layer_id:
            self.target_id = None
        self.canvas.rebuild()
        self._update_center()
        if not self.project.layers:
            self.go_step("import")
        else:
            self.go_step(self.step)

    def delete_selected_sheets(self) -> None:
        """Del in step 1: remove the selected scan(s) (Ctrl+click selects several). Undoable."""
        if self.step != "import" or self.match_mode:
            return
        ids = [i for i in self.sheets.selected_ids() if self.project.layer(i) is not None]
        if not ids:
            return
        n = len(ids)

        def fn():
            for i in ids:
                self.project.remove_layer(i)
        self.edit(tr("Remove {n} sheets", n=n) if n > 1 else tr("Remove {name}", name=self.project.layer(ids[0]).name), fn)
        self.selected_id = self.project.layers[-1].id if self.project.layers else None
        self.target_id = None
        self.canvas.set_selected(self.selected_id)
        self.sheets.set_selected(self.selected_id)
        self._update_center()
        self.go_step("import")
        self.toast.show_message(tr("Removed {n} scan(s).", n=n), "info", tr("Undo"), self.undo.undo, ms=5000)

    def reorder(self, ids: list[int]) -> None:
        by_id = {l.id: l for l in self.project.layers}
        new = [by_id[i] for i in ids if i in by_id]
        if len(new) == len(self.project.layers):
            self.edit("Reorder sheets", lambda: setattr(self.project, "layers", new))
            self.canvas.rebuild()

    def rotate_quarter(self, layer_id: int | None, k: int) -> None:
        l = self.project.layer(layer_id)
        if l is None:
            return
        self.edit("Rotate sheet 90°", lambda: self.project.rotate_layer_quarter(l, k), pixels=True)
        if self.step == "crop":
            self.canvas.fit_layer(l.id)

    def set_inverted(self, layer_id: int | None, on: bool) -> None:
        l = self.project.layer(layer_id)
        if l is None or l.inverted == on:
            return
        self.edit("Invert sheet", lambda: setattr(l, "inverted", on), pixels=True)

    # crop ---------------------------------------------------------------------------------
    def _on_crop_edited(self, layer_id: int, old, new) -> None:
        before = self.project.snapshot()
        st = before.layer_states.get(layer_id)
        if st is not None:
            st.crop = tuple(old)
        self.push_done("Crop sheet", before)
        self.canvas.refresh_layer(layer_id)

    def auto_trim_selected(self) -> None:
        self._auto_trim([self.project.layer(self.selected_id)])

    def auto_trim_all(self) -> None:
        self._auto_trim(list(self.project.layers))

    def _auto_trim(self, layers) -> None:
        from ..core.imaging import auto_trim_border
        layers = [l for l in layers if l is not None]
        if not layers:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            crops = {l.id: tuple(float(v) for v in auto_trim_border(l.image())) for l in layers}
        finally:
            QApplication.restoreOverrideCursor()

        def fn():
            for l in layers:
                l.crop = crops[l.id]
        self.edit("Auto-trim border", fn)
        changed = sum(1 for l in layers if crops[l.id] != l.full_rect())
        self.toast.show_message(tr("No dark film border found.") if not changed
                                else _pl(changed, "Trimmed {n} sheet.", "Trimmed {n} sheets."), "info", ms=3000)

    def reset_crop(self) -> None:
        l = self.project.layer(self.selected_id)
        if l is not None:
            self.edit("Reset crop", lambda: setattr(l, "crop", l.full_rect()))

    # =====================================================================================
    # align
    # =====================================================================================
    def _apply_locks(self) -> None:
        base = self.project.base()
        self.canvas.set_locked_ids({base.id} if (base is not None and self.lock_base) else set())

    def set_lock_base(self, on: bool) -> None:
        self.lock_base = on
        self._apply_locks()
        self.refresh_inspector()

    def _ensure_align_pair(self, keep_selected: bool = False) -> None:
        p = self.project
        base = p.base()
        if not p.layers:
            return
        mov = p.layer(self.selected_id)
        if (mov is None or (base is not None and mov.id == base.id and len(p.layers) > 1
                            and self.lock_base and not keep_selected)):
            others = [l for l in p.layers if base is None or l.id != base.id]
            if others:
                mov = others[0]
                self.selected_id = mov.id
        if mov is None:
            return
        tgt = p.layer(self.target_id)
        if tgt is None or tgt.id == mov.id:
            tgt = self._best_target(mov)
            self.target_id = tgt.id if tgt is not None else None
        self.canvas.set_selected(self.selected_id)
        self.canvas.set_target(self.target_id)
        self.sheets.set_selected(self.selected_id)

    def _best_target(self, mov):
        p = self.project
        others = [l for l in p.visible_layers() if l.id != mov.id] or [l for l in p.layers if l.id != mov.id]
        if not others:
            return None
        mb = mov.world_bounds()
        best, area = None, 0.0
        for l in others:
            a = G.rect_area(G.intersect(mb, l.world_bounds()))
            if a > area:
                best, area = l, a
        if best is not None:
            return best
        # no overlap yet: previous sheet in the list (or the base)
        idx = p.layers.index(mov)
        prev = [l for l in p.layers[:idx] if l.id != mov.id]
        return prev[-1] if prev else (p.base() if p.base() is not mov else others[0])

    def set_target(self, layer_id: int) -> None:
        if layer_id == self.selected_id:
            return
        self.target_id = layer_id
        self.canvas.set_target(layer_id)
        self._reset_pivot()
        self.refresh_inspector()

    def _reset_pivot(self) -> None:
        mov = self.project.layer(self.selected_id)
        tgt = self.project.layer(self.target_id)
        if mov is None:
            return
        piv = None
        if tgt is not None:
            inter = G.intersect(mov.world_bounds(), tgt.world_bounds())
            if inter is not None:
                piv = ((inter[0] + inter[2]) / 2, (inter[1] + inter[3]) / 2)
        if piv is None:
            piv = mov.crop_center_world()
        self.canvas.set_pivot(*piv)

    def _pivot(self):
        p = self.canvas.pivot()
        if p is None:
            mov = self.project.layer(self.selected_id)
            return mov.crop_center_world() if mov is not None else (0.0, 0.0)
        return p

    def set_overlay(self, mode: str) -> None:
        self.overlay = mode
        self.canvas.set_overlay(mode)
        self.refresh_inspector()

    def set_tool(self, tool: str) -> None:
        if tool != "straighten" and self.tool == "straighten" and hasattr(self.canvas, "clear_straighten"):
            self.canvas.clear_straighten()
        self.tool = tool
        self.canvas.set_tool(tool)
        self._update_hint()

    def _tool_key(self, tool: str) -> None:
        if self.match_mode:
            return
        allowed = {"align": ("move", "rotate", "pivot", "hand"), "finish": ("crop", "straighten", "hand"),
                   "export": ("hand",)}.get(self.step, ())
        if tool in allowed:
            self.set_tool(tool)

    def _on_tool_changed(self, tool: str) -> None:
        self.tool = tool
        self._update_hint()
        if self.step == "finish":
            self.page_finish.refresh()

    def _update_hint(self) -> None:
        if self.step == "align":
            hints = {
                "move": tr("<b>Drag</b> to move the red sheet · <b>Arrows</b> nudge 1 px (Shift 10) · "
                           "<b>[ ]</b> rotate {d}° · <b>Alt+click</b> sets the pivot", d=num(0.01, 2)),
                "rotate": tr("<b>Drag</b> around the pivot to rotate (Shift = fine) · "
                             "<b>Alt+click</b> moves the pivot"),
                "pivot": tr("<b>Click</b> to place the rotation pivot – ideally on a detail in the overlap"),
                "hand": tr("<b>Drag</b> to pan · <b>Wheel</b> zoom"),
            }
            self.canvas.set_hint(hints.get(self.tool, ""))
        elif self.step == "finish":
            hints = {
                "crop": tr("<b>Drag</b> the frame edges to crop · the image shows exactly what will be exported"),
                "straighten": tr("<b>Click</b> two points on a long straight line · <b>Drag</b> pans · <b>Wheel</b> zooms · drag a point to adjust"),
                "hand": tr("<b>Drag</b> to pan · <b>Wheel</b> zoom"),
            }
            self.canvas.set_hint(hints.get(self.tool, ""))

    def _moving(self):
        l = self.project.layer(self.selected_id)
        if l is None:
            return None
        base = self.project.base()
        if self.lock_base and base is not None and l.id == base.id:
            self.toast.show_message(tr("The base sheet stays in place – select another sheet to move it."), "info", ms=3500)
            return None
        return l

    def nudge(self, dx: float, dy: float) -> None:
        l = self._moving()
        if l is None:
            return
        self.edit("Nudge sheet", lambda: l.translate_world(dx, dy), merge_key=("nudge", l.id))

    def rotate_by(self, deg: float) -> None:
        l = self._moving()
        if l is None:
            return
        piv = self._pivot()
        self.edit("Rotate sheet", lambda: l.rotate_world(deg, piv), merge_key=("rot", l.id))

    def set_rotation(self, deg: float) -> None:
        l = self._moving()
        if l is None:
            return
        piv = self._pivot()
        self.edit("Rotate sheet", lambda: l.set_angle(deg, piv), merge_key=("rot", l.id))

    def reset_rotation(self) -> None:
        self.set_rotation(0.0)

    def set_position(self, x: float | None = None, y: float | None = None) -> None:
        l = self._moving()
        if l is None:
            return
        cx, cy = l.crop_center_world()
        dx = 0.0 if x is None else x - cx
        dy = 0.0 if y is None else y - cy
        self.edit("Move sheet", lambda: l.translate_world(dx, dy), merge_key=("pos", l.id))

    def set_scale_percent(self, pct: float) -> None:
        l = self._moving()
        if l is None or pct <= 0:
            return
        cur = G.decompose(l.matrix)["scale"] * 100.0
        if abs(cur - pct) < 1e-9:
            return
        k = pct / cur
        px, py = self._pivot()

        def fn():
            l.matrix = G.translate(px, py) @ G.scale(k) @ G.translate(-px, -py) @ l.matrix
        self.edit("Scale sheet", fn, merge_key=("scale", l.id))

    def _on_transform_edited(self, layer_id: int, old, new) -> None:
        before = self.project.snapshot()
        st = before.layer_states.get(layer_id)
        if st is not None:
            st.matrix = np.array(old, dtype=np.float64)
        self.push_done("Move sheet", before)
        self.refresh_inspector()

    def _on_live(self) -> None:
        page = self.pages.currentWidget()
        if page in (self.page_align, self.page_crop, self.page_finish):
            page.refresh()

    # automatic ----------------------------------------------------------------------------
    def auto_align(self) -> None:
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None or tgt is None:
            return
        inter = G.rect_area(G.intersect(mov.world_bounds(), tgt.world_bounds()))
        small = min(G.rect_area(mov.world_bounds()), G.rect_area(tgt.world_bounds()))
        guess = mov.matrix.copy() if small > 0 and inter > 0.05 * small else None
        self._run_busy(auto_align_job(tgt, mov, guess), tr("Step 1 of 2: looking for matching details…"),
                       lambda r: self._on_auto_aligned(r, mov.id, tgt.id))

    def auto_align_all(self) -> None:
        """Align all sheets automatically: every pair is compared, the strongest landmark
        connections decide which sheet goes onto which; film distortion is corrected per joint."""
        p = self.project
        if len(p.layers) < 2:
            return
        if self.match_mode:
            self.exit_match_mode(False)
        base = p.base() or p.layers[0]
        layers = [base] + [l for l in p.layers if l.id != base.id]
        keys = {l.id: l.base_key() for l in layers}
        n = len(layers)
        self._run_busy(auto_align_chain_job(layers),
                       _pl(n, "Aligning {n} sheet automatically…", "Aligning {n} sheets automatically…")
                       + "\n" + tr("Comparing every part with every other part and correcting film distortion."),
                       lambda res: self._on_chain_aligned(res, keys))

    def _on_chain_aligned(self, result, keys) -> None:
        results, unplaced = result
        p = self.project
        if any(p.layer(i) is None or p.layer(i).base_key() != k for i, k in keys.items()):
            self.toast.show_message(tr("The sheets changed meanwhile – please align again."), "warning")
            return
        before = p.snapshot()
        corrected = 0
        for r in results:
            mov, tgt = p.layer(r["mov"]), p.layer(r["tgt"])
            mov.matrix = np.array(r["matrix"], dtype=np.float64)
            mov.flex = r["warp"]
            if r["warp"] is not None:
                corrected += 1
                dst = [tuple(q) for q in G.apply(G.invert(tgt.matrix), np.array(r["dst"], dtype=np.float64))] \
                    if r["dst"] else []
                mov.match = MatchSet(tgt.id, list(r["src"]), dst, "flexible")
                mov.install_image(r["image"], r["pyramid"])
            else:
                mov.match = None
        self.push_done("Automatic alignment", before)
        self.after_edit(pixels=True)
        self._drafts.clear()
        self._pending_refine = None
        names = [p.layer(i).name for i in unplaced]
        joints = len(results)
        msg = _pl(joints, "<b>Aligned automatically</b> – {n} joint found.",
                  "<b>Aligned automatically</b> – {n} joints found.")
        if corrected:
            msg += " " + _pl(corrected, "Film distortion corrected at {n} joint.",
                             "Film distortion corrected at {n} joints.")
        self.canvas.fit_all()
        self.set_overlay("color")
        self._reset_pivot()
        if names:
            self.selected_id = unplaced[0]
            self.target_id = None
            self._ensure_align_pair(keep_selected=True)
            self._align_action = "match"
            self.page_align.notice.set(
                msg + "<br>" + tr("<b>No overlap found for:</b> {names}. Place it with <b>Match points</b> "
                                  "or by dragging.", names=", ".join(names)),
                "warning", tr("Match points"), primary=True)
        else:
            self._align_action = "check"
            self.page_align.notice.set(msg + " " + tr("Check the overlay: aligned lines turn dark."),
                                       "success", tr("Check at 100 %"))
        self.refresh_inspector()

    def _on_auto_aligned(self, r, mov_id: int, tgt_id: int) -> None:
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        if not r.ok or r.matrix is None:
            self.page_align.notice.set(f"<b>{tr_core(r.message)}</b>", "warning", tr("Match points"), primary=True)
            self._align_action = "match"
            return
        dst_local = [tuple(p) for p in G.apply(G.invert(tgt.matrix), r.pairs_dst)] if len(r.pairs_dst) else []
        src = [tuple(p) for p in r.pairs_src]
        had_flex = mov.flex is not None

        def fn():
            mov.matrix = np.array(r.matrix, dtype=np.float64)
            mov.flex = None
            mov.match = MatchSet(tgt.id, src, dst_local, "similarity")
        self.edit("Automatic alignment", fn, pixels=had_flex)
        self._drafts.pop((mov.id, tgt.id), None)
        self._after_alignment(tr("<b>Aligned automatically</b> – {n} matching details. "
                                 "Check the overlay: aligned lines turn dark.", n=r.inliers), "success",
                              mov.id, tgt.id)

    def _after_alignment(self, msg: str, kind: str, mov_id: int | None = None,
                         tgt_id: int | None = None, check: bool = True) -> None:
        self.canvas.fit_all()
        self.set_overlay("color")
        self._reset_pivot()
        self._pending_refine = None
        self._align_action = "check"
        self._align_msg = (msg, kind)
        mov = self.project.layer(mov_id)
        if check and mov is not None and mov.flex is None and hasattr(align, "refine_flexible"):
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))   # stays if the check is cancelled
            self._check_distortion(mov_id, tgt_id)
        else:
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))
        self.refresh_inspector()

    def _check_distortion(self, mov_id: int, tgt_id: int) -> None:
        """Measure the remaining (non-rigid) distortion in the background and offer to
        correct it."""
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        args = (tgt.image(), tgt.matrix.copy(), tuple(tgt.crop), mov.base_image(), tuple(mov.crop),
                mov.matrix.copy())

        def run(progress, cancel):
            try:
                return align.refine_flexible(*args, progress=progress, cancel=cancel)
            except compose.Cancelled:
                raise
            except Exception:
                traceback.print_exc()
                return None
        # Modal on purpose: the result must not pop up later while the user is already working on.
        self._run_busy(run, tr("Step 2 of 2: checking the film for distortion…"),
                       lambda res: self._on_refine_measured(res, mov_id, tgt_id, args[5]))

    def _on_refine_measured(self, res, mov_id, tgt_id, matrix_used) -> None:
        mov = self.project.layer(mov_id)
        if mov is None or not np.allclose(mov.matrix, matrix_used) or mov.flex is not None:
            return  # the sheet changed meanwhile: result is stale
        msg, kind = getattr(self, "_align_msg", ("", "success"))
        before, after = (getattr(res, "before_rms", 0.0), getattr(res, "after_rms", 0.0)) if res else (0, 0)
        if res is not None and getattr(res, "ok", False) and before > 0.9 and after < before * 0.75:
            tgt = self.project.layer(tgt_id)
            self._pending_refine = (res, mov_id, tgt_id, None if tgt is None else tgt.matrix.copy())
            self._align_action = "refine"
            self.page_align.notice.set(
                tr("<b>Aligned.</b> The film stretched slightly between the two shots – lines are "
                   "off by about {before} px. Correcting it brings that to about {after} px.",
                   before=num(before, 1), after=num(after, 1)),
                "warning", tr("Correct distortion"), primary=True)
            self.toast.show_message(tr("Film distortion found: about {before} px.", before=num(before, 1)),
                                    "warning", tr("Correct distortion"), self.apply_pending_refine, ms=12000)
        else:
            self._align_action = "check"
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))

    def on_align_notice_action(self) -> None:
        if self._align_action == "match":
            self.enter_match_mode()
        elif self._align_action == "check":
            self.check_overlap_100()
        elif self._align_action == "refine" and self._pending_refine is not None:
            self.apply_pending_refine()

    def apply_pending_refine(self) -> None:
        if self._pending_refine is None:
            return
        res, mov_id, tgt_id, tgt_m = self._pending_refine
        self._pending_refine = None
        tgt = self.project.layer(tgt_id)
        if tgt is None or tgt_m is None or not np.allclose(tgt.matrix, tgt_m):
            return
        msg = tr("<b>Distortion corrected</b> – {before} px → {after} px remaining.",
                 before=num(res.before_rms, 1), after=num(res.after_rms, 1))
        self._apply_flex_result(mov_id, tgt_id, res.matrix, res.warp,
                                [tuple(p) for p in res.pairs_src], [tuple(p) for p in res.pairs_dst],
                                "Correct distortion", msg)

    def check_overlap_100(self) -> None:
        """Zoom to 100 % in the middle of the overlap so the user can judge the alignment."""
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None:
            return
        c = None
        if tgt is not None:
            inter = G.intersect(mov.world_bounds(), tgt.world_bounds())
            if inter is not None:
                c = ((inter[0] + inter[2]) / 2, (inter[1] + inter[3]) / 2)
        if c is None:
            c = mov.crop_center_world()
        self.set_overlay("color")
        self.canvas.zoom_100()
        self.canvas.center_on_world(*c)

    # match points -------------------------------------------------------------------------
    def enter_match_mode(self) -> None:
        if self.step != "align":
            self.go_step("align")
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None or tgt is None:
            self.toast.show_message(tr("Load at least two sheets to match points."), "info")
            return
        self.match_mode = True
        mv = self.match_view
        mv.set_layers(tgt, mov)
        mv.set_initial_relation(G.invert(mov.matrix) @ tgt.matrix)
        draft = self._drafts.get((mov.id, tgt.id))
        model = "rigid"
        if draft is not None:
            mv.set_pairs(draft[0], draft[1])
            model = draft[2]
        elif mov.match is not None and mov.match.target_id == tgt.id:
            mv.set_pairs(list(mov.match.src), list(mov.match.dst))
            model = mov.match.model if mov.match.model in ("rigid", "similarity", "perspective", "flexible") else "rigid"
        else:
            mv.set_pairs([], [])
        self.page_match.model.blockSignals(True)
        self.page_match.set_model(model)
        self.page_match.model.blockSignals(False)
        mv.set_snap(self.page_match.snap.isChecked())
        self._match_entry = (mv.pairs(), model, mov.match is not None and mov.match.target_id == tgt.id)
        self.pages.setCurrentWidget(self.page_match)
        self._update_center()
        mv.zoom_to_overlap()
        self.update_fit()

    def _match_layers(self):
        """(moving, target) shown in the match view, if both still exist."""
        mv = self.match_view
        mov, tgt = getattr(mv, "_moving", None), getattr(mv, "_target", None)
        if mov is None or tgt is None or self.project.layer(mov.id) is not mov or self.project.layer(tgt.id) is not tgt:
            return None, None
        return mov, tgt

    def exit_match_mode(self, applied: bool) -> None:
        if not self.match_mode:
            return
        mov, tgt = self._match_layers()
        if not applied and mov is not None and tgt is not None:
            src, dst = self.match_view.pairs()
            if src:
                self._drafts[(mov.id, tgt.id)] = (src, dst, self.page_match.current_model())
        self.match_mode = False
        self.pages.setCurrentWidget(self.page_align)
        self._update_center()
        self.canvas.setFocus()
        self.refresh_inspector()

    def set_snap(self, on: bool) -> None:
        self.match_view.set_snap(on)

    def clear_points(self) -> None:
        self.match_view.clear()

    def _current_fit(self):
        mov, tgt = self._match_layers()
        if mov is None or tgt is None:
            return None, 0
        src, dst = self.match_view.pairs()
        n = len(src)
        model = self.page_match.current_model()
        if n < align.MIN_POINTS[model]:
            return None, n
        dst_world = G.apply(tgt.matrix, np.array(dst, dtype=np.float64))
        return align.fit_transform(np.array(src, dtype=np.float64), dst_world, model), n

    def update_fit(self) -> None:
        if not self.match_mode:
            return
        try:
            fit, n = self._current_fit()
        except Exception as e:
            traceback.print_exc()
            self.page_match.notice.set(tr("Couldn't fit: {e}", e=tr_core(str(e))), "danger")
            return
        if fit is None:
            self.page_match.show_need(n, self.page_match.current_model())
            self.match_view.set_residuals(None)
        else:
            self.page_match.show_fit(fit, n)
            self.match_view.set_residuals([float(r) for r in fit.residuals])
        self._update_match_hint()

    def _update_match_hint(self) -> None:
        pass

    def apply_match(self) -> None:
        mov, tgt = self._match_layers()
        fit, n = self._current_fit()
        if fit is None or mov is None or tgt is None:
            return
        src, dst = self.match_view.pairs()
        model = self.page_match.current_model()
        entry = getattr(self, "_match_entry", None)
        if entry is not None and entry[2] and entry[0] == (src, dst) and entry[1] == model:
            # nothing changed: keep the current alignment (it may be a dense automatic correction)
            self.exit_match_mode(True)
            return
        if isinstance(mov.flex, getattr(align, "GridWarp", ())):
            r = QMessageBox.question(
                self, tr("Replace the automatic correction?"),
                tr("This sheet has an automatic distortion correction based on thousands of matched "
                   "details. Applying these points replaces it with a fit to just these pairs."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
            if r != QMessageBox.StandardButton.Yes:
                return
        base = self.project.base()
        if self.lock_base and base is not None and mov.id == base.id:
            self.toast.show_message(tr("The base sheet stays in place – select another sheet to move it."), "info")
            return
        msg = tr("<b>Aligned with {n} point pairs</b> – {msg}", n=n, msg=tr_core(fit.message))
        if fit.warp is not None:
            self.exit_match_mode(True)
            self._apply_flex_result(mov.id, tgt.id, fit.matrix, fit.warp, src, dst, "Match points", msg,
                                    model=model, dst_is_world=False)
            return

        def fn():
            mov.matrix = np.array(fit.matrix, dtype=np.float64)
            mov.flex = None
            mov.match = MatchSet(tgt.id, list(src), list(dst), model)
        had_flex = mov.flex is not None
        self.exit_match_mode(True)
        self.edit("Match points", fn, pixels=had_flex)
        self._drafts.pop((mov.id, tgt.id), None)
        self._after_alignment(msg, "success" if fit.max_residual <= 2.5 else "warning", mov.id, tgt.id)

    def _apply_flex_result(self, mov_id, tgt_id, matrix, warp, src, dst, label, msg,
                           model="flexible", dst_is_world=True) -> None:
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        if dst_is_world and dst:
            dst = [tuple(p) for p in G.apply(G.invert(tgt.matrix), np.array(dst, dtype=np.float64))]
        base = mov.base_image()
        key0 = mov.base_key()

        def done(result):
            img, pyr = result
            if self.project.layer(mov_id) is not mov or mov.base_key() != key0:
                self.toast.show_message(tr("The sheet changed meanwhile – please align again."), "warning")
                return
            before = self.project.snapshot()
            mov.matrix = np.array(matrix, dtype=np.float64)
            mov.flex = warp
            mov.match = MatchSet(tgt.id, list(src), list(dst), model)
            mov.install_image(img, pyr)
            self.push_done(label, before)
            self.canvas.rebuild()
            self.canvas.refresh_output()
            self._drafts.pop((mov.id, tgt.id), None)
            self._after_alignment(msg, "success", mov.id, tgt.id, check=False)
        self._run_busy(flex_job(base, warp), "Bending the sheet into place…", done)

    # =====================================================================================
    # finish
    # =====================================================================================
    def set_output_angle(self, deg: float) -> None:
        deg = ((deg + 180.0) % 360.0) - 180.0
        if abs(deg - self.project.output_angle) < 1e-9:
            return
        self.edit("Rotate drawing", lambda: self.project.set_output_angle(deg), merge_key=("oangle",))

    def apply_straighten(self) -> None:
        ang = self.canvas.straighten_angle()
        if ang is None:
            return
        self.canvas.clear_straighten()
        self.straighten(ang)

    def straighten(self, line_angle: float) -> None:
        delta = line_angle - round(line_angle / 90.0) * 90.0
        if abs(delta) > 30:
            return
        self.set_output_angle(self.project.output_angle - delta)
        self.set_tool("crop")
        self.toast.show_message(tr("Straightened by {d}°", d=signed(-delta, 2)), "success", ms=2500)

    def _on_output_crop_edited(self, old, new) -> None:
        before = self.project.snapshot()
        before.output_crop = None if old is None else tuple(old)
        self.push_done("Crop drawing", before)
        self.refresh_inspector()

    def crop_fit_sheets(self) -> None:
        self.edit("Fit crop to sheets", lambda: setattr(self.project, "output_crop", None))

    def crop_trim_content(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            r = compose.trim_to_content(self.project)
        finally:
            QApplication.restoreOverrideCursor()
        if r is None:
            self.toast.show_message(tr("The drawing looks empty."), "warning")
            return
        self.edit("Trim drawing to content", lambda: setattr(self.project, "output_crop", tuple(r)))

    def set_clean_specks(self, on: bool) -> None:
        self.edit("Remove specks", lambda: setattr(self.project, "clean_specks", bool(on)))

    def set_despeckle(self, on: bool) -> None:
        self.edit("Remove tiny dots", lambda: setattr(self.project, "despeckle", bool(on)))

    def set_overlap(self, mode: str) -> None:
        if mode != self.project.overlap:
            self.edit("Change overlap mode", lambda: setattr(self.project, "overlap", mode))

    # =====================================================================================
    # export
    # =====================================================================================
    def set_export_format(self, fmt: str) -> None:
        self.export_fmt = fmt
        self.page_export.refresh()
        self._schedule_export_preview()

    def set_bw(self, on: bool) -> None:
        self.edit("Change color mode", lambda: setattr(self.project, "bw", on))

    def set_threshold(self, v: int) -> None:
        self.edit("Change threshold", lambda: setattr(self.project, "threshold", int(v)), merge_key=("thr",))

    def set_dpi(self, v: int) -> None:
        self.edit("Change resolution", lambda: setattr(self.project, "out_dpi", float(v)), merge_key=("dpi",))

    def _schedule_export_preview(self, ms: int = 250) -> None:
        if self.step == "export":
            self._preview_timer.start(ms)

    def _run_export_preview(self) -> None:
        if not self.project.layers or self.step != "export":
            return
        job = Job(preview_job(self.project, 900, self.project.effective_bw(), self.export_fmt), self)

        def ok(res):
            img, s, est = res
            self.page_export.set_preview(gray_qimage(img), est)
        job.succeeded.connect(ok)
        self.page_export.preview_note.setText(tr("Preview of the exported file"))
        self._start_job(job)

    def export_now(self) -> None:
        if not self.project.layers:
            return
        base = self.project.base() or self.project.layers[0]
        ext = ".tif" if self.export_fmt == "tiff" else ".pdf"
        stem = os.path.splitext(os.path.basename(base.path))[0] or "drawing"
        default = os.path.join(os.path.dirname(base.path), f"{stem}_merged{ext}")
        filt = tr("TIFF scans") + " (*.tif *.tiff)" if self.export_fmt == "tiff" else tr("PDF documents") + " (*.pdf)"
        path, _ = QFileDialog.getSaveFileName(self, tr("Save merged drawing"), default, filt)
        if not path:
            return
        e = os.path.splitext(path)[1].lower()
        if e in (".pdf",):
            self.export_fmt = "pdf"
        elif e in (".tif", ".tiff"):
            self.export_fmt = "tiff"
        else:
            path += ext
        self._export_to(path)

    def _export_to(self, path: str) -> None:
        self.page_export.refresh()
        p = self.project
        bw = p.effective_bw()
        self._run_busy(export_job(p, path, self.export_fmt, bw, p.threshold, p.effective_dpi()),
                       tr("Saving {name}…", name=os.path.basename(path)), self._on_exported)

    def _on_exported(self, path: str) -> None:
        self.last_export = path
        self.dirty = False
        size = os.path.getsize(path) if os.path.exists(path) else 0
        kb = size / 1024
        human = f"{kb:.0f} KB" if kb < 1024 else f"{num(kb / 1024, 1)} MB"
        self.page_export.result.set(tr("<b>Saved</b> {name} ({size})", name=os.path.basename(path), size=human),
                                    "success", tr("Open folder"))
        self.page_export.next_drawing.show()
        if self.batch:
            self.batch_saved[self.batch_idx] = path
            self._update_batch_bar()
            self.page_export.refresh()
        self.write_autosave()

    def open_export_folder(self) -> None:
        if self.last_export and os.path.exists(self.last_export):
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(self.last_export)])
            except Exception:
                os.startfile(os.path.dirname(self.last_export))  # type: ignore[attr-defined]

    def start_next_drawing(self) -> None:
        if self.batch:
            self.batch_next()
            return
        if self.dirty and self.project.layers:
            if QMessageBox.question(self, tr("Start next drawing"),
                                    tr("Discard the current drawing? It hasn't been exported since your last change."),
                                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel
                                    ) != QMessageBox.StandardButton.Discard:
                return
        self._reset_project(Project())
        try:
            os.remove(AUTOSAVE)
        except OSError:
            pass

    # =====================================================================================
    # batch mode: many dropped scans -> drawings, processed one after the other
    # =====================================================================================
    def _detect_batch(self, paths: list[str]) -> None:
        drawings, singles = batchmod.group_by_name(paths)

        def finish(content):
            ds, rest = list(drawings), list(singles)
            if content is not None:
                ds += content[0]
                rest = content[1]
            if len(ds) < 2:
                self._load_direct(paths)
            else:
                self._offer_batch(ds, rest, paths)

        if len(singles) >= 2:
            def run(progress, cancel):
                res = batchmod.group_by_content(singles, progress, cancel)
                if cancel():
                    raise compose.Cancelled()
                return res
            self._run_busy(run, tr("Sorting the scans into drawings…"), finish)
        else:
            finish(None)

    def _load_direct(self, paths: list[str]) -> None:
        n = len(paths)
        self._run_busy(load_files_job(paths), _pl(n, "Loading {n} file…", "Loading {n} files…"),
                       self._on_loaded)

    def _offer_batch(self, drawings: list, rest: list[str], paths: list[str]) -> None:
        lines = []
        for d in drawings:
            files = ", ".join(os.path.basename(f) for f in d.files)
            lines.append(f"  •  {d.name}   ({files})" + ("  – " + tr("matched by content") if d.by_content else ""))
        text = "\n".join(lines)
        if rest:
            text += "\n\n" + tr("Not assigned (opened on their own at the end): ") + \
                ", ".join(os.path.basename(f) for f in rest)
        box = QMessageBox(self)
        box.setWindowTitle(tr("Several drawings recognised"))
        box.setText(tr("<b>{n} drawings recognised.</b> Process them one after the other?", n=len(drawings)))
        box.setInformativeText(text)
        one_by_one = box.addButton(tr("One after the other"), QMessageBox.ButtonRole.AcceptRole)
        together = box.addButton(tr("Load all together"), QMessageBox.ButtonRole.NoRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(one_by_one)
        choice = exec_choice(box, {"one": one_by_one, "together": together})
        if choice == "one":
            self.start_batch(list(drawings) + [batchmod.Drawing(os.path.splitext(os.path.basename(f))[0], [f])
                                               for f in rest])
        elif choice == "together":
            self._load_direct(paths)

    def start_batch(self, drawings: list) -> None:
        self.batch = list(drawings)
        self.batch_states.clear()
        self.batch_saved.clear()
        self.batch_idx = -1
        self.batch_bar.show()
        self.open_batch(0)

    def _update_batch_bar(self) -> None:
        if not self.batch:
            self.batch_bar.hide()
            return
        self.batch_bar.set_state([d.name for d in self.batch], [len(d.files) for d in self.batch],
                                 self.batch_idx, set(self.batch_saved))
        self.batch_bar.show()

    def _stash_batch(self) -> None:
        if 0 <= self.batch_idx < len(self.batch) and self.project.layers:
            self.batch_states[self.batch_idx] = {
                "project": self.project.to_json(), "step": self.step, "selected": self.selected_id,
                "target": self.target_id, "dirty": self.dirty}

    def open_batch(self, i: int) -> None:
        if not (0 <= i < len(self.batch)) or self._busy_job is not None:
            return
        if i == self.batch_idx and self.project.layers:
            return
        if self.match_mode:
            self.exit_match_mode(False)
        self._stash_batch()
        self._reset_project(Project())
        self.batch_idx = i
        self._update_batch_bar()
        st = self.batch_states.get(i)
        if st is not None:
            def after():
                self.dirty = st.get("dirty", True)
                if i in self.batch_saved:
                    self.last_export = self.batch_saved[i]
                    self.page_export.result.set(tr("<b>Already saved</b> as {name}",
                                                   name=os.path.basename(self.batch_saved[i])),
                                                "success", tr("Open folder"))
                self.page_export.refresh()
            self._restore_from(st, after)
        else:
            self._batch_autoalign = True
            self.load_paths(self.batch[i].files)

    def batch_next(self) -> None:
        n = len(self.batch)
        order = list(range(self.batch_idx + 1, n)) + list(range(0, self.batch_idx))
        for j in order:
            if j not in self.batch_saved:
                self.open_batch(j)
                return
        QMessageBox.information(self, tr("Batch finished"), tr("All {n} drawings are saved.", n=n))
        self.end_batch(ask=False)

    def end_batch(self, ask: bool = True) -> None:
        if not self.batch:
            return
        if ask:
            self._stash_batch()
            open_ = [d.name for i, d in enumerate(self.batch) if i not in self.batch_saved]
            if open_:
                if QMessageBox.question(
                        self, tr("End batch"),
                        tr("These drawings have not been saved yet:") + "\n  •  " + "\n  •  ".join(open_)
                        + "\n\n" + tr("End the batch anyway?"),
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
                        ) != QMessageBox.StandardButton.Yes:
                    return
        self.batch = []
        self.batch_idx = -1
        self.batch_states.clear()
        self.batch_saved.clear()
        self._batch_autoalign = False
        self.batch_bar.hide()
        self._reset_project(Project())
        try:
            os.remove(AUTOSAVE)
        except OSError:
            pass

    def batch_default_path(self) -> str | None:
        if not (self.batch and 0 <= self.batch_idx < len(self.batch)):
            return None
        d = self.batch[self.batch_idx]
        ext = ".tif" if self.export_fmt == "tiff" else ".pdf"
        return os.path.join(os.path.dirname(d.files[0]), f"{d.name}_merged{ext}")

    def export_primary(self) -> None:
        """Ctrl+E / big button: quick save in batch mode, otherwise the save dialog."""
        if self.batch_default_path():
            self.quick_save()
        else:
            self.export_now()

    def quick_save(self) -> None:
        path = self.batch_default_path()
        if not path or not self.project.layers:
            return
        if os.path.exists(path) and self.batch_saved.get(self.batch_idx) != path:
            if QMessageBox.question(self, tr("Replace file?"),
                                    tr("{name} already exists. Replace it?", name=os.path.basename(path)),
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
                                    ) != QMessageBox.StandardButton.Yes:
                return
        self._export_to(path)

    def _reset_project(self, project: Project) -> None:
        self.canvas.shutdown() if hasattr(self.canvas, "shutdown") else None
        self.project = project
        self.undo.clear()
        self.selected_id = project.layers[0].id if project.layers else None
        self.target_id = None
        self.dirty = False
        self.last_export = None
        self._drafts.clear()
        self._pending_refine = None
        self.match_mode = False
        from ..core.model import Layer as _L
        dummy = _L(0, "", "", 0, np.full((1, 1), 255, np.uint8), None, True)
        self.match_view.set_layers(dummy, dummy)   # drop references to the old scans
        self.canvas.set_project(project)
        self._canvas_sig = None
        self.sheets.set_project(project)
        self.page_import.set_notices([])
        self.page_align.notice.set("", "info")
        self.page_export.result.set("", "success")
        self.page_export.next_drawing.hide()
        self.go_step("import" if not project.layers else "align")
        self._update_center()

    # =====================================================================================
    # busy jobs
    # =====================================================================================
    def _start_job(self, job: Job) -> None:
        self._jobs.add(job)
        job.finished.connect(lambda j=job: self._jobs.discard(j))
        job.finished.connect(job.deleteLater)
        job.start()

    def _run_busy(self, fn, text: str, on_ok, cancellable: bool = True) -> None:
        if self._busy_job is not None:
            self.toast.show_message(tr("Please wait for the current task to finish."), "info")
            return
        job = Job(fn, self)
        self._busy_job = job
        self.busy.start(text, cancellable)
        job.progressed.connect(self.busy.set_progress)

        def finished_ok(res):
            self._busy_done()
            try:
                on_ok(res)
            except Exception as e:
                traceback.print_exc()
                self.toast.show_message(tr("Something went wrong: {e}", e=tr_core(str(e))), "danger", ms=9000)

        def failed(msg):
            self._busy_done()
            if msg != "__cancelled__":
                self.toast.show_message(tr("Failed: {msg}", msg=tr_core(msg)), "danger", ms=9000)
            else:
                self.st_msg.setText(tr("Cancelled."))
        job.succeeded.connect(finished_ok)
        job.failed.connect(failed)
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._set_busy_ui(True)
        self._start_job(job)

    def _set_busy_ui(self, busy: bool) -> None:
        """While a job runs nothing else may change the project (prevents e.g. an invert
        landing in the middle of a distortion correction)."""
        self.body.setEnabled(not busy)
        self.header.setEnabled(not busy)
        self.batch_bar.setEnabled(not busy)
        for a in self.actions():
            a.setEnabled(not busy)

    def _busy_done(self) -> None:
        self._busy_job = None
        self.busy.hide()
        self._set_busy_ui(False)
        QApplication.restoreOverrideCursor()

    def _cancel_busy(self) -> None:
        if self._busy_job is not None:
            self._busy_job.cancel()
            self.busy.set_text(tr("Cancelling…"))

    # =====================================================================================
    # autosave / restore
    # =====================================================================================
    def write_autosave(self) -> None:
        if not self.project.layers:
            return
        data = {"project": self.project.to_json(), "step": self.step, "selected": self.selected_id,
                "target": self.target_id}
        try:
            tmp = AUTOSAVE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, AUTOSAVE)
        except Exception:
            traceback.print_exc()

    def offer_restore(self, ask: bool = True) -> None:
        if self.project.layers or not os.path.exists(AUTOSAVE):
            return
        try:
            with open(AUTOSAVE, encoding="utf-8") as f:
                data = json.load(f)
            layers = data["project"]["layers"]
        except Exception:
            return
        files = [l["path"] for l in layers]
        if not files or not all(os.path.exists(p) for p in files):
            return
        names = "\n".join("  • " + os.path.basename(p) for p in dict.fromkeys(files))
        if not ask:
            self._restore_from(data)
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("Restore previous session?"))
        box.setText(tr("You were working on a drawing last time:"))
        box.setInformativeText(names + "\n\n" + tr("Restore it?"))
        restore = box.addButton(tr("Restore"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Start fresh"), QMessageBox.ButtonRole.RejectRole)
        if exec_choice(box, {"restore": restore}) != "restore":
            return
        self._restore_from(data)

    def _restore_from(self, data: dict, after=None) -> None:
        def run(progress, cancel):
            p = Project.from_json(data["project"], load_page)
            for i, l in enumerate(p.layers):
                l.pyramid()
                progress((i + 1) / len(p.layers))
            return p

        def done(p):
            self._reset_project(p)
            self.selected_id = data.get("selected") if p.layer(data.get("selected")) else self.selected_id
            self.target_id = data.get("target") if p.layer(data.get("target")) else None
            self.go_step(data.get("step", "align") if data.get("step") in STEPS else "align")
            self.dirty = True
            if after is not None:
                after()
        self._run_busy(run, tr("Restoring your previous session…"), done)

    # =====================================================================================
    # keys / help / close
    # =====================================================================================
    def eventFilter(self, obj, ev) -> bool:
        if (ev.type() == QEvent.Type.KeyPress and self.step == "align" and not self.match_mode
                and self._busy_job is None and self.isActiveWindow()):
            k = ev.key()
            if k in _NUDGE_KEYS:
                fw = QApplication.focusWidget()
                typing = isinstance(fw, (QAbstractSpinBox, QLineEdit, QComboBox, QAbstractItemView))
                if fw is not None and fw.window() is self and not typing:
                    self.keyPressEvent(ev)
                    return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, e) -> None:
        if self._busy_job is not None:
            return
        k = e.key()
        mods = e.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if k == Qt.Key.Key_Escape:
            if self.match_mode:
                if self.match_view.has_pending():
                    self.match_view.cancel_pending()
                elif time.monotonic() - getattr(self.match_view, "_last_cancel", 0.0) > 0.3:
                    self.exit_match_mode(False)
                return
            if self.step == "finish" and self.tool == "straighten":
                self.set_tool("crop")
                return
        if self.step == "align" and not self.match_mode:
            step = 10.0 if shift else 1.0
            moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                     Qt.Key.Key_Up: (0, -step), Qt.Key.Key_Down: (0, step)}
            if k in moves:
                self.nudge(*moves[k])
                return
            if k in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight, Qt.Key.Key_BraceLeft, Qt.Key.Key_BraceRight):
                d = 0.1 if shift or k in (Qt.Key.Key_BraceLeft, Qt.Key.Key_BraceRight) else 0.01
                self.rotate_by(-d if k in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BraceLeft) else d)
                return
        super().keyPressEvent(e)

    def show_help(self) -> None:
        d = QDialog(self)
        d.setWindowTitle(tr("Keyboard shortcuts"))
        lay = QGridLayout(d)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setHorizontalSpacing(24)
        lay.setVerticalSpacing(8)
        rows = [
            ("Ctrl+O", "Add sheets"), ("Ctrl+Z / Ctrl+Y", "Undo / redo"),
            ("Wheel", "Zoom at the cursor"), ("Middle-drag / Space+drag", "Pan"),
            ("F or Ctrl+0", "Fit to window"), ("Ctrl+1", "100 % zoom"),
            ("Del", "Remove selected scans (step 1)"),
            ("", ""), ("Align", ""),
            ("P", "Match points"), ("V / R / H", "Move / rotate / pan tool"),
            ("Arrows (Shift)", "Nudge sheet 1 px (10 px)"), ("[ ] (Shift)", "Rotate 0.01° (0.1°)"),
            ("Alt+click", "Set rotation pivot"), ("O", "Toggle color overlay"),
            ("", ""), ("Match points", ""),
            ("Click", "Place point (left = target, right = moving)"), ("Alt+click", "Place without snapping"),
            ("Right-click marker", "Delete pair"), ("Esc", "Cancel pending point / leave"),
            ("", ""), ("Ctrl+E", "Export"),
        ]
        rows = [(tr(a) if a else a, tr(b) if b else b) for a, b in rows]
        for i, (a, b) in enumerate(rows):
            la = QLabel(a)
            if a and not b:
                la.setObjectName("SectionTitle")
                la.setText(a.upper())
            else:
                la.setProperty("role", "mono")
            lb = QLabel(b)
            lay.addWidget(la, i, 0)
            lay.addWidget(lb, i, 1)
        d.exec()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        set_dark_titlebar(self)
        self._update_undo_buttons()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.toast.reposition()
        self.busy.reposition()

    def _go_home(self) -> None:
        if self._busy_job is not None:
            return
        self._going_home = True
        self.homeRequested.emit()
        self._going_home = False

    def closeEvent(self, e) -> None:
        if self.batch and not getattr(self, "_restarting", False):
            open_ = [d.name for i, d in enumerate(self.batch) if i not in self.batch_saved]
            if open_ and QMessageBox.question(
                    self, tr("End batch"),
                    tr("These drawings have not been saved yet:") + "\n  •  " + "\n  •  ".join(open_)
                    + "\n\n" + tr("End the batch anyway?"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
                    ) != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
        elif self.project.layers and self.dirty and not getattr(self, "_restarting", False):
            r = QMessageBox.question(
                self, tr("Back to tool selection?") if getattr(self, "_going_home", False) else tr("Quit TIFF Tools?"),
                tr("The merged drawing hasn't been exported since your last change.\n\n"
                   "Your work is saved automatically and can be restored next time."),
                QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel)
            if r != QMessageBox.StandardButton.Close:
                e.ignore()
                return
        self.write_autosave()
        for j in list(self._jobs):
            j.cancel()
            j.wait(60000 if j is self._busy_job else 3000)
        QApplication.instance().removeEventFilter(self)
        if hasattr(self.canvas, "shutdown"):
            self.canvas.shutdown()
        super().closeEvent(e)
