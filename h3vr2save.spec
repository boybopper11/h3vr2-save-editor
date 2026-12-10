# PyInstaller spec: `pyinstaller h3vr2save.spec`
# Windows and Linux: onedir (dist/H3VR2SaveEditor/, Qt libraries stay separate files so users can
# swap them, as the LGPL asks). macOS: dist/H3VR2SaveEditor.app, universal2.
import sys
from pathlib import Path

ROOT = Path(SPECPATH)

a = Analysis(
    [str(ROOT / "src" / "h3vr2save" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    # catalog/*.json lands in sys._MEIPASS/catalog, which ui.main_window.catalog_dir() reads
    datas=[(str(p), "catalog") for p in sorted((ROOT / "catalog").glob("*.json"))]
    # the Facility theme's fonts and icons, read by ui.theme from next to its own module
    + [(str(p), f"h3vr2save/ui/{p.parent.name}")
       for d, pattern in (("fonts", "*.ttf"), ("icons", "*.png"), ("art", "*.svg"))
       for p in sorted((ROOT / "src" / "h3vr2save" / "ui" / d).glob(pattern))],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.Qt3DCore"],  # QtMultimedia plays sounds
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # onedir
    name="H3VR2SaveEditor",
    console=False,
    upx=False,
    target_arch="universal2" if sys.platform == "darwin" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="H3VR2SaveEditor")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="H3VR2SaveEditor.app",
        bundle_identifier="io.github.h3vr2saveeditor",
        info_plist={"CFBundleShortVersionString": "0.1.2", "NSHighResolutionCapable": True},
    )
