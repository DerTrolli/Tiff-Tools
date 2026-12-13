"""Dark theme for TIFF Merger: colour tokens, QSS, palette, helpers.

STYLING CONTRACT  (objectName / dynamic property -> look)
==========================================================
Call ``apply_theme(app)`` once, then ``set_dark_titlebar(window)`` after creating each top-level
window.  After changing a dynamic property at runtime use ``set_prop(widget, name, value)`` (it
re-polishes the widget; plain setProperty() does not restyle in Qt).

Header (52 px, `QFrame#Header`)
  QFrame#Header ............ top bar (bg `header`, 1 px bottom border).  Fixed height 52.
  QLabel#AppTitle .......... app name next to the logo (`logo_pixmap(28)` in a plain QLabel).
  QToolButton#StepButton ... stepper entry.  Checkable (auto-exclusive group) or plain.
        Dynamic property  state = "done" | "current" | "upcoming".
        Use ``make_step_button(number, text)`` / ``set_step_state(btn, number, state)``:
        they set text, toolButtonStyle (icon beside text), the number-badge icon (check mark when
        done) and the `state` property.  Give the buttons ~4-8 px spacing in an HBox.
  QToolButton#HeaderButton . 34x34 icon button in the header (undo/redo/help).
  QFrame[role="separator"] . 1 px divider (QFrame with setFixedWidth(1) or setFixedHeight(1)).

Side panels
  QFrame#SidePanel ......... left (sheets) / right (inspector) column; bg `panel`.
                             Use layout margins 16, spacing 12 (8-px grid).
  QLabel#PanelTitle ........ 12.5 pt semibold title at top of a panel.
  QLabel#SectionTitle ...... section header (muted, bold, 8.5 pt, letter-spaced; write text in UPPERCASE).
  QLabel[role="hint"] ...... muted helper text (set wordWrap).  QLabel[role="value"] = readout text,
                             QLabel[role="mono"] = tabular numbers.
  QFrame[role="notice"] .... rounded box; property kind = "info" | "warning" | "success" | "danger".
                             Typical content: HBox[icon QLabel(`pixmap()`), wordwrapped QLabel].
  QFrame[role="card"] ...... generic raised box (panel_alt).
  QWidget#Transparent ...... give scroll-area content widgets this objectName for a transparent bg.

Buttons (QPushButton)
  QPushButton .............. default = secondary look.
  QPushButton[variant="primary"|"secondary"|"ghost"|"danger"]
  QPushButton[size="lg"] ... 44 px tall, 11 pt semibold (combine with variant="primary" for "Match points").
  QPushButton[size="sm"] ... 28 px tall compact (step buttons "-0.1", "+0.01").
  QToolButton#ToolButton ... 36x36 checkable icon tool on floating canvas palettes (icon(name, size=20)).
  QToolButton[variant="ghost"|"secondary"]  generic icon buttons (plain QToolButton = ghost).
  QToolButton#Expander ..... collapsible-section header (text + chevron icon). Use
                             ``make_expander(text, content_widget)`` which wires show/hide + chevron.

Segmented control  (REQUIRED STRUCTURE)
  QFrame#Segmented (parent) -> QHBoxLayout(margins 3, spacing 2) -> N x QPushButton#SegmentButton
  (setCheckable(True)), all in one exclusive QButtonGroup.  Buttons: sizePolicy Expanding horizontally.
  ``make_segmented(["Color overlay","Normal"]) -> (frame, group)`` builds exactly this.

Sheet cards (left panel)
  QFrame#SheetCard ......... property selected = "true"|"false" (use set_prop).  Hover highlights.
  QLabel#Badge ............. pill, e.g. "Base"  (accent-tinted).  kind="muted"|"success" variants.
  QLabel#Thumb ............. thumbnail frame (dark bg, border, radius 6) - fixed size by caller.
  QLabel#CardTitle / QLabel#CardMeta  name (semibold) / size & DPI line (muted, 9 pt).
  QToolButton (default ghost) for the eye / more buttons inside cards.

Floating overlays on the canvas  (children of the canvas view / its viewport)
  QFrame#FloatingBar ....... rounded translucent bar for tool palette / zoom bar.  Layout margins 6,
                             spacing 4.  Call ``add_shadow(bar)`` after creation.
  QLabel#HintStrip ......... contextual hint strip (bottom-left).  Call add_shadow() as well.
  QLabel#ZoomLabel ......... "100 %" readout inside the zoom bar.
  QFrame#Toast ............. transient message; kind = "info"|"success"|"warning"|"danger".
  QFrame#DropCard .......... big empty-state drop target (dashed border); property active="true" while
                             a file is dragged over it.  QLabel#DropTitle / QLabel#DropSub inside.

Canvas
  QGraphicsView#Canvas ..... bg `canvas_bg`, no frame.  (Also QWidget#CanvasHost.)

Inputs (styled globally, no objectName needed)
  QLineEdit, QSpinBox, QDoubleSpinBox (themed up/down arrows; setButtonSymbols(NoButtons) hides them),
  QComboBox (+popup), QSlider (horizontal), QCheckBox, QRadioButton, QProgressBar (slim 8 px bar, call
  setTextVisible(False)), QScrollBar, QMenu, QToolTip, QTableWidget/QTableView + QHeaderView,
  QStatusBar, QSplitter, QGroupBox.
  QLabel#FieldLabel ........ muted label placed left of an input.  QLabel#Unit = "px", "deg" suffix.

Status bar
  QStatusBar ............... bg `header`; QLabel#StatusLabel for cursor/zoom items (muted, mono).

Colour tokens: see COLORS below.  Convenience: ``rgba(token, alpha)``.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import re
import sys
import tempfile

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QMessageBox, QPushButton, QButtonGroup, QFrame, QGraphicsDropShadowEffect, QHBoxLayout,
                               QPushButton, QSizePolicy, QToolButton, QWidget)

log = logging.getLogger("tiffmerger.theme")

DARK: dict[str, str] = {
    # surfaces
    "bg": "#121418", "header": "#15181d", "panel": "#1a1d23", "panel_alt": "#21252c", "panel_hover": "#2a2f38",
    "canvas_bg": "#0d0f12", "border": "#2b303a", "border_strong": "#3b4250", "border_hover": "#4b5361",
    # text
    "text": "#e8eaee", "text_muted": "#a0a8b5", "text_disabled": "#5f6773",
    # accent
    "accent": "#3568e8", "accent_hover": "#4a7bf2", "accent_pressed": "#2a55c8", "accent_fg": "#86a8ff",
    "accent_text": "#ffffff", "accent_soft": "#1e2d57", "accent_border": "#2f4684", "accent_soft_hover": "#26376a",
    "accent_disabled_bg": "#232c44", "accent_disabled_text": "#7d88a3",
    # status
    "success": "#3fb97c", "success_bg": "#16302a", "success_border": "#21503f",
    "warning": "#e8a838", "warning_bg": "#33291a", "warning_border": "#5a4521",
    "danger": "#ef5b5b", "danger_bg": "#3a1f23", "danger_border": "#64303a", "danger_pressed": "#4a2429",
    "info_bg": "#1a2540", "info_border": "#2a3c66",
    # overlay view
    "overlay_ref_cyan": "#00d5e6", "overlay_mov_red": "#ff4d4f",
    "selection": "#2c4a8f", "selection_text": "#ffffff",
    # widget details
    "card_hover": "#262b33", "card_selected": "#1c2438", "check_border": "#556070",
    "scroll": "#3a404c", "scroll_hover": "#505968", "tooltip_bg": "#272c35", "row_alt": "#1f232a",
    "slider_handle": "#f2f5fb", "slider_disabled": "#3a4560", "toast_success_bg": "#17292a",
    "tool_hover": "rgba(255,255,255,20)", "tool_pressed": "rgba(255,255,255,34)",
    "drop_bg": "rgba(26,29,35,160)", "drop_active_bg": "rgba(30,45,87,170)",
    "float_bg": "#1a1d23", "float_border": "#3b4250",
    # canvas chrome (painted in code)
    "canvas_dot": "rgba(255,255,255,16)", "crop_dim": "rgba(0,0,0,150)", "guide_line": "rgba(255,255,255,90)",
    "outline_faint": "rgba(255,255,255,40)", "label_bg": "rgba(13,15,18,225)", "label_text": "#e8eaee",
    "pane_dim": "rgba(8,10,14,120)", "paper_edge": "rgba(255,255,255,0)",
}

LIGHT: dict[str, str] = {
    "bg": "#e6eaf0", "header": "#f4f6fa", "panel": "#ffffff", "panel_alt": "#f2f4f8", "panel_hover": "#e6eaf1",
    "canvas_bg": "#c6ccd5", "border": "#d6dbe4", "border_strong": "#b6bfcc", "border_hover": "#98a3b3",
    "text": "#1a1e26", "text_muted": "#505a69", "text_disabled": "#9aa3b0",
    "accent": "#2457d6", "accent_hover": "#3468e6", "accent_pressed": "#1b45b0", "accent_fg": "#1d4ec2",
    "accent_text": "#ffffff", "accent_soft": "#e0e8fb", "accent_border": "#a9bff0", "accent_soft_hover": "#d2defa",
    "accent_disabled_bg": "#c9d3ea", "accent_disabled_text": "#f4f6fb",
    "success": "#1b7a4a", "success_bg": "#e2f4ea", "success_border": "#a6d8bd",
    "warning": "#955f00", "warning_bg": "#fdf0d4", "warning_border": "#e6c780",
    "danger": "#c62d2d", "danger_bg": "#fde9e9", "danger_border": "#eeb0b0", "danger_pressed": "#f9d4d4",
    "info_bg": "#e6eefc", "info_border": "#b5c9f2",
    "overlay_ref_cyan": "#00a6c0", "overlay_mov_red": "#e5383b",
    "selection": "#cddbf8", "selection_text": "#1a1e26",
    "card_hover": "#f7f9fc", "card_selected": "#eaf0fd", "check_border": "#8892a3",
    "scroll": "#bcc4d0", "scroll_hover": "#9aa5b5", "tooltip_bg": "#1f2430", "row_alt": "#f6f8fb",
    "slider_handle": "#ffffff", "slider_disabled": "#c3cbe0", "toast_success_bg": "#e2f4ea",
    "tool_hover": "rgba(20,30,50,14)", "tool_pressed": "rgba(20,30,50,28)",
    "drop_bg": "rgba(255,255,255,150)", "drop_active_bg": "rgba(224,232,251,200)",
    "float_bg": "#ffffff", "float_border": "#b6bfcc",
    "canvas_dot": "rgba(20,30,50,26)", "crop_dim": "rgba(20,28,42,130)", "guide_line": "rgba(30,40,60,120)",
    "outline_faint": "rgba(20,30,50,70)", "label_bg": "rgba(26,30,38,235)", "label_text": "#f2f4f8",
    "pane_dim": "rgba(20,28,42,110)", "paper_edge": "rgba(40,50,70,140)",
}

# Single shared token dict.  apply_theme() mutates it IN PLACE, so `from .theme import COLORS` stays valid.
COLORS: dict[str, str] = dict(LIGHT)
_mode = "light"


def current_mode() -> str:
    return _mode


FONT_FAMILY = "Segoe UI Variable Text"
FONT_FALLBACK = "Segoe UI"


def qcolor(token_or_value: str) -> QColor:
    """QColor from a token name, '#rrggbb' or 'rgba(r,g,b,a255)' (token values may be rgba strings)."""
    v = COLORS.get(token_or_value, token_or_value)
    if v.startswith("rgba"):
        r, g, b, a = [int(x) for x in v[v.index("(") + 1:v.index(")")].split(",")]
        return QColor(r, g, b, a)
    return QColor(v)


def rgba(token_or_hex: str, alpha: float) -> str:
    c = QColor(COLORS.get(token_or_hex, token_or_hex))
    return f"rgba({c.red()},{c.green()},{c.blue()},{int(round(alpha * 255))})"


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def set_prop(widget: QWidget, name: str, value) -> None:
    """setProperty + re-polish so the QSS [property=...] selectors update."""
    widget.setProperty(name, value)
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)
    widget.update()


def add_shadow(widget: QWidget, blur: int = 28, dy: int = 6, alpha: int = 150) -> QGraphicsDropShadowEffect:
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(eff)
    return eff


def set_titlebar(widget: QWidget) -> None:
    """Title bar matching the active theme (immersive dark flag on/off, header-coloured caption on Win11).
    Never raises."""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.c_void_p(int(widget.winId()))
        dwm = ctypes.windll.dwmapi
        val = ctypes.c_int(1 if _mode == "dark" else 0)
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)) != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
        for attr, token in ((35, "header"), (34, "header"), (36, "text")):  # caption, border, text colour
            c = QColor(COLORS[token])
            v = ctypes.c_int(c.red() | (c.green() << 8) | (c.blue() << 16))
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        log.debug("coloured title bar not available", exc_info=True)  # older Windows: cosmetic only


set_dark_titlebar = set_titlebar  # backwards-compatible alias


def step_badge_icon(number: int, state: str, size: int = 22) -> QIcon:
    """Round number badge: done = check, current = accent fill, upcoming = outline."""
    dpr = 2.0
    px = int(size * dpr)
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(1.5 * dpr, 1.5 * dpr, px - 3 * dpr, px - 3 * dpr)
    if state == "current":
        p.setBrush(QColor(COLORS["accent"]))
        p.setPen(Qt.NoPen)
        p.drawEllipse(r)
        fg = QColor(COLORS["accent_text"])
    elif state == "done":
        p.setBrush(QColor(COLORS["accent_soft"]))
        p.setPen(QPen(QColor(COLORS["accent"]), 1.2 * dpr))
        p.drawEllipse(r)
        fg = QColor(COLORS["accent_fg"])
    else:
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(COLORS["border_strong"]), 1.3 * dpr))
        p.drawEllipse(r)
        fg = QColor(COLORS["text_muted"])
    if state == "done":
        pen = QPen(fg, 1.8 * dpr)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        c = px / 2
        u = px / 24
        p.drawPolyline([QPointF(c - 3.6 * u, c + 0.2 * u), QPointF(c - 1.0 * u, c + 2.8 * u), QPointF(c + 3.8 * u, c - 2.8 * u)])
    else:
        f = QFont(FONT_FALLBACK)
        f.setPixelSize(int(px * 0.5))
        f.setBold(True)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(0, 0, px, px), Qt.AlignCenter, str(number))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    return QIcon(pm)


def set_step_state(btn: QToolButton, number: int, state: str) -> None:
    btn.setIcon(step_badge_icon(number, state))
    set_prop(btn, "state", state)


def make_step_button(number: int, text: str, state: str = "upcoming") -> QToolButton:
    b = QToolButton()
    b.setObjectName("StepButton")
    b.setText(text)
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    b.setIconSize(QSize(22, 22))
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoRaise(True)
    set_step_state(b, number, state)
    return b


def make_segmented(labels: list[str], current: int = 0) -> tuple[QFrame, QButtonGroup]:
    f = QFrame()
    f.setObjectName("Segmented")
    lay = QHBoxLayout(f)
    lay.setContentsMargins(3, 3, 3, 3)
    lay.setSpacing(2)
    grp = QButtonGroup(f)
    grp.setExclusive(True)
    for i, t in enumerate(labels):
        b = QPushButton(t)
        b.setObjectName("SegmentButton")
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        b.setChecked(i == current)
        grp.addButton(b, i)
        lay.addWidget(b)
    return f, grp


def make_expander(text: str, content: QWidget, expanded: bool = False) -> QToolButton:
    from .icons import icon
    b = QToolButton()
    b.setObjectName("Expander")
    b.setText(text)
    b.setCheckable(True)
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    b.setIconSize(QSize(16, 16))
    b.setCursor(Qt.PointingHandCursor)
    b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sync(on: bool) -> None:
        b.setIcon(icon("chevron_down" if on else "chevron_right", COLORS["text_muted"], 16))
        content.setVisible(on)

    b.toggled.connect(sync)
    b.setChecked(expanded)
    sync(expanded)
    return b


# ---------------------------------------------------------------------------------------------
# QSS (generated from COLORS: @token@ placeholders)
# ---------------------------------------------------------------------------------------------
_QSS = r"""
* { outline: 0; }
QWidget { color: @text@; font-family: "Segoe UI Variable Text", "Segoe UI"; }
QMainWindow, QDialog { background: @bg@; }
QWidget#CanvasHost { background: @canvas_bg@; }
QGraphicsView#Canvas { background: @canvas_bg@; border: none; }
QLabel { background: transparent; }
QLabel:disabled { color: @text_disabled@; }

