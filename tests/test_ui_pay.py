"""Paying for items in the Storage tab: the choice, the warning, the confirm step and the bill."""
import dataclasses

import pytest

from h3vr2save import wiki
from h3vr2save.model import fields
from h3vr2save.model.inventory import can_add
from h3vr2save.model.profile import Profile
from h3vr2save.ui import pay as paying
from test_ui import (CAPSULE, Dialogs, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)

HEALTH = wiki.Prices(400, (50, 0, 250))


@pytest.fixture
def w(qtbot, store, settings, tmp_path, profile_copy):
    win = make_window(qtbot, store, settings, tmp_path)
    win.open_folder(profile_copy)
    qtbot.waitUntil(lambda: win.profile is not None)
    win.asked = []

    def confirm(title, text, answer=True):
        win.asked.append(text)
        return win.answer
    win.answer = True
    win.storage.confirm_payment = confirm
    return win


def _place(win, mode=None, **boxes):
    s = win.storage
    s.start_placing(win.catalog.by_id(CAPSULE))
    if mode:
        s.pay.set_mode(mode)
    for attr, v in boxes.items():
        s.pay.boxes[attr].setValue(v)
    s._place_first_free()


def _money(win):
    return fields.get_economy(win.profile).money


def test_free_is_the_default_and_asks_nothing(w):
    _place(w)
    assert w.asked == [] and _money(w) == 7341
    assert w.profile.dirty() == {"Inventory"}


def test_the_warning_shows_only_when_paying(w):
    s = w.storage
    s.start_placing(w.catalog.by_id(CAPSULE))
    assert s.pay.warning.isHidden()
    s.pay.set_mode(paying.MONEY)
    assert not s.pay.warning.isHidden() and "takes these resources" in s.pay.warning.text()
    assert "Sellable" in s.pay.mode.itemData(1, paying.Qt.ItemDataRole.ToolTipRole)


def test_paying_money_asks_then_takes_it(w, qtbot):
    paid = []
    w.storage.paid.connect(lambda: paid.append(1))
    _place(w, paying.MONEY, money=400)
    assert "Pay 400 money for Health Capsule?" in w.asked[0]
    assert "6,941 money left" in w.asked[0]
    assert _money(w) == 7341 - 400
    assert w.economy.boxes()[0].value() == 7341 - 400  # the Economy tab shows it at once
    assert paid == [1]


def test_saying_no_changes_nothing(w):
    w.answer = False
    _place(w, paying.VENDO, meat=50, mustard=250)
    assert len(w.asked) == 1 and w.profile.dirty() == set()


def test_keep_placing_asks_once_per_price(w):
    s = w.storage
    s.keep_placing.setChecked(True)
    _place(w, paying.MONEY, money=100)
    s._place_first_free()
    assert len(w.asked) == 1 and _money(w) == 7341 - 200
    assert "won't be asked again" in w.asked[0]
    s.pay.boxes["money"].setValue(150)
    s._place_first_free()
    assert len(w.asked) == 2 and _money(w) == 7341 - 350


def test_not_enough_is_refused_before_asking(w, monkeypatch):
    dialogs = Dialogs(monkeypatch, "warning")
    _place(w, paying.MONEY, money=9_000)
    assert w.asked == [] and "Money (need 9,000, have 7,341)" in dialogs.texts()
    assert w.profile.dirty() == set()


def test_a_paid_mode_with_no_price_goes_in_free(w):
    _place(w, paying.MONEY)  # the box is 0
    assert w.asked == [] and _money(w) == 7341


def test_wiki_off_never_asks_the_wiki(w):
    def boom(item):
        raise AssertionError("the wiki was asked while off")
    w.storage.price_lookup = boom
    w.settings.wiki_pictures = False
    w.storage.start_placing(w.catalog.by_id(CAPSULE))
    w.storage.pay.set_mode(paying.MONEY)
    assert w.storage.pay.note.text() == paying.NO_WIKI_NOTE


def test_placing_free_never_asks_the_wiki(w):
    asked = []
    w.settings.wiki_pictures = True
    w.storage.price_lookup = lambda item: asked.append(item) or HEALTH
    _place(w)
    assert asked == []
    w.storage.start_placing(w.catalog.by_id(CAPSULE))
    w.storage.pay.set_mode(paying.MONEY)
    w.storage.pay.set_mode(paying.VENDO)  # asked once per item, not per choice
    assert len(asked) == 1


def test_wiki_on_fills_in_the_prices(w):
    w.settings.wiki_pictures = True
    w.storage.price_lookup = lambda item: HEALTH
    w.storage.start_placing(w.catalog.by_id(CAPSULE))
    w.storage.pay.set_mode(paying.VENDO)
    s = w.storage.pay
    assert (s.boxes["money"].value(), s.boxes["meat"].value(), s.boxes["mustard"].value()) == (
        400, 50, 250)
    assert s.note.text() == paying.FOUND_NOTE


