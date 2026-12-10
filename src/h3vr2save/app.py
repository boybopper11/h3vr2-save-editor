"""Entry point: `h3vr2save` starts the desktop app."""
from __future__ import annotations

import sys
from pathlib import Path


def smoke_test(out_path: str | None = None) -> int:
    """Build the main window with the shipped catalog, print "ok" and return 0.

    Used to check a packaged build. It never looks for adb, headsets or backups, and writes
    nothing outside a temporary folder (settings are an ini file there, not the real ones).
    With out_path, "ok" is written to that file, since a windowed build may have no stdout.
    """
    import tempfile

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from .backups.store import BackupStore
    from .ui import theme
    from .ui.main_window import MainWindow, default_catalog_loader
    from .ui.settings import AppSettings

    def no_adb(*_args, **_kwargs):
        raise RuntimeError("adb is not used by the smoke test")

    app = QApplication.instance() or QApplication(sys.argv)
    catalog = default_catalog_loader(None)
    if not catalog.items:
        _say("catalog is empty", None, stream="stderr")
        return 1
    # the default look must find its bundled fonts and icons in a packaged build
    from .ui import fx
    missing = theme.missing_assets() + fx.missing_art()
    if missing:
        _say("Facility theme files missing: " + ", ".join(missing), None, stream="stderr")
        return 1
    from .ui import sound
    problem = sound.check()
    if problem:
        _say("Sound: " + problem, None, stream="stderr")
        return 1
    theme.apply(app, "facility")
    with tempfile.TemporaryDirectory(prefix="h3vr2save-smoke-") as tmp:
        settings = AppSettings(QSettings(str(Path(tmp) / "settings.ini"), QSettings.Format.IniFormat))
        window = MainWindow(store=BackupStore(Path(tmp) / "backups"), settings=settings, runner=no_adb,
                            workdir=Path(tmp) / "work")
        window.close()
        window.deleteLater()
    app.processEvents()
    theme.apply(app, "system")  # leave the app as it was (tests run this in-process)
    _say("ok", out_path)
    return 0


def _say(text: str, out_path: str | None, stream: str = "stdout") -> None:
    """Write to out_path if given, else to stdout/stderr, which a windowed build may not have."""
    if out_path:
        Path(out_path).write_text(text + "\n", encoding="utf-8")
        return
    target = getattr(sys, stream, None)
    if target is not None:
        print(text, file=target)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    for i, a in enumerate(args):
        if a == "--smoke-test":
            return smoke_test(args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("-") else None)
        if a.startswith("--smoke-test="):
            return smoke_test(a.split("=", 1)[1] or None)
    from PySide6.QtCore import QThreadPool, QTimer
    from PySide6.QtWidgets import QApplication

    from .ui import theme
    from .ui.main_window import APP_NAME, MainWindow
    from .ui.settings import AppSettings

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("h3vr2save")
    app.setOrganizationName("H3VR2SaveEditor")
    app.setApplicationDisplayName(APP_NAME)
    theme.apply(app, AppSettings().theme)  # before the window, so it never flashes light
    window = MainWindow()
    window.show()
    from .ui import sound
    QTimer.singleShot(0, sound.backend)  # make the sound files and load them before the first click
    QTimer.singleShot(0, window.refresh)  # list headsets and backups once the window is up
    code = app.exec()
    QThreadPool.globalInstance().waitForDone()  # never exit in the middle of a write
    return code


if __name__ == "__main__":
    sys.exit(main())
