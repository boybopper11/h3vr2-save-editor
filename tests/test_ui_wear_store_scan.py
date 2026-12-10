"""UI tests for the Worn gear, Cosmetics, Store stock and Scans tabs and the Story NPCs group."""
import shutil
from pathlib import Path

import pytest
from PySide6.QtWidgets import QComboBox, QGroupBox

from h3vr2save.model import scans, stores, wearables
from h3vr2save.model.profile import Profile
from h3vr2save.ui import main_window as mw
from test_ui import (Dialogs, _rewrite, find_item, make_window, no_unexpected_dialogs, settings, store,  # noqa: F401
                     sync_workers)

B = "extref://footlong.base/"
SHOOTING = B + "Shooting Gloves"
CAMO7 = B + "Item/Gloves_Camo_7"
HANDY = B + "Item/Outfit_Handy"
SECURITY = B + "Outfit Security"
UTILITY = B + "Item/UtilityRig"
SCOUT = B + "Item/ScoutRig"
BELT = B + "Item/Belt_Tac_Rookie"
HARDHAT = B + "SosigHeadwear_HardHat"
STARTER = B + "Store/Store_Starter"
CANNED = B + "FacilityFlag/CannedMeat"
ALARM_BUTTON = B + "Scannable/Scannable_Facility_AlarmButton"
TESLA = B + "Scannable/Scannable_Robot_TeslaWeenie"
GRINDER = B + "Scannable/Scannable_Facility_Grinder"  # in the save, not in catalog_small
POCKETS_NOTE = "Empty this item's pockets in the game first"
RESTOCK = "The game restocks shops after you complete a facility level, which replaces edited stock."


def opened(qtbot, store, settings, tmp_path, profile):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile)
    assert w.profile is not None
    return w


def combo_ids(combo: QComboBox) -> list:
    return [combo.itemData(i) for i in range(combo.count())]


def combo_texts(combo: QComboBox) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


def shown_rows(combo: QComboBox) -> list:
    """Ids of the drop-down rows the view actually shows."""
    return [combo.itemData(i) for i in range(combo.count()) if not combo.view().isRowHidden(i)]


def choose(combo: QComboBox, item_id) -> None:
    i = combo_ids(combo).index(item_id)
    combo.setCurrentIndex(i)


def _empty_chest_pockets(profile: Path) -> None:
    def change(env):
        for c in env["Data"]["PlayerState"]["Wearables"][0]["State"]["Objects"][0]["Components"]:
            c["State"]["contents"] = None
    _rewrite(profile, "PlayerHubState", change)


# --- tab order ---------------------------------------------------------------------------------

def test_tab_order(qtbot, store, settings, tmp_path):
    w = make_window(qtbot, store, settings, tmp_path)
    assert [w.tabs.tabText(i) for i in range(w.tabs.count())] == [
        "Economy", "Progress", "Spawner", "Base && Levels", "Storage", "Worn gear", "Cosmetics",
        "Store stock", "Scans", "Wiki", "All files"]


# --- Story NPCs --------------------------------------------------------------------------------