/* ---------- header ---------- */
QFrame#Header { background: @header@; border: none; border-bottom: 1px solid @border@; border-radius: 0; }
QLabel#AppTitle { font-size: 11.5pt; font-weight: 600; color: @text@; }
QPushButton#ToolCard { background: @panel@; border: 1px solid @border@; border-radius: 16px; text-align: left; min-height: 220px; min-width: 360px; }
QPushButton#ToolCard:hover { border: 2px solid @accent@; background: @panel@; }
QPushButton#ToolCard:pressed { background: @panel_alt@; }
QPushButton#ToolCard[drag="true"] { border: 2px dashed @accent@; background: @panel_alt@; }
QLabel#ToolCardTitle { font-size: 15pt; font-weight: 600; color: @text@; }
QLabel#ToolCardText { font-size: 10.5pt; color: @text_muted@; }
QLabel#StartQuestion { font-size: 18pt; font-weight: 600; color: @text@; }
QFrame#BatchBar { background: @panel_alt@; border: none; border-bottom: 1px solid @border@; border-radius: 0; }
QLabel#BatchTitle { font-weight: 600; color: @text@; }
QFrame[role="separator"] { background: @border@; border: none; min-width: 1px; max-width: 1px; min-height: 1px; max-height: 1px; }

QToolButton#StepButton { background: transparent; border: 1px solid transparent; border-radius: 9px;
    padding: 6px 14px 6px 8px; color: @text_muted@; font-weight: 500; }
