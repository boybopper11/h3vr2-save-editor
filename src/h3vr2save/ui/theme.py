"""Facility (the default), light, dark or system appearance.

"facility" is the Venture edition's look (by buizness, MIT): dark concrete panels, mustard yellow,
hazard tape, chunky pressable buttons and three bundled OFL fonts. It is Fusion plus a palette,
an app stylesheet and per-class fonts; every other theme clears all three again.

apply() asks Qt for the colour scheme first (Windows 11, macOS and some Linux desktops follow it
natively). Some styles report the new scheme but keep their colours (the Windows 10 style does),
so the result is checked on the actual palette; if it did not change, the app switches to the
Fusion style with a palette of its own. "system" puts back the style and palette the app started
with.

Widgets that set their own colours use fixed text-and-background pairs that read the same in
both themes, so nothing needs repainting when the theme changes.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPalette
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QRadioButton, QStyleFactory,
                               QTabBar, QWidget)

THEMES = ("facility", "system", "light", "dark")
DEFAULT = "facility"
LABELS = {"facility": "Facility (default)", "system": "Same as the system", "light": "Light",
          "dark": "Dark"}

# fixed pairs (readable on light and dark windows alike)
WARNING_STYLE = "color: #6b3d00; background: #fff1d6;"
ERROR_STYLE = "color: #8a0019; background: #fde7ea;"
INFO_STYLE = "color: #1d2a3a; background: #eef4ff;"
CELL_TEXT = QColor("#1a1a1a")  # on the Storage grid's pastel cells
# the Storage grid in the Facility theme: dark tints with light text
FACILITY_CELLS = ["#2b3d4f", "#4c3a28", "#2f4630", "#3f2f48", "#4a4325", "#30365a", "#4a2f2b"]
FACILITY_CELL_TEXT = QColor("#ece6d8")

FONT_DIR = Path(__file__).with_name("fonts")
ICON_DIR = Path(__file__).with_name("icons")
FONT_FILES = ("Barlow-Regular.ttf", "Barlow-Medium.ttf", "Barlow-SemiBold.ttf",
              "ChakraPetch-Medium.ttf", "ChakraPetch-Bold.ttf", "JetBrainsMono-Variable.ttf")
ICON_FILES = ("arrow_up", "arrow_down", "arrow_up_hover", "arrow_down_hover", "arrow_up_disabled",
              "arrow_down_disabled", "check", "partial")
HEAD_FONT, BODY_FONT, MONO_FONT = "Chakra Petch", "Barlow", "JetBrains Mono"

# Venture's colours
BG, BG2, PANEL, PANEL2 = "#121110", "#191714", "#1f1c18", "#27231d"
LINE, LINE2 = "#3a342a", "#4d4537"
TEXT, MUTED = "#ece6d8", "#a39a87"
MUSTARD, MUSTARD2, INK = "#f2b705", "#ffd23f", "#151310"

_original: tuple[str, QPalette, QFont] | None = None  # style, palette and font at the first apply
_current = "system"
_fonts_loaded = False
_caps: "_Capitals | None" = None


def is_dark(palette: QPalette | None = None) -> bool:
    pal = palette if palette is not None else QApplication.palette()
    return pal.color(QPalette.ColorRole.Window).lightness() < 128


def dark_palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: "#2b2b2b", QPalette.ColorRole.WindowText: "#e8e8e8",
        QPalette.ColorRole.Base: "#1f1f1f", QPalette.ColorRole.AlternateBase: "#2a2a2a",
        QPalette.ColorRole.ToolTipBase: "#3a3a3a", QPalette.ColorRole.ToolTipText: "#f0f0f0",
        QPalette.ColorRole.PlaceholderText: "#8c8c8c", QPalette.ColorRole.Text: "#e8e8e8",
        QPalette.ColorRole.Button: "#353535", QPalette.ColorRole.ButtonText: "#e8e8e8",
        QPalette.ColorRole.BrightText: "#ff6b6b", QPalette.ColorRole.Link: "#6cb4ff",
        QPalette.ColorRole.Highlight: "#3d7bd9", QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.Light: "#4a4a4a", QPalette.ColorRole.Midlight: "#3f3f3f",
        QPalette.ColorRole.Mid: "#2f2f2f", QPalette.ColorRole.Dark: "#1a1a1a",
        QPalette.ColorRole.Shadow: "#0d0d0d",
    }
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#7a7a7a"))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor("#4a4a4a"))
    return p


def facility_palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG2, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: "#0f0e0c", QPalette.ColorRole.AlternateBase: PANEL,
        QPalette.ColorRole.ToolTipBase: PANEL2, QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.PlaceholderText: "#7d7566", QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.Button: "#2a251f", QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.BrightText: "#ff6a50", QPalette.ColorRole.Link: MUSTARD2,
        QPalette.ColorRole.Highlight: MUSTARD, QPalette.ColorRole.HighlightedText: INK,
        QPalette.ColorRole.Light: LINE2, QPalette.ColorRole.Midlight: LINE,
        QPalette.ColorRole.Mid: PANEL2, QPalette.ColorRole.Dark: BG, QPalette.ColorRole.Shadow: "#000000",
    }
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b6456"))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(LINE2))
    return p


def _icon(name: str) -> str:
    """A bundled icon's path, quoted for a style sheet url()."""
    return '"' + (ICON_DIR / f"{name}.png").as_posix() + '"'


