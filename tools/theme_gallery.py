"""Offscreen design-review gallery (not part of the app). Run: python tools/theme_gallery.py"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, QSize, Qt  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFrame,  # noqa: E402
                               QGridLayout, QHBoxLayout, QLabel, QMainWindow, QProgressBar, QPushButton,
                               QScrollArea, QSlider, QStatusBar, QToolButton, QVBoxLayout, QWidget)

from tiffmerger.ui import icons  # noqa: E402
from tiffmerger.ui.icons import icon, logo_pixmap, pixmap  # noqa: E402
from tiffmerger.ui.theme import (COLORS, add_shadow, apply_theme, make_expander, make_segmented,  # noqa: E402
                                 make_step_button, set_prop, set_step_state)


def hline():
    f = QFrame()
    f.setProperty("role", "separator")
    f.setFixedHeight(1)
    return f


def vline(h=24):
    f = QFrame()
    f.setProperty("role", "separator")
    f.setFixedSize(1, h)
    return f


def lbl(text, obj=None, role=None, wrap=False):
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    if role:
        l.setProperty("role", role)
    l.setWordWrap(wrap)
    return l


def notice(kind, ic, text):
    f = QFrame()
    f.setProperty("role", "notice")
    f.setProperty("kind", kind)
    lay = QHBoxLayout(f)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(10)
    col = {"info": COLORS["accent_fg"], "warning": COLORS["warning"], "success": COLORS["success"],
           "danger": COLORS["danger"]}[kind]
    i = QLabel()
    i.setPixmap(pixmap(ic, col, 18))
    i.setAlignment(Qt.AlignTop)
    lay.addWidget(i)
    t = QLabel(text)
    t.setWordWrap(True)
    lay.addWidget(t, 1)
    return f


def tool_btn(name, tip, checked=False, obj="ToolButton"):
    b = QToolButton()
    b.setObjectName(obj)
    b.setIcon(icon(name, size=20))
    b.setIconSize(QSize(20, 20))
    b.setCheckable(True)
    b.setChecked(checked)
    b.setToolTip(tip)
    return b


def thumb(w, h, dark=False):
    from PySide6.QtGui import QPixmap
    pm = QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(QColor(COLORS["canvas_bg"]))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#e9ecf1"))
    p.setPen(Qt.NoPen)
    r = QRectF(6, 6, w - 12, h - 12)
    p.drawRoundedRect(r, 2, 2)
    p.setPen(QPen(QColor("#9aa3b0"), 1))
    for k in range(1, 5):
        y = r.top() + k * r.height() / 5
        p.drawLine(QPointF(r.left() + 6, y), QPointF(r.right() - 6 - (k % 2) * 14, y))
    p.end()
    l = QLabel()
    l.setObjectName("Thumb")
    l.setPixmap(pm)
    l.setFixedSize(w, h)
    return l


def sheet_card(name, meta, selected=False, base=False):
    c = QFrame()
    c.setObjectName("SheetCard")
    c.setProperty("selected", "true" if selected else "false")
    lay = QHBoxLayout(c)
    lay.setContentsMargins(10, 10, 8, 10)
    lay.setSpacing(12)
    lay.addWidget(thumb(56, 56))
    col = QVBoxLayout()
    col.setSpacing(2)
    top = QHBoxLayout()
    top.setSpacing(6)
    t = lbl(name, "CardTitle")
    top.addWidget(t)
    if base:
        top.addWidget(lbl("Base", "Badge"))
    top.addStretch(1)
    col.addLayout(top)
    col.addWidget(lbl(meta, "CardMeta"))
    row = QHBoxLayout()
    row.setSpacing(0)
    for n in ("eye", "more"):
        b = QToolButton()
        b.setIcon(icon(n, COLORS["text_muted"], 18))
        b.setIconSize(QSize(18, 18))
        b.setFixedSize(28, 28)
        row.addWidget(b)
    row.addStretch(1)
    col.addLayout(row)
    lay.addLayout(col, 1)
    return c


class Canvas(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(COLORS["canvas_bg"]))
        # subtle dot grid
        p.setPen(QPen(QColor(255, 255, 255, 10), 2))
        for x in range(12, self.width(), 24):
            for y in range(12, self.height(), 24):
                p.drawPoint(x, y)
        # two sheets in colour-overlay look
        a = QRectF(150, 130, 330, 460)
        b = QRectF(400, 150, 330, 460)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#f2f4f7"))
        p.drawRect(a)
        p.drawRect(b)
        p.setCompositionMode(QPainter.CompositionMode_Multiply)
        p.setBrush(QColor(COLORS["overlay_ref_cyan"]))
        p.drawRect(a)
        p.setBrush(QColor(COLORS["overlay_mov_red"]))
        p.drawRect(b)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(0, 0, 0, 150), 1.5))
        for i in range(10):
            y = 170 + i * 38
            p.drawLine(QPointF(170, y), QPointF(460, y))
            p.drawLine(QPointF(420, y + 14), QPointF(710, y + 14))
        p.setPen(QPen(QColor(COLORS["accent"]), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(b)
        # pivot crosshair
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        c = QPointF(440, 380)
        p.drawEllipse(c, 7, 7)
        p.drawLine(QPointF(c.x() - 14, c.y()), QPointF(c.x() + 14, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - 14), QPointF(c.x(), c.y() + 14))


def build_window() -> QMainWindow:
    w = QMainWindow()
    w.resize(1400, 860)
    w.setWindowTitle("TIFF Merger – theme gallery")
    w.setWindowIcon(icons.app_icon())
    central = QWidget()
    w.setCentralWidget(central)
    root = QVBoxLayout(central)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)

    # ---- header ----
    header = QFrame()
    header.setObjectName("Header")
    header.setFixedHeight(52)
    h = QHBoxLayout(header)
    h.setContentsMargins(16, 0, 12, 0)
    h.setSpacing(10)
    logo = QLabel()
    logo.setPixmap(logo_pixmap(28))
    h.addWidget(logo)
    h.addWidget(lbl("TIFF Merger", "AppTitle"))
    h.addStretch(1)
    steps = [("Import", "done"), ("Crop", "done"), ("Align", "current"), ("Finish", "upcoming"), ("Export", "upcoming")]
    grp = QButtonGroup(header)
    for i, (t, st) in enumerate(steps, 1):
        b = make_step_button(i, t, st)
        b.setCheckable(True)
        b.setChecked(st == "current")
        grp.addButton(b)
        h.addWidget(b)
        if i < len(steps):
            ch = QLabel()
            ch.setPixmap(pixmap("chevron_right", COLORS["text_disabled"], 14))
            h.addWidget(ch)
    h.addStretch(1)
    for n, tip, en in (("undo", "Undo", True), ("redo", "Redo", False)):
        b = QToolButton()
        b.setObjectName("HeaderButton")
        b.setIcon(icon(n, size=20))
        b.setIconSize(QSize(20, 20))
        b.setEnabled(en)
        b.setToolTip(tip)
        h.addWidget(b)
    h.addWidget(vline(20))
    hb = QToolButton()
    hb.setObjectName("HeaderButton")
    hb.setIcon(icon("help", size=20))
    hb.setIconSize(QSize(20, 20))
    h.addWidget(hb)
    root.addWidget(header)

    body = QHBoxLayout()
    body.setSpacing(0)
    root.addLayout(body, 1)

    # ---- left panel ----
    left = QFrame()
    left.setObjectName("SidePanel")
    left.setFixedWidth(260)
    ll = QVBoxLayout(left)
    ll.setContentsMargins(16, 16, 16, 16)
    ll.setSpacing(12)
    ll.addWidget(lbl("Sheets", "PanelTitle"))
    ll.addWidget(sheet_card("drawing_A.tif", "21 400 × 14 900 · 400 dpi", selected=False, base=True))
    ll.addWidget(sheet_card("drawing_B.tif", "21 380 × 14 910 · 400 dpi", selected=True))
    ll.addStretch(1)
    add = QPushButton("  Add sheets")
    add.setIcon(icon("plus", size=18))
    add.setIconSize(QSize(18, 18))
    ll.addWidget(add)
    body.addWidget(left)
    sep = QFrame()
    sep.setProperty("role", "separator")
    sep.setFixedWidth(1)
    body.addWidget(sep)

    # ---- canvas ----
    canvas = Canvas()
    canvas.setObjectName("CanvasHost")
    body.addWidget(canvas, 1)

    palette = QFrame(canvas)
    palette.setObjectName("FloatingBar")
    pl = QVBoxLayout(palette)
    pl.setContentsMargins(6, 6, 6, 6)
    pl.setSpacing(4)
    pg = QButtonGroup(palette)
    for i, (n, tip) in enumerate((("move", "Move"), ("rotate", "Rotate"), ("pivot", "Set pivot"), ("hand", "Hand"))):
        b = tool_btn(n, tip, i == 0)
        pg.addButton(b)
        pl.addWidget(b)
    palette.adjustSize()
    palette.move(16, 16)
    add_shadow(palette)

    zoom = QFrame(canvas)
    zoom.setObjectName("FloatingBar")
    zl = QHBoxLayout(zoom)
    zl.setContentsMargins(6, 6, 6, 6)
    zl.setSpacing(2)
    zl.addWidget(tool_btn("zoom_out", "Zoom out", obj="ToolButton"))
    z = lbl("63 %", "ZoomLabel")
    z.setAlignment(Qt.AlignCenter)
    zl.addWidget(z)
    zl.addWidget(tool_btn("zoom_in", "Zoom in"))
    zl.addWidget(vline(20))
    zl.addWidget(tool_btn("fit", "Fit"))
    zl.addWidget(tool_btn("one_to_one", "1:1"))
    for i in range(zl.count()):
        wd = zl.itemAt(i).widget()
        if isinstance(wd, QToolButton):
            wd.setCheckable(False)
    zoom.adjustSize()
    canvas._zoom = zoom
    canvas._hint = hint = QLabel("Drag to move the sheet  ·  Arrows nudge 1 px (Shift 10 px)  ·  [ ] rotate 0.01°", canvas)
    hint.setObjectName("HintStrip")
    hint.adjustSize()
    add_shadow(zoom)
    add_shadow(hint)

    def relayout(ev=None):
        zoom.move((canvas.width() - zoom.width()) // 2, canvas.height() - zoom.height() - 16)
        hint.move((canvas.width() - hint.width()) // 2, canvas.height() - zoom.height() - hint.height() - 28)
    canvas.resizeEvent = lambda e: relayout()  # noqa
    canvas._relayout = relayout

    sep2 = QFrame()
    sep2.setProperty("role", "separator")
    sep2.setFixedWidth(1)
    body.addWidget(sep2)

    # ---- right inspector ----
    right = QFrame()
    right.setObjectName("SidePanel")
    right.setFixedWidth(310)
    rl = QVBoxLayout(right)
    rl.setContentsMargins(16, 16, 16, 16)
    rl.setSpacing(12)
    rl.addWidget(lbl("Align", "PanelTitle"))
    mv = QHBoxLayout()
    mv.addWidget(lbl("Moving", "FieldLabel"))
    mv.addStretch(1)
    mv.addWidget(lbl("drawing_B.tif", role="value"))
    rl.addLayout(mv)
    tgt = QComboBox()
    tgt.addItems(["Target: drawing_A.tif", "Target: drawing_C.tif"])
    rl.addWidget(tgt)

    mp = QPushButton("  Match points")
    mp.setProperty("variant", "primary")
    mp.setProperty("size", "lg")
    mp.setIcon(icon("points", COLORS["accent_text"], 20))
    mp.setIconSize(QSize(20, 20))
    rl.addWidget(mp)
    au = QPushButton("  Try automatic")
    au.setIcon(icon("auto", size=18))
    au.setIconSize(QSize(18, 18))
    rl.addWidget(au)
    rl.addWidget(notice("info", "info", "Click the same spot in both sheets. Spread points far apart along the overlap."))

    rl.addSpacing(4)
    rl.addWidget(lbl("VIEW", "SectionTitle"))
    seg, sg = make_segmented(["Color overlay", "Normal"])
    rl.addWidget(seg)

    rl.addSpacing(4)
    rl.addWidget(lbl("FINE-TUNE", "SectionTitle"))
    grid = QGridLayout()
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(8)
    for r, (name, unit, val, dec) in enumerate((("X", "px", 12.0, 1), ("Y", "px", -3.0, 1), ("Rotation", "°", 0.213, 3))):
        grid.addWidget(lbl(name, "FieldLabel"), r, 0)
        sp = QDoubleSpinBox()
        sp.setRange(-99999, 99999)
        sp.setDecimals(dec)
        sp.setValue(val)
        sp.setSuffix(f" {unit}")
        grid.addWidget(sp, r, 1)
    grid.setColumnStretch(1, 1)
    rl.addLayout(grid)
    srow = QHBoxLayout()
    srow.setSpacing(6)
    for t in ("−0.1", "−0.01", "+0.01", "+0.1"):
        b = QPushButton(t)
        b.setProperty("size", "sm")
        b.setSizePolicy(QSizePolicy_Expanding(), QSizePolicy_Fixed())
        srow.addWidget(b)
    rl.addLayout(srow)
    reset = QPushButton("Reset")
    reset.setProperty("variant", "ghost")
    reset.setIcon(icon("refresh", COLORS["text_muted"], 16))
    rl.addWidget(reset)

    adv = QWidget()
    al = QVBoxLayout(adv)
    al.setContentsMargins(4, 0, 0, 0)
    al.setSpacing(8)
    cb = QCheckBox("Lock base sheet")
    cb.setChecked(True)
    al.addWidget(cb)
    al.addWidget(QCheckBox("Snap to detail"))
    ex = make_expander("Advanced", adv, expanded=False)
    rl.addWidget(ex)
    rl.addWidget(adv)
    rl.addStretch(1)
    nxt = QPushButton("Next: Finish  →")
    nxt.setProperty("variant", "primary")
    nxt.setProperty("size", "lg")
    rl.addWidget(nxt)
    body.addWidget(right)

    sb = QStatusBar()
    sb.setSizeGripEnabled(False)
    sb.addWidget(lbl("x 12 480   y 7 402 px", "StatusLabel"))
    sb.addWidget(lbl("63 %", "StatusLabel"))
    sb.addPermanentWidget(lbl("Aligned automatically – check the overlay", "StatusLabel"))
    w.setStatusBar(sb)

    canvas._relayout()
    return w


def QSizePolicy_Expanding():
    from PySide6.QtWidgets import QSizePolicy
    return QSizePolicy.Expanding


def QSizePolicy_Fixed():
    from PySide6.QtWidgets import QSizePolicy
    return QSizePolicy.Fixed


def build_icon_sheet() -> QWidget:
    w = QWidget()
    w.setObjectName("CanvasHost")
    w.setStyleSheet(f"QWidget#CanvasHost{{background:{COLORS['bg']};}}")
    g = QGridLayout(w)
    g.setContentsMargins(24, 24, 24, 24)
    g.setSpacing(10)
    cols = 8
    for i, n in enumerate(icons.names()):
        cell = QFrame()
        cell.setProperty("role", "card")
        cl = QVBoxLayout(cell)
        cl.setContentsMargins(8, 12, 8, 8)
        cl.setSpacing(6)
        cl.setAlignment(Qt.AlignCenter)
        a = QLabel()
        a.setPixmap(pixmap(n, COLORS["text"], 28))
        a.setAlignment(Qt.AlignCenter)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addStretch(1)
        for col, sz in ((COLORS["accent_fg"], 20), (COLORS["text_muted"], 20), (COLORS["text_disabled"], 16)):
            s = QLabel()
            s.setPixmap(pixmap(n, col, sz))
            row.addWidget(s)
        row.addStretch(1)
        cl.addWidget(a)
        cl.addLayout(row)
        t = lbl(n, role="hint")
        t.setAlignment(Qt.AlignCenter)
        cl.addWidget(t)
        g.addWidget(cell, i // cols, i % cols)
    # logo row
    lg = QHBoxLayout()
    for s in (96, 48, 32, 16):
        l = QLabel()
        l.setPixmap(logo_pixmap(s, tile=True))
        lg.addWidget(l)
    lg.addStretch(1)
    g.addLayout(lg, (len(icons.names()) + cols - 1) // cols, 0, 1, cols)
    w.resize(1100, 10)
    return w


if __name__ == "__main__":
    app = QApplication(sys.argv)
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    for mode, gname, iname in (("dark", "gallery.png", "icons_sheet.png"),
                               ("light", "gallery_light.png", "icons_sheet_light.png")):
        apply_theme(app, mode)
        win = build_window()
        win.show()
        app.processEvents()
        win.centralWidget().findChild(QWidget, "CanvasHost")._relayout()
        app.processEvents()
        win.grab().save(str(out / gname))
        sheet = build_icon_sheet()
        sheet.show()
        sheet.adjustSize()
        app.processEvents()
        sheet.grab().save(str(out / iname))
        win.close()
        sheet.close()
    print("saved")