def test_story_npc_checkbox(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    titles = [b.title() for b in w.flags.widget().findChildren(QGroupBox)]
    assert "Story NPCs" in titles
    check = w.flags.check_for(CANNED)
    assert check.text() == "Rescued"
    assert w.flags.check_for(B + "FacilityFlag/FoundMerchant_0_StarterMeat").text() == "Unlocked"
    was = check.isChecked()
    check.setChecked(not was)
    assert w.profile.data("Flags")["Flags"][CANNED] == (1 if was else 2)
    check.setChecked(was)
    assert w.profile.data("Flags")["Flags"][CANNED] == (2 if was else 1)


# --- Cosmetics ---------------------------------------------------------------------------------

def test_cosmetics_lists_slot_items_and_current(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    g, o = w.cosmetics.combo_for("Gloves"), w.cosmetics.combo_for("Outfit")
    assert combo_texts(g) == ["Gloves Camo 7", "Shooting Gloves"]  # sorted by name
    assert g.currentData() == SHOOTING
    assert combo_texts(o) == ["Handy Outfit", "Security Outfit"]
    assert o.currentData() == HANDY
    assert w.profile.dirty() == set()


def test_cosmetics_change_writes_only_cosmetics(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    choose(w.cosmetics.combo_for("Gloves"), CAMO7)
    assert wearables.get_cosmetic(w.profile, "Gloves") == CAMO7
    assert w.profile.dirty() == {"Cosmetics"}
    assert w.windowTitle().endswith("*")


def test_cosmetics_search_filters_without_writing(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.cosmetics.search_for("Gloves").setText("camo")
    assert w.cosmetics.visible_ids("Gloves") == [CAMO7]
    assert shown_rows(w.cosmetics.combo_for("Gloves")) == [CAMO7, SHOOTING]  # selected row stays
    assert w.cosmetics.combo_for("Gloves").currentData() == SHOOTING
    assert w.profile.dirty() == set()
    w.cosmetics.search_for("Gloves").setText("")
    assert w.cosmetics.visible_ids("Gloves") == [CAMO7, SHOOTING]
    assert shown_rows(w.cosmetics.combo_for("Gloves")) == [CAMO7, SHOOTING]


def test_gear_other_slot_item_labelled(qtbot, store, settings, tmp_path, profile_copy):
    _empty_chest_pockets(profile_copy)
    _rewrite(profile_copy, "PlayerHubState", lambda e: e["Data"]["PlayerState"]["Wearables"][0]
             ["State"]["Objects"][0].update(ItemDef=HARDHAT))  # a Head item saved in Chest
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    chest = w.gear.combo_for("Chest")
    assert chest.currentData() == HARDHAT and chest.currentText() == "Hard Hat (other slot)"
    assert w.profile.dirty() == set()


def test_filter_removes_rows_from_selection(qtbot, store, settings, tmp_path, profile_copy):
    """Filtered-out rows are not in the combo at all, so arrow keys or the wheel cannot land on
    them; the saved item and "(none)" stay."""
    _empty_chest_pockets(profile_copy)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.gear.search_for("Belt").setText("zzz")
    assert combo_ids(w.gear.combo_for("Belt")) == [None]
    w.cosmetics.search_for("Gloves").setText("camo")
    assert combo_ids(w.cosmetics.combo_for("Gloves")) == [CAMO7, SHOOTING]
    choose(w.cosmetics.combo_for("Gloves"), CAMO7)  # picking from the filtered list still writes
    assert wearables.get_cosmetic(w.profile, "Gloves") == CAMO7
    assert w.cosmetics.combo_for("Gloves").currentData() == CAMO7
    w.cosmetics.search_for("Gloves").setText("")
    assert combo_ids(w.cosmetics.combo_for("Gloves")) == [CAMO7, SHOOTING]


def test_gear_search_hides_rows_without_writing(qtbot, store, settings, tmp_path, profile_copy):
    _empty_chest_pockets(profile_copy)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.gear.search_for("Chest").setText("scout")
    assert shown_rows(w.gear.combo_for("Chest")) == [None, SCOUT, UTILITY]  # "(none)" and current stay
    w.gear.search_for("Chest").setText("zzz")
    assert shown_rows(w.gear.combo_for("Chest")) == [None, UTILITY]
    assert w.gear.combo_for("Chest").currentData() == UTILITY
    assert w.profile.dirty() == set()


def test_cosmetics_missing_slot_placeholder_never_writes(qtbot, store, settings, tmp_path, profile_copy):
    _rewrite(profile_copy, "Cosmetics", lambda e: e["Data"]["EquippedCosmetics"].pop(1))
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    o = w.cosmetics.combo_for("Outfit")
    assert o.currentData() is None and o.currentText() == "(none)"
    choose(o, SECURITY)
    assert wearables.get_cosmetic(w.profile, "Outfit") == SECURITY
    assert None not in combo_ids(o)  # the placeholder is gone once an outfit is worn
    assert o.currentData() == SECURITY


def test_cosmetics_unknown_current_kept(qtbot, store, settings, tmp_path, profile_copy):
    odd = B + "Item/Gloves_Mystery"
    _rewrite(profile_copy, "Cosmetics", lambda e: e["Data"]["EquippedCosmetics"][0]["State"]
             ["Objects"][0].update(ItemDef=odd))
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    g = w.cosmetics.combo_for("Gloves")
    assert g.currentData() == odd and g.currentText() == "Gloves_Mystery (unknown)"
    assert w.profile.dirty() == set()
    choose(w.cosmetics.combo_for("Outfit"), SECURITY)  # editing the other slot keeps it
    assert wearables.get_cosmetic(w.profile, "Gloves") == odd
    assert g.currentData() == odd


def test_cosmetics_error_shown_not_raised(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)

    def boom(*a, **k):
        raise ValueError("cosmetics broke")
    monkeypatch.setattr(wearables, "set_cosmetic", boom)
    dialogs = Dialogs(monkeypatch, "warning")
    choose(w.cosmetics.combo_for("Gloves"), CAMO7)
    assert "cosmetics broke" in dialogs.texts()
    assert w.cosmetics.combo_for("Gloves").currentData() == SHOOTING  # back to what is saved
    assert w.profile.dirty() == set()


# --- Worn gear ---------------------------------------------------------------------------------

def test_gear_combos(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    chest = w.gear.combo_for("Chest")
    assert combo_texts(chest) == ["(none)", "Scout Chest Rig", "Utility Chest Rig"]
    assert chest.currentData() == UTILITY
    belt = w.gear.combo_for("Belt")
    assert combo_texts(belt) == ["(none)", "Rookie Tactical Belt"] and belt.currentData() is None
    assert combo_texts(w.gear.combo_for("Ears")) == ["(none)"]
    assert w.gear.banner.isHidden()
    assert w.profile.dirty() == set()


def test_gear_slot_with_contents_is_disabled(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    chest = w.gear.combo_for("Chest")
    assert not chest.isEnabled()
    assert chest.toolTip() == POCKETS_NOTE
    assert w.gear.combo_for("Belt").isEnabled()
    w.economy.money.setValue(1)  # an edit elsewhere re-applies read-only: the slot stays locked
    assert not chest.isEnabled()


def test_gear_change_writes_wearables(qtbot, store, settings, tmp_path, profile_copy):
    _empty_chest_pockets(profile_copy)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    before = w.profile.data("PlayerHubState")["PlayerState"]
    chest = w.gear.combo_for("Chest")
    assert chest.isEnabled()
    choose(chest, SCOUT)
    choose(w.gear.combo_for("Belt"), BELT)
    after = w.profile.data("PlayerHubState")["PlayerState"]
    assert wearables.get_gear(w.profile, "Chest") == SCOUT
    assert wearables.get_gear(w.profile, "Belt") == BELT
    assert {k: v for k, v in after.items() if k != "Wearables"} == \
           {k: v for k, v in before.items() if k != "Wearables"}
    assert w.profile.dirty() == {"PlayerHubState"}
    choose(w.gear.combo_for("Belt"), None)
    assert wearables.get_gear(w.profile, "Belt") is None


def test_gear_not_empty_error_shown_and_reverted(qtbot, store, settings, tmp_path, profile_copy,
                                                 monkeypatch):
    _empty_chest_pockets(profile_copy)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)

    def boom(p, slot, item, **k):
        raise wearables.GearNotEmptyError(slot)
    monkeypatch.setattr(wearables, "set_gear", boom)
    dialogs = Dialogs(monkeypatch, "warning")
    choose(w.gear.combo_for("Chest"), SCOUT)
    assert "Empty its pockets" in dialogs.texts()
    assert w.gear.combo_for("Chest").currentData() == UTILITY
    assert w.profile.dirty() == set()


def test_gear_null_player_state_shows_banner(qtbot, store, settings, tmp_path, profile_copy):
    _rewrite(profile_copy, "PlayerHubState", lambda e: e["Data"].update(PlayerState=None))
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    i = w.tabs.indexOf(w.gear)
    assert w.tabs.isTabEnabled(i) and "not in this save" not in w.tabs.tabText(i)
    assert not w.gear.banner.isHidden() and "no worn gear" in w.gear.banner.text().lower()
    for slot in wearables.GEAR_SLOTS:
        assert not w.gear.combo_for(slot).isEnabled()
    w.economy.money.setValue(1)
    assert not w.gear.combo_for("Belt").isEnabled()


def test_gear_unknown_current_kept(qtbot, store, settings, tmp_path, profile_copy):
    odd = B + "Item/MysteryRig"
    _empty_chest_pockets(profile_copy)
    _rewrite(profile_copy, "PlayerHubState", lambda e: e["Data"]["PlayerState"]["Wearables"][0]
             ["State"]["Objects"][0].update(ItemDef=odd))
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    chest = w.gear.combo_for("Chest")
    assert chest.currentData() == odd and chest.currentText() == "MysteryRig (unknown)"
    assert w.profile.dirty() == set()


# --- Store stock -------------------------------------------------------------------------------

def test_stores_lists_boxes(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    assert w.stock.note.text() == RESTOCK
    assert w.stock.store_titles() == ["Starter"]
    assert w.stock.row_count(STARTER) == 12
    assert w.stock.section_text(STARTER, 10) == "supershotgun"
    assert w.stock.price_spin(STARTER, 10).value() == 10640
    assert w.stock.price_spin(STARTER, 10).maximum() == 2147483647
    assert w.stock.price_spin(STARTER, 10).minimum() == 0
    assert w.stock.item_text(STARTER, 2) == "Rookie Tactical Belt"
    assert w.stock.item_text(STARTER, 0) == "MapR (unknown)"
    assert w.profile.dirty() == set()


def test_stores_price_edit(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.stock.price_spin(STARTER, 3).setValue(1)
    boxes = stores.list_boxes(w.profile)
    assert boxes[3].price == 1 and boxes[4].price == 672
    assert w.profile.dirty() == {"Stores"}


def test_stores_change_item(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    assert all(i.storable for i in w.stock.storable_items())
    names = [i.name.casefold() for i in w.stock.storable_items()]
    assert names == sorted(names)
    hat = w.catalog.by_id(HARDHAT)
    monkeypatch.setattr(w.stock, "pick_item", lambda: hat)
    w.stock.change_button(STARTER, 0).click()
    boxes = stores.list_boxes(w.profile)
    assert boxes[0].item == HARDHAT and boxes[0].price == 350 and boxes[0].section == "basics"
    assert w.stock.item_text(STARTER, 0) == "Hard Hat"
    assert w.profile.dirty() == {"Stores"}


def test_stores_picker_cancel_writes_nothing(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    monkeypatch.setattr(w.stock, "pick_item", lambda: None)
    w.stock.change_button(STARTER, 0).click()
    assert w.profile.dirty() == set()


def test_stores_error_shown(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)

    def boom(*a, **k):
        raise IndexError("no such box")
    monkeypatch.setattr(stores, "set_box_price", boom)
    dialogs = Dialogs(monkeypatch, "warning")
    w.stock.price_spin(STARTER, 3).setValue(5)
    assert "no such box" in dialogs.texts()
    assert w.stock.price_spin(STARTER, 3).value() == 18  # shows what is saved again
    assert w.profile.dirty() == set()


@pytest.mark.parametrize("raw", [-5, "lots", 1.5, 2**40, True, None])
def test_stores_unreadable_price_left_alone(qtbot, store, settings, tmp_path, profile_copy, raw):
    _rewrite(profile_copy, "Stores", lambda e: e["Data"]["storeStates"][STARTER]["boxes"][0]
             .update(price=raw))
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    assert w.stock.price_spin(STARTER, 0).value() == 0
    assert "left unchanged" in w.stock.price_spin(STARTER, 0).toolTip()
    w.stock.price_spin(STARTER, 1).setValue(7)
    d = w.profile.data("Stores")["storeStates"][STARTER]["boxes"]
    assert d[0]["price"] == raw and d[1]["price"] == 7
    w.stock.price_spin(STARTER, 0).setValue(9)  # the user sets it: now it is written
    assert w.profile.data("Stores")["storeStates"][STARTER]["boxes"][0]["price"] == 9


def test_storable_items_skip_excluded(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    from h3vr2save.catalog import EXCLUDED_ITEMS
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    hat = w.catalog.by_id(HARDHAT)
    bad = type(hat)(**{**hat.__dict__, "id": next(iter(EXCLUDED_ITEMS)), "name": "Preorder"})
    w.catalog.items.append(bad)  # as if a catalog slipped one past Catalog's own filter
    assert bad.id not in [i.id for i in w.stock.storable_items()]


def test_stores_real_picker(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    """The real "Change item…" path through CatalogPicker (only exec is replaced)."""
    from h3vr2save.ui import inventory_tab
    seen = {}

    def fake_exec(dialog):
        seen["title"] = dialog.windowTitle()
        dialog.search.setText("hard hat")
        shown = [dialog.list.item(i) for i in range(dialog.list.count())
                 if not dialog.list.item(i).isHidden()]
        seen["shown"] = [r.text() for r in shown]
        dialog.list.setCurrentItem(shown[0])
        return 1
    monkeypatch.setattr(inventory_tab.CatalogPicker, "exec", fake_exec)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.stock.change_button(STARTER, 5).click()
    assert seen["title"] == "Change store item"
    assert len(seen["shown"]) == 1 and seen["shown"][0].startswith("Hard Hat")
    assert stores.list_boxes(w.profile)[5].item == HARDHAT
    assert w.stock.item_text(STARTER, 5) == "Hard Hat"


# --- Scans -------------------------------------------------------------------------------------

def test_scans_list_and_count(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    labels = w.scans.known_labels()
    assert labels == ["Alarm Button", "Extruder", "SoSec Guard", "Tesla Weenie"]
    assert w.scans.is_checked(ALARM_BUTTON) and not w.scans.is_checked(TESLA)
    assert w.scans.count_label.text().startswith("3 of 4 scanned")
    assert GRINDER in w.scans.unknown_ids() and w.scans.is_checked(GRINDER)
    assert len(w.scans.unknown_ids()) == 13
    assert w.profile.dirty() == set()


def test_scans_toggle_keeps_order_and_unknowns(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    saved = scans.get_scanned(w.profile)
    w.scans.set_checked(TESLA, True)
    assert scans.get_scanned(w.profile) == saved + [TESLA]
    assert w.scans.count_label.text().startswith("4 of 4 scanned")
    w.scans.set_checked(ALARM_BUTTON, False)
    assert scans.get_scanned(w.profile) == [i for i in saved if i != ALARM_BUTTON] + [TESLA]
    w.scans.set_checked(GRINDER, False)  # an unknown one can be unchecked
    assert GRINDER not in scans.get_scanned(w.profile)
    assert w.profile.dirty() == {"ScanData"}


def test_scans_mark_all(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    saved = scans.get_scanned(w.profile)
    w.scans.mark_all_button.click()
    got = scans.get_scanned(w.profile)
    assert got[:len(saved)] == saved and got[len(saved):] == [TESLA]
    assert all(w.scans.is_checked(s.id) for s in w.catalog.scannables)
    assert w.scans.count_label.text().startswith("4 of 4 scanned")


# --- read-only, missing files, unreadable files -------------------------------------------------

NEW_TABS = ("gear", "cosmetics", "stock", "scans")


def test_backup_makes_new_tabs_read_only(qtbot, store, settings, tmp_path, profile_copy):
    _empty_chest_pockets(profile_copy)
    store.create(profile_copy, source="folder", serial=None, game_version=None, profile=0)
    w = make_window(qtbot, store, settings, tmp_path)
    w.refresh()
    w.sources.setCurrentItem(find_item(w.sources, "PC backups").child(0))
    assert type(w.source).__name__ == "BackupSource"
    assert w.gear.profile is w.profile and w.scans.profile is w.profile
    assert not any(w.gear.combo_for(s).isEnabled() for s in wearables.GEAR_SLOTS)
    assert not any(w.cosmetics.combo_for(s).isEnabled() for s in wearables.COSMETIC_SLOTS)
    assert not w.stock.price_spin(STARTER, 0).isEnabled()
    assert not w.stock.change_button(STARTER, 0).isEnabled()
    assert not w.scans.mark_all_button.isEnabled()
    assert not w.scans.is_checkable(ALARM_BUTTON)
    w.scans.mark_all_button.click()
    assert w.profile.dirty() == set()


@pytest.mark.parametrize("name,attr", [("PlayerHubState", "gear"), ("Cosmetics", "cosmetics"),
                                       ("Stores", "stock"), ("ScanData", "scans")])
def test_new_tab_missing_file(qtbot, store, settings, tmp_path, profile_copy, name, attr):
    (profile_copy / "footlong.base" / f"{name}.json.gz").unlink()
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    tab = getattr(w, attr)
    i = w.tabs.indexOf(tab)
    assert tab.profile is None and not w.tabs.isTabEnabled(i)
    assert "not in this save" in w.tabs.tabText(i)
    for other in NEW_TABS:
        if other != attr:
            assert getattr(w, other).profile is w.profile, other


_BROKEN_NEW = {
    "cosmetics list not a list": lambda p: _rewrite(p, "Cosmetics",
                                                    lambda e: e["Data"].update(EquippedCosmetics=5)),
    "hub state not an object": lambda p: _rewrite(p, "PlayerHubState", lambda e: e.update(Data=[1])),
    "wearables not a list": lambda p: _rewrite(p, "PlayerHubState",
                                               lambda e: e["Data"]["PlayerState"].update(Wearables={})),
    "store states not a mapping": lambda p: _rewrite(p, "Stores", lambda e: e["Data"].update(storeStates=[])),
    "store boxes not a list": lambda p: _rewrite(p, "Stores", lambda e: e["Data"]["storeStates"][STARTER]
                                                 .update(boxes="x")),
    "scans not a list": lambda p: _rewrite(p, "ScanData", lambda e: e["Data"].update(ScannedScannables="x")),
}


@pytest.mark.parametrize("breakage", list(_BROKEN_NEW), ids=list(_BROKEN_NEW))
def test_new_files_unreadable_switch_nothing(qtbot, store, settings, tmp_path, profile_copy,
                                             monkeypatch, breakage):
    other = tmp_path / "other" / "Profile0"
    shutil.copytree(profile_copy, other)
    _BROKEN_NEW[breakage](other)
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    old = w.profile
    dialogs = Dialogs(monkeypatch, "critical")
    w.open_folder(other)
    assert [c[1] for c in dialogs.calls] == ["Cannot open save"]
    assert w.profile is old
    for attr in NEW_TABS:
        assert getattr(w, attr).profile is old, attr


def test_save_round_trip_new_files(qtbot, store, settings, tmp_path, profile_copy, monkeypatch):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    choose(w.cosmetics.combo_for("Gloves"), CAMO7)
    w.stock.price_spin(STARTER, 3).setValue(2)
    w.scans.mark_all_button.click()
    Dialogs(monkeypatch, "information")
    w.save_action.trigger()
    p = Profile.load(profile_copy)
    assert wearables.get_cosmetic(p, "Gloves") == CAMO7
    assert stores.list_boxes(p)[3].price == 2
    assert TESLA in scans.get_scanned(p)


# --- docs --------------------------------------------------------------------------------------

WRITES = ("It writes only these save files: Economy, Experience, VendOS, Flags, Inventory, "
          "Cosmetics, ScanData, Stores and PlayerHubState.")


def test_readme_and_about_list_the_written_files():
    readme = " ".join((Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8").split())
    about = " ".join(mw.ABOUT_TEXT.split())
    assert WRITES in about and WRITES in readme
    for area in ("worn gear", "cosmetics", "store stock", "scans"):
        assert area in about.lower() and area in readme.lower()


# --- mouse wheel ---------------------------------------------------------------------------------

def _wheel(widget, up=True):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    pos = QPointF(widget.rect().center())
    ev = QWheelEvent(pos, QPointF(widget.mapToGlobal(pos.toPoint())), QPoint(0, 0),
                     QPoint(0, 120 if up else -120), Qt.MouseButton.NoButton,
                     Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, ev)
    return ev


def _focus(qtbot, w, widget):
    w.show()
    w.activateWindow()
    qtbot.waitExposed(w)
    widget.setFocus()
    qtbot.waitUntil(widget.hasFocus, timeout=2000)


def _unfocus(qtbot, w, widget):
    w.tabs.setFocus()
    qtbot.waitUntil(lambda: not widget.hasFocus(), timeout=2000)


def test_wheel_ignored_unless_focused_spin(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.tabs.setCurrentWidget(w.stock)
    spin = w.stock.price_spin(STARTER, 3)
    _focus(qtbot, w, w.tabs)
    _unfocus(qtbot, w, spin)
    _wheel(spin)
    assert spin.value() == 18 and w.profile.dirty() == set()
    _focus(qtbot, w, spin)
    _wheel(spin)
    assert spin.value() == 19 and w.profile.dirty() == {"Stores"}


@pytest.mark.parametrize("which", ["economy", "flags"])
def test_wheel_ignored_unless_focused_editor_spins(qtbot, store, settings, tmp_path, profile_copy, which):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    spin = w.economy.money if which == "economy" else next(iter(w.flags._spins.values()))
    w.tabs.setCurrentWidget(w.economy if which == "economy" else w.flags)
    _focus(qtbot, w, w.tabs)
    before = spin.value()
    _wheel(spin, up=spin.value() == spin.minimum())
    assert spin.value() == before and w.profile.dirty() == set()


def test_wheel_ignored_unless_focused_combo(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.tabs.setCurrentWidget(w.cosmetics)
    combo = w.cosmetics.combo_for("Gloves")
    _focus(qtbot, w, w.tabs)
    _wheel(combo)  # Shooting Gloves is last: wheel up would go to Gloves Camo 7
    assert combo.currentData() == SHOOTING and w.profile.dirty() == set()
    _focus(qtbot, w, combo)
    _wheel(combo)
    assert combo.currentData() == CAMO7 and w.profile.dirty() == {"Cosmetics"}


def test_wheel_guard_on_every_editor_spin_and_combo(qtbot, store, settings, tmp_path, profile_copy):
    from PySide6.QtWidgets import QAbstractSpinBox
    from h3vr2save.ui.widgets import has_wheel_guard
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    widgets = []
    for tab in (w.economy, w.progress, w.flags, w.storage, w.gear, w.cosmetics, w.stock, w.scans):
        root = tab.widget() if hasattr(tab, "widget") and callable(tab.widget) and tab.widget() else tab
        widgets += root.findChildren(QAbstractSpinBox) + root.findChildren(QComboBox)
        if root is not tab:
            widgets += tab.findChildren(QAbstractSpinBox) + tab.findChildren(QComboBox)
    assert len(widgets) > 20
    missing = [type(x).__name__ for x in widgets if not has_wheel_guard(x)]
    assert missing == []


def test_wheel_over_unfocused_spin_scrolls_the_page(qtbot, store, settings, tmp_path, profile_copy):
    w = opened(qtbot, store, settings, tmp_path, profile_copy)
    w.resize(900, 400)
    w.tabs.setCurrentWidget(w.flags)
    _focus(qtbot, w, w.tabs)
    bar = w.flags.verticalScrollBar()
    assert bar.maximum() > 0
    spin = next(iter(w.flags._spins.values()))
    before = spin.value()
    _wheel(spin, up=False)  # wheel down over the box: the page scrolls, the value stays
    assert spin.value() == before and w.profile.dirty() == set()
    assert bar.value() > 0