_BUTTON = f"""
    border: 1px solid {LINE2}; border-bottom-width: 3px; border-radius: 3px; color: {TEXT};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2e2922, stop:1 #24201a);"""

FACILITY_QSS = f"""
QMainWindow, QDialog {{ background: {BG2}; }}
QToolBar {{ border: 0; spacing: 5px; padding: 6px 8px 4px 8px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #24201a, stop:1 #1a1713); }}
QLabel#brand {{ font-family: "{HEAD_FONT}"; font-weight: 700; font-size: 11pt; color: {TEXT};
    padding: 0 6px 0 2px; }}
QLabel#welcome {{ color: {MUTED}; font-size: 11pt; }}
QToolBar::separator {{ width: 1px; background: {LINE}; margin: 4px 4px; }}
QToolButton, QPushButton, QTabBar {{ font-family: "{HEAD_FONT}"; font-weight: 700; }}
QHeaderView, QStatusBar, QAbstractSpinBox {{ font-family: "{MONO_FONT}"; }}
QToolButton, QPushButton {{ {_BUTTON} padding: 6px 11px; }}
QToolButton:hover, QPushButton:hover {{ border-color: {MUSTARD}; color: {MUSTARD2}; }}
QToolButton:pressed, QPushButton:pressed {{ border-bottom-width: 1px; margin-top: 2px; }}
QToolButton:disabled, QPushButton:disabled {{ color: #5f584c; border-color: {LINE}; background: #1f1c17; }}
QToolButton#primary, QPushButton:default {{ color: {INK}; border-color: #8a6a00;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {MUSTARD2}, stop:1 {MUSTARD}); }}
QToolButton#primary:hover, QPushButton:default:hover {{ color: {INK}; border-color: {MUSTARD2}; }}
QToolButton#primary:disabled {{ color: #3d3311; border-color: #4a3c0e; background: #6b5512; }}
QTabWidget::pane {{ border: 0; border-top: 2px solid {MUSTARD}; top: -1px; }}
QTabBar::tab {{ color: {MUTED}; background: #211e19; border: 1px solid {LINE};
    border-bottom: 0; border-top-left-radius: 3px; border-top-right-radius: 3px;
    padding: 6px 8px; margin-right: 2px; }}
QTabBar::tab:hover:!selected {{ color: {MUSTARD2}; border-color: {MUSTARD}; }}
QTabBar::tab:selected {{ color: {INK}; background: {MUSTARD}; border-color: {MUSTARD}; }}
QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{ background: #0f0e0c;
    color: {TEXT}; border: 1px solid {LINE2}; border-radius: 3px; padding: 4px 6px;
    selection-background-color: {MUSTARD}; selection-color: {INK}; }}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border-color: {MUSTARD}; }}
QAbstractSpinBox {{ padding-right: 18px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border;
    width: 16px; background: #2a251f; border-left: 1px solid {LINE2}; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 3px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 3px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: #3a3326; }}
QAbstractSpinBox::up-arrow {{ image: url({_icon("arrow_up")}); width: 8px; height: 5px; }}
QAbstractSpinBox::down-arrow {{ image: url({_icon("arrow_down")}); width: 8px; height: 5px; }}
QAbstractSpinBox::up-arrow:hover {{ image: url({_icon("arrow_up_hover")}); }}
QAbstractSpinBox::down-arrow:hover {{ image: url({_icon("arrow_down_hover")}); }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{
    image: url({_icon("arrow_up_disabled")}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{
    image: url({_icon("arrow_down_disabled")}); }}
QCheckBox::indicator, QAbstractItemView::indicator {{ width: 13px; height: 13px;
    border: 1px solid #7a705d; border-radius: 2px; background: #0f0e0c; }}
QCheckBox::indicator:hover, QAbstractItemView::indicator:hover {{ border-color: {MUSTARD}; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{ background: {MUSTARD};
    border-color: {MUSTARD}; image: url({_icon("check")}); }}
QCheckBox::indicator:indeterminate, QAbstractItemView::indicator:indeterminate {{
    image: url({_icon("partial")}); }}
QCheckBox::indicator:disabled, QAbstractItemView::indicator:disabled {{ border-color: {LINE}; }}
QCheckBox::indicator:checked:disabled, QAbstractItemView::indicator:checked:disabled {{
    background: #6b5512; border-color: #6b5512; }}
QComboBox QAbstractItemView {{ background: #1b1915; border: 1px solid {LINE2};
    selection-background-color: {MUSTARD}; selection-color: {INK}; }}
QTreeView, QTableView, QListView {{ background: #141210; alternate-background-color: #1a1814;
    border: 1px solid {LINE}; gridline-color: {LINE}; }}
QHeaderView::section {{ background: {PANEL}; color: {MUSTARD}; border: 0;
    border-right: 1px solid {LINE}; border-bottom: 1px solid {LINE}; padding: 4px 6px; }}
QTableCornerButton::section {{ background: {PANEL}; border: 0; }}
QScrollBar:vertical {{ background: {BG2}; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: {BG2}; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: {LINE2}; border: 2px solid {BG2}; border-radius: 5px;
    min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {MUSTARD}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QStatusBar {{ background: #0c0b0a; color: {MUTED}; border-top: 1px solid #000; }}
QSplitter::handle {{ background: #000; }}
QGroupBox {{ border: 1px solid {LINE}; border-radius: 4px; margin-top: 14px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {MUSTARD}; }}
QToolTip {{ background: {PANEL2}; color: {TEXT}; border: 1px solid {MUSTARD}; padding: 4px; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE2}; }}
QMenu::item:selected {{ background: {MUSTARD}; color: {INK}; }}
QProgressBar {{ border: 1px solid {LINE2}; border-radius: 3px; background: #0f0e0c;
    text-align: center; }}
QProgressBar::chunk {{ background: {MUSTARD}; }}
"""


