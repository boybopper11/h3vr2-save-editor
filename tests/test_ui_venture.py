"""The Venture section of the sources list: listing, opening, saving, and no duplicate rows."""
import shutil

from h3vr2save.devices import venture
from h3vr2save.model import fields
from h3vr2save.model.profile import Profile
from h3vr2save.ui.sources import VentureSource
from conftest import FIXTURES
from test_ui import (Dialogs, find_item, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)
from test_venture import save_root


def _venture(tmp_path, monkeypatch, running=False):
    data = tmp_path / "Venture"
    live = save_root(data) / "Profile0"
    shutil.copytree(FIXTURES / "Profile0", live)
    (save_root(data, "local", "com.rustltd.h3vr2@20261203O")).mkdir(parents=True)  # no profiles yet
    monkeypatch.setenv("VENTURE_DATA_DIR", str(data))
    monkeypatch.setattr(venture, "is_venture_running", lambda: running)
    return live


def test_venture_saves_listed_and_open(qtbot, store, settings, tmp_path, monkeypatch):
    live = _venture(tmp_path, monkeypatch)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    find_item(w.sources, "Venture (this PC)")
    find_item(w.sources, "Local account, version 20261203O")
    find_item(w.sources, "No profiles yet")
    row = find_item(w.sources, "Profile 0")
    assert isinstance(row.data(0, 0x0100), VentureSource)
    w.sources.setCurrentItem(row)
    assert w.source.path == live and w.profile is not None
    assert w.economy.money.isEnabled()
    assert w.manual_box.isHidden()  # no "No headset was detected" offer above Venture saves


def test_manual_offer_still_shown_without_venture_profiles(qtbot, store, settings, tmp_path, monkeypatch):
    data = tmp_path / "Venture"
    save_root(data).mkdir(parents=True)  # Venture has the game but no profiles yet
    monkeypatch.setenv("VENTURE_DATA_DIR", str(data))
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    assert not w.manual_box.isHidden() and "No headset was detected" in w.manual_note.text()


def test_venture_save_writes_with_backup(qtbot, store, settings, tmp_path, monkeypatch):
    live = _venture(tmp_path, monkeypatch)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.sources.setCurrentItem(find_item(w.sources, "Profile 0"))
    w.economy.money.setValue(9999)
    dialogs = Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    assert fields.get_economy(Profile.load(live)).money == 9999
    assert len(store.list()) == 1
    assert "Venture, account 1234567890 Profile0" in dialogs.texts()


def test_venture_save_refused_while_running(qtbot, store, settings, tmp_path, monkeypatch):
    live = _venture(tmp_path, monkeypatch, running=True)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.sources.setCurrentItem(find_item(w.sources, "Profile 0"))
    w.economy.money.setValue(9999)
    dialogs = Dialogs(monkeypatch, "critical", "warning")
    w.save_action.trigger()
    assert "running in Venture" in dialogs.texts()
    assert fields.get_economy(Profile.load(live)).money != 9999 and store.list() == []


def test_opening_a_venture_folder_by_hand_selects_its_row(qtbot, store, settings, tmp_path, monkeypatch):
    live = _venture(tmp_path, monkeypatch)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.open_folder(live)
    assert isinstance(w.source, VentureSource)
    labels = [w.sources.topLevelItem(i).text(0) for i in range(w.sources.topLevelItemCount())]
    assert "Folders" not in labels  # no second row for the same save


def test_restore_into_venture_asks_when_run_state_unreadable(qtbot, store, settings, tmp_path, monkeypatch):
    import gzip
    import json

    from PySide6.QtWidgets import QMessageBox

    from h3vr2save.backups.copier import md5s
    from h3vr2save.ui import main_window as mw

    live = _venture(tmp_path, monkeypatch)
    backup = store.create(FIXTURES / "Profile0", source="folder", serial=None, game_version=None,
                          profile=0)
    f = live / "footlong.base" / "FacilityRunInProgress.json.gz"
    obj = json.loads(gzip.decompress(f.read_bytes()))
    obj["Data"] = "not a run state"  # a shape this version cannot read
    f.write_bytes(gzip.compress(json.dumps(obj).encode()))
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    assert [t.label for t in w.restore_targets()] == ["Venture, account 1234567890",
                                                     "Venture, local account, version 20261203O"]
    w.sources.setCurrentItem(find_item(w.sources, "PC backups").child(0))
    monkeypatch.setattr(mw.RestoreDialog, "exec", lambda self: 1)  # first target, Profile 0
    dialogs = Dialogs(monkeypatch, "warning", "information", answer=QMessageBox.StandardButton.Yes)
    w.restore_action.trigger()
    assert [c[1] for c in dialogs.calls] == ["Run state unreadable", "Restored"]
    assert md5s(live) == backup.md5s
