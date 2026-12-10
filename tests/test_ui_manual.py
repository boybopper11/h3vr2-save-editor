"""Manual mode: the offer when no headset with H3VR2 is available, and the picker dialog."""
import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog

from fake_adb import FakeRunner
from h3vr2save.model.locate import clean_path, profile_folders
from h3vr2save.ui import main_window as mw
from h3vr2save.ui.manual_dialog import ManualModeDialog
from test_ui import (Dialogs, FakeQuest, find_item, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)


def no_game_runner():
    return (FakeRunner()
            .on("devices -l", 0, "List of devices attached\nFAKE123  device product:x model:Quest_3 device:y\n")
            .on("pm path", 1, ""))


def test_offer_hidden_before_looking(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    assert w.manual_box.isHidden()


def test_offer_when_no_headset(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    assert not w.manual_box.isHidden()
    assert "No headset was detected" in w.manual_note.text()
    assert w.manual_button.text() == mw.MANUAL_BUTTON and w.manual_button.isEnabled()


def test_offer_when_game_not_installed(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path, runner=no_game_runner())
    w.refresh()
    assert not w.manual_box.isHidden()
    assert "not installed" in w.manual_note.text()


def test_offer_when_adb_missing(qtbot, store, settings, tmp_path, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    # no adb, no Steam Frame: (adb runner, frame runner, targets, explicit, ssh missing)
    monkeypatch.setattr(w, "_discover_transports", lambda: (None, None, [], False, False))
    monkeypatch.setattr(mw, "offer_adb_download", lambda *a, **k: None)
    w.refresh()
    assert not w.manual_box.isHidden()
    assert "adb was not found" in w.manual_note.text()


def test_no_offer_with_game_on_headset(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    assert w.manual_box.isHidden()


def test_offer_goes_away_when_headset_arrives(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy})
    w = make_window(qtbot, store, settings, tmp_path, runner=no_game_runner())
    w.refresh()
    assert not w.manual_box.isHidden()
    w._fixed_runner = quest.runner
    w.refresh()
    assert w.manual_box.isHidden()


class FakeDialog:
    """Stands in for ManualModeDialog: the user picked `picked` and pressed Open (or cancelled)."""
    picked = None
    freed = 0

    def __init__(self, parent=None):
        self.folders = []

    def deleteLater(self):
        FakeDialog.freed += 1

    def exec(self):
        if FakeDialog.picked is None:
            return QDialog.DialogCode.Rejected
        # the real lookup the dialog runs on Open, without building a second window
        self.folders = profile_folders(clean_path(str(FakeDialog.picked)))
        return QDialog.DialogCode.Accepted


def test_manual_mode_opens_a_save_file(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    FakeDialog.picked = profile_copy / "footlong.base" / "Flags.json.gz"
    monkeypatch.setattr(mw, "ManualModeDialog", FakeDialog)
    w.manual_button.click()
    assert w.source.path == profile_copy and w.profile is not None
    assert w.economy.money.isEnabled()  # editable, saved like Open folder…
    assert str(profile_copy) in w.windowTitle()


def test_manual_mode_cancel_opens_nothing(qtbot, store, settings, tmp_path, monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    FakeDialog.picked = None
    monkeypatch.setattr(mw, "ManualModeDialog", FakeDialog)
    freed = FakeDialog.freed
    w.manual_mode()
    assert w.source is None and w.profile is None
    assert FakeDialog.freed == freed + 1  # the dialog is freed after use


# --- the dialog ----------------------------------------------------------------------------

def test_dialog_accepts_quoted_pasted_path(qtbot, profile_copy):
    d = ManualModeDialog()
    qtbot.addWidget(d)
    d.path.setText(f'"{profile_copy}"')
    d.accept()
    assert d.result() == QDialog.DialogCode.Accepted and d.folders == [profile_copy]


def test_dialog_stays_open_with_reason(qtbot, tmp_path):
    d = ManualModeDialog()
    qtbot.addWidget(d)
    (tmp_path / "x.txt").write_text("hi")
    d.path.setText(str(tmp_path / "x.txt"))
    d.accept()
    assert d.result() != QDialog.DialogCode.Accepted and d.folders == []
    assert "not an H3VR2 save file" in d.error.text()
    assert not d.error.isHidden()
    d.path.setText("")
    assert d.error.text() == ""  # typing clears the message
    assert d.error.isHidden()  # an empty message shows no bar
    d.accept()
    assert "Enter the path" in d.error.text()


def test_dialog_choose_file(qtbot, profile_copy, monkeypatch):
    f = profile_copy / "footlong.base" / "Economy.json.gz"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(f), "")))
    d = ManualModeDialog()
    qtbot.addWidget(d)
    d.file_button.click()
    assert d.result() == QDialog.DialogCode.Accepted and d.folders == [profile_copy]


def test_dialog_choose_folder_cancelled(qtbot, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
    d = ManualModeDialog()
    qtbot.addWidget(d)
    d.folder_button.click()
    assert d.result() != QDialog.DialogCode.Accepted and d.path.text() == ""


def test_dialog_choose_save_data_folder(qtbot, tmp_path, fixture_profile, monkeypatch):
    root = tmp_path / "SaveData"
    for n in (0, 2):
        shutil.copytree(fixture_profile, root / f"Profile{n}")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(root)))
    d = ManualModeDialog()
    qtbot.addWidget(d)
    d.folder_button.click()
    assert d.folders == [root / "Profile0", root / "Profile2"]


def test_open_folder_not_a_save_message(qtbot, store, settings, tmp_path, monkeypatch):
    (tmp_path / "junk").mkdir()
    w = make_window(qtbot, store, settings, tmp_path)
    dialogs = Dialogs(monkeypatch, "critical")
    w.open_folder(tmp_path / "junk")
    assert [c[1] for c in dialogs.calls] == ["Not a save folder"]
    assert "holds none" in dialogs.texts()


def test_locked_profiles_shown_not_selectable_and_offer_manual(qtbot, store, settings, tmp_path, profile_copy):
    quest = FakeQuest({0: profile_copy, 2: profile_copy})
    quest.runner.on("h3vr2save-locked", 0, "h3vr2save-locked Profile2 ls: Profile2/: Permission denied\n")
    w = make_window(qtbot, store, settings, tmp_path, runner=quest.runner)
    w.refresh()
    head = find_item(w.sources, "Headset (")
    rows = [head.child(i) for i in range(head.childCount())]
    assert [r.text(0) for r in rows] == ["Profile 0", "Profile 2: can't be read over adb (permission denied)"]
    assert rows[1].data(0, Qt.ItemDataRole.UserRole) is None  # never a save source
    assert "manual mode" in rows[1].toolTip(0)
    assert not w.manual_box.isHidden() and "permission denied" in w.manual_note.text()
