"""Light, dark or system appearance.

apply() asks Qt for the colour scheme first (Windows 11, macOS and some Linux desktops follow it
natively). Some styles report the new scheme but keep their colours (the Windows 10 style does),
so the result is checked on the actual palette; if it did not change, the app switches to the
Fusion style with a palette of its own. "system" puts back the style and palette the app started
with.

Widgets that set their own colours use fixed text-and-background pairs that read the same in
both themes, so nothing needs repainting when the theme changes.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

THEMES = ("system", "light", "dark")
LABELS = {"system": "Same as the system", "light": "Light", "dark": "Dark"}

# fixed pairs (readable on light and dark windows alike)
WARNING_STYLE = "color: #6b3d00; background: #fff1d6;"
ERROR_STYLE = "color: #8a0019; background: #fde7ea;"
INFO_STYLE = "color: #1d2a3a; background: #eef4ff;"
CELL_TEXT = QColor("#1a1a1a")  # on the Storage grid's pastel cells

_original: tuple[str, QPalette] | None = None  # the style name and palette at the first apply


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


def apply(app: QApplication, theme: str) -> None:
    """Switch the whole app to theme ("system", "light" or "dark"); unknown values mean system."""
    global _original
    if _original is None:
        _original = (app.style().name(), QPalette(app.palette()))
    hints = app.styleHints()
    style, palette = _original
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
