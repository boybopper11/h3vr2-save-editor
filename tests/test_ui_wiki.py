"""The Wiki tab: browsing the catalog, the pictures opt-in, picture loading and its limits, and
"Add to storage…". Nothing here goes online (conftest's no_real_wiki)."""
import pytest
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage

from h3vr2save import wiki
from h3vr2save.ui import wiki_tab
from test_ui import (CAPSULE, Dialogs, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)

COACH = "extref://footlong.base/CoachGun12g"


def _png() -> bytes:
    img = QImage(16, 12, QImage.Format.Format_RGB32)
    img.fill(QColor("#3366cc"))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


@pytest.fixture
def fetches(monkeypatch):
    """Record picture fetches; answer with a PNG unless told otherwise per item id."""
    calls: list[str] = []
    answers: dict[str, object] = {}

    def fake(item, get=None):
        calls.append(item.id)
        a = answers.get(item.id, _png())
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(wiki, "fetch_picture", fake)
    return calls, answers


def _open(qtbot, store, settings, tmp_path, profile_copy, show=True):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    if show:
        w.resize(1300, 850)
        w.show()
        qtbot.waitExposed(w)
    w.tabs.setCurrentWidget(w.wiki)
    return w


def _ids(tab):
    return [i.id for i in tab.shown_items()]


