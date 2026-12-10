"""Light, dark and system themes, and the fixed colours that must read well in both."""
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from h3vr2save.ui import theme
from h3vr2save.ui.inventory_tab import _COLOURS
from h3vr2save.ui.settings import AppSettings, SettingsDialog
from test_ui import CAPSULE, make_window, no_unexpected_dialogs, settings, store, sync_workers  # noqa: F401


@pytest.fixture
def app(qapp):
    yield qapp
    theme.apply(qapp, "system")  # never leave another test in a changed theme


def test_setting_defaults_to_facility_and_rejects_unknown_values(tmp_path):
    s = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert s.theme == "facility"
    s.theme = "dark"
    assert s.theme == "dark"
    s.theme = "system"
    assert s.theme == "system"  # a saved choice wins over the default
    s.theme = "purple"
    assert s.theme == "facility"


def test_dark_and_light_change_the_palette_and_system_puts_it_back(app):
    theme.apply(app, "system")
    style, window = app.style().name(), app.palette().color(app.palette().ColorRole.Window)
    theme.apply(app, "dark")
    assert theme.is_dark()
    theme.apply(app, "light")
    assert not theme.is_dark()
    theme.apply(app, "dark")
    theme.apply(app, "system")
    assert app.style().name() == style
    assert app.palette().color(app.palette().ColorRole.Window) == window


def test_dark_palette_is_dark_with_light_text():
    p = theme.dark_palette()
    assert theme.is_dark(p)
    assert p.color(p.ColorRole.WindowText).lightness() > 200


def test_settings_dialog_saves_the_theme(qtbot, settings):
    d = SettingsDialog(settings)
    qtbot.addWidget(d)
    assert d.theme.currentData() == "facility"
    d.theme.setCurrentIndex(theme.THEMES.index("dark"))
    d._accept()
    assert settings.theme == "dark"


def _luminance(c: QColor) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def _contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@pytest.mark.parametrize("style", [theme.WARNING_STYLE, theme.ERROR_STYLE, theme.INFO_STYLE])
def test_fixed_colour_pairs_are_readable(style):
    fg, bg = (QColor(m) for m in re.findall(r"#[0-9a-fA-F]{6}", style))
    assert _contrast(fg, bg) >= 4.5  # WCAG AA for normal text


def test_storage_cells_use_dark_text_on_every_pastel():
    for colour in _COLOURS:
        assert _contrast(theme.CELL_TEXT, QColor(colour)) >= 4.5


def test_storage_cells_set_their_text_colour(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.storage.grid.item(7, 0).foreground().color() == theme.CELL_TEXT


# --- Facility ----------------------------------------------------------------------------

def test_bundled_fonts_and_icons_are_there(app):
    assert {p.name for p in theme.FONT_DIR.glob("*.ttf")} == set(theme.FONT_FILES)
    assert {p.stem for p in theme.ICON_DIR.glob("*.png")} == set(theme.ICON_FILES)
    assert theme.missing_assets() == []
    for url in re.findall(r'url\("([^"]+)"\)', theme.FACILITY_QSS):
        assert Path(url).is_file(), url


def test_fonts_have_their_licences_next_to_ours():
    root = Path(__file__).resolve().parent.parent
    for name in ("ChakraPetch", "Barlow", "JetBrainsMono"):
        text = (root / "LICENSES" / f"OFL-1.1-{name}.txt").read_text(encoding="utf-8")
        assert "SIL OPEN FONT LICENSE Version 1.1" in text
    assert "buizness" in (root / "THIRD_PARTY.md").read_text(encoding="utf-8")


def test_facility_loads_fonts_palette_and_style_sheet(app):
    theme.apply(app, "facility")
    assert theme.current() == "facility"
    assert theme.load_fonts()
    assert app.font().family() == theme.BODY_FONT
    assert app.styleSheet()  # (style().name() is "" while a style sheet wraps the style)
    assert theme.is_dark()
    assert app.palette().color(app.palette().ColorRole.Highlight) == QColor(theme.MUSTARD)
    assert theme.HEAD_FONT in app.styleSheet()


def test_facility_buttons_and_tabs_use_capitals_checkboxes_do_not(app, qtbot):
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QCheckBox, QPushButton, QTabBar
    before = QPushButton("made before")
    qtbot.addWidget(before)
    theme.apply(app, "facility")
    after, tabs, box = QPushButton("made after"), QTabBar(), QCheckBox("box")
    for w in (after, tabs, box):
        qtbot.addWidget(w)
        w.ensurePolished()
    caps = QFont.Capitalization.AllUppercase
    assert before.font().capitalization() == caps
    assert after.font().capitalization() == caps
    assert tabs.font().capitalization() == caps
    assert box.font().capitalization() != caps
    theme.apply(app, "light")
    assert theme.current() == "light"
    assert app.styleSheet() == ""
    assert after.font().capitalization() != caps
    assert app.font().family() != theme.BODY_FONT


def test_facility_storage_cells_are_readable():
    for colour in theme.FACILITY_CELLS:
        assert _contrast(theme.FACILITY_CELL_TEXT, QColor(colour)) >= 4.5


def test_facility_window_has_the_stripe_and_dark_storage_cells(qtbot, store, settings, tmp_path,
                                                                profile_copy, app):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    assert w.hazard.isHidden()  # tests run in the system theme
    theme.apply(app, "facility")
    w.theme_changed()
    assert not w.hazard.isHidden()
    assert w.storage.grid.item(7, 0).foreground().color() == theme.FACILITY_CELL_TEXT
    theme.apply(app, "system")
    w.theme_changed()
    assert w.hazard.isHidden()
    assert w.storage.grid.item(7, 0).foreground().color() == theme.CELL_TEXT


def test_status_bar_is_laid_out_from_the_start(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    w.resize(900, 600)
    w.show()
    qtbot.waitExposed(w)
    assert w.statusBar().width() == w.width()
