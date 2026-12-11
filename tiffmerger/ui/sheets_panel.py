"""Left "Sheets" panel (thumbnail cards, drag-reorder) and the empty-state DropZone.

SheetsPanel does not mutate the project: every user action is a signal; the owner applies it
(with undo) and then calls ``refresh()`` / ``refresh_layer()``.  Cards are non-focusable and
the panel ignores arrow keys so the main window can use them to nudge sheets.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QMimeData, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QAction, QDrag, QFontMetrics, QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget, QApplication)

from ..i18n import tr
from .icons import icon, pixmap
from .theme import COLORS, set_prop

MIME = "application/x-tiffmerger-sheet"
THUMB = 64
NBSP = " "


def _fmt_int(n: int) -> str:
    return f"{int(n):,}".replace(",", NBSP)


# ---------------------------------------------------------------------------------------------
# thumbnails
# ---------------------------------------------------------------------------------------------
def thumbnail_image(layer) -> QImage | None:
    """Grayscale8 QImage of the layer's cropped region from its smallest pyramid level >= 128 px."""
    levels = layer.pyramid()
    lvl = levels[0]
    for cand in levels:
        if max(cand.shape[:2]) >= 128:
            lvl = cand
    h0, w0 = levels[0].shape[:2]
    h, w = lvl.shape[:2]
    sx, sy = w / w0, h / h0
    x0, y0, x1, y1 = layer.crop
    a = max(0, min(w - 1, int(np.floor(x0 * sx))))
    b = max(0, min(h - 1, int(np.floor(y0 * sy))))
    c = max(a + 1, min(w, int(np.ceil(x1 * sx))))
    d = max(b + 1, min(h, int(np.ceil(y1 * sy))))
    region = lvl[b:d, a:c]
    if region.ndim == 3:
        region = region.mean(axis=2)
    if region.dtype != np.uint8:
        region = np.clip(region, 0, 255).astype(np.uint8)
    region = np.ascontiguousarray(region)
    rh, rw = region.shape
    img = QImage(region.data, rw, rh, region.strides[0], QImage.Format_Grayscale8)
    return img.copy()