def test_wiki_unreachable_says_so(w):
    def offline(item):
        raise wiki.WikiError("cannot reach")
    w.settings.wiki_pictures = True
    w.storage.price_lookup = offline
    w.storage.start_placing(w.catalog.by_id(CAPSULE))
    w.storage.pay.set_mode(paying.MONEY)
    assert w.storage.pay.note.text() == paying.FAILED_NOTE


def test_a_late_price_for_another_item_is_ignored(w):
    w.settings.wiki_pictures = True
    late = []
    w.storage.price_lookup = lambda item: HEALTH
    from h3vr2save.ui import workers
    workers.set_synchronous(False)
    try:
        orig = workers.run
        workers.run = lambda fn, done, failed: late.append((fn, done))
        w.storage.start_placing(w.catalog.by_id(CAPSULE))
        w.storage.pay.set_mode(paying.MONEY)
        w.storage.stop_placing()
        fn, done = late[0]
        done(fn())  # arrives after placing stopped
    finally:
        workers.run = orig
        workers.set_synchronous(True)
    assert w.storage.pay.boxes["money"].value() == 0


def test_paying_then_editing_economy_then_saving_keeps_the_payment(w, monkeypatch, profile_copy):
    _place(w, paying.MONEY, money=400)
    w.economy.boxes()[1].setValue(1000)  # Meat
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    e = fields.get_economy(Profile.load(profile_copy))
    assert (e.money, e.meat) == (7341 - 400, 1000)


# --- Quick add ------------------------------------------------------------------------------------

def _quick(win, mode, monkeypatch, n=3):
    # the test catalog has one capsule; copies under other ids stand in for more
    cap = win.catalog.by_id(CAPSULE)
    items = [cap] + [dataclasses.replace(cap, id=f"{CAPSULE}_{k}", name=f"Test Capsule {k}")
                     for k in range(1, n)]
    assert all(can_add(i) for i in items)

    def ask(groups, stored):
        win.storage.quick_pay_mode = mode
        return items
    win.storage.ask_quick_add = ask
    return items


def test_quick_add_shows_the_bill_then_pays(w, monkeypatch):
    items = _quick(w, paying.MONEY, monkeypatch)
    w.settings.wiki_pictures = True
    w.storage.price_lookup = lambda item: HEALTH if item is items[0] else wiki.Prices(4000, None)
    dialogs = Dialogs(monkeypatch, "information", "warning")
    w.storage.quick_button.click()
    bill = w.asked[0]
    assert "Pay 4,400 money for 2 of 3 items?" in bill
    assert "1 can't be paid for and will be skipped" in bill
    assert _money(w) == 7341 - 4400
    assert "Paid 4,400 money" in dialogs.texts() and "skipped: not enough" in dialogs.texts()


def test_quick_add_lists_items_without_a_price(w, monkeypatch):
    items = _quick(w, paying.VENDO, monkeypatch, n=2)
    w.settings.wiki_pictures = True
    w.storage.price_lookup = lambda item: HEALTH if item is items[0] else wiki.NO_PRICES
    dialogs = Dialogs(monkeypatch, "information", "warning")
    w.storage.quick_button.click()
    assert f"no wiki price and go in free: {items[1].name}" in w.asked[0]
    e = fields.get_economy(w.profile)
    assert (e.meat, e.mustard) == (1132 - 50, 1348 - 250)
    assert "went in free" in dialogs.texts()


def test_quick_add_cancelled_bill_changes_nothing(w, monkeypatch):
    _quick(w, paying.MONEY, monkeypatch)
    w.settings.wiki_pictures = True
    w.storage.price_lookup = lambda item: HEALTH
    w.answer = False
    w.storage.quick_button.click()
    assert w.profile.dirty() == set()


def test_quick_add_paying_needs_the_wiki(w, monkeypatch):
    _quick(w, paying.MONEY, monkeypatch)
    w.settings.wiki_pictures = False
    dialogs = Dialogs(monkeypatch, "warning")
    w.storage.quick_button.click()
    assert "Turn the wiki on in Settings" in dialogs.texts()
    assert w.profile.dirty() == set()


def test_quick_add_free_is_unchanged(w, monkeypatch):
    _quick(w, paying.FREE_MODE, monkeypatch)
    Dialogs(monkeypatch, "information", "warning")
    w.storage.quick_button.click()
    assert w.asked == [] and _money(w) == 7341 and "Inventory" in w.profile.dirty()


def test_settings_say_the_wiki_gives_prices_too(tmp_path, qtbot):
    from PySide6.QtCore import QSettings
    from h3vr2save.ui.settings import AppSettings, SettingsDialog
    d = SettingsDialog(AppSettings(QSettings(str(tmp_path / "s.ini"),
                                             QSettings.Format.IniFormat)))
    qtbot.addWidget(d)
    assert "pictures and prices" in d.wiki_pictures.text()
