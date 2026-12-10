"""The All files tab in the window: listing, editing, refusing, and staying in step with the
other tabs."""
import pytest
from PySide6.QtCore import Qt

from h3vr2save.model import fields, rawedit
from h3vr2save.model.profile import Profile
from h3vr2save.ui import files_tab
from test_ui import Dialogs, make_window, no_unexpected_dialogs, settings, store, sync_workers  # noqa: F401


@pytest.fixture
def w(qtbot, store, settings, tmp_path, profile_copy):
    win = make_window(qtbot, store, settings, tmp_path)
    win.open_folder(profile_copy)
    qtbot.waitUntil(lambda: win.profile is not None)
    win.tabs.setCurrentWidget(win.files)
    return win


def _pick(win, name):
    f = win.files
    f.file.setCurrentIndex(f.file.findData(name))
    return f


def _cell_editable(f, path):
    return bool(f.table.item(f.row_of(path), files_tab.VALUE).flags() & Qt.ItemFlag.ItemIsEditable)


def test_files_are_listed_without_run_score_or_stats(w):
    names = [w.files.file.itemData(i) for i in range(w.files.file.count())]
    assert names == rawedit.shown_files(w.profile)
    assert not any(rawedit.hidden(n) for n in names)
    labels = [w.files.file.itemText(i) for i in range(w.files.file.count())]
    assert "Settings (read-only)" in labels and "Economy" in labels


def test_editing_money_reaches_the_economy_tab_and_the_disk(w, monkeypatch, profile_copy):
    f = _pick(w, "Economy")
    assert "goes straight into the file" in f.note.text()
    f.set_value_at(f.row_of(("Money",)), "12,345")
    assert w.economy.boxes()[0].value() == 12345  # the Economy tab reloaded
    assert w.windowTitle().endswith("*")
    assert "Economy *" in [f.file.itemText(i) for i in range(f.file.count())]
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert fields.get_economy(Profile.load(profile_copy)).money == 12345


def test_read_only_files_cannot_be_edited(w):
    f = _pick(w, "Settings")
    assert f.note.text() == files_tab.READ_ONLY_NOTE
    assert not _cell_editable(f, ("Settings", "turnMode"))


def test_backups_and_busy_windows_are_read_only(w):
    f = _pick(w, "Economy")
    assert _cell_editable(f, ("Money",))
    f.set_read_only(True)
    assert not _cell_editable(f, ("Money",))


def test_a_wrong_value_is_refused_and_put_back(w, monkeypatch):
    f = _pick(w, "Economy")
    dialogs = Dialogs(monkeypatch, "warning")
    row = f.row_of(("Money",))
    f.set_value_at(row, "lots")
    assert "whole number" in dialogs.texts()
    assert f.table.item(row, files_tab.VALUE).text() == "7341"
    assert w.profile.dirty() == set()


def test_edits_in_other_tabs_show_here(w):
    w.tabs.setCurrentWidget(w.economy)
    w.economy.boxes()[0].setValue(555)
    w.tabs.setCurrentWidget(w.files)
    f = _pick(w, "Economy")
    assert f.table.item(f.row_of(("Money",)), files_tab.VALUE).text() == "555"


def test_a_value_another_tab_cannot_show_is_undone(w, monkeypatch):
    f = _pick(w, "Inventory")
    path = ("InventoryPages", 0, "gridSize", 0)
    before = w.profile.data("Inventory")

    def broken(*a, **k):
        raise ValueError("the grid cannot be drawn")
    monkeypatch.setattr(w.storage, "load", broken)
    dialogs = Dialogs(monkeypatch, "critical")
    f.set_value_at(f.row_of(path), "99")
    assert "change was undone" in dialogs.texts()
    assert w.profile.data("Inventory") == before


def test_search_and_numbers_only(w, qtbot):
    f = _pick(w, "PlayerHubState")
    total = f.table.rowCount()
    f.numbers.setChecked(True)
    assert 0 < f.table.rowCount() < total
    f.numbers.setChecked(False)
    f.search.setText("HealthSaved")
    qtbot.waitUntil(lambda: f.table.rowCount() == 1)
    assert "HealthSaved" in f.table.item(0, files_tab.PATH).text()


def test_big_files_are_capped_with_a_note(w, monkeypatch):
    monkeypatch.setattr(files_tab, "MAX_ROWS", 50)
    f = _pick(w, "Inventory")
    f.refresh()
    assert f.table.rowCount() == 51
    assert "Search to narrow it down" in f.table.item(50, files_tab.PATH).text()


def test_closing_the_save_empties_the_tab(w):
    w._clear()
    assert w.files.file.count() == 0 and w.files.table.rowCount() == 0
