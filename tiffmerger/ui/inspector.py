"""Right-hand inspector: one page per step (+ the Match points page).

Pages are thin views: they call methods on the main window (`win`) and get `refresh()`ed from
the project state. Programmatic updates block signals to avoid feedback loops.
"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QScrollArea, QSlider, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import geometry as G
from ..core.align import MIN_POINTS
from .icons import icon, pixmap
from .theme import COLORS, make_expander, make_segmented
from ..i18n import num, signed, tr, tr_core
from .widgets import (Notice, button, field_row, fmt_int, hbox, hint, section, spin, value_label)


class Page(QWidget):
    """Title + scrollable content + pinned footer."""

    def __init__(self, win, title: str, subtitle: str | None = None):
        super().__init__()
        self.win = win
        self.setObjectName("Transparent")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget()
        head.setObjectName("Transparent")
        hl = QVBoxLayout(head)
        hl.setContentsMargins(16, 16, 16, 4)
        hl.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("PanelTitle")
        hl.addWidget(self.title)
        self.subtitle = hint(subtitle or "")
        self.subtitle.setVisible(bool(subtitle))
        hl.addWidget(self.subtitle)
        outer.addWidget(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("Transparent")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(16, 10, 16, 16)
        self.body.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        foot = QWidget()
        foot.setObjectName("Transparent")
        self.footer = QVBoxLayout(foot)
        self.footer.setContentsMargins(16, 8, 16, 16)
        self.footer.setSpacing(8)
        outer.addWidget(foot)

    def add(self, w: QWidget) -> QWidget:
        self.body.addWidget(w)
        return w

    def finish(self) -> None:
        self.body.addStretch(1)

    def next_button(self, text: str, step: str) -> QPushButton:
        b = button(text + "  →", "primary")
        b.clicked.connect(lambda: self.win.go_step(step))
        self.footer.addWidget(b)
        return b

    def refresh(self) -> None:  # override
        pass


def _block(*ws):
    class _B:
        def __enter__(self_):
            for w in ws:
                w.blockSignals(True)

        def __exit__(self_, *a):
            for w in ws:
                w.blockSignals(False)
    return _B()


def _dot(color: str) -> QLabel:
    lab = QLabel()
    pm = QPixmap(10, 10)
    pm.fill(Qt.GlobalColor.transparent)
    from PySide6.QtGui import QColor, QPainter
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(0, 0, 10, 10)
    p.end()
    lab.setPixmap(pm)
    lab.setFixedSize(12, 12)
    return lab


def _shrinkable(combo: QComboBox) -> QComboBox:
    """Long sheet names must not widen the inspector."""
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(10)
    return combo


def iso_paper(w_mm: float, h_mm: float) -> str:
    long_, short = max(w_mm, h_mm), min(w_mm, h_mm)
    sizes = [("A0", 1189, 841), ("A1", 841, 594), ("A2", 594, 420), ("A3", 420, 297), ("A4", 297, 210)]
    best = None
    for name, L, S in sizes:
        err = max(abs(long_ - L) / L, abs(short - S) / S)
        if best is None or err < best[1]:
            best = (name, err)
    if best and best[1] < 0.12:
        return f"≈ {best[0]}"
    if long_ > 1189 * 1.12:
        return tr("larger than A0")
    return ""


def fmt_bytes(n: int | None) -> str:
    if n is None:
        return "–"
    if n < 1024 * 1024:
        return f"≈ {max(1, round(n / 1024))} KB"
    return f"≈ {num(n / (1024 * 1024), 1)} MB"


# =========================================================================================
class ImportPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Import"), tr("Add every section of one drawing."))
        self.add(hint(tr("Drag the TIFF or PDF files anywhere onto this window, or browse for them. "
                      "The order doesn't matter – you'll match them up in Align.")))
        self.add(hint(tr("Wrong file? Click it in the list (Ctrl+click for several) and press Del.")))
        self.summary = value_label("")
        self.add(self.summary)
        self.notices = QVBoxLayout()
        self.notices.setSpacing(8)
        holder = QWidget()
        holder.setObjectName("Transparent")
        holder.setLayout(self.notices)
        self.add(holder)
        self.finish()
        self.next = self.next_button(tr("Next: Align"), "align")

    def set_notices(self, items: list[tuple[str, str]]) -> None:
        while self.notices.count():
            it = self.notices.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for text, kind in items:
            self.notices.addWidget(Notice(text, kind))

    def refresh(self) -> None:
        p = self.win.project
        n = len(p.layers)
        self.next.setEnabled(n > 0)
        if not n:
            self.summary.setText("")
            return
        dpis = sorted({int(round(l.dpi[0])) for l in p.layers if l.dpi})
        dpi = (" · " + " / ".join(f"{d} dpi" for d in dpis)) if dpis else ""
        bw = tr("black & white") if all(l.bilevel for l in p.layers) else tr("grayscale")
        count = tr("{n} sheet", n=n) if n == 1 else tr("{n} sheets", n=n)
        self.summary.setText(f"{count}{dpi} · {bw}")


# =========================================================================================
class CropPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Crop"))
        self.prev = QPushButton()
        self.prev.setIcon(icon("chevron_left"))
        self.prev.setProperty("size", "sm")
        self.prev.setToolTip(tr("Previous sheet"))
        self.next_s = QPushButton()
        self.next_s.setIcon(icon("chevron_right"))
        self.next_s.setProperty("size", "sm")
        self.next_s.setToolTip(tr("Next sheet"))
        self.which = QLabel()
        self.which.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.which.setProperty("role", "value")
        self.prev.clicked.connect(lambda: win.cycle_selection(-1))
        self.next_s.clicked.connect(lambda: win.cycle_selection(+1))
        self.add(hbox(self.prev, self.which, self.next_s))
        self.add(hint(tr("The sheets are shown aligned, the others faintly behind. Pull the frame "
                      "in until no black film border reaches into the neighbouring sheet.")))
        self.size = value_label("")
        self.add(self.size)
        b1 = button(tr("Auto-trim film border"), "secondary", icon=icon("trim"))
        b1.clicked.connect(win.auto_trim_selected)
        b2 = button(tr("Trim all sheets"), "secondary", "sm")
        b2.setToolTip(tr("Auto-trim the film border on every sheet"))
        b2.clicked.connect(win.auto_trim_all)
        b3 = button(tr("Reset"), "secondary", "sm", icon("refresh"))
        b3.setToolTip(tr("Use the whole image"))
        b3.clicked.connect(win.reset_crop)
        self.add(b1)
        self.add(hbox(b2, b3))
        self.add(section(tr("Orientation")))
        rl = button(tr("90° left"), "secondary", "sm", icon("rotate_left"))
        rr = button(tr("90° right"), "secondary", "sm", icon("rotate_right"))
        rl.clicked.connect(lambda: win.rotate_quarter(win.selected_id, -1))
        rr.clicked.connect(lambda: win.rotate_quarter(win.selected_id, +1))
        self.add(hbox(rl, rr))
        self.invert = QCheckBox(tr("Negative film (invert)"))
        self.invert.toggled.connect(lambda on: win.set_inverted(win.selected_id, on))
        self.add(self.invert)
        self.add(hint(tr("Use these if a section was scanned sideways or as a negative "
                      "(white lines on black).")))
        self.finish()
        self.next_button(tr("Next: Finish"), "finish")

    def refresh(self) -> None:
        p = self.win.project
        l = p.layer(self.win.selected_id)
        n = len(p.layers)
        if l is None:
            self.which.setText("–")
            self.size.setText("")
            return
        idx = n - 1 - p.layers.index(l)  # numbered like the sheet list (top = 1)
        self.which.setText(f"{l.name}  ·  {idx + 1} / {n}")
        self.which.setToolTip(l.path)
        self.prev.setEnabled(n > 1)
        self.next_s.setEnabled(n > 1)
        x0, y0, x1, y1 = l.crop
        self.size.setText(tr("Crop") + f"  {fmt_int(x1 - x0)} × {fmt_int(y1 - y0)} px\n"
                          + tr("Scan") + f"  {fmt_int(l.width)} × {fmt_int(l.height)} px")
        with _block(self.invert):
            self.invert.setChecked(l.inverted)


# =========================================================================================
class AlignPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Align"))
        self.moving = QComboBox()
        self.target = QComboBox()
        self.moving.currentIndexChanged.connect(self._moving_changed)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.add(self._labeled(_dot(COLORS["overlay_mov_red"]), tr("Sheet to move"), self.moving))
        self.add(self._labeled(_dot(COLORS["overlay_ref_cyan"]), tr("Align to"), self.target))
        self.match = button(tr("Match points"), "primary", "lg", icon("points", "#ffffff"))
        self.match.setIconSize(QSize(20, 20))
        self.match.setToolTip(tr("Click the same detail in both sheets – they align themselves (P)"))
        self.match.clicked.connect(win.enter_match_mode)
        self.add(self.match)
        self.auto = button(tr("Align automatically"), "secondary", icon=icon("auto"))
        self.auto.setToolTip(tr("Find matching details automatically"))
        self.auto.clicked.connect(win.auto_align)
        self.add(self.auto)
        self.auto_all = button(tr("Align all sheets automatically"), "secondary", icon=icon("auto"))
        self.auto_all.setToolTip(tr("Aligns every sheet onto its neighbour, one after the other"))
        self.auto_all.clicked.connect(win.auto_align_all)
        self.add(self.auto_all)
        self.notice = Notice("", "info")
        self.notice.actionClicked.connect(win.on_align_notice_action)
        self.add(self.notice)

        self.add(section(tr("View")))
        seg, self.view_group = make_segmented([tr("Color overlay"), tr("Normal")])
        self.view_group.idClicked.connect(lambda i: win.set_overlay("color" if i == 0 else "normal"))
        self.add(seg)
        self.view_hint = hint(tr("Aligned lines turn dark. Red or cyan fringes show where the sheets still differ."))
        self.add(self.view_hint)

        self.add(section(tr("Fine-tune")))
        self.x = spin(1, -1e7, 1e7, 1.0, " px")
        self.y = spin(1, -1e7, 1e7, 1.0, " px")
        self.rot = spin(3, -360, 360, 0.01, " °")
        self.x.valueChanged.connect(lambda v: win.set_position(x=v))
        self.y.valueChanged.connect(lambda v: win.set_position(y=v))
        self.rot.valueChanged.connect(win.set_rotation)
        self.add(field_row(tr("Rotation"), self.rot))
        steps = []
        for d in (-0.1, -0.01, 0.01, 0.1):
            t = signed(d, 2 if abs(d) < 0.05 else 1)
            b = button(t, "secondary", "sm")
            b.setStyleSheet("padding: 0 4px;")   # five buttons must fit the 288 px column
            b.setToolTip(tr("Rotate {t}° around the pivot", t=t))
            b.clicked.connect(lambda _=False, d=d: win.rotate_by(d))
            steps.append(b)
        reset = QPushButton()
        reset.setProperty("size", "sm")
        reset.setStyleSheet("padding: 0 4px;")
        reset.setIcon(icon("refresh"))
        reset.setToolTip(tr("Reset rotation to 0°"))
        reset.clicked.connect(win.reset_rotation)
        self.add(hbox(*steps, reset, spacing=6))

        adv = QWidget()
        adv.setObjectName("Transparent")
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 4, 0, 0)
        al.setSpacing(8)
        self.scale = spin(3, 50, 200, 0.01, " %")
        self.scale.valueChanged.connect(win.set_scale_percent)
        al.addWidget(field_row("X", self.x))
        al.addWidget(field_row("Y", self.y))
        al.addWidget(field_row(tr("Scale"), self.scale))
        self.lock = QCheckBox(tr("Base sheet can't be moved"))
        self.lock.setChecked(True)
        self.lock.toggled.connect(win.set_lock_base)
        al.addWidget(self.lock)
        exp = make_expander(tr("Advanced"), adv)
        self.add(exp)
        self.add(adv)
        self.finish()
        self.next_button(tr("Next: Crop"), "crop")

    def _labeled(self, dot: QLabel, text: str, combo: QComboBox) -> QWidget:
        lab = QLabel(text)
        lab.setObjectName("FieldLabel")
        _shrinkable(combo)
        w = QWidget()
        w.setObjectName("Transparent")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        v.addWidget(hbox(dot, lab, None, spacing=6))
        v.addWidget(combo)
        return w

    def _moving_changed(self, i: int) -> None:
        lid = self.moving.itemData(i)
        if lid is not None:
            self.win.select(lid)

    def _target_changed(self, i: int) -> None:
        lid = self.target.itemData(i)
        if lid is not None:
            self.win.set_target(lid)

    def refresh(self) -> None:
        w = self.win
        p = w.project
        base = p.base()
        mov = p.layer(w.selected_id)
        with _block(self.moving, self.target, self.x, self.y, self.rot, self.scale, self.lock):
            self.moving.clear()
            for l in p.layers:
                if base is None or l.id != base.id:
                    self.moving.addItem(l.name, l.id)
            if mov is not None:
                self.moving.setCurrentIndex(max(0, self.moving.findData(mov.id)))
            self.target.clear()
            for l in p.layers:
                if mov is None or l.id != mov.id:
                    self.target.addItem(l.name + (tr("  (base)") if base is not None and l.id == base.id else ""), l.id)
            if w.target_id is not None:
                self.target.setCurrentIndex(max(0, self.target.findData(w.target_id)))
            self.view_group.button(0 if w.overlay == "color" else 1).setChecked(True)
            self.lock.setChecked(w.lock_base)
            ok = mov is not None and (base is None or mov.id != base.id or not w.lock_base)
            for x in (self.x, self.y, self.rot, self.scale):
                x.setEnabled(ok)
            self.match.setEnabled(mov is not None and w.target_id is not None)
            self.auto.setEnabled(mov is not None and w.target_id is not None)
            self.auto_all.setVisible(len(w.project.layers) >= 3)
            if mov is not None:
                cx, cy = mov.crop_center_world()
                self.x.setValue(cx)
                self.y.setValue(cy)
                d = G.decompose(mov.matrix)
                self.rot.setValue(d["angle"])
                self.scale.setValue(d["scale"] * 100.0)
        self.view_hint.setVisible(w.overlay == "color")


# =========================================================================================
def _model_items():
    return [("rigid", tr("Rotate + move")), ("similarity", tr("Rotate + move + resize")),
            ("perspective", tr("Perspective (tilted shot) · 4+ pairs")),
            ("flexible", tr("Fix warping (bend to fit) · 5+ pairs"))]


class MatchPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Match points"))
        self.add(hint(tr("Click a detail on the <b>left</b>, then the same detail on the <b>right</b>. "
                      "2 pairs align the sheets; add 5 or more to also correct warping. Spread them "
                      "out. Drag a marker to adjust, right-click to delete.")))
        self.add(section(tr("Correction")))
        self.model = QComboBox()
        for key, text in _model_items():
            self.model.addItem(text, key)
        _shrinkable(self.model)
        self.model.currentIndexChanged.connect(lambda _: win.update_fit())
        self.add(self.model)
        self.snap = QCheckBox(tr("Snap to matching detail"))
        self.snap.setChecked(True)
        self.snap.toggled.connect(win.set_snap)
        self.add(self.snap)
        self.add(hint(tr("Hold Alt while clicking to place a point exactly where you click.")))
        self.notice = Notice("", "info")
        self.notice.actionClicked.connect(self._suggest)
        self.add(self.notice)
        self._suggestion = None

        det = QWidget()
        det.setObjectName("Transparent")
        dl = QVBoxLayout(det)
        dl.setContentsMargins(0, 4, 0, 0)
        dl.setSpacing(8)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([tr("Pair"), tr("Error")])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setFixedHeight(150)
        self.table.cellClicked.connect(lambda r, c: win.match_view.highlight_pair(r))
        dl.addWidget(self.table)
        self.stats = value_label("")
        self.stats.setWordWrap(True)
        dl.addWidget(self.stats)
        self.add(make_expander(tr("Details"), det))
        self.add(det)
        self.finish()
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        clear = button(tr("Clear"), "ghost", icon=icon("trash"))
        clear.clicked.connect(win.clear_points)
        cancel = button(tr("Cancel"), "secondary")
        cancel.setToolTip(tr("Back to the overview without applying (Esc)"))
        cancel.clicked.connect(lambda: win.exit_match_mode(False))
        rl.addWidget(clear)
        rl.addStretch(1)
        rl.addWidget(cancel)
        self.footer.addWidget(row)
        self.apply = button(tr("Apply alignment"), "primary", "lg", icon("check", "#ffffff"))
        self.apply.clicked.connect(win.apply_match)
        self.footer.addWidget(self.apply)

    def current_model(self) -> str:
        return self.model.currentData()

    def set_model(self, key: str) -> None:
        i = self.model.findData(key)
        if i >= 0:
            self.model.setCurrentIndex(i)

    def _suggest(self) -> None:
        if self._suggestion:
            self.set_model(self._suggestion)

    def show_need(self, n: int, model: str) -> None:
        need = MIN_POINTS[model]
        self._suggestion = None
        self.apply.setEnabled(False)
        if n == 1:
            msg = tr("1 pair placed – this correction needs {need}.", need=need)
        elif n:
            msg = tr("{n} pairs placed – this correction needs {need}.", n=n, need=need)
        else:
            msg = tr("No pairs yet – start by clicking a sharp detail (a corner, a crossing, "
                     "a circle centre) in the left sheet.")
        self.notice.set(msg, "info")
        self.table.setRowCount(0)
        self.stats.setText("")

    def show_fit(self, fit, n: int) -> None:
        self._suggestion = getattr(fit, "suggestion", None)
        good = fit.well_conditioned and fit.max_residual <= 2.5
        kind = "success" if good else "warning"
        label = {"similarity": tr("Use: Rotate + move + resize"), "perspective": tr("Use: Perspective"),
                 "flexible": tr("Use: Fix warping")}.get(self._suggestion or "", None)
        detail = (tr("{n} pairs", n=n) if fit.warp is not None
                  else tr("{n} pairs · largest error {e} px", n=n, e=num(fit.max_residual, 1)))
        self.notice.set(f"<b>{tr_core(fit.message)}</b><br>{detail}", kind, label)
        self.apply.setEnabled(True)
        res = list(fit.residuals)
        self.table.setRowCount(len(res))
        for i, r in enumerate(res):
            a = QTableWidgetItem(str(i + 1))
            b = QTableWidgetItem(f"{num(r, 2)} px")
            if r > 2.5:
                b.setForeground(Qt.GlobalColor.yellow)
            self.table.setItem(i, 0, a)
            self.table.setItem(i, 1, b)
        sx, sy = fit.scale_xy
        self.stats.setText(tr("RMS {rms} px · rotation {rot}° · scale {sc} %", rms=num(fit.rms, 2),
                              rot=signed(fit.angle_deg, 3), sc=num(fit.scale * 100, 3)))

    def refresh(self) -> None:
        pass


# =========================================================================================
class FinishPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Finish"))
        self.add(section(tr("Rotate drawing")))
        self.angle = spin(2, -180, 180, 0.01, " °")
        self.angle.valueChanged.connect(win.set_output_angle)
        self.add(field_row(tr("Angle"), self.angle))
        steps = []
        for d in (-0.1, -0.01, 0.01, 0.1):
            b = button(signed(d, 2 if abs(d) < 0.05 else 1), "secondary", "sm")
            b.clicked.connect(lambda _=False, d=d: win.set_output_angle(win.project.output_angle + d))
            steps.append(b)
        self.add(hbox(*steps))
        l90 = button(tr("90° left"), "secondary", "sm", icon("rotate_left"))
        r90 = button(tr("90° right"), "secondary", "sm", icon("rotate_right"))
        l90.clicked.connect(lambda: win.set_output_angle(win.project.output_angle - 90))
        r90.clicked.connect(lambda: win.set_output_angle(win.project.output_angle + 90))
        self.add(hbox(l90, r90))
        self.straighten = button(tr("Straighten with 2 points"), "secondary", icon=icon("straighten"))
        self.straighten.setCheckable(True)
        self.straighten.toggled.connect(lambda on: win.set_tool("straighten" if on else "crop"))
        self.add(self.straighten)
        self.sbox = QWidget()
        self.sbox.setObjectName("Transparent")
        sl = QVBoxLayout(self.sbox)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(6)
        self.sstatus = hint("")
        sl.addWidget(self.sstatus)
        self.sapply = button(tr("Apply"), "primary", "sm", icon("check", "#ffffff"))
        self.sapply.clicked.connect(win.apply_straighten)
        scancel = button(tr("Cancel"), "secondary", "sm")
        scancel.clicked.connect(lambda: win.set_tool("crop"))
        sl.addWidget(hbox(self.sapply, scancel))
        self.add(self.sbox)
        self.sbox.hide()

        self.add(section(tr("Crop")))
        self.size = value_label("")
        self.add(self.size)
        fit = button(tr("Fit to sheets"), "secondary", "sm", icon("fit"))
        fit.setToolTip(tr("Fit the crop frame to all sheets"))
        fit.clicked.connect(win.crop_fit_sheets)
        trim = button(tr("Trim to content"), "secondary", "sm", icon("trim"))
        trim.setToolTip(tr("Crop to the drawn content"))
        trim.clicked.connect(win.crop_trim_content)
        self.add(hbox(fit, trim))
        self.add(hint(tr("Drag the frame edges on the canvas to crop the merged drawing – pull them "
                      "inside any black film border that is left at the outside.")))

        self.add(section(tr("Overlap")))
        seg, self.overlap_group = make_segmented([tr("Seam"), tr("Fill in"), tr("Combine")])
        self.overlap_group.idClicked.connect(lambda i: win.set_overlap(["seam", "fill", "darken"][i]))
        self.add(seg)
        self.overlap_note = hint("")
        self.add(self.overlap_note)
        self.add(section(tr("Clean up")))
        self.clean = QCheckBox(tr("Remove specks only one scan has"))
        self.clean.setToolTip(tr("Where the scans overlap, real lines appear in both. Small dots that "
                                 "only one scan shows (dust, scanner noise) are removed – but only "
                                 "where both scans clearly agree on the surrounding lines."))
        self.clean.toggled.connect(win.set_clean_specks)
        self.add(self.clean)
        self.desp = QCheckBox(tr("Also remove tiny dots everywhere"))
        self.desp.setToolTip(tr("Removes isolated dots of a few pixels anywhere in the drawing. "
                                "Larger dots (e.g. in dash-dot lines) are kept."))
        self.desp.toggled.connect(win.set_despeckle)
        self.add(self.desp)
        adv = QWidget()
        adv.setObjectName("Transparent")
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 4, 0, 0)
        self.top = QCheckBox(tr("Top sheet covers (uses the list order)"))
        self.top.toggled.connect(lambda on: win.set_overlap("top" if on else "fill"))
        al.addWidget(self.top)
        self.add(make_expander(tr("Advanced"), adv))
        self.add(adv)
        self.finish()
        self.next_button(tr("Next: Export"), "export")

    def update_straighten(self) -> None:
        on = self.win.tool == "straighten"
        self.sbox.setVisible(on)
        if not on:
            return
        n = self.win.canvas.straighten_points()
        ang = self.win.canvas.straighten_angle()
        if n == 0:
            self.sstatus.setText(tr("Click a point on a long straight line (zoom in for precision)."))
        elif n == 1:
            self.sstatus.setText(tr("Now zoom out, move to the other end of the same line, zoom in "
                                    "and click the second point."))
        else:
            dev = ang - round(ang / 90.0) * 90.0 if ang is not None else 0.0
            self.sstatus.setText(tr("The line is off by {d}°. Drag a point to fine-tune, then Apply.",
                                    d=signed(dev, 3)))
        self.sapply.setEnabled(n == 2 and ang is not None)

    def refresh(self) -> None:
        p = self.win.project
        with _block(self.angle, self.top, self.straighten, self.clean, self.desp):
            self.clean.setChecked(p.clean_specks)
            self.desp.setChecked(p.despeckle)
            self.angle.setValue(p.output_angle)
            self.top.setChecked(p.overlap == "top")
            self.straighten.setChecked(self.win.tool == "straighten")
        self.update_straighten()
        if p.overlap in ("seam", "fill", "darken"):
            self.overlap_group.button(["seam", "fill", "darken"].index(p.overlap)).setChecked(True)
        x0, y0, x1, y1 = p.output_rect()
        self.size.setText(f"{fmt_int(x1 - x0)} × {fmt_int(y1 - y0)} px")
        self.overlap_note.setText({
            "seam": tr("Each spot comes from one sheet; the cut runs down the middle of the overlap. "
                       "Cleanest result – no doubled lines."),
            "fill": tr("Like Seam, plus details only the other scan has (faded spots, gaps in lines) "
                       "are filled in – without doubling or thickening lines. Recommended."),
            "darken": tr("Combines the lines of all scans – fills gaps where one scan lost part "
                         "of a line. Best after the distortion is corrected; otherwise lines can "
                         "look doubled."),
            "top": tr("Sheets higher in the list cover the ones below."),
        }[p.overlap])


# =========================================================================================
class ExportPage(Page):
    def __init__(self, win):
        super().__init__(win, tr("Export"))
        self.preview_note = hint(tr("The canvas shows exactly what will be saved."))
        self.add(self.preview_note)

        self.add(section(tr("Format")))
        seg, self.fmt_group = make_segmented(["TIFF", "PDF"])
        self.fmt_group.idClicked.connect(lambda i: win.set_export_format(["tiff", "pdf"][i]))
        self.add(seg)
        self.add(section(tr("Color")))
        seg2, self.bw_group = make_segmented([tr("Black && white"), tr("Grayscale")])
        self.bw_group.idClicked.connect(lambda i: win.set_bw(i == 0))
        self.add(seg2)
        self.thr = QSlider(Qt.Orientation.Horizontal)
        self.thr.setRange(20, 235)
        self.thr.valueChanged.connect(win.set_threshold)
        self.thr_label = QLabel()
        self.thr_label.setObjectName("FieldLabel")
        self.thr_row = hbox(self.thr_label, self.thr)
        self.thr_label.setFixedWidth(96)
        self.add(self.thr_row)
        self.dpi = QSpinBox()
        self.dpi.setRange(50, 2400)
        self.dpi.setSuffix(" dpi")
        self.dpi.setKeyboardTracking(False)
        self.dpi.valueChanged.connect(win.set_dpi)
        self.add(field_row(tr("Resolution"), self.dpi, 80))

        self.add(section(tr("Output")))
        self.info = value_label("")
        self.info.setWordWrap(True)
        self.add(self.info)

        self.result = Notice("", "success")
        self.result.actionClicked.connect(win.open_export_folder)
        self.add(self.result)
        self.next_drawing = button(tr("Start next drawing"), "ghost", icon=icon("plus"))
        self.next_drawing.clicked.connect(win.start_next_drawing)
        self.next_drawing.hide()
        self.add(self.next_drawing)
        self.finish()
        self.export = button(tr("Export…"), "primary", "lg", icon("export", "#ffffff"))
        self.export.setIconSize(QSize(20, 20))
        self.export.setToolTip(tr("Save the merged drawing (Ctrl+E)"))
        self.export.clicked.connect(win.export_primary)
        self.footer.addWidget(self.export)
        self.save_as = button(tr("Save as…"), "ghost")
        self.save_as.clicked.connect(win.export_now)
        self.save_as.hide()
        self.footer.addWidget(self.save_as)

    def set_preview(self, img_qimage, est_bytes) -> None:
        self._est = est_bytes
        self.refresh()

    def refresh(self) -> None:
        w = self.win
        p = w.project
        bw = p.effective_bw()
        dpi = p.effective_dpi() or 300
        with _block(self.thr, self.dpi):
            self.thr.setValue(p.threshold)
            self.dpi.setValue(int(round(dpi)))
        self.fmt_group.button(0 if w.export_fmt == "tiff" else 1).setChecked(True)
        self.bw_group.button(0 if bw else 1).setChecked(True)
        self.thr_row.setVisible(bw and not all(l.bilevel for l in p.visible_layers()))
        quick = w.batch_default_path()
        if quick:
            self.export.setText(tr("Save"))
            self.export.setToolTip(tr("Saves next to the scans (Ctrl+E)") + "\n" + quick)
            self.next_drawing.setText(tr("Continue with next drawing →"))
            self.next_drawing.setVisible(w.batch_idx in w.batch_saved)
        else:
            self.export.setText(tr("Export…"))
            self.export.setToolTip(tr("Save the merged drawing (Ctrl+E)"))
            self.next_drawing.setText(tr("Start next drawing"))
        self.save_as.setVisible(bool(quick))
        self.thr_label.setText(tr("Threshold {v}", v=p.threshold))
        x0, y0, x1, y1 = p.output_rect()
        W, H = math.ceil(x1 - x0), math.ceil(y1 - y0)
        mm_w, mm_h = W / dpi * 25.4, H / dpi * 25.4
        paper = iso_paper(mm_w, mm_h)
        comp = ("CCITT G4" if bw else "LZW") if w.export_fmt == "tiff" else ("CCITT G4" if bw else "JPEG")
        self.info.setText(f"{fmt_int(W)} × {fmt_int(H)} px\n{fmt_int(mm_w)} × {fmt_int(mm_h)} mm"
                          f"{'  ·  ' + paper if paper else ''}\n"
                          f"{tr('1-bit') if bw else tr('8-bit gray')} · {comp} · {fmt_bytes(getattr(self, '_est', None))}")
        quick = w.batch_default_path()
        if quick:
            self.info.setText(self.info.text() + "\n\n" + tr("File: {name}", name=os.path.basename(quick))
                              + "\n" + tr("Folder: {folder}", folder=os.path.dirname(quick).replace("\\", "\\\u200b")))