def missing_assets() -> list[str]:
    """Bundled fonts and icons the Facility theme cannot find or load (empty when all is well)."""
    need = [*(FONT_DIR / n for n in FONT_FILES), *(ICON_DIR / f"{n}.png" for n in ICON_FILES)]
    missing = [p.name for p in need if not p.is_file()]
    if not missing and not load_fonts():
        missing.append("fonts could not be loaded")
    return missing


def load_fonts() -> bool:
    """Register the bundled fonts once; False if any is missing (the theme then falls back)."""
    global _fonts_loaded
    if not _fonts_loaded:
        ok = [QFontDatabase.addApplicationFont(str(p)) >= 0 for p in sorted(FONT_DIR.glob("*.ttf"))]
        _fonts_loaded = bool(ok) and all(ok)
    return _fonts_loaded


def body_font(base: QFont) -> QFont:
    """Barlow, a point larger than the app's own font (it runs small)."""
    size = base.pointSizeF() if base.pointSizeF() > 0 else 9.0
    body = QFont(base)
    body.setFamilies([BODY_FONT, "Segoe UI", "sans-serif"])
    body.setPointSizeF(size + 1)
    return body


def _wants_capitals(w: QObject) -> bool:
    return (isinstance(w, QTabBar) or isinstance(w, QAbstractButton)
            and not isinstance(w, (QCheckBox, QRadioButton)))


def _set_capitals(w: QWidget, on: bool) -> None:
    if not on:
        w.setFont(QFont())  # nothing explicit left behind (no button sets its own font)
        return
    f = QFont(w.font())
    f.setCapitalization(QFont.Capitalization.AllUppercase)
    f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
    w.setFont(f)