QToolButton#StepButton:hover { background: @panel_alt@; color: @text@; }
QToolButton#StepButton:pressed { background: @panel_hover@; }
QToolButton#StepButton[state="done"] { color: @text@; }
QToolButton#StepButton[state="current"], QToolButton#StepButton:checked {
    background: @panel_alt@; border: 1px solid @border_strong@; color: @text@; font-weight: 600; }
QToolButton#StepButton:disabled { color: @text_disabled@; }

QToolButton#HeaderButton { background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 0;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; }
QToolButton#HeaderButton:hover { background: @panel_alt@; }
QToolButton#HeaderButton:pressed { background: @panel_hover@; }
QToolButton#HeaderButton:disabled { background: transparent; }

/* ---------- side panels ---------- */
QFrame#SidePanel { background: @panel@; border: none; border-radius: 0; }
QLabel#PanelTitle { font-size: 12.5pt; font-weight: 600; color: @text@; }
QLabel#SectionTitle { font-size: 8.5pt; font-weight: 700; color: @text_muted@; letter-spacing: 1px; }
QLabel[role="hint"] { color: @text_muted@; font-size: 9pt; }
QLabel[role="value"] { color: @text@; font-weight: 600; }
QLabel[role="mono"] { font-size: 9pt; color: @text_muted@; }
QLabel#FieldLabel { color: @text_muted@; font-size: 9.5pt; }
QLabel#Unit { color: @text_muted@; font-size: 9pt; }
QLabel#StatusLabel { color: @text_muted@; font-size: 9pt; padding: 0 8px; }
QFrame[role="card"] { background: @panel_alt@; border: 1px solid @border@; border-radius: 10px; }

