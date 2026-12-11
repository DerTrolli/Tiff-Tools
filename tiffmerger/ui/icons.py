"""Embedded SVG icon set for TIFF Merger (original glyphs, 24x24 grid, round strokes).

Usage
-----
    from tiffmerger.ui.icons import icon, pixmap, app_icon, logo_pixmap
    btn.setIcon(icon("plus"))                    # text-coloured; muted when disabled;
                                                 # accent-coloured when the button is checked
    btn.setIcon(icon("check", "#ffffff", 18))    # explicit colour (e.g. on primary buttons)
    btn.setIconSize(QSize(20, 20))               # match the `size` you asked for

`icon()` results are cached.  Pixmaps are rendered at 2x device-pixel-ratio so they stay crisp
on HiDPI screens.  `names()` lists every available icon name.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import COLORS

_STROKE = 1.75

# Inner SVG markup per icon.  Everything is stroked with currentColor, fill none, unless noted.
_ICONS: dict[str, str] = {
    "import": '<path d="M12 4v11"/><path d="M7.5 10.5 12 15l4.5-4.5"/>'
              '<path d="M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16"/>',
    "crop": '<path d="M6.5 2.5v13a2 2 0 0 0 2 2h13"/><path d="M2.5 6.5h13a2 2 0 0 1 2 2v13"/>',
    "align": '<path d="M4 3.5v17"/><rect x="8" y="5.5" width="12" height="5" rx="1.5"/>'
             '<rect x="8" y="13.5" width="7" height="5" rx="1.5"/>',
    "finish": '<path d="M5.5 21V3.5"/><path d="M5.5 4.5h12l-2.5 4 2.5 4h-12"/>',
    "export": '<path d="M14 3.5h6.5V10"/><path d="M20.5 3.5 11 13"/>'
              '<path d="M18.5 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8.5a2 2 0 0 1 2-2h4"/>',
    "undo": '<path d="M8.5 13.5 4 9l4.5-4.5"/><path d="M4 9h9.5a6 6 0 0 1 0 12H10"/>',
    "redo": '<path d="M15.5 13.5 20 9l-4.5-4.5"/><path d="M20 9h-9.5a6 6 0 0 0 0 12H14"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.4 9.6a2.7 2.7 0 1 1 3.9 2.4c-.9.5-1.3 1-1.3 2"/>'
            '<path d="M12 17.2h.01"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "trash": '<path d="M4 7h16"/><path d="M9.5 7V4.5h5V7"/><path d="M6.5 7l1 12.5a1 1 0 0 0 1 .9h7a1 1 0 0 0 1-.9L17.5 7"/>'
             '<path d="M10 11v5.5M14 11v5.5"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "eye_off": '<path d="M9.9 5.8A9.6 9.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a16 16 0 0 1-2.6 3.4"/>'
               '<path d="M6.2 7.6A16 16 0 0 0 2.5 12S6 18.5 12 18.5a9.4 9.4 0 0 0 4-.9"/>'
               '<path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/><path d="M4 4l16 16"/>',
    "more": '<circle cx="5.5" cy="12" r="1.3" fill="currentColor"/><circle cx="12" cy="12" r="1.3" fill="currentColor"/>'
            '<circle cx="18.5" cy="12" r="1.3" fill="currentColor"/>',
    "rotate_left": '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5"/>',
    "rotate_right": '<path d="M20 12a8 8 0 1 1-2.4-5.7L20 8.5"/><path d="M20 4v4.5h-4.5"/>',
    "invert": '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor"/>',
    "base": '<rect x="4" y="4" width="16" height="16" rx="3.5"/>'
            '<path d="M4 14h16v2.5a3.5 3.5 0 0 1-3.5 3.5h-9A3.5 3.5 0 0 1 4 16.5z" fill="currentColor"/>',
    "lock": '<rect x="5" y="11" width="14" height="9.5" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9.5" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 7.6-1.7"/>',
    "move": '<path d="M12 3.5v17M3.5 12h17"/><path d="M9 6.5l3-3 3 3M9 17.5l3 3 3-3M6.5 9l-3 3 3 3M17.5 9l3 3-3 3"/>',
    "rotate": '<path d="M19.5 12A7.5 7.5 0 1 1 17.3 6.7"/><path d="M19.5 4v4.5H15"/>'
              '<circle cx="12" cy="12" r="1.6" fill="currentColor"/>',
    "pivot": '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v4.5M12 17v4.5M2.5 12H7M17 12h4.5"/>',
    "hand": '<path d="M8.5 12.5V6a1.5 1.5 0 0 1 3 0v5"/><path d="M11.5 11V4.5a1.5 1.5 0 0 1 3 0V11"/>'
            '<path d="M14.5 11V6.2a1.5 1.5 0 0 1 3 0V13"/>'
            '<path d="M17.5 9.5a1.5 1.5 0 0 1 3 0V15a6 6 0 0 1-6 6h-1.3a6 6 0 0 1-4.7-2.3L4.8 14.6a1.5 1.5 0 0 1 2.3-1.9l1.4 1.6"/>',
    "points": '<circle cx="6.5" cy="7.5" r="2.5"/><circle cx="17.5" cy="16.5" r="2.5"/>'
              '<path d="M9 9.2l6 5.6" stroke-dasharray="0.1 3.2"/>',
    "auto": '<path d="M10.5 3.5l1.9 5.1 5.1 1.9-5.1 1.9-1.9 5.1-1.9-5.1-5.1-1.9 5.1-1.9z"/>'
            '<path d="M18.5 15.5v5M16 18h5"/>',
    "zoom_in": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 20.5 20.5"/><path d="M10.5 7.8v5.4M7.8 10.5h5.4"/>',
    "zoom_out": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 20.5 20.5"/><path d="M7.8 10.5h5.4"/>',
    "fit": '<path d="M3.5 9V5.5a2 2 0 0 1 2-2H9M15 3.5h3.5a2 2 0 0 1 2 2V9M20.5 15v3.5a2 2 0 0 1-2 2H15M9 20.5H5.5a2 2 0 0 1-2-2V15"/>'
           '<rect x="8.5" y="8.5" width="7" height="7" rx="1.2"/>',
    "one_to_one": '<rect x="3" y="4.5" width="18" height="15" rx="3"/><path d="M6.5 10.2 8.5 9v6.2"/>'
                  '<path d="M12 10.6h.01M12 13.8h.01"/><path d="M15.5 10.2 17.5 9v6.2"/>',
    "chevron_left": '<path d="M14.5 5.5 8 12l6.5 6.5"/>',
    "chevron_right": '<path d="M9.5 5.5 16 12l-6.5 6.5"/>',
    "chevron_down": '<path d="M5.5 9.5 12 16l6.5-6.5"/>',
    "chevron_up": '<path d="M5.5 14.5 12 8l6.5 6.5"/>',
    "check": '<path d="M4.5 12.5 9.5 17.5 19.5 7"/>',
    "warning": '<path d="M12 3.8 21.2 19.6H2.8z"/><path d="M12 10v4.5"/><path d="M12 17.1h.01"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5"/><path d="M12 7.6h.01"/>',
    "folder": '<path d="M3.5 7a2 2 0 0 1 2-2h3.8a2 2 0 0 1 1.5.7L12 7.2h6.5a2 2 0 0 1 2 2v8.3a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    "file": '<path d="M6 3.5h8l4.5 4.5v11.5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/><path d="M14 3.5V8h4.5"/>',
    "straighten": '<rect x="2.5" y="8" width="19" height="8.5" rx="2"/><path d="M7 8v3.2M11 8v4.5M15 8v3.2M19 8v2"/>',
    "trim": '<path d="M3.5 8.5v-3a2 2 0 0 1 2-2h3M15.5 3.5h3a2 2 0 0 1 2 2v3M20.5 15.5v3a2 2 0 0 1-2 2h-3M8.5 20.5h-3a2 2 0 0 1-2-2v-3"/>'
            '<rect x="8" y="8" width="8" height="8" rx="1.2" fill="currentColor" stroke="none" opacity=".35"/>'
            '<path d="M9 12h6M12 9v6"/>',
    "home": '<path d="M3.5 11 12 3.8l8.5 7.2"/><path d="M5.8 9.3v10.2a1 1 0 0 0 1 1h3.7v-6h3v6h3.7a1 1 0 0 0 1-1V9.3"/>',
    "convert": '<path d="M6 3.5h8l4.5 4.5v11.5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/><path d="M14 3.5V8h4.5"/><path d="M8.5 14.5h7"/><path d="M13 12l2.5 2.5L13 17"/>',
    "stitch": '<rect x="2.5" y="6" width="10" height="12" rx="1.5"/><rect x="11.5" y="6" width="10" height="12" rx="1.5"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "layers": '<path d="M12 3.5 21 8.2l-9 4.7-9-4.7z"/><path d="M3 12.3l9 4.7 9-4.7"/><path d="M3 16.4l9 4.7 9-4.7"/>',
    "overlay": '<rect x="3.5" y="3.5" width="12" height="12" rx="2.5"/><rect x="8.5" y="8.5" width="12" height="12" rx="2.5"/>'
               '<rect x="8.5" y="8.5" width="7" height="7" fill="currentColor" stroke="none" opacity=".4"/>',
    "split": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M12 4.5v15"/>',
    "target": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4"/><circle cx="12" cy="12" r="1" fill="currentColor"/>',
    "magnet": '<path d="M5.5 3.5v8a6.5 6.5 0 0 0 13 0v-8"/><path d="M5.5 8h4M14.5 8h4"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.5-3.5"/><path d="M5 3.5v4h4"/><path d="M4 13a8 8 0 0 0 14.5 3.5"/><path d="M19 20.5v-4h-4"/>',
    "upload": '<path d="M14 2.8H7a2 2 0 0 0-2 2v14.4a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 2.8V8h5"/>'
              '<path d="M12 17.5v-6.2"/><path d="M9.2 13.8 12 11l2.8 2.8"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.7"/>'
             '<path d="M4 17.5l5-4.5 3.5 3 3-2.5 4.5 3.5"/>',
}

_cache: dict[tuple, QIcon] = {}
_pm_cache: dict[tuple, QPixmap] = {}


def clear_cache() -> None:
    _cache.clear()
    _pm_cache.clear()


def names() -> list[str]:
    return list(_ICONS)


def _svg(name: str, color: str, stroke: float = _STROKE) -> bytes:
    inner = _ICONS[name].replace("currentColor", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{inner}</svg>').encode()


def _render(svg: bytes, size: int, dpr: float = 2.0) -> QPixmap:
    px = int(round(size * dpr))
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    QSvgRenderer(QByteArray(svg)).render(p, QRectF(0, 0, px, px))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    return pm


def pixmap(name: str, color: str | None = None, size: int = 20) -> QPixmap:
    color = color or COLORS["text"]
    key = (name, color, size)
    if key not in _pm_cache:
        _pm_cache[key] = _render(_svg(name, color, _STROKE if size >= 16 else 2.0), size)
    return _pm_cache[key]


def icon(name: str, color: str | None = None, size: int = 20) -> QIcon:
    """QIcon with Normal / Active / Disabled pixmaps and a checked (On) accent variant."""
    key = (name, color, size)
    if key in _cache:
        return _cache[key]
    normal = color or COLORS["text"]
    ic = QIcon()
    ic.addPixmap(pixmap(name, normal, size), QIcon.Normal, QIcon.Off)
    ic.addPixmap(pixmap(name, color or COLORS["text"], size), QIcon.Active, QIcon.Off)
    ic.addPixmap(pixmap(name, COLORS["text_disabled"], size), QIcon.Disabled, QIcon.Off)
    on = color or COLORS["accent_fg"]
    ic.addPixmap(pixmap(name, on, size), QIcon.Normal, QIcon.On)
    ic.addPixmap(pixmap(name, on, size), QIcon.Active, QIcon.On)
    ic.addPixmap(pixmap(name, COLORS["text_disabled"], size), QIcon.Disabled, QIcon.On)
    _cache[key] = ic
    return ic


def logo_svg(tile: bool = False) -> bytes:
    """Two offset sheets overlapping, with a dashed seam and alignment marks in the overlap."""
    a, b, c = "#86a8ff", "#3568e8", "#eef3ff"  # fixed brand colours (theme independent)
    bgtile = (f'<rect x="0" y="0" width="64" height="64" rx="15" fill="#171a20"/>'
              f'<rect x="0.75" y="0.75" width="62.5" height="62.5" rx="14.25" fill="none" stroke="#2f3541" stroke-width="1.5"/>'
              if tile else "")
    s = "scale(1)" if not tile else "translate(32 32) scale(.84) translate(-32 -32)"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">{bgtile}<g transform="{s}">'
            f'<defs><clipPath id="ca"><rect x="7" y="9" width="35" height="42" rx="6"/></clipPath></defs>'
            f'<rect x="7" y="9" width="35" height="42" rx="6" fill="{a}"/>'
            f'<rect x="22" y="15" width="35" height="42" rx="6" fill="{b}"/>'
            f'<rect x="22" y="15" width="35" height="42" rx="6" fill="{c}" clip-path="url(#ca)"/>'
            f'<path d="M32 19v34" stroke="{b}" stroke-width="2.6" stroke-linecap="round" stroke-dasharray="0.1 5.2"/>'
            f'<g stroke="{b}" stroke-width="2.4" stroke-linecap="round"><path d="M27.5 27h9M32 22.5v9"/><path d="M27.5 41h9M32 36.5v9"/></g>'
            f'</g></svg>').encode()


def logo_pixmap(size: int = 32, tile: bool = False, dpr: float = 2.0) -> QPixmap:
    return _render(logo_svg(tile), size, dpr)


def app_icon() -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(_render(logo_svg(True), s, 1.0))
    return ic