def facility_qss(base: QFont) -> str:
    """The style sheet, with tabs a point under the system font: capitals run wide, and all ten
    tabs should fit at the default window size (8pt on Windows, where the system font is 9pt)."""
    size = base.pointSizeF() if base.pointSizeF() > 0 else 9.0
    return FACILITY_QSS + f"QTabBar {{ font-size: {max(size - 1, 7):g}pt; }}\n"


class _Capitals(QObject):
    """Facility headings are capitals with a little letter spacing. Stylesheets can't do either,
    so buttons and tabs get it here as they are polished (style sheet fonts are applied first)."""

    def eventFilter(self, obj, event):  # noqa: N802 (Qt name)
        if event.type() == QEvent.Type.Polish and _wants_capitals(obj):
            _set_capitals(obj, True)
        return False


def current() -> str:
    """The theme apply() last switched to."""
    return _current


def apply(app: QApplication, theme: str) -> None:
    """Switch the whole app to theme (one of THEMES); unknown values mean system."""
    leaving = _current == "facility" and theme != "facility"
    _apply(app, theme)
    if leaving:
        # tab bars keep their Facility tab sizes until a tab changes: change them once Qt has
        # handled the style change (right after this returns to the event loop)
        QTimer.singleShot(0, lambda: _resize_tabs(app))


def _resize_tabs(app: QApplication) -> None:
    for w in app.allWidgets():
        if isinstance(w, QTabBar):
            for i in range(w.count()):
                w.setTabText(i, w.tabText(i))


def _apply(app: QApplication, theme: str) -> None:
    global _original, _current
    if _original is None:
        _original = (app.style().name(), QPalette(app.palette()), QFont(app.font()))
    hints = app.styleHints()
    style, palette, font = _original
    global _caps
    # leave the Facility theme (harmless when it was not on). The style sheet goes first: removing
    # it puts back the fonts it saved, which already had capitals.
    app.setStyleSheet("")
    if _caps is not None:
        app.removeEventFilter(_caps)
        _caps = None
        for w in app.allWidgets():
            if _wants_capitals(w):
                _set_capitals(w, False)
    app.setFont(font)
    if theme == "facility":
        _current = "facility"
        load_fonts()
        if hasattr(hints, "setColorScheme"):
            hints.setColorScheme(Qt.ColorScheme.Dark)
        _set_style(app, "fusion")
        app.setPalette(facility_palette())
        app.setFont(body_font(font))
        app.setStyleSheet(facility_qss(font))
        _caps = _Capitals(app)
        app.installEventFilter(_caps)
        for w in app.allWidgets():  # widgets that already exist
            if _wants_capitals(w):
                _set_capitals(w, True)
        return
    _current = theme if theme in ("light", "dark") else "system"
    if theme not in ("light", "dark"):
        if hasattr(hints, "unsetColorScheme"):
            hints.unsetColorScheme()
        _set_style(app, style)
        app.setPalette(palette)
        return
    want_dark = theme == "dark"
    _set_style(app, style)
    app.setPalette(palette)
    if hasattr(hints, "setColorScheme"):  # Qt 6.8+
        hints.setColorScheme(Qt.ColorScheme.Dark if want_dark else Qt.ColorScheme.Light)
        app.processEvents()
    if is_dark(app.palette()) == want_dark:
        return  # the style followed the scheme
    _set_style(app, "fusion")
    app.setPalette(dark_palette() if want_dark else app.style().standardPalette())


def _set_style(app: QApplication, name: str) -> None:
    if app.style().name().casefold() != name.casefold():
        style = QStyleFactory.create(name)
        if style is not None:
            app.setStyle(style)


class HazardStripe(QWidget):
    """The yellow-and-black hazard tape under the Facility toolbar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(5)

    def paintEvent(self, event):  # noqa: N802 (Qt name)
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(INK))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(MUSTARD))
        h = self.height()
        for x in range(-h, self.width() + 24, 24):  # 12px yellow, 12px black, at -45 degrees
            p.drawPolygon([QPointF(x, h), QPointF(x + 12, h), QPointF(x + 12 + h, 0),
                           QPointF(x + h, 0)])
        p.end()