QFrame[role="notice"] { border-radius: 8px; border: 1px solid @border@; background: @panel_alt@; }
QFrame[role="notice"][kind="info"] { background: @info_bg@; border-color: @info_border@; }
QFrame[role="notice"][kind="warning"] { background: @warning_bg@; border-color: @warning_border@; }
QFrame[role="notice"][kind="success"] { background: @success_bg@; border-color: @success_border@; }
QFrame[role="notice"][kind="danger"] { background: @danger_bg@; border-color: @danger_border@; }
QFrame[role="notice"] QLabel { font-size: 9.5pt; }

/* ---------- buttons ---------- */
QPushButton { background: @panel_alt@; border: 1px solid @border_strong@; border-radius: 8px; padding: 0 16px;
    min-height: 34px; color: @text@; font-weight: 500; }
QPushButton:hover { background: @panel_hover@; border-color: @border_hover@; }
QPushButton:pressed { background: @border@; }
QPushButton:disabled { background: @panel@; border-color: @border@; color: @text_disabled@; }
QPushButton[variant="primary"] { background: @accent@; border: 1px solid @accent@; color: @accent_text@; font-weight: 600; }
QPushButton[variant="primary"]:hover { background: @accent_hover@; border-color: @accent_hover@; }
QPushButton[variant="primary"]:pressed { background: @accent_pressed@; border-color: @accent_pressed@; }
QPushButton[variant="primary"]:disabled { background: @accent_disabled_bg@; border-color: @accent_disabled_bg@; color: @accent_disabled_text@; }
QPushButton[variant="ghost"] { background: transparent; border: 1px solid @border_strong@; color: @text@; }
QPushButton[variant="ghost"]:hover { background: @panel_hover@; border-color: @border_hover@; color: @text@; }
QPushButton[variant="ghost"]:pressed { background: @panel_hover@; }
QPushButton[variant="ghost"]:disabled { background: transparent; border-color: @border@; color: @text_disabled@; }
QPushButton[variant="danger"] { background: transparent; border: 1px solid @danger_border@; color: @danger@; }
QPushButton[variant="danger"]:hover { background: @danger_bg@; border-color: @danger@; }
QPushButton[variant="danger"]:pressed { background: @danger_pressed@; }
QPushButton[variant="danger"]:disabled { background: transparent; border-color: @border@; color: @text_disabled@; }
QPushButton[size="lg"] { min-height: 44px; border-radius: 10px; font-size: 11pt; font-weight: 600; padding: 0 20px; }
QPushButton[size="sm"] { min-height: 28px; min-width: 24px; padding: 0 8px; border-radius: 7px; font-size: 9pt; }

