"""Dropping save files and folders onto the main window."""
import shutil

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from test_ui import (Dialogs, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)


def _mime(*paths, text=None):
    m = QMimeData()
    if paths:
        m.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    if text is not None:
        m.setText(text)
    return m


def _enter(w, mime) -> bool:
    ev = QDragEnterEvent(QPointF(w.rect().center()), Qt.DropAction.CopyAction, mime,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.dragEnterEvent(ev)
    return ev.isAccepted()


def _drop(w, mime) -> bool:
    ev = QDropEvent(QPointF(w.rect().center()), Qt.DropAction.CopyAction, mime,
                    Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.dropEvent(ev)
    return ev.isAccepted()


def _listed(w):
    return [w.sources.topLevelItem(i) for i in range(w.sources.topLevelItemCount())]


def test_window_accepts_dropped_local_paths_only(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    assert w.acceptDrops()
    assert _enter(w, _mime(profile_copy))
    assert not _enter(w, _mime(text="just text"))
    remote = QMimeData()
    remote.setUrls([QUrl("https://example.com/Profile0")])
    assert not _enter(w, remote)


def test_dropping_a_profile_folder_opens_it(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    assert _drop(w, _mime(profile_copy))
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.source.path == profile_copy


def test_dropping_a_save_file_opens_its_profile(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    save_file = next((profile_copy / "footlong.base").glob("*.json.gz"))
    assert _drop(w, _mime(save_file))
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.source.path == profile_copy


def test_dropping_save_data_lists_every_profile(qtbot, store, settings, tmp_path, profile_copy):
    root = tmp_path / "SaveData"
    for n in (0, 2):
        shutil.copytree(profile_copy, root / f"Profile{n}")
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_paths([root, root / "Profile2"])  # the same profile twice is listed once
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.source.path == root / "Profile0"
    texts = " ".join(i.text(0) for top in _listed(w) for i in
                     [top] + [top.child(j) for j in range(top.childCount())])
    assert texts.count("Profile2") == 1


def test_dropped_junk_is_reported_once_with_the_good_ones_opened(qtbot, store, settings, tmp_path,
                                                                profile_copy, monkeypatch):
    junk = tmp_path / "junk"
    junk.mkdir()
    note = tmp_path / "notes.txt"
    note.write_text("hi")
    w = make_window(qtbot, store, settings, tmp_path)
    dialogs = Dialogs(monkeypatch, "critical")
    w.open_paths([junk, profile_copy, note])
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.source.path == profile_copy
    assert [c[1] for c in dialogs.calls] == ["Not a save folder"]  # one message for both
    assert "notes.txt" in dialogs.texts() and "holds none" in dialogs.texts()


def test_no_drops_while_busy(qtbot, store, settings, tmp_path, profile_copy):
    w = make_window(qtbot, store, settings, tmp_path)
    w._begin()
    try:
        assert not _enter(w, _mime(profile_copy))
        assert not _drop(w, _mime(profile_copy))
    finally:
        w._end()


def test_open_folder_with_several_profiles_selects_the_first(qtbot, store, settings, tmp_path,
                                                              profile_copy):
    # each added folder rebuilds the list; the first row used to be read after it was deleted
    root = tmp_path / "SaveData"
    for n in (0, 2, 3):
        shutil.copytree(profile_copy, root / f"Profile{n}")
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(root)
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.source.path == root / "Profile0"