def test_wiki_without_a_save(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    assert w.tabs.tabText(w.tabs.indexOf(w.wiki)) == "Wiki"
    assert not w.wiki.note.isHidden() and w.wiki.body.isHidden()
    assert w.wiki.note.text() == wiki_tab.NO_SAVE_NOTE


def test_wiki_lists_the_catalog_by_category(qtbot, store, settings, tmp_path, profile_copy):
    w = _open(qtbot, store, settings, tmp_path, profile_copy, show=False)
    tab = w.wiki
    visible = [i for i in w.catalog.items if not i.hidden]
    assert sorted(_ids(tab)) == sorted(i.id for i in visible)
    assert tab.count.text() == f"{len(visible)} items"
    tops = [tab.categories.topLevelItem(n).text(0) for n in range(tab.categories.topLevelItemCount())]
    assert tops[0] == f"All items ({len(visible)})"
    firearms = next(tab.categories.topLevelItem(n) for n in range(len(tops))
                    if tab.categories.topLevelItem(n).text(0).startswith("Firearms"))
    tab.categories.setCurrentItem(firearms)
    assert set(_ids(tab)) == {COACH, "extref://footlong.base/SimpleGun",
                              "extref://footlong.base/Vz61Skorpion"}
    pistol = next(firearms.child(n) for n in range(firearms.childCount())
                  if firearms.child(n).data(0, Qt.ItemDataRole.UserRole) == ("folder", "Firearms/Pistol"))
    tab.categories.setCurrentItem(pistol)
    assert len(_ids(tab)) == 2  # SimpleGun and the Škorpion (in Firearms/Pistol/MachinePistol)


def test_wiki_search_and_hidden_items(qtbot, store, settings, tmp_path, profile_copy):
    w = _open(qtbot, store, settings, tmp_path, profile_copy, show=False)
    tab = w.wiki
    tab.search.setText("capsule")
    assert _ids(tab) == [CAPSULE]
    tab.search.setText("SecCard")
    assert _ids(tab) == []  # hidden
    tab.show_hidden.setChecked(True)
    tab.search.setText("SecCard")
    assert _ids(tab) == ["extref://footlong.base/SecCard_L0"]


def test_no_pictures_until_the_user_turns_them_on(qtbot, store, settings, tmp_path, profile_copy,
                                                  fetches):
    calls, _ = fetches
    w = _open(qtbot, store, settings, tmp_path, profile_copy)
    tab = w.wiki
    assert not settings.wiki_pictures
    assert not tab.consent_bar.isHidden()
    tab.grid.setCurrentRow(0)
    tab._load_visible()
    assert calls == []
    tab.consent_button.click()
    assert settings.wiki_pictures and tab.consent_bar.isHidden()
    assert calls and set(calls) <= {i.id for i in w.catalog.items}
    first = tab.grid.item(0).data(Qt.ItemDataRole.UserRole)
    assert tab._pix[first] is not None
    assert tab.picture.pixmap().width() > wiki_tab.ICON.width()  # the large picture is shown


def test_pictures_turned_off_in_settings_stop_loading(qtbot, store, settings, tmp_path, profile_copy,
                                                     fetches):
    calls, _ = fetches
    w = _open(qtbot, store, settings, tmp_path, profile_copy)
    settings.wiki_pictures = False
    w.wiki.pictures_changed()
    w.wiki.search.setText("coach")
    w.wiki._load_visible()
    assert calls == [] and not w.wiki.consent_bar.isHidden()


def test_a_picture_the_wiki_lacks_is_not_asked_again(qtbot, store, settings, tmp_path, profile_copy,
                                                    fetches):
    calls, answers = fetches
    answers[COACH] = None
    settings.wiki_pictures = True
    w = _open(qtbot, store, settings, tmp_path, profile_copy)
    w.wiki.search.setText("coach")
    w.wiki._load_visible()
    assert calls.count(COACH) == 1 and w.wiki._pix[COACH] is None
    w.wiki._load_visible()
    w.wiki.grid.setCurrentRow(0)
    assert calls.count(COACH) == 1


def test_loading_stops_after_failures_until_retry(qtbot, store, settings, tmp_path, profile_copy):
    """With the network unreachable (as in every test), three failures stop loading and the
    reason is shown; nothing is cached as "no picture"."""
    settings.wiki_pictures = True
    w = _open(qtbot, store, settings, tmp_path, profile_copy)
    tab = w.wiki
    tab._load_visible()
    assert tab._stopped and not tab.retry_bar.isHidden()
    assert "tests never go online" in tab.retry_label.text()
    assert tab._pix == {} and tab._queue == []
    assert not any(wiki_tab.wiki_cache_dir().glob("*"))
    tab.retry_button.click()
    assert tab._stopped  # still offline: stopped again after three more tries


def test_cached_pictures_are_used_without_fetching(qtbot, store, settings, tmp_path, profile_copy,
                                                  fetches):
    calls, _ = fetches
    wiki.PictureCache(wiki_tab.wiki_cache_dir()).put(COACH, _png())
    settings.wiki_pictures = True
    w = _open(qtbot, store, settings, tmp_path, profile_copy)
    w.wiki.search.setText("coach")
    w.wiki._load_visible()
    assert COACH not in calls and w.wiki._pix[COACH] is not None


def test_detail_and_add_to_storage(qtbot, store, settings, tmp_path, profile_copy):
    w = _open(qtbot, store, settings, tmp_path, profile_copy, show=False)
    tab = w.wiki
    tab.search.setText("Health Capsule")
    tab.grid.setCurrentRow(0)
    assert tab.name.text() == "Health Capsule"
    facts = {tab.facts.itemAt(n, tab.facts.ItemRole.LabelRole).widget().text():
             tab.facts.itemAt(n, tab.facts.ItemRole.FieldRole).widget().text()
             for n in range(tab.facts.rowCount())}
    assert facts["Game ID:"] == CAPSULE and facts["Grid size:"] == "1 × 1"
    assert tab.store_button.isEnabled()
    tab.store_button.click()
    assert w.tabs.currentWidget() is w.storage
    assert w.storage.placing is not None and w.storage.placing.id == CAPSULE
    assert w.profile.dirty() == set()  # nothing is added until a cell is clicked


def test_add_to_storage_only_when_storage_can_take_it(qtbot, store, settings, tmp_path, profile_copy):
    w = _open(qtbot, store, settings, tmp_path, profile_copy, show=False)
    tab = w.wiki
    tab.search.setText("coach")
    tab.grid.setCurrentRow(0)
    assert not tab.store_button.isEnabled()  # only capsules can be added for now
    tab.search.setText("Health Capsule")
    tab.grid.setCurrentRow(0)
    assert tab.store_button.isEnabled()
    w.storage.set_read_only(True)
    tab.update_actions()
    assert not tab.store_button.isEnabled()


def test_open_on_wiki_opens_the_items_page(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    opened = []
    monkeypatch.setattr(wiki_tab.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    w = _open(qtbot, store, settings, tmp_path, profile_copy, show=False)
    w.wiki.search.setText("coach")
    w.wiki.grid.setCurrentRow(0)
    w.wiki.open_button.click()
    assert opened == ["https://wiki.h3vr2.com/Coach_Gun_12ga"]


def test_settings_dialog_has_the_pictures_switch(qtbot, settings):
    from h3vr2save.ui.settings import SettingsDialog
    d = SettingsDialog(settings)
    qtbot.addWidget(d)
    assert not d.wiki_pictures.isChecked()
    d.wiki_pictures.setChecked(True)
    d._accept()
    assert settings.wiki_pictures


def test_no_pictures_load_while_the_tab_is_not_shown(qtbot, store, settings, tmp_path, profile_copy,
                                                    fetches):
    """Turning pictures on once must not make every opened save contact the wiki."""
    calls, _ = fetches
    settings.wiki_pictures = True
    w = make_window(qtbot, store, settings, tmp_path)
    w.resize(1300, 850)
    w.show()
    qtbot.waitExposed(w)
    w.open_folder(profile_copy)  # stays on the Economy tab
    w.wiki.grid.setCurrentRow(0)
    w.wiki._load_visible()
    qtbot.wait(300)  # the debounce timer has fired
    assert calls == []
    w.tabs.setCurrentWidget(w.wiki)
    qtbot.waitUntil(lambda: bool(calls))