QToolButton { background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px; color: @text@; }
QToolButton:hover { background: @panel_alt@; }
QToolButton:pressed { background: @panel_hover@; }
QToolButton:checked { background: @accent_soft@; border-color: @accent_border@; color: @accent_fg@; }
QToolButton:disabled { color: @text_disabled@; background: transparent; }
QToolButton[variant="secondary"] { background: @panel_alt@; border: 1px solid @border_strong@; }
QToolButton[variant="secondary"]:hover { background: @panel_hover@; }
QToolButton::menu-indicator { image: none; width: 0; }

QToolButton#ToolButton { min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px; padding: 0; border-radius: 9px; }
QToolButton#ToolButton:hover { background: @tool_hover@; }
QToolButton#ToolButton:pressed { background: @tool_pressed@; }
QToolButton#ToolButton:checked { background: @accent_soft@; border: 1px solid @accent@; }
QToolButton#ToolButton:checked:hover { background: @accent_soft_hover@; }

QToolButton#Expander { background: transparent; border: none; border-radius: 6px; padding: 6px 4px; color: @text_muted@;
    font-weight: 600; text-align: left; }
QToolButton#Expander:hover { color: @text@; background: @panel_alt@; }
QToolButton#Expander:checked { background: transparent; color: @text@; border: none; }
QToolButton#Expander:checked:hover { background: @panel_alt@; }

