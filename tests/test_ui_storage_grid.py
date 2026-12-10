"""The Storage grid as the user drives it: dragging items with the real mouse, the Wiki tab's
"Add to storage…" hand-off, and wiki pictures on the tiles."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from test_ui import CAPSULE, Dialogs, make_window, no_unexpected_dialogs, settings, store, sync_workers  # noqa: F401

COACH = "extref://footlong.base/CoachGun12g"


@pytest.fixture
def w(qtbot, store, settings, tmp_path, profile_copy):
    win = make_window(qtbot, store, settings, tmp_path)
    win.open_folder(profile_copy)
    win.resize(1200, 800)
    win.show()
    qtbot.waitExposed(win)
    win.tabs.setCurrentWidget(win.storage)
    return win


def _mouse(g, kind, at: QPoint, buttons=Qt.MouseButton.NoButton, button=Qt.MouseButton.NoButton):
    QApplication.sendEvent(g, QMouseEvent(kind, QPointF(at), QPointF(g.mapToGlobal(at)), button,
                                          buttons, Qt.KeyboardModifier.NoModifier))


def _drag(g, start: QPoint, end: QPoint) -> None:
    """Press, move in steps and let go, as a real mouse drag sends it."""
    left = Qt.MouseButton.LeftButton
    _mouse(g, QEvent.Type.MouseButtonPress, start, left, left)
    for k in range(1, 6):
        _mouse(g, QEvent.Type.MouseMove, start + (end - start) * k / 5, left)
    _mouse(g, QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton, left)


def _items(win, page=0):
    return win.profile.data("Inventory")["InventoryPages"][page]["items"]


def test_dragging_an_item_moves_it(w):
    g = w.storage.grid
    # the 1x1 capsule at rectMin [0, 0] (bottom-left) to the top of the free column x=8
    _drag(g, g.cell_rect(7, 0).center(), g.cell_rect(0, 8).center())
    assert _items(w)[0]["rectMin"] == [8, 7]
    assert w.profile.dirty() == {"Inventory"} and w.windowTitle().endswith("*")
    t = g.tile_at(0, 8)
    assert t is not None and t.name.startswith("PowerupCapsule_MuscleMeat")
    assert g.tile_at(7, 0) is None and g.selected == t.number


def test_dragging_shows_a_green_or_red_outline(w):
    g, left = w.storage.grid, Qt.MouseButton.LeftButton
    start = g.cell_rect(7, 0).center()
    _mouse(g, QEvent.Type.MouseButtonPress, start, left, left)
    _mouse(g, QEvent.Type.MouseMove, g.cell_rect(0, 8).center(), left)
    assert g.dragging is not None and g.ghost == (0, 8, 1, 1, True)
    _mouse(g, QEvent.Type.MouseMove, g.cell_rect(0, 0).center(), left)
    assert g.ghost == (0, 0, 1, 1, False)  # another item is there
    _mouse(g, QEvent.Type.MouseButtonRelease, g.cell_rect(0, 0).center(), Qt.MouseButton.NoButton, left)
    assert w.profile.dirty() == set() and _items(w)[0]["rectMin"] == [0, 0]  # stayed put
    assert g.ghost is None


def test_a_big_item_keeps_the_spot_it_was_grabbed_by(w, monkeypatch):
    """Grab the 3x8 item at x=9 by its middle and drop one column left: it lands at x=8."""
    d = w.profile.data("Inventory")
    del d["InventoryPages"][0]["items"][13]  # free the whole of column 8
    w.profile.set_data("Inventory", d)
    w.storage.load(w.profile, w.catalog)
    g = w.storage.grid
    _drag(g, g.cell_rect(4, 10).center(), g.cell_rect(4, 9).center())
    assert _items(w)[8]["rectMin"] == [8, 0]


def test_esc_cancels_a_drag(w, qtbot):
    g, left = w.storage.grid, Qt.MouseButton.LeftButton
    _mouse(g, QEvent.Type.MouseButtonPress, g.cell_rect(7, 0).center(), left, left)
    _mouse(g, QEvent.Type.MouseMove, g.cell_rect(0, 8).center(), left)
    qtbot.keyClick(g, Qt.Key.Key_Escape)
    assert g.dragging is None and g.ghost is None
    _mouse(g, QEvent.Type.MouseButtonRelease, g.cell_rect(0, 8).center(), Qt.MouseButton.NoButton, left)
    assert w.profile.dirty() == set()


def test_a_click_without_moving_only_selects(w):
    g = w.storage.grid
    _drag(g, g.cell_rect(7, 0).center(), g.cell_rect(7, 0).center())
    assert w.profile.dirty() == set() and g.selected == g.tile_at(7, 0).number


def test_backups_cannot_be_dragged(w):
    w.storage.set_read_only(True)
    g = w.storage.grid
    _drag(g, g.cell_rect(7, 0).center(), g.cell_rect(0, 8).center())
    assert w.profile.dirty() == set()


def test_wiki_add_to_storage_switches_tab_and_places_where_clicked(w):
    tab = w.wiki
    w.tabs.setCurrentWidget(tab)
    tab.search.setText("coach")
    tab.grid.setCurrentRow(0)
    assert tab.store_button.isEnabled()
    tab.store_button.click()
    st, g = w.storage, w.storage.grid
    assert w.tabs.currentWidget() is st and st.placing.id == COACH
    assert g.hasFocus() and not st.experimental_note.isHidden()  # a gun: experimental
    st.page.setCurrentIndex(1)  # page 2 has room for a 4x2 gun
    free = next((r, c) for r in range(g.rows) for c in range(g.cols)
                if st.spot_fits(st.placing_spot(r, c)))
    _mouse(g, QEvent.Type.MouseMove, g.cell_rect(*free).center())
    assert g.ghost is not None and g.ghost[2:] == (4, 2, True)  # the item's outline, green
    left = Qt.MouseButton.LeftButton
    _mouse(g, QEvent.Type.MouseButtonPress, g.cell_rect(*free).center(), left, left)
    _mouse(g, QEvent.Type.MouseButtonRelease, g.cell_rect(*free).center(), Qt.MouseButton.NoButton, left)
    assert _items(w, 1)[-1]["contents"]["Objects"][0]["ItemDef"] == COACH
    assert st.placing is None


def test_tiles_show_wiki_pictures_only_with_the_wiki_on(w):
    pic = QPixmap(8, 8)
    pic.fill(Qt.GlobalColor.red)
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pic.save(buf, "PNG")
    asked = []

    def source(item):
        asked.append(item.id)
        return bytes(data)
    st = w.storage
    st.picture_source = source
    st.pictures_changed()
    assert asked == []  # the wiki is off: never contacted
    w.settings.wiki_pictures = True
    st.pictures_changed()
    assert CAPSULE in asked
    assert st.grid.picture(CAPSULE) is not None
    w.settings.wiki_pictures = False
    assert st.grid.picture(CAPSULE) is None
