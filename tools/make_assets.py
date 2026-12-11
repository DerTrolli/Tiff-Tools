"""Generate assets/app.ico and assets/splash.png (run: python tools/make_assets.py)."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPen, QRadialGradient)

from tiffmerger.ui import icons  # noqa: E402
from tiffmerger.ui.theme import COLORS, FONT_FALLBACK, FONT_FAMILY, ensure_fonts  # noqa: E402

app = QGuiApplication(sys.argv)
ensure_fonts()
out = ROOT / "assets"
out.mkdir(exist_ok=True)

# ---- app.ico ----
sizes = [16, 24, 32, 48, 64, 128, 256]
tmp = out / "_ico"
tmp.mkdir(exist_ok=True)
from PIL import Image  # noqa: E402

imgs = []
for s in sizes:
    path = tmp / f"{s}.png"
    icons._render(icons.logo_svg(True), s, 1.0).save(str(path), "PNG")
    imgs.append(Image.open(path).convert("RGBA"))
imgs[-1].save(out / "app.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
for f in tmp.iterdir():
    f.unlink()
tmp.rmdir()

# ---- splash.png ----
W, H, dpr = 520, 300, 1
img = QImage(W * dpr, H * dpr, QImage.Format_ARGB32_Premultiplied)
img.fill(QColor(COLORS["bg"]))
p = QPainter(img)
p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
p.scale(dpr, dpr)
g = QLinearGradient(0, 0, 0, H)
g.setColorAt(0, QColor("#ffffff"))
g.setColorAt(1, QColor("#e9edf3"))
p.fillRect(0, 0, W, H, g)
glow = QRadialGradient(130, 120, 220)
glow.setColorAt(0, QColor(36, 87, 214, 28))
glow.setColorAt(1, QColor(36, 87, 214, 0))
p.fillRect(0, 0, W, H, glow)
p.setPen(QPen(QColor(COLORS["border_strong"]), 1))
p.setBrush(Qt.NoBrush)
p.drawRect(QRectF(0.5, 0.5, W - 1, H - 1))
p.drawPixmap(48, 76, icons.logo_pixmap(96, tile=False))

title = QFont()
title.setFamilies([FONT_FAMILY, FONT_FALLBACK])
title.setPixelSize(36)
title.setWeight(QFont.DemiBold)
p.setFont(title)
p.setPen(QColor(COLORS["text"]))
p.drawText(QRectF(168, 82, 330, 50), Qt.AlignLeft | Qt.AlignVCenter, "TIFF Tools")
sub = QFont()
sub.setFamilies([FONT_FAMILY, FONT_FALLBACK])
sub.setPixelSize(15)
p.setFont(sub)
p.setPen(QColor(COLORS["text_muted"]))
p.drawText(QRectF(169, 132, 330, 28), Qt.AlignLeft | Qt.AlignVCenter, "Mikrofilm-Zeichnungen zusammenf\u00fcgen")
# accent rule above the (blank) status line area
p.fillRect(QRectF(48, 250, 36, 2), QColor(COLORS["accent"]))
p.end()
img.save(str(out / "splash.png"), "PNG")
print("wrote", out / "app.ico", out / "splash.png")
