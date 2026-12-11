"""PDF input: scanned pages come back pixel-exact, vector pages are rendered."""
import os

import numpy as np
from PIL import Image

from tiffmerger.core import convert, imaging, split


def _grid_sheet() -> np.ndarray:
    """A bilevel sheet ruled into 3 x 2 fields, each with some 'drawing' in it."""
    h, w = 1200, 1800
    img = np.full((h, w), 255, np.uint8)
    img[40:44, 40:w - 40] = 0
    img[h - 44:h - 40, 40:w - 40] = 0
    img[40:h - 40, 40:44] = 0
    img[40:h - 40, w - 44:w - 40] = 0
    img[598:602, 40:w - 40] = 0                      # horizontal divider across the sheet
    for x in (612, 1188):
        img[40:h - 40, x - 2:x + 2] = 0              # vertical dividers
    rng = np.random.default_rng(1)
    for (x0, y0) in [(100, 100), (700, 100), (1250, 100), (100, 650), (700, 650), (1250, 650)]:
        img[y0 + 50:y0 + 400, x0 + 100:x0 + 104] = 0
        img[y0 + 200:y0 + 204, x0 + 50:x0 + 400] = 0
        for _ in range(40):
            x, y = rng.integers(x0 + 20, x0 + 420), rng.integers(y0 + 20, y0 + 420)
            img[y:y + 6, x:x + 12] = 0
    return img


def _scan_pdf(tmp_path, img: np.ndarray, dpi: int = 200) -> str:
    p = os.path.join(tmp_path, "scan.pdf")
    Image.fromarray(img).convert("1").save(p, "PDF", resolution=dpi)
    return p


def test_scanned_pdf_loads_pixel_exact(tmp_path):
    img = _grid_sheet()
    p = _scan_pdf(str(tmp_path), img)
    pages = imaging.load_tiff(p)
    assert len(pages) == 1
    pg = pages[0]
    assert pg.pixels.shape == img.shape
    assert pg.bilevel
    assert pg.dpi and abs(pg.dpi[0] - 200) < 1
    assert np.array_equal(pg.pixels, img)


def test_multipage_pdf(tmp_path):
    a = _grid_sheet()
    b = 255 - a
    p = os.path.join(str(tmp_path), "two.pdf")
    Image.fromarray(a).convert("1").save(p, "PDF", resolution=200, save_all=True,
                                         append_images=[Image.fromarray(b).convert("1")])
    pages = imaging.load_tiff(p)
    assert [x.page for x in pages] == [0, 1] and pages[1].name.endswith("p2")
    assert np.array_equal(pages[1].pixels, b)


def test_bad_pdf_raises_value_error(tmp_path):
    p = os.path.join(str(tmp_path), "broken.pdf")
    open(p, "wb").write(b"%PDF-1.4 nonsense")
    try:
        imaging.load_tiff(p)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_grid_sheet_split_into_fields(tmp_path):
    pg = imaging.load_tiff(_scan_pdf(str(tmp_path), _grid_sheet()))[0]
    regs = split.detect_regions(pg.pixels, pg.dpi)
    assert len(regs) == 6
    # reading order: top row left to right, then bottom row
    assert regs[0][0] < regs[1][0] < regs[2][0] and regs[0][1] < regs[3][1]


def test_convert_accepts_pdf(tmp_path):
    src = _scan_pdf(str(tmp_path), _grid_sheet())
    assert convert.is_input(src)
    dst = os.path.join(str(tmp_path), "out.tif")
    convert.convert_file(src, dst, convert.Options(fmt="tiff"))
    with Image.open(dst) as im:
        assert im.mode == "1" and im.size == (1800, 1200)