# ---------------------------------------------------------------------------------------------
# card
# ---------------------------------------------------------------------------------------------
class SheetCard(QFrame):
    clicked = Signal(int)
    doubleClicked = Signal(int)

    def __init__(self, layer_id: int, parent=None):
        super().__init__(parent)
        self.layer_id = layer_id
        self.setObjectName("SheetCard")
        self.setProperty("selected", "false")
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(76)
        self.setCursor(Qt.PointingHandCursor)
        self._press: QPoint | None = None
        self._visible = True
        self._dim = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        self.inner = QWidget(self)
        self.inner.setAttribute(Qt.WA_TransparentForMouseEvents)
        il = QHBoxLayout(self.inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(10)
        self.thumb = QLabel()
        self.thumb.setObjectName("Thumb")
        self.thumb.setFixedSize(THUMB, THUMB)
        self.thumb.setAlignment(Qt.AlignCenter)
        il.addWidget(self.thumb)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        trow = QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        trow.setSpacing(6)
        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        self.title.setMinimumWidth(10)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.badge = QLabel(tr("Base"))
        self.badge.setObjectName("Badge")
        self.badge.setToolTip(tr("Other sheets are aligned to this one"))
        self.badge.setAttribute(Qt.WA_AlwaysShowToolTips)
        trow.addWidget(self.title, 1)
        trow.addWidget(self.badge, 0)
        col.addLayout(trow)
        self.meta = QLabel()
        self.meta.setObjectName("CardMeta")
        self.meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        col.addWidget(self.meta)
        self.chips = QWidget()
        cl = QHBoxLayout(self.chips)
        cl.setContentsMargins(0, 3, 0, 0)
        cl.setSpacing(4)
        self.chip_neg = QLabel(tr("Negative"))
        self.chip_rot = QLabel(tr("Rotated {deg}°", deg=90))
        for c in (self.chip_neg, self.chip_rot):
            c.setObjectName("Badge")
            c.setProperty("kind", "muted")
            c.setStyleSheet("padding: 0px 4px; font-size: 7pt;")
            cl.addWidget(c)
        cl.addStretch(1)
        col.addWidget(self.chips)
        col.addStretch(1)
        il.addLayout(col, 1)
        lay.addWidget(self.inner, 1)

        bcol = QVBoxLayout()
        bcol.setContentsMargins(0, 0, 0, 0)
        bcol.setSpacing(2)
        self.eye = QToolButton()
        self.eye.setFocusPolicy(Qt.NoFocus)
        self.eye.setAutoRaise(True)
        self.eye.setFixedSize(28, 28)
        self.eye.setToolTip(tr("Show/hide"))
        self.eye.setCursor(Qt.ArrowCursor)
        self.more = QToolButton()
        self.more.setFocusPolicy(Qt.NoFocus)
        self.more.setAutoRaise(True)
        self.more.setFixedSize(28, 28)
        self.more.setIcon(icon("more", size=18))
        self.more.setToolTip(tr("More"))
        self.more.setCursor(Qt.ArrowCursor)
        self.more.setPopupMode(QToolButton.InstantPopup)
        bcol.addWidget(self.eye)
        bcol.addWidget(self.more)
        lay.addLayout(bcol, 0)

        self.menu = QMenu(self)
        self.act_base = self.menu.addAction(icon("base", size=18), tr("Make base"))
        self.act_left = self.menu.addAction(icon("rotate_left", size=18), tr("Rotate 90° left"))
        self.act_right = self.menu.addAction(icon("rotate_right", size=18), tr("Rotate 90° right"))
        self.act_invert = self.menu.addAction(icon("invert", size=18), tr("Invert (negative film)"))
        self.act_invert.setCheckable(True)
        self.menu.addSeparator()
        self.act_remove = self.menu.addAction(icon("trash", COLORS["danger"], 18), tr("Remove"))
        self.more.setMenu(self.menu)

        self._effect = QGraphicsOpacityEffect(self.inner)
        self._effect.setOpacity(1.0)
        self.inner.setGraphicsEffect(self._effect)

    # ---- content
    def update_content(self, layer, is_base: bool, pm: QPixmap | None, dimmed: bool) -> None:
        self._full_name = layer.name
        self._visible = bool(layer.visible)
        self._dim = dimmed
        self._fit_title()
        self.title.setToolTip(layer.path or layer.name)
        self.badge.setVisible(is_base)
        dpi = tr("{n} dpi", n=int(round(layer.dpi[0]))) if layer.dpi and layer.dpi[0] else None
        kind = tr("B/W") if layer.bilevel else tr("Gray")
        line2 = " · ".join(x for x in (dpi, kind) if x)
        self.meta_text = f"{_fmt_int(layer.width)} × {_fmt_int(layer.height)}{NBSP}px\n{line2}"
        self.meta.setText(self.meta_text)
        qt = layer.quarter_turns % 4
        self.chip_neg.setVisible(bool(layer.inverted))
        self.chip_rot.setVisible(qt != 0)
        self.chip_rot.setText(tr("Rotated {deg}°", deg=qt * 90))
        self.chips.setVisible(bool(layer.inverted) or qt != 0)
        if pm is not None:
            self.thumb.setPixmap(pm)
        self.eye.setIcon(icon("eye" if layer.visible else "eye_off", size=18))
        self.act_base.setEnabled(not is_base)
        self.act_invert.setChecked(bool(layer.inverted))
        self._effect.setOpacity(0.42 if not layer.visible else (0.55 if dimmed else 1.0))

    def _fit_title(self) -> None:
        w = max(20, self.title.width() or 80)
        self.title.setText(QFontMetrics(self.title.font()).elidedText(self._full_name, Qt.ElideMiddle, w))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "_full_name"):
            self._fit_title()

    def showEvent(self, e):
        super().showEvent(e)
        if hasattr(self, "_full_name"):
            self._fit_title()

    # ---- mouse: click / dblclick / drag
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self.clicked.emit(self.layer_id)
        e.accept()

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            return
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance() + 4:
            return
        hot = self._press
        self._press = None
        mime = QMimeData()
        mime.setData(MIME, str(self.layer_id).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        pm = self.grab()
        drag.setPixmap(pm)
        drag.setHotSpot(hot)
        drag.exec(Qt.MoveAction)   # the card may be deleted (rebuild) while this runs: touch nothing after

    def mouseReleaseEvent(self, e):
        self._press = None
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.doubleClicked.emit(self.layer_id)
        e.accept()


# ---------------------------------------------------------------------------------------------
class _CardList(QWidget):
    """Container of cards that accepts card drags and paints the drop indicator."""

    def __init__(self, panel: "SheetsPanel"):
        super().__init__()
        self.setObjectName("Transparent")
        self._panel = panel
        self.setAcceptDrops(True)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        self.lay.addStretch(1)
        self.line = QFrame(self)
        self.line.setFixedHeight(3)
        self.line.setStyleSheet(f"background:{COLORS['accent_fg']}; border-radius:1px; border:none;")
        self.line.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.line.hide()

    def _slot(self, y: int) -> int:
        cards = self._panel._ordered_cards()
        return sum(1 for c in cards if c.y() + c.height() / 2 < y)

    def _show_line(self, slot: int) -> None:
        cards = self._panel._ordered_cards()
        if not cards:
            return
        if slot < len(cards):
            y = cards[slot].y() - 4
        else:
            y = cards[-1].y() + cards[-1].height() + 4
        self.line.setGeometry(2, y - 1, self.width() - 4, 3)
        self.line.raise_()
        self.line.show()

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if not e.mimeData().hasFormat(MIME):
            return
        e.acceptProposedAction()
        y = int(e.position().y())
        self._show_line(self._slot(y))
        sb = self._panel._scroll.verticalScrollBar()
        vy = y - sb.value()
        vh = self._panel._scroll.viewport().height()
        if vy < 28:
            sb.setValue(sb.value() - 14)
        elif vy > vh - 28:
            sb.setValue(sb.value() + 14)

    def dragLeaveEvent(self, e):
        self.line.hide()

    def dropEvent(self, e):
        self.line.hide()
        if not e.mimeData().hasFormat(MIME):
            return
        lid = int(bytes(e.mimeData().data(MIME)).decode())
        slot = self._slot(int(e.position().y()))
        e.acceptProposedAction()
        self._panel.move_card(lid, slot)


class _NoArrowScroll(QScrollArea):
    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
            e.ignore()
            return
        super().keyPressEvent(e)


# ---------------------------------------------------------------------------------------------
class SheetsPanel(QFrame):
    selectedChanged = Signal(int)
    visibilityToggled = Signal(int, bool)
    makeBaseRequested = Signal(int)
    rotateRequested = Signal(int, int)
    invertRequested = Signal(int)
    removeRequested = Signal(int)
    reorderRequested = Signal(list)
    addRequested = Signal()
    zoomToRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setFixedWidth(260)
        self.setFocusPolicy(Qt.NoFocus)
        self._project = None
        self._cards: dict[int, SheetCard] = {}
        self._selected: int | None = None
        self._extra: set[int] = set()      # additional Ctrl+click selection (for Del)
        self._dimmed: set[int] = set()
        self._thumbs: dict[tuple, QPixmap] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 16, 8, 12)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 0, 0)
        head.setSpacing(8)
        title = QLabel(tr("Sheets"))
        title.setObjectName("PanelTitle")
        self.count = QLabel("0")
        self.count.setObjectName("Badge")
        self.count.setProperty("kind", "muted")
        self.add_btn = QToolButton()
        self.add_btn.setIcon(icon("plus", size=18))
        self.add_btn.setToolTip(tr("Add sheets… (Ctrl+O)"))
        self.add_btn.setFocusPolicy(Qt.NoFocus)
        self.add_btn.setAutoRaise(True)
        self.add_btn.setFixedSize(30, 30)
        self.add_btn.clicked.connect(self.addRequested)
        head.addWidget(title)
        head.addWidget(self.count)
        head.addStretch(1)
        head.addWidget(self.add_btn)
        root.addLayout(head)

        self._scroll = _NoArrowScroll()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.viewport().setFocusPolicy(Qt.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self._list = _CardList(self)
        self._scroll.setWidget(self._list)
        root.addWidget(self._scroll, 1)

        # empty state
        self.empty = QWidget()
        self.empty.setObjectName("Transparent")
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(10)
        el.addStretch(2)
        ic = QLabel()
        ic.setPixmap(pixmap("layers", COLORS["text_disabled"], 40))
        ic.setAlignment(Qt.AlignCenter)
        hint = QLabel(tr("No sheets yet"))
        hint.setProperty("role", "hint")
        hint.setAlignment(Qt.AlignCenter)
        self.empty_btn = QPushButton(tr("Add sheets…"))
        self.empty_btn.setProperty("variant", "secondary")
        self.empty_btn.setFocusPolicy(Qt.NoFocus)
        self.empty_btn.clicked.connect(self.addRequested)
        el.addWidget(ic)
        el.addWidget(hint)
        el.addWidget(self.empty_btn)
        el.addStretch(3)
        root.addWidget(self.empty, 1)

        self.footer = QLabel(tr("Top of the list is drawn on top."))
        self.footer.setProperty("role", "hint")
        self.footer.setWordWrap(True)
        root.addWidget(self.footer)
        self.refresh()

    # ------------------------------------------------------------------ API
    def set_project(self, project) -> None:
        self._project = project
        self._thumbs.clear()
        self.refresh()

    def refresh(self) -> None:
        layers = list(self._project.layers) if self._project is not None else []
        old = list(self._cards.values())
        for c in old:
            c.hide()
            self._list.lay.removeWidget(c)
            c.deleteLater()
        self._cards = {}
        ids = {l.id for l in layers}
        for k in [k for k in self._thumbs if k[0] not in ids]:
            del self._thumbs[k]
        base = self._project.base() if self._project is not None else None
        for i, layer in enumerate(reversed(layers)):
            card = self._make_card(layer)
            self._cards[layer.id] = card
            self._list.lay.insertWidget(i, card)
            card.update_content(layer, base is not None and base.id == layer.id,
                                self._thumb(layer), layer.id in self._dimmed)
            card.show()
        if self._selected not in ids:
            self._selected = None
        self._apply_selection()
        n = len(layers)
        self.count.setText(str(n))
        self.count.setVisible(n > 0)
        self._scroll.setVisible(n > 0)
        self.empty.setVisible(n == 0)
        self.footer.setVisible(n >= 2 and getattr(self._project, 'overlap', '') == 'top')

    def refresh_layer(self, layer_id: int) -> None:
        if self._project is None:
            return
        layer = self._project.layer(layer_id)
        card = self._cards.get(layer_id)
        if layer is None or card is None:
            return
        base = self._project.base()
        card.update_content(layer, base is not None and base.id == layer_id,
                            self._thumb(layer), layer_id in self._dimmed)

    def set_selected(self, layer_id: int | None) -> None:
        self._selected = layer_id if layer_id in self._cards else None
        self._extra.discard(layer_id)
        self._apply_selection()
        if self._selected is not None:
            self._scroll.ensureWidgetVisible(self._cards[self._selected], 0, 8)

    def set_dimmed_ids(self, ids: set[int]) -> None:
        self._dimmed = set(ids)
        for lid in self._cards:
            self.refresh_layer(lid)

    # ------------------------------------------------------------------ internals
    def card_order(self) -> list[int]:
        """Layer ids as displayed, top card first."""
        return [c.layer_id for c in self._ordered_cards()]

    def _ordered_cards(self) -> list[SheetCard]:
        out = []
        for i in range(self._list.lay.count()):
            w = self._list.lay.itemAt(i).widget()
            if isinstance(w, SheetCard):
                out.append(w)
        return out

    def _make_card(self, layer) -> SheetCard:
        lid = layer.id
        card = SheetCard(lid, self._list)
        card.clicked.connect(self._on_clicked)
        card.doubleClicked.connect(self.zoomToRequested)
        card.eye.clicked.connect(lambda _=False, i=lid: self._on_eye(i))
        card.act_base.triggered.connect(lambda _=False, i=lid: self.makeBaseRequested.emit(i))
        card.act_left.triggered.connect(lambda _=False, i=lid: self.rotateRequested.emit(i, -1))
        card.act_right.triggered.connect(lambda _=False, i=lid: self.rotateRequested.emit(i, 1))
        card.act_invert.triggered.connect(lambda _=False, i=lid: self.invertRequested.emit(i))
        card.act_remove.triggered.connect(lambda _=False, i=lid: self.removeRequested.emit(i))
        return card

    def _on_clicked(self, lid: int) -> None:
        from PySide6.QtWidgets import QApplication
        mods = QApplication.keyboardModifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            if lid == self._selected:
                return
            if lid in self._extra:
                self._extra.discard(lid)
            else:
                self._extra.add(lid)
            self._apply_selection()
            return
        self._extra.clear()
        if lid != self._selected:
            self._selected = lid
            self._apply_selection()
            self.selectedChanged.emit(lid)
        else:
            self._apply_selection()

    def selected_ids(self) -> list[int]:
        """Primary selection plus Ctrl+clicked cards (still present)."""
        ids = ([] if self._selected is None else [self._selected]) + sorted(self._extra)
        return [i for i in dict.fromkeys(ids) if i in self._cards]

    def _on_eye(self, lid: int) -> None:
        layer = self._project.layer(lid) if self._project is not None else None
        if layer is not None:
            self.visibilityToggled.emit(lid, not layer.visible)

    def _apply_selection(self) -> None:
        for lid, c in self._cards.items():
            set_prop(c, "selected", "true" if (lid == self._selected or lid in self._extra) else "false")

    def _thumb(self, layer) -> QPixmap | None:
        key = (layer.id, layer.pixel_revision, tuple(round(v, 1) for v in layer.crop))
        pm = self._thumbs.get(key)
        if pm is None:
            for k in [k for k in self._thumbs if k[0] == layer.id]:
                del self._thumbs[k]
            img = thumbnail_image(layer)
            if img is None:
                return None
            box = THUMB - 6
            dpr = 2
            pm = QPixmap.fromImage(img).scaled(box * dpr, box * dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._thumbs[key] = pm
        return pm

    def move_card(self, layer_id: int, slot: int) -> None:
        """Move card `layer_id` so it ends up before display slot `slot` (0..n, 0 = top).
        Emits reorderRequested(bottom-first ids) if the order changed."""
        disp = self.card_order()
        if layer_id not in disp:
            return
        src = disp.index(layer_id)
        slot = max(0, min(len(disp), slot))
        disp.pop(src)
        disp.insert(slot - 1 if src < slot else slot, layer_id)
        new_bottom_first = list(reversed(disp))
        current = [l.id for l in self._project.layers] if self._project is not None else []
        if new_bottom_first != current:
            self.reorderRequested.emit(new_bottom_first)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
            e.ignore()
            return
        super().keyPressEvent(e)


# ---------------------------------------------------------------------------------------------
# drop zone
# ---------------------------------------------------------------------------------------------
class DropZone(QFrame):
    browseRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DropCard")
        self.setProperty("active", "false")
        self.setMaximumWidth(520)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 40, 40, 32)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignHCenter)

        self.icon_lbl = QLabel()
        self.icon_lbl.setPixmap(pixmap("upload", COLORS["accent_fg"], 64))
        self.icon_lbl.setAlignment(Qt.AlignCenter)
        self.icon_lbl.setStyleSheet("background: transparent;")
        title = QLabel(tr("Drop TIFF or PDF scans here"))
        title.setObjectName("DropTitle")
        title.setAlignment(Qt.AlignCenter)
        sub = QLabel(tr("or"))
        sub.setObjectName("DropSub")
        sub.setAlignment(Qt.AlignCenter)
        self.browse = QPushButton(tr("Browse…"))
        self.browse.setProperty("variant", "primary")
        self.browse.setProperty("size", "lg")
        self.browse.setMinimumWidth(160)
        self.browse.setCursor(Qt.PointingHandCursor)
        self.browse.clicked.connect(self.browseRequested)
        formats = QLabel(tr("TIFF · multi-page · CCITT G4 / LZW · black & white or grayscale"))
        formats.setProperty("role", "hint")
        formats.setAlignment(Qt.AlignCenter)
        formats.setWordWrap(True)

        lay.addWidget(self.icon_lbl)
        lay.addSpacing(4)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(2)
        lay.addWidget(self.browse, 0, Qt.AlignHCenter)
        lay.addSpacing(8)
        lay.addWidget(formats)
        lay.addSpacing(6)

    def set_drag_active(self, active: bool) -> None:
        set_prop(self, "active", "true" if active else "false")
        self.icon_lbl.setPixmap(pixmap("upload", COLORS["accent_fg"] if active else COLORS["accent_fg"], 64))


class DropHost(QWidget):
    """Centers a DropZone (with stretch around it) inside the canvas area."""
    browseRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.zone = DropZone(self)
        self.zone.browseRequested.connect(self.browseRequested)
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 32, 32, 32)
        v.addStretch(1)
        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(self.zone, 100)
        h.addStretch(1)
        v.addLayout(h)
        v.addStretch(1)

    def set_drag_active(self, active: bool) -> None:
        self.zone.set_drag_active(active)
