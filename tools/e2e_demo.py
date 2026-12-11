"""Drive the real main window offscreen through every step and save screenshots.

usage: python tools/e2e_demo.py OUT_DIR file1.tif file2.tif [...]
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

out = sys.argv[1]
files = sys.argv[2:]
os.makedirs(out, exist_ok=True)

app = QApplication(sys.argv[:1])
from PySide6.QtCore import QLocale  # noqa: E402
from tiffmerger.i18n import set_language  # noqa: E402
from tiffmerger.ui.theme import apply_theme  # noqa: E402

_lang = os.environ.get("TM_LANG", "de")
set_language(_lang)
QLocale.setDefault(QLocale(QLocale.Language.German, QLocale.Country.Germany) if _lang == "de"
                   else QLocale(QLocale.Language.English, QLocale.Country.UnitedStates))
apply_theme(app)
import tiffmerger.ui.main_window as mw  # noqa: E402

mw.AUTOSAVE = os.path.join(out, "autosave.json")
mw.MainWindow.offer_restore = lambda self, ask=True: None


def pump(ms=50):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_busy(win, timeout=120):
    t = time.time()
    pump(50)
    while (win._busy_job is not None or any(j.isRunning() for j in win._jobs)) and time.time() - t < timeout:
        pump(50)
    pump(300)


def shot(win, name):
    pump(400)
    win.grab().save(os.path.join(out, name + ".png"))
    print("shot", name)


win = mw.MainWindow()
win.resize(1480, 920)
win.show()
pump(200)
shot(win, "00_empty")
win.load_paths(files)
wait_busy(win)
shot(win, "01_import")
win.go_step("crop")
shot(win, "02_crop")
win.go_step("align")
shot(win, "03_align_initial")
t = time.time()
win.auto_align()
wait_busy(win)
print("auto align took", round(time.time() - t, 2), "s; notice:", win.page_align.notice._text.text())
shot(win, "04_align_auto")
wait_busy(win)
print("after distortion check:", win._align_action, "|", win.page_align.notice._text.text())
if win._align_action == "refine":
    t = time.time()
    win.on_align_notice_action()
    wait_busy(win)
    print("distortion corrected in", round(time.time() - t, 2), "s:", win.page_align.notice._text.text())
    shot(win, "04b_align_refined")
c = win.canvas
mov = win.project.layer(win.selected_id)
cx, cy = mov.crop_center_world()
c.center_on_world(cx, cy)
c.zoom_100()
c.center_on_world(cx - 900, cy)
shot(win, "04c_align_100pct")
c.fit_all()
win.enter_match_mode()
pump(300)
shot(win, "05_match")
win.exit_match_mode(False)
win.go_step("finish")
pump(1500)
shot(win, "06_finish")
win.go_step("export")
pump(2500)
shot(win, "07_export")
# export without the dialog
from tiffmerger.ui.workers import export_job  # noqa: E402

p = win.project
for fmt, ext in (("tiff", ".tif"), ("pdf", ".pdf")):
    path = os.path.join(out, "merged" + ext)
    win._run_busy(export_job(p, path, fmt, p.effective_bw(), p.threshold, p.effective_dpi()), "Exporting", win._on_exported)
    wait_busy(win)
    print("exported", path, os.path.getsize(path), "bytes")
shot(win, "08_exported")
win.dirty = False
win.close()