/* ---------- segmented ---------- */
QFrame#Segmented { background: @bg@; border: 1px solid @border@; border-radius: 10px; }
QPushButton#SegmentButton { background: transparent; border: 1px solid transparent; border-radius: 7px; min-height: 28px;
    padding: 0 12px; color: @text_muted@; font-weight: 500; }
QPushButton#SegmentButton:hover { color: @text@; background: @panel_alt@; }
QPushButton#SegmentButton:checked { background: @panel_hover@; border: 1px solid @border_strong@; color: @text@; font-weight: 600; }
QPushButton#SegmentButton:checked:hover { background: @panel_hover@; }
QPushButton#SegmentButton:disabled { color: @text_disabled@; background: transparent; border-color: transparent; }

/* ---------- sheet cards ---------- */
QFrame#SheetCard { background: @panel_alt@; border: 1px solid @border@; border-radius: 10px; }
QFrame#SheetCard:hover { background: @card_hover@; border-color: @border_strong@; }
QFrame#SheetCard[selected="true"] { background: @card_selected@; border: 1px solid @accent@; }
QLabel#Thumb { background: @canvas_bg@; border: 1px solid @border@; border-radius: 6px; }
QLabel#CardTitle { font-weight: 600; color: @text@; }
QLabel#CardMeta { color: @text_muted@; font-size: 9pt; }
QLabel#Badge { background: @accent_soft@; color: @accent_fg@; border: 1px solid @accent_border@; border-radius: 8px; padding: 1px 8px;
    font-size: 8pt; font-weight: 700; }
QLabel#Badge[kind="muted"] { background: @panel_hover@; color: @text_muted@; border: 1px solid @border_strong@; }
QLabel#Badge[kind="success"] { background: @success_bg@; color: @success@; border: 1px solid @success_border@; }

/* ---------- floating overlays ---------- */
QFrame#FloatingBar { background: @float_bg@; border: 1px solid @float_border@; border-radius: 12px; }
QLabel#HintStrip { background: @float_bg@; border: 1px solid @float_border@; border-radius: 9px; padding: 7px 12px;
    color: @text_muted@; font-size: 9pt; }
QLabel#ZoomLabel { color: @text@; font-size: 9pt; font-weight: 600; min-width: 48px; }
QFrame#Toast { background: @panel_alt@; border: 1px solid @border_strong@; border-radius: 10px; }
QFrame#Toast[kind="success"] { border-color: @success_border@; background: @toast_success_bg@; }
QFrame#Toast[kind="warning"] { border-color: @warning_border@; }
QFrame#Toast[kind="danger"] { border-color: @danger_border@; }
QFrame#DropCard { background: @drop_bg@; border: 2px dashed @border_strong@; border-radius: 18px; }
QFrame#DropCard[active="true"] { border-color: @accent@; background: @drop_active_bg@; }
QLabel#DropTitle { font-size: 19pt; font-weight: 600; color: @text@; }
QLabel#DropSub { color: @text_muted@; font-size: 10pt; }

