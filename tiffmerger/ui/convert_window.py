"""Batch conversion window ("Stapel-Umwandlung"): many image files -> individual files or one PDF.

Three steps (header stepper): 1 Files, 2 Mode, 3 Save. The ordered file list ``self.files`` is the
single source of truth shared by step 1 and the merge page.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import traceback

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QCursor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QStackedWidget,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import compose, convert
from ..i18n import language, num, tr
from .icons import app_icon, icon, logo_pixmap, pixmap
from .theme import COLORS, make_segmented, make_step_button, set_prop, set_step_state
from .widgets import BusyOverlay, Notice, Toast, button, field_row, hbox, hint, section
from .workers import Job

STEPS = ("files", "mode", "save")
STEP_TITLES = {"files": "Files", "mode": "Type", "save": "Save"}
_FMT_LABELS = ("PDF", "TIFF", "PNG", "JPEG")
FILE_FILTER = "Images and PDFs (*.tif *.tiff *.pdf *.png *.jpg *.jpeg *.bmp *.gif);;All files (*)"


def _pl(n: int, one: str, many: str) -> str:
    return tr(one if n == 1 else many, n=n)


def human_size(b: float) -> str:
    if b < 1024 * 1024:
        return f"{num(max(1.0, b / 1024), 0)} KB"
    if b < 1024 ** 3:
        return f"{num(b / 1024 ** 2, 1)} MB"
    return f"{num(b / 1024 ** 3, 2)} GB"


def _date(ts: float) -> str:
    t = time.localtime(ts)
    return time.strftime("%d.%m.%Y %H:%M" if language() == "de" else "%Y-%m-%d %H:%M", t)


class FileTree(QTreeWidget):
    """File list. In ``reorder`` mode rows can be dragged to reorder (emits ``orderChanged``)."""
    orderChanged = Signal()

    def __init__(self, numbered: bool = False, reorder: bool = False, parent=None):
        super().__init__(parent)
        self.numbered = numbered
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setIndentation(0)
        self.setIconSize(QSize(18, 18))
        cols = ([tr("No.")] if numbered else []) + [tr("Name"), tr("Folder"), tr("Size"), tr("Modified")]
        self.setColumnCount(len(cols))
        self.setHeaderLabels(cols)
        h = self.header()
        h.setStretchLastSection(False)
        h.setSectionsClickable(True)
        c0 = 1 if numbered else 0
        for i in range(len(cols)):
            h.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(c0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(c0 + 1, QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(c0 + 1, 220)
        if reorder:
            self.setDragEnabled(True)
            self.setAcceptDrops(True)
            self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
            self.setDefaultDropAction(Qt.DropAction.MoveAction)
            self.setDropIndicatorShown(True)

    @property
    def name_col(self) -> int:
        return 1 if self.numbered else 0

    def dragEnterEvent(self, e) -> None:
        if e.source() is not self:        # files dragged in from outside: let the window take them
            e.ignore()
            return
        super().dragEnterEvent(e)

    def dropEvent(self, e) -> None:
        if e.source() is not self:
            e.ignore()
            return
        super().dropEvent(e)
        self.orderChanged.emit()

    def paths(self) -> list[str]:
        return [self.topLevelItem(i).data(self.name_col, Qt.ItemDataRole.UserRole)
                for i in range(self.topLevelItemCount())]

    def selected_paths(self) -> list[str]:
        return [it.data(self.name_col, Qt.ItemDataRole.UserRole) for it in self.selectedItems()]

    def fill(self, paths: list[str], keep_selection: bool = True) -> None:
        sel = set(self.selected_paths()) if keep_selection else set()
        self.setUpdatesEnabled(False)
        self.clear()
        dim = Qt.GlobalColor.gray
        nc = self.name_col
        file_icon = icon("file", COLORS["text_muted"], 18)
        for i, p in enumerate(paths):
            try:
                st = os.stat(p)
                size, mtime = st.st_size, st.st_mtime
            except OSError:
                size, mtime = 0, 0.0
            texts = [f"{i + 1}."] if self.numbered else []
            texts += [os.path.basename(p), os.path.dirname(p), human_size(size), _date(mtime)]
            it = QTreeWidgetItem(texts)
            it.setData(nc, Qt.ItemDataRole.UserRole, p)
            it.setIcon(nc, file_icon)
            it.setToolTip(nc, p)
            it.setForeground(nc + 1, dim)
            it.setForeground(nc + 2, dim)
            it.setForeground(nc + 3, dim)
            it.setTextAlignment(nc + 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)   # rows can't be dropped *into* rows
            if self.numbered:
                it.setForeground(0, dim)
            self.addTopLevelItem(it)
            if p in sel:
                it.setSelected(True)
        self.setUpdatesEnabled(True)


class ConvertWindow(QMainWindow):
    homeRequested = Signal()

    def __init__(self, files: list[str] | None = None):
        super().__init__()
        self.setWindowTitle("TIFF Tools – " + tr("Batch conversion"))
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1000, 650)
        self.resize(1280, 800)
        self.setAcceptDrops(True)

        self.files: list[str] = []
        self.mode: str | None = None            # "single" | "merge"
        self.step = "files"
        self.sort_key: str | None = None        # None = manual / drop order
        self.sort_reverse = False
        self._job: Job | None = None
        self._merge_dir_set = False
        self._merge_name_set = False
        self._out_dir: str | None = None        # individual: None = next to the originals
        self._last_result: str | None = None

        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.header = self._build_header()
        v.addWidget(self.header)
        self.body = QStackedWidget()
        self.body.setObjectName("CanvasHost")
        self.page_files = self._build_files_page()
        self.page_mode = self._build_mode_page()
        self.page_save = self._build_save_page()
        for p in (self.page_files, self.page_mode, self.page_save):
            self.body.addWidget(p)
        v.addWidget(self.body, 1)
        self.setCentralWidget(root)
        self.toast = Toast(self.body)
        self.busy = BusyOverlay(root)
        self.busy.cancelled.connect(self._cancel_busy)

        act = QAction(self)
        act.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        act.triggered.connect(self.remove_selected)
        self.addAction(act)
        act2 = QAction(self)
        act2.setShortcut(QKeySequence("Ctrl+O"))
        act2.triggered.connect(self.browse)
        self.addAction(act2)

        if files:
            self.add_paths(files)
        self._refresh_all()

    # ===================================================================== header
    def _build_header(self) -> QFrame:
        h = QFrame()
        h.setObjectName("Header")
        h.setFixedHeight(52)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(16, 0, 12, 0)
        lay.setSpacing(8)
        home = QToolButton()
        home.setObjectName("HeaderButton")
        home.setIcon(icon("home"))
        home.setIconSize(QSize(20, 20))
        home.setToolTip(tr("Back to tool selection"))
        home.setCursor(Qt.CursorShape.PointingHandCursor)
        home.clicked.connect(self._go_home)
        lay.addWidget(home)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(28))
        title = QLabel(tr("Batch conversion"))
        title.setObjectName("AppTitle")
        lay.addWidget(logo)
        lay.addWidget(title)
        lay.addStretch(1)
        self.step_buttons: dict[str, QToolButton] = {}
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
        spacer = QWidget()
        spacer.setFixedWidth(34)     # balances the home button so the stepper is centred
        lay.addWidget(spacer)
        return h

    def _go_home(self) -> None:
        if self._job is None:
            self.homeRequested.emit()

    def go_step(self, step: str) -> None:
        if self._job is not None:
            return
        if step != "files" and not self.files:
            step = "files"
        if step == "save" and self.mode is None:
            step = "mode"
        self.step = step
        self.body.setCurrentIndex(STEPS.index(step))
        if step == "save":
            self._refresh_save_page()
        self._update_steps()

    def _update_steps(self) -> None:
        cur = STEPS.index(self.step)
        for i, s in enumerate(STEPS):
            b = self.step_buttons[s]
            state = "current" if i == cur else ("done" if i < cur else "upcoming")
            set_step_state(b, i + 1, state)
            b.setEnabled(i == 0 or bool(self.files))

    # ===================================================================== step 1: files
    def _build_files_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        self.files_stack = QStackedWidget()
        outer.addWidget(self.files_stack)

        # empty state
        empty = QWidget()
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(32, 32, 32, 32)
        self.drop_card = QFrame()
        self.drop_card.setObjectName("DropCard")
        self.drop_card.setProperty("active", "false")
        self.drop_card.setMaximumWidth(560)
        cl = QVBoxLayout(self.drop_card)
        cl.setContentsMargins(40, 40, 40, 36)
        cl.setSpacing(12)
        ic = QLabel()
        ic.setPixmap(pixmap("upload", COLORS["accent_fg"], 64))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet("background: transparent;")
        t = QLabel(tr("Drop TIF files here"))
        t.setObjectName("DropTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t.setWordWrap(True)
        sub = QLabel(tr("or"))
        sub.setObjectName("DropSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b = button(tr("Select files…"), "primary", "lg")
        b.setMinimumWidth(200)
        b.clicked.connect(self.browse)
        fm = hint(tr("You can also drop whole folders."))
        fm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(ic)
        cl.addWidget(t)
        cl.addWidget(sub)
        cl.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        cl.addSpacing(6)
        cl.addWidget(fm)
        ev.addStretch(1)
        eh = QHBoxLayout()
        eh.addStretch(1)
        eh.addWidget(self.drop_card, 100)
        eh.addStretch(1)
        ev.addLayout(eh)
        ev.addStretch(1)
        self.files_stack.addWidget(empty)

        # list
        lst = QWidget()
        lv = QVBoxLayout(lst)
        lv.setContentsMargins(24, 20, 24, 20)
        lv.setSpacing(12)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_add = button(tr("Add…"), "secondary", None, icon("plus"))
        self.btn_add.clicked.connect(self.browse)
        self.btn_remove = button(tr("Remove"), "secondary", None, icon("trash"))
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear = button(tr("Remove all"), "ghost")
        self.btn_clear.clicked.connect(self.clear_files)
        self.lbl_count = QLabel()
        self.lbl_count.setProperty("role", "value")
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_remove)
        bar.addWidget(self.btn_clear)
        bar.addStretch(1)
        bar.addWidget(self.lbl_count)
        lv.addLayout(bar)
        self.tree = FileTree()
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.header().sectionClicked.connect(self._on_header_click)
        lv.addWidget(self.tree, 1)
        foot = QHBoxLayout()
        foot.addWidget(hint(tr("Click a column title to sort the list.")), 1)
        self.btn_next = button(tr("Continue") + "  →", "primary", "lg")
        self.btn_next.setMinimumWidth(180)
        self.btn_next.clicked.connect(lambda: self.go_step("mode"))
        foot.addWidget(self.btn_next)
        lv.addLayout(foot)
        self.files_stack.addWidget(lst)
        return page

    def _on_header_click(self, col: int) -> None:
        key = {0: "name", 2: "size", 3: "date"}.get(col)
        if key:
            self.sort_by(key)

    # ===================================================================== step 2: mode
    def _build_mode_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        v = QVBoxLayout(page)
        v.setContentsMargins(40, 40, 40, 40)
        v.addStretch(2)
        q = QLabel(tr("How should the files be converted?"))
        q.setObjectName("StartQuestion")
        q.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(q)
        v.addSpacing(28)
        row = QHBoxLayout()
        row.setSpacing(24)
        row.addStretch(1)
        self.mode_cards = {}
        for mode, ic, t, d in (
            ("single", "convert", tr("Convert individually"),
             tr("Each file becomes its own file (e.g. 100 TIFs → 100 PDFs).")),
            ("merge", "layers", tr("Combine into one PDF"),
             tr("All files are placed one after another into one PDF with many pages.")),
        ):
            c = QPushButton()
            c.setObjectName("ToolCard")
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            c.setMinimumSize(340, 220)
            # the global QPushButton rule (min-height 34) overrides setMinimumSize: restate it
            c.setStyleSheet("QPushButton#ToolCard { min-height: 200px; }")
            cl = QVBoxLayout(c)
            cl.setContentsMargins(28, 28, 28, 24)
            cl.setSpacing(10)
            il = QLabel()
            il.setPixmap(icon(ic, COLORS["accent"], 48).pixmap(48, 48))
            tl = QLabel(t)
            tl.setObjectName("ToolCardTitle")
            tl.setWordWrap(True)
            dl = QLabel(d)
            dl.setObjectName("ToolCardText")
            dl.setWordWrap(True)
            for w in (il, tl, dl):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            cl.addWidget(il)
            cl.addSpacing(4)
            cl.addWidget(tl)
            cl.addWidget(dl)
            cl.addStretch(1)
            c.clicked.connect(lambda _=False, m=mode: self.choose_mode(m))
            self.mode_cards[mode] = c
            row.addWidget(c)
        row.addStretch(1)
        v.addLayout(row)
        v.addSpacing(20)
        back = button("←  " + tr("Back to files"), "ghost")
        back.clicked.connect(lambda: self.go_step("files"))
        v.addWidget(back, 0, Qt.AlignmentFlag.AlignHCenter)
        v.addStretch(3)
        return page

    def choose_mode(self, mode: str) -> None:
        self.mode = mode
        self._last_result = None
        self.notice.hide()
        self.go_step("save")

    # ===================================================================== step 3: save
    def _build_save_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("CanvasHost")
        hb = QHBoxLayout(page)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(0)

        # centre: preview (individual) or order list (merge)
        centre = QWidget()
        centre.setObjectName("CanvasHost")
        cv = QVBoxLayout(centre)
        cv.setContentsMargins(24, 20, 24, 20)
        cv.setSpacing(12)
        self.centre_stack = QStackedWidget()
        cv.addWidget(self.centre_stack, 1)

        prev = QWidget()
        pv = QVBoxLayout(prev)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(8)
        self.lbl_prev_title = QLabel()
        self.lbl_prev_title.setObjectName("PanelTitle")
        pv.addWidget(self.lbl_prev_title)
        self.preview = QTreeWidget()
        self.preview.setRootIsDecorated(False)
        self.preview.setAlternatingRowColors(True)
        self.preview.setUniformRowHeights(True)
        self.preview.setIndentation(0)
        self.preview.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.preview.setColumnCount(2)
        self.preview.setHeaderLabels([tr("Original"), tr("Will be saved as")])
        self.preview.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        pv.addWidget(self.preview, 1)
        self.centre_stack.addWidget(prev)

        mg = QWidget()
        mv = QVBoxLayout(mg)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(10)
        self.lbl_merge_title = QLabel()
        self.lbl_merge_title.setObjectName("PanelTitle")
        mv.addWidget(self.lbl_merge_title)
        tb = QHBoxLayout()
        tb.setSpacing(6)
        so = QLabel(tr("Sort by:"))
        so.setObjectName("FieldLabel")
        tb.addWidget(so)
        self.sort_buttons: dict[str, QPushButton] = {}
        for key, label in (("name", tr("Name")), ("date", tr("Date")), ("size", tr("Size"))):
            b = button(label, "secondary", "sm")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.sort_by(k))
            self.sort_buttons[key] = b
            tb.addWidget(b)
        tb.addStretch(1)
        self.btn_up = button(tr("Up"), "secondary", "sm", icon("chevron_up"))
        self.btn_up.clicked.connect(lambda: self.move_selected(-1))
        self.btn_down = button(tr("Down"), "secondary", "sm", icon("chevron_down"))
        self.btn_down.clicked.connect(lambda: self.move_selected(1))
        tb.addWidget(self.btn_up)
        tb.addWidget(self.btn_down)
        mv.addLayout(tb)
        self.order_tree = FileTree(numbered=True, reorder=True)
        self.order_tree.orderChanged.connect(self._on_reordered)
        mv.addWidget(self.order_tree, 1)
        mv.addWidget(hint(tr("Drag files up or down to change the order of the pages.")))
        self.centre_stack.addWidget(mg)
        hb.addWidget(centre, 1)

        sep = QFrame()
        sep.setProperty("role", "separator")
        sep.setFixedWidth(1)
        hb.addWidget(sep)

        # right: options
        panel = QFrame()
        panel.setObjectName("SidePanel")
        panel.setFixedWidth(380)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        head = QWidget()
        head.setObjectName("Transparent")
        hl = QVBoxLayout(head)
        hl.setContentsMargins(16, 16, 16, 4)
        self.lbl_panel_title = QLabel()
        self.lbl_panel_title.setObjectName("PanelTitle")
        hl.addWidget(self.lbl_panel_title)
        pl.addWidget(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.opt_stack = QStackedWidget()
        self.opt_stack.setObjectName("Transparent")
        self.opt_stack.addWidget(self._build_single_options())
        self.opt_stack.addWidget(self._build_merge_options())
        scroll.setWidget(self.opt_stack)
        pl.addWidget(scroll, 1)
        foot = QWidget()
        foot.setObjectName("Transparent")
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(16, 8, 16, 16)
        fl.setSpacing(8)
        self.notice = Notice("", "success")
        self.notice.actionClicked.connect(self.open_result_folder)
        self.notice.hide()
        fl.addWidget(self.notice)
        self.btn_run = button("", "primary", "lg")
        self.btn_run.clicked.connect(self.start)
        fl.addWidget(self.btn_run)
        self.btn_new = button(tr("New conversion"), "ghost")
        self.btn_new.clicked.connect(self.new_conversion)
        fl.addWidget(self.btn_new)
        pl.addWidget(foot)
        hb.addWidget(panel)
        return page

    def _slider(self, default: int) -> tuple[QWidget, QSlider]:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(30, 100)
        s.setValue(default)
        lab = QLabel(f"{default} %")
        lab.setProperty("role", "mono")
        lab.setMinimumWidth(44)
        lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        s.valueChanged.connect(lambda v, lab=lab: lab.setText(f"{v} %"))
        return hbox(s, lab, spacing=10), s

    def _scroll_body(self) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        w.setObjectName("Transparent")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 10, 16, 16)
        lay.setSpacing(12)
        return w, lay

    def _folder_row(self) -> tuple[QWidget, QLineEdit, QPushButton]:
        ed = QLineEdit()
        ed.setReadOnly(True)
        ch = button(tr("Change…"), "secondary", "sm")
        return hbox(ed, ch, spacing=8), ed, ch

    def _build_single_options(self) -> QWidget:
        w, lay = self._scroll_body()
        lay.addWidget(section(tr("File type")))
        seg, self.fmt_group = make_segmented(list(_FMT_LABELS))
        self.fmt_group.idClicked.connect(lambda _i: self._on_format())
        lay.addWidget(seg)

        self.grp_pdf = QWidget()
        self.grp_pdf.setObjectName("Transparent")
        g = QVBoxLayout(self.grp_pdf)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(8)
        g.addWidget(hint(tr("Black-and-white scans stay lossless.")))
        g.addWidget(QLabel(tr("Quality for gray and colour images")))
        row, self.q_pdf = self._slider(85)
        g.addWidget(row)
        lay.addWidget(self.grp_pdf)

        self.grp_tiff = QWidget()
        self.grp_tiff.setObjectName("Transparent")
        g = QVBoxLayout(self.grp_tiff)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(8)
        g.addWidget(QLabel(tr("Compression")))
        self.cmb_tiff = QComboBox()
        self.cmb_tiff.addItem(tr("Automatic (G4 for B/W, otherwise LZW)"), "auto")
        self.cmb_tiff.addItem("LZW", "lzw")
        self.cmb_tiff.addItem(tr("Uncompressed"), "none")
        g.addWidget(self.cmb_tiff)
        lay.addWidget(self.grp_tiff)

        self.grp_png = QWidget()
        self.grp_png.setObjectName("Transparent")
        g = QVBoxLayout(self.grp_png)
        g.setContentsMargins(0, 0, 0, 0)
        g.addWidget(hint(tr("PNG is lossless: the image content stays exactly as it is.")))
        lay.addWidget(self.grp_png)

        self.grp_jpeg = QWidget()
        self.grp_jpeg.setObjectName("Transparent")
        g = QVBoxLayout(self.grp_jpeg)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(8)
        g.addWidget(QLabel(tr("Quality")))
        row, self.q_jpeg = self._slider(90)
        g.addWidget(row)
        g.addWidget(hint(tr("Black-and-white scans get much larger as JPEG. PDF or TIFF is better for them.")))
        lay.addWidget(self.grp_jpeg)

        lay.addWidget(section(tr("File name")))
        self.ed_prefix = QLineEdit()
        self.ed_prefix.setPlaceholderText(tr("optional"))
        self.ed_suffix = QLineEdit()
        self.ed_suffix.setPlaceholderText(tr("optional"))
        lay.addWidget(field_row(tr("Before name"), self.ed_prefix, 110))
        lay.addWidget(field_row(tr("After name"), self.ed_suffix, 110))
        self.lbl_example = QLabel()
        self.lbl_example.setProperty("role", "hint")
        self.lbl_example.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_example.setWordWrap(True)
        lay.addWidget(self.lbl_example)
        self.ed_prefix.textChanged.connect(self._on_name_changed)
        self.ed_suffix.textChanged.connect(self._on_name_changed)

        lay.addWidget(section(tr("Save to")))
        self.cmb_where = QComboBox()
        self.cmb_where.addItem(tr("Next to the original files"), "next")
        self.cmb_where.addItem(tr("In this folder:"), "folder")
        self.cmb_where.currentIndexChanged.connect(self._on_where)
        lay.addWidget(self.cmb_where)
        self.folder_row, self.ed_out, self.btn_out = self._folder_row()
        self.btn_out.clicked.connect(self._choose_out_dir)
        lay.addWidget(self.folder_row)
        self.chk_over = QCheckBox(tr("Overwrite existing files"))
        self.chk_over.setToolTip(tr("If off, existing files are kept and the new file gets a number, e.g. “name (2)”."))
        self.chk_over.toggled.connect(self._on_name_changed)
        lay.addWidget(self.chk_over)
        lay.addStretch(1)
        return w

    def _build_merge_options(self) -> QWidget:
        w, lay = self._scroll_body()
        lay.addWidget(section(tr("Output format")))
        out = QLabel(tr("Output: PDF"))
        out.setStyleSheet("font-weight: 600;")
        lay.addWidget(out)
        lay.addWidget(hint(tr("Black-and-white scans stay lossless.")))
        lay.addWidget(QLabel(tr("Quality for gray and colour images")))
        row, self.q_merge = self._slider(85)
        lay.addWidget(row)
        lay.addWidget(section(tr("File name")))
        self.ed_merge_name = QLineEdit()
        self.ed_merge_name.textEdited.connect(lambda _t: setattr(self, "_merge_name_set", True))
        lay.addWidget(self.ed_merge_name)
        lay.addWidget(section(tr("Save to")))
        self.merge_folder_row, self.ed_merge_dir, self.btn_merge_dir = self._folder_row()
        self.btn_merge_dir.clicked.connect(self._choose_merge_dir)
        lay.addWidget(self.merge_folder_row)
        lay.addStretch(1)
        return w

    # ---------------------------------------------------------------- option helpers
    @property
    def fmt(self) -> str:
        return convert.FORMATS[max(0, self.fmt_group.checkedId())]

    def _on_format(self) -> None:
        f = self.fmt
        self.grp_pdf.setVisible(f == "pdf")
        self.grp_tiff.setVisible(f == "tiff")
        self.grp_png.setVisible(f == "png")
        self.grp_jpeg.setVisible(f == "jpeg")
        self._on_name_changed()

    def _on_where(self) -> None:
        folder = self.cmb_where.currentData() == "folder"
        self.folder_row.setVisible(folder)
        if folder and not self._out_dir:
            self._choose_out_dir(first=True)
        if not folder:
            self._out_dir = None
        self._on_name_changed()

    def _choose_out_dir(self, first: bool = False) -> None:
        start = self._out_dir or (os.path.dirname(self.files[0]) if self.files else "")
        d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), start)
        if d:
            self._out_dir = os.path.normpath(d)
            self.ed_out.setText(self._out_dir)
        elif first and not self._out_dir:
            self.cmb_where.setCurrentIndex(0)
        self._on_name_changed()

    def _choose_merge_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), self.ed_merge_dir.text())
        if d:
            self.ed_merge_dir.setText(os.path.normpath(d))
            self._merge_dir_set = True

    def _on_name_changed(self, *_a) -> None:
        if not self.files:
            self.lbl_example.setText("")
            return
        stem = os.path.splitext(os.path.basename(self.files[0]))[0]
        pre, suf = self.ed_prefix.text(), self.ed_suffix.text()
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
        self.lbl_example.setText(tr("Example: ") + f"<b>{esc(pre)}</b>{esc(stem)}<b>{esc(suf)}</b>"
                                 + convert.EXT[self.fmt])
        self._fill_preview()

    def _plan(self) -> list[tuple[str, str]]:
        return convert.plan_individual(self.files, self.ed_prefix.text(), self.ed_suffix.text(),
                                       self.fmt, self._out_dir, self.chk_over.isChecked())

    def _fill_preview(self) -> None:
        if self.mode != "single":
            return
        self.preview.setUpdatesEnabled(False)
        self.preview.clear()
        for src, dst in self._plan():
            it = QTreeWidgetItem([os.path.basename(src), os.path.basename(dst)])
            it.setToolTip(1, dst)
            self.preview.addTopLevelItem(it)
        self.preview.setUpdatesEnabled(True)

    # ===================================================================== file list
    def browse(self) -> None:
        if self._job is not None:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Select files"), "", tr(FILE_FILTER))
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths: list[str]) -> None:
        found: list[str] = []
        skipped = 0
        for p in paths:
            if os.path.isdir(p):
                try:
                    names = [os.path.join(p, n) for n in os.listdir(p)]
                except OSError:
                    continue
                imgs = [x for x in names if convert.is_input(x)]
                found += convert.sort_files(imgs, "name")
            elif convert.is_input(p):
                found.append(p)
            elif os.path.exists(p):
                skipped += 1
        have = {os.path.normcase(os.path.abspath(f)) for f in self.files}
        added = 0
        for p in convert.sort_files(found, "name"):   # each added batch in natural name order
            key = os.path.normcase(os.path.abspath(p))
            if key in have:
                continue
            have.add(key)
            self.files.append(os.path.normpath(p))
            added += 1
        if added and self.sort_key:
            self.files = convert.sort_files(self.files, self.sort_key, self.sort_reverse)
        if skipped:
            self.toast.show_message(_pl(skipped, "{n} file skipped (not an image format)",
                                        "{n} files skipped (not an image format)"), "warning", ms=6000)
        self._refresh_all()

    def remove_selected(self) -> None:
        if self._job is not None:
            return
        tree = self.order_tree if self.step == "save" and self.mode == "merge" else self.tree
        sel = set(tree.selected_paths())
        if not sel:
            return
        self.files = [f for f in self.files if f not in sel]
        self._refresh_all()

    def clear_files(self) -> None:
        if self._job is not None:
            return
        self.files = []
        self._refresh_all()

    def new_conversion(self) -> None:
        if self._job is not None:
            return
        self.files = []
        self.mode = None
        self.sort_key = None
        self.sort_reverse = False
        self._last_result = None
        self._merge_dir_set = self._merge_name_set = False
        self.notice.hide()
        self.step = "files"
        self._refresh_all()

    def sort_by(self, key: str) -> None:
        if self._job is not None:
            return
        if self.sort_key == key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key, self.sort_reverse = key, False
        self.files = convert.sort_files(self.files, key, self.sort_reverse)
        self._refresh_all()

    def move_selected(self, delta: int) -> None:
        sel = set(self.order_tree.selected_paths())
        if not sel or self._job is not None:
            return
        f = self.files
        idx = [i for i, p in enumerate(f) if p in sel]
        if delta < 0:
            for i in idx:
                if i > 0 and f[i - 1] not in sel:
                    f[i - 1], f[i] = f[i], f[i - 1]
        else:
            for i in reversed(idx):
                if i < len(f) - 1 and f[i + 1] not in sel:
                    f[i + 1], f[i] = f[i], f[i + 1]
        self.sort_key = None
        self._refresh_all()

    def _on_reordered(self) -> None:
        self.files = self.order_tree.paths()
        self.sort_key = None
        self._refresh_all()

    def _refresh_all(self) -> None:
        """Re-fill every view from ``self.files`` and fix the step/enable state."""
        n = len(self.files)
        self.tree.fill(self.files)
        self.files_stack.setCurrentIndex(1 if n else 0)
        total = 0
        for p in self.files:
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
        self.lbl_count.setText(tr("{n} file · {size}" if n == 1 else "{n} files · {size}",
                                  n=n, size=human_size(total)))
        # sort indicators
        names = {"name": 0, "size": 2, "date": 3}
        h = self.tree.header()
        if self.sort_key:
            h.setSortIndicatorShown(True)
            h.setSortIndicator(names[self.sort_key], Qt.SortOrder.DescendingOrder if self.sort_reverse
                               else Qt.SortOrder.AscendingOrder)
        else:
            h.setSortIndicatorShown(False)
        if not n:
            self.step = "files"
            self.mode = None
        self.body.setCurrentIndex(STEPS.index(self.step))
        self._update_steps()
        self._update_buttons()
        if self.step == "save" or n:
            self._refresh_save_page()
        self.toast.reposition() if self.toast.isVisible() else None

    def _update_buttons(self) -> None:
        has = bool(self.files)
        self.btn_remove.setEnabled(bool(self.tree.selectedItems()))
        self.btn_clear.setEnabled(has)
        self.btn_next.setEnabled(has)

    # ===================================================================== save page
    def _refresh_save_page(self) -> None:
        n = len(self.files)
        merge = self.mode == "merge"
        self.centre_stack.setCurrentIndex(1 if merge else 0)
        self.opt_stack.setCurrentIndex(1 if merge else 0)
        self.lbl_panel_title.setText(tr("Combine into one PDF") if merge else tr("Convert individually"))
        if not n:
            return
        if merge:
            self.order_tree.fill(self.files)
            self.lbl_merge_title.setText(_pl(n, "Order of the pages ({n} file)", "Order of the pages ({n} files)"))
            for k, b in self.sort_buttons.items():
                active = self.sort_key == k
                b.setChecked(active)
                arrow = ("  ▼" if self.sort_reverse else "  ▲") if active else ""
                b.setText({"name": tr("Name"), "date": tr("Date"), "size": tr("Size")}[k] + arrow)
            if not self._merge_name_set:
                self.ed_merge_name.setText(convert.merged_default_name(self.files))
            if not self._merge_dir_set:
                self.ed_merge_dir.setText(os.path.dirname(os.path.abspath(self.files[0])))
            self.btn_run.setText(tr("Create PDF"))
        else:
            self.lbl_prev_title.setText(_pl(n, "{n} file will be created", "{n} files will be created"))
            self.btn_run.setText(_pl(n, "Convert {n} file", "Convert {n} files"))
            self._on_format()
            self.folder_row.setVisible(self.cmb_where.currentData() == "folder")
            self.ed_out.setText(self._out_dir or "")

    # ===================================================================== running
    def _options(self) -> convert.Options:
        if self.mode == "merge":
            return convert.Options("pdf", self.q_merge.value(), "auto", True)
        f = self.fmt
        q = {"pdf": self.q_pdf, "jpeg": self.q_jpeg}.get(f)
        return convert.Options(f, q.value() if q else 85, self.cmb_tiff.currentData(), self.chk_over.isChecked())

    def start(self) -> None:
        if self._job is not None or not self.files:
            return
        self.notice.hide()
        files = list(self.files)
        opts = self._options()
        if self.mode == "merge":
            name = self.ed_merge_name.text().strip() or convert.merged_default_name(files)
            if not name.lower().endswith(".pdf"):
                name += ".pdf"
            name = "".join("_" if c in '<>:"/\\|?*' else c for c in name)
            dst = os.path.join(self.ed_merge_dir.text() or os.path.dirname(files[0]), name)
            if os.path.exists(dst):
                r = QMessageBox.question(self, "TIFF Tools",
                                         tr("The file “{name}” already exists.\n\nReplace it?", name=name),
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel)
                if r != QMessageBox.StandardButton.Yes:
                    return
            n = len(files)

            def run(progress, cancel):
                try:
                    pages, errors = convert.merge_to_pdf(files, dst, opts, progress, cancel)
                except convert.Cancelled:
                    raise compose.Cancelled()
                return ("merge", dst, pages, errors)
            self._run(run, lambda f: tr("Creating PDF… {i} of {n}", i=min(n, int(f * n) + 1), n=n))
        else:
            plan = self._plan()
            n = len(plan)

            def run(progress, cancel):
                try:
                    written, errors = convert.run_individual(plan, opts, progress, cancel)
                except convert.Cancelled:
                    raise compose.Cancelled()
                return ("single", written, errors)
            self._run(run, lambda f: tr("Converting… {i} of {n}", i=min(n, int(f * n) + 1), n=n))

    def _run(self, fn, text_for) -> None:
        job = Job(fn, self)
        self._job = job
        self._text_for = text_for
        self.busy.start(text_for(0.0), True)
        job.progressed.connect(self._on_progress)
        job.succeeded.connect(self._on_done)
        job.failed.connect(self._on_failed)
        job.finished.connect(job.deleteLater)
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.body.setEnabled(False)
        self.header.setEnabled(False)
        job.start()

    def _on_progress(self, f: float) -> None:
        if f < 0:
            return
        self.busy.set_progress(f)
        self.busy.set_text(self._text_for(f))

    def _end_busy(self) -> None:
        self._job = None
        self.busy.hide()
        self.body.setEnabled(True)
        self.header.setEnabled(True)
        QApplication.restoreOverrideCursor()

    def _cancel_busy(self) -> None:
        if self._job is not None:
            self._job.cancel()
            self.busy.set_text(tr("Cancelling…"))

    def _on_failed(self, msg: str) -> None:
        self._end_busy()
        if msg == "__cancelled__":
            self.toast.show_message(tr("Cancelled."), "info")
        else:
            self.notice.set(tr("<b>Failed</b> – {msg}", msg=msg), "danger")

    def _on_done(self, res) -> None:
        self._end_busy()
        try:
            self._show_result(res)
        except Exception as e:
            traceback.print_exc()
            self.notice.set(tr("<b>Failed</b> – {msg}", msg=str(e)), "danger")

    def _show_result(self, res) -> None:
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
        if res[0] == "merge":
            _k, dst, pages, errors = res
            self._last_result = dst
            text = _pl(pages, "<b>Done</b> – PDF with {n} page created",
                       "<b>Done</b> – PDF with {n} pages created")
        else:
            _k, written, errors = res
            self._last_result = written[0] if written else None
            text = _pl(len(written), "<b>Done</b> – {n} file created", "<b>Done</b> – {n} files created")
        kind = "success"
        if errors:
            kind = "warning"
            shown = "".join(f"<br>• {esc(e)}" for e in errors[:5])
            more = "<br>" + tr("+ {n} more", n=len(errors) - 5) if len(errors) > 5 else ""
            text += "<br>" + _pl(len(errors), "{n} file could not be converted:", "{n} files could not be converted:") \
                + shown + more
        if res[0] == "single" and not res[1]:
            kind = "danger"
            text = tr("<b>Nothing was created</b>") + text[text.index("<br>"):] if "<br>" in text \
                else tr("<b>Nothing was created</b>")
        self.notice.set(text, kind, tr("Open folder") if self._last_result else None, primary=kind == "success")

    def open_result_folder(self) -> None:
        p = self._last_result
        if not p or not os.path.exists(p):
            return
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", p])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(p)])
        except Exception:
            traceback.print_exc()

    # ===================================================================== events
    def closeEvent(self, e) -> None:
        if self._job is not None:
            e.ignore()
            self.toast.show_message(tr("Please wait for the current task to finish."), "info")
            return
        super().closeEvent(e)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if hasattr(self, "busy"):
            self.busy.reposition() if self.busy.isVisible() else None

    def dragEnterEvent(self, e) -> None:
        if self._job is None and e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            set_prop(self.drop_card, "active", "true")

    def dragLeaveEvent(self, e) -> None:
        set_prop(self.drop_card, "active", "false")

    def dropEvent(self, e) -> None:
        set_prop(self.drop_card, "active", "false")
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths and self._job is None:
            e.acceptProposedAction()
            self.add_paths(paths)
