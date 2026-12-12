"""Entry point: python -m tiffmerger [files...]"""
from __future__ import annotations

import os
import sys


def _asset(name: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)


def _setup_logging() -> str:
    """Windowed builds have no console (sys.stderr is None): send output to a log file."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "TIFF Tools")
    os.makedirs(d, exist_ok=True)
    log = os.path.join(d, "log.txt")
    if sys.stderr is None or sys.stdout is None:
        try:
            if os.path.exists(log) and os.path.getsize(log) > 2_000_000:
                os.replace(log, log + ".old")
            f = open(log, "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or f
            sys.stderr = sys.stderr or f
        except OSError:
            import io
            sys.stdout = sys.stdout or io.StringIO()
            sys.stderr = sys.stderr or io.StringIO()
    # Route `logging` (e.g. best-effort steps that failed) into the same place as print/tracebacks.
    import logging
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return log


def _install_excepthook(log: str) -> None:
    import traceback

    def hook(etype, value, tb):
        traceback.print_exception(etype, value, tb)
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            from .i18n import tr
            if QApplication.instance() is not None:
                QMessageBox.warning(None, "TIFF Tools",
                                    tr("Something went wrong:\n\n{value}\n\nYour work is autosaved. "
                                       "Details were written to:\n{log}", value=value, log=log))
        except Exception:
            pass
    sys.excepthook = hook


def main() -> int:
    log = _setup_logging()
    _install_excepthook(log)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TIFFMerger.App")
        except Exception:
            pass
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPixmap
    from PySide6.QtWidgets import QApplication, QSplashScreen

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("TIFF Tools")
    app.setOrganizationName("TIFF Tools")

    from . import settings as _settings
    from .i18n import set_language, tr
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    lang = _settings.get("language")
    set_language(lang)
    QLocale.setDefault(QLocale(QLocale.Language.German, QLocale.Country.Germany) if lang == "de"
                       else QLocale(QLocale.Language.English, QLocale.Country.UnitedStates))
    if lang == "de":   # standard dialog buttons (Ja/Nein/Abbrechen), file dialogs, spin box menus
        tp = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        app._qt_translators = []
        for name in ("qtbase_de", "qt_de"):
            t = QTranslator(app)
            if t.load(name, tp):
                app.installTranslator(t)
                app._qt_translators.append(t)

    splash = None
    sp = _asset("splash.png")
    if os.path.exists(sp):
        pm = QPixmap(sp)
        splash = QSplashScreen(pm)
        splash.show()
        splash.showMessage(tr("Starting…"), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                           QColor("#a0a8b5"))
        app.processEvents()

    from .ui.theme import apply_theme
    apply_theme(app, _settings.get("theme"))
    from .ui.start_window import Controller

    args = sys.argv[1:]
    files = [a for a in args if os.path.isfile(a)]
    tool = None
    if "--tool" in args and args.index("--tool") + 1 < len(args):
        tool = args[args.index("--tool") + 1]
    ctl = Controller()
    app._controller = ctl
    if "--restore" in args or tool == "stitch":
        ctl.open_tool("stitch", files, restore="--restore" in args)
    elif tool == "convert":
        ctl.open_tool("convert", files)
    elif files:
        # files dropped onto the exe: open them in the stitching tool (it sorts them into drawings)
        ctl.open_tool("stitch", files)
    else:
        ctl.show_start()
    if splash is not None:
        splash.finish(ctl.window)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