/* ---------- inputs ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: @panel_alt@; border: 1px solid @border_strong@; border-radius: 8px;
    min-height: 32px; padding: 0 10px; color: @text@; selection-background-color: @selection@; selection-color: @selection_text@; }
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: @border_hover@; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QComboBox:on { border: 1px solid @accent@; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { background: @panel@; border-color: @border@; color: @text_disabled@; }
QSpinBox, QDoubleSpinBox { padding-right: 24px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 22px;
    border: none; border-left: 1px solid @border@; border-top-right-radius: 7px; background: transparent; margin: 1px 1px 0 0; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 22px;
    border: none; border-left: 1px solid @border@; border-bottom-right-radius: 7px; background: transparent; margin: 0 1px 1px 0; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: @panel_hover@; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(@img_up@); width: 10px; height: 10px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(@img_down@); width: 10px; height: 10px; }
QComboBox { padding-right: 28px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 28px; border: none; }
QComboBox::down-arrow { image: url(@img_down@); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: @panel_alt@; border: 1px solid @border_strong@; border-radius: 8px; padding: 4px; outline: 0;
    selection-background-color: @selection@; selection-color: @selection_text@; }
QComboBox QAbstractItemView::item { min-height: 28px; padding: 0 8px; border-radius: 5px; }

QCheckBox, QRadioButton { spacing: 8px; color: @text@; background: transparent; }
QCheckBox:disabled, QRadioButton:disabled { color: @text_disabled@; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 5px; border: 1px solid @check_border@; background: @panel_alt@; }
QCheckBox::indicator:hover { border-color: @accent_fg@; }
QCheckBox::indicator:checked { background: @accent@; border-color: @accent@; image: url(@img_check@); }
QCheckBox::indicator:disabled { background: @panel@; border-color: @border@; }
QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px; border: 1px solid @check_border@; background: @panel_alt@; }
QRadioButton::indicator:hover { border-color: @accent_fg@; }
QRadioButton::indicator:checked { background: @accent@; border-color: @accent@; image: url(@img_dot@); }
QRadioButton::indicator:disabled { background: @panel@; border-color: @border@; }

QSlider::groove:horizontal { height: 4px; background: @border_strong@; border-radius: 2px; }
QSlider::sub-page:horizontal { background: @accent@; border-radius: 2px; }
QSlider::handle:horizontal { background: @slider_handle@; width: 14px; height: 14px; margin: -6px 0; border-radius: 8px; border: 2px solid @accent@; }
QSlider::handle:horizontal:hover { border-color: @accent_hover@; }
QSlider::groove:horizontal:disabled { background: @border@; }
QSlider::sub-page:horizontal:disabled { background: @slider_disabled@; }
QSlider::handle:horizontal:disabled { background: @text_disabled@; border-color: @text_disabled@; }

QProgressBar { background: @panel_alt@; border: none; border-radius: 4px; text-align: center; color: @text_muted@; min-height: 8px; max-height: 8px; }
QProgressBar::chunk { background: @accent@; border-radius: 4px; }

/* ---------- scrollbars ---------- */
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle:vertical { background: @scroll@; border-radius: 4px; min-height: 32px; margin: 0 1px; }
QScrollBar::handle:horizontal { background: @scroll@; border-radius: 4px; min-width: 32px; margin: 1px 0; }
QScrollBar::handle:hover { background: @scroll_hover@; }
QScrollBar::handle:pressed { background: @accent@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; background: none; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QAbstractScrollArea { background: transparent; border: none; }
QWidget#Transparent { background: transparent; }

/* ---------- menu / tooltip ---------- */
QMenu { background: @panel_alt@; border: 1px solid @border_strong@; border-radius: 8px; padding: 6px; }
QMenu::item { padding: 7px 28px 7px 12px; border-radius: 6px; color: @text@; min-width: 120px; }
QMenu::item:selected { background: @selection@; color: @selection_text@; }
QMenu::item:disabled { color: @text_disabled@; }
QMenu::icon { padding-left: 6px; }
QMenu::separator { height: 1px; background: @border@; margin: 5px 8px; }
QToolTip { background: @tooltip_bg@; color: #f2f4f8; border: 1px solid @border_strong@; border-radius: 6px; padding: 5px 8px; }

/* ---------- tables ---------- */
QTableWidget, QTableView, QListWidget, QTreeView { background: @panel_alt@; alternate-background-color: @row_alt@; border: 1px solid @border@;
    border-radius: 8px; gridline-color: @border@; selection-background-color: @selection@; selection-color: @selection_text@; }
QTableWidget::item, QTableView::item { padding: 4px 8px; border: none; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background: @panel@; color: @text_muted@; border: none; border-bottom: 1px solid @border@; padding: 6px 8px;
    font-size: 8.5pt; font-weight: 700; }
QTableCornerButton::section { background: @panel@; border: none; }

/* ---------- status bar / splitter / group ---------- */
QStatusBar { background: @header@; color: @text_muted@; border-top: 1px solid @border@; min-height: 28px; }
QStatusBar::item { border: none; }
QSplitter::handle { background: @border@; }
QGroupBox { border: 1px solid @border@; border-radius: 8px; margin-top: 12px; padding: 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: @text_muted@; }
QDialog QPushButton { min-width: 80px; }
"""


def _make_images() -> dict[str, str]:
    """Render small PNGs (chevrons, check, dot) for QSS image: url(...) usage."""
    from .icons import _render, _svg
    d = os.path.join(tempfile.gettempdir(), "tiffmerger_theme_" + hashlib.md5(
        (COLORS["text_muted"] + COLORS["accent_text"] + COLORS["accent"] + "v4").encode()).hexdigest()[:8])
    os.makedirs(d, exist_ok=True)
    out = {}
    specs = {
        "img_down": ("chevron_down", COLORS["text_muted"], 2.6),
        "img_up": ("chevron_up", COLORS["text_muted"], 2.6),
        "img_check": ("check", COLORS["accent_text"], 3.2),
    }
    for key, (name, col, sw) in specs.items():
        path = os.path.join(d, key + ".png")
        _render(_svg(name, col, sw), 16, 2.0).save(path, "PNG")
        out[key] = path.replace("\\", "/")
    path = os.path.join(d, "img_dot.png")
    dot = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4.2" '
           f'fill="{COLORS["accent_text"]}"/></svg>').encode()
    _render(dot, 16, 2.0).save(path, "PNG")
    out["img_dot"] = path.replace("\\", "/")
    return out


def build_qss() -> str:
    vals = dict(COLORS)
    vals.update(_make_images())
    return re.sub(r"@(\w+)@", lambda m: vals[m.group(1)], _QSS)


def _palette() -> QPalette:
    c = {k: QColor(v) for k, v in COLORS.items() if not v.startswith("rgba")}
    p = QPalette()
    p.setColor(QPalette.Window, c["bg"])
    p.setColor(QPalette.WindowText, c["text"])
    p.setColor(QPalette.Base, c["panel_alt"])
    p.setColor(QPalette.AlternateBase, c["panel"])
    p.setColor(QPalette.Text, c["text"])
    p.setColor(QPalette.Button, c["panel_alt"])
    p.setColor(QPalette.ButtonText, c["text"])
    p.setColor(QPalette.BrightText, QColor("#ffffff"))
    p.setColor(QPalette.ToolTipBase, c["tooltip_bg"])
    p.setColor(QPalette.ToolTipText, QColor("#f2f4f8"))
    p.setColor(QPalette.Highlight, c["selection"])
    p.setColor(QPalette.HighlightedText, c["selection_text"])
    p.setColor(QPalette.Link, c["accent_fg"])
    p.setColor(QPalette.PlaceholderText, c["text_disabled"])
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, c["text_disabled"])
    return p


def ensure_fonts() -> None:
    """The Qt 'offscreen' platform on Windows ships no fonts: register Segoe UI / Consolas files so
    headless renders (gallery, splash generation) show real text.  No-op when fonts already exist."""
    from PySide6.QtGui import QFontDatabase
    if QFontDatabase.families():
        return
    fdir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for f in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf", "segoeuil.ttf", "consola.ttf", "SegUIVar.ttf"):
        pth = os.path.join(fdir, f)
        if os.path.exists(pth):
            QFontDatabase.addApplicationFont(pth)


def apply_theme(app: QApplication, mode: str = "light") -> None:
    """Select the palette ("light" | "dark"), update COLORS in place, then style the app.
    Call before building widgets (existing widgets keep already-rendered icons/pixmaps)."""
    global _mode
    _mode = "dark" if mode == "dark" else "light"
    COLORS.clear()
    COLORS.update(DARK if _mode == "dark" else LIGHT)
    try:
        from . import icons
        icons.clear_cache()
    except Exception:
        log.warning("couldn't clear the icon cache", exc_info=True)
    ensure_fonts()
    app.setStyle("Fusion")
    app.setPalette(_palette())
    font = QFont()
    font.setFamilies([FONT_FAMILY, FONT_FALLBACK])
    font.setPointSize(10)
    font.setStyleStrategy(QFont.PreferAntialias)
    app.setFont(font)
    app.setStyleSheet(build_qss())
    _install_dialog_fix(app)


class _DialogButtonFix(QObject):
    """Message boxes size their buttons before the stylesheet padding/font are applied, so long
    (German) labels get clipped. On show, give every button at least the width its text needs."""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Show and isinstance(obj, (QMessageBox, QDialogButtonBox)):
            for b in obj.findChildren(QPushButton):
                fm = b.fontMetrics()
                need = fm.horizontalAdvance(b.text().replace("&&", "\0").replace("&", "").replace("\0", "&")) + 40
                if not b.icon().isNull():
                    need += b.iconSize().width() + 8
                if b.minimumWidth() < need:
                    b.setMinimumWidth(need)
            if isinstance(obj, QMessageBox):
                obj.adjustSize()
        return False


def _install_dialog_fix(app: QApplication) -> None:
    if getattr(app, "_tm_dialog_fix", None) is None:
        app._tm_dialog_fix = _DialogButtonFix(app)
        app.installEventFilter(app._tm_dialog_fix)
