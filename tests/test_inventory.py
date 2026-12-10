import copy
import dataclasses
import random
from pathlib import Path

import pytest

from h3vr2save.catalog import Catalog
from h3vr2save.catalog import EXCLUDED_ITEMS
from h3vr2save.model.inventory import (CannotMoveError, InvEntry, NoRoomError, add_item, add_many,
                                       can_add, experimental, list_inventory, move_item)
from h3vr2save.model.purchase import FREE, buy_item
from h3vr2save.model.profile import Profile

CATALOG = Path(__file__).parent / "fixtures" / "catalog_small.json"
CAPSULE = "extref://footlong.base/PowerupCapsule_Health"
COACH = "extref://footlong.base/CoachGun12g"
WORKPACK = "extref://footlong.base/Item/SosigBackpack_WorkPack"
HELMET = "extref://footlong.base/SosigHeadwear_LightHelmet"


@pytest.fixture
def cat():
    return Catalog.load(CATALOG)


def _occupied(page: dict) -> set[tuple[int, int]]:
    cells = set()
    for it in page["items"]:
        (x0, y0), (w, h) = it["rectMin"], it["rectSize"]
        cells |= {(x, y) for x in range(x0, x0 + w) for y in range(y0, y0 + h)}
    return cells


def test_list_counts(fixture_profile, cat):
    entries = list_inventory(Profile.load(fixture_profile), cat)
    assert all(isinstance(e, InvEntry) for e in entries)
    assert sum(e.page == 0 for e in entries) == 14
    assert sum(e.page == 1 for e in entries) == 8
    first = entries[0]
    assert first.item_id == "extref://footlong.base/PowerupCapsule_MuscleMeat"
    assert first.rect_min == (0, 0) and first.rect_size == (1, 1)
    assert first.name == "PowerupCapsule_MuscleMeat (unknown)"  # not in the small catalog
    workpack = next(e for e in entries if e.item_id == WORKPACK)
    assert workpack.page == 1
    assert HELMET in [c.item_id for c in workpack.children]
    helmet = next(c for c in workpack.children if c.item_id == HELMET)
    assert helmet.page == 1 and helmet.rect_min == (1, 1) and helmet.rect_size == (2, 2)


def test_list_includes_pocket_children(fixture_profile, cat):
    def walk(es):
        for e in es:
            yield e
            yield from walk(e.children)
    ids = [e.item_id for e in walk(list_inventory(Profile.load(fixture_profile), cat))]
    assert "extref://footlong.base/M1911A1" in ids  # held in a Pocket_L component


def test_add_first_fit_skips_occupied(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("Inventory")
    capsule = cat.by_id(CAPSULE)
    page, (x, y) = add_item(p, capsule, rng=random.Random(1))
    assert page == 0
    assert (x, y) not in _occupied(before["InventoryPages"][0])
    assert (x, y) == (8, 1)  # scan y outer, x inner: the first free cell on page 0
    after = p.data("Inventory")
    items = after["InventoryPages"][0]["items"]
    assert items[:-1] == before["InventoryPages"][0]["items"]
    new = items[-1]
    gw, gh = after["InventoryPages"][0]["gridSize"]
    bx, by, bz = capsule.bounds_center
    cx = 0.1 * (x + 1 / 2 - gw / 2)
    cy = 0.1 * (y + 1 / 2 - gh / 2)
    assert new["position"] == pytest.approx([cx - bx, cy - by, 0.0 - bz])
    assert new["rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert new["rectMin"] == [x, y] and new["rectSize"] == [1, 1]
    assert set(new) == {"contents", "rectMin", "rectSize", "position", "rotation"}
    assert new["contents"]["Affixments"] == [] and new["contents"]["Version"] == 0
    assert new["contents"]["GridSize"] == [1, 1]
    [obj] = new["contents"]["Objects"]
    assert obj["ItemDef"] == CAPSULE
    assert obj["Transform"] == {"Position": [0.0, 0.0, 0.0], "Rotation": [0.0, 0.0, 0.0, 1.0]}
    assert obj["Components"] == []
    assert isinstance(obj["InstanceSeed"], int) and -2**31 <= obj["InstanceSeed"] < 2**31
    assert p.dirty() == {"Inventory"}


def test_add_position_without_bounds_center(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    capsule = copy.copy(cat.by_id(CAPSULE))
    capsule.bounds_center = None
    page, (x, y) = add_item(p, capsule)
    new = p.data("Inventory")["InventoryPages"][page]["items"][-1]
    assert new["position"] == pytest.approx([0.1 * (x + 0.5 - 6), 0.1 * (y + 0.5 - 4), 0.0])


def test_add_uses_page_grid_size(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    d["InventoryPages"][1] = {"gridSize": [3, 2], "items": [], "Version": 0}
    d["InventoryPages"][0]["items"].append(
        {"contents": {}, "rectMin": [0, 0], "rectSize": d["InventoryPages"][0]["gridSize"],
         "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]})
    p.set_data("Inventory", d)
    capsule = copy.copy(cat.by_id(CAPSULE))
    capsule.bounds_center = None
    assert add_item(p, capsule) == (1, (0, 0))
    new = p.data("Inventory")["InventoryPages"][1]["items"][-1]
    assert new["position"] == pytest.approx([0.1 * (0.5 - 1.5), 0.1 * (0.5 - 1.0), 0.0])


def test_add_respects_page_argument(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    page, (x, y) = add_item(p, cat.by_id(CAPSULE), page=1)
    assert page == 1
    assert (x, y) not in _occupied(Profile.load(fixture_profile).data("Inventory")["InventoryPages"][1])
    with pytest.raises(IndexError):
        add_item(p, cat.by_id(CAPSULE), page=5)


def _fill_all_pages(p: Profile) -> None:
    d = p.data("Inventory")
    for pg in d["InventoryPages"]:
        pg["items"].append({"contents": {}, "rectMin": [0, 0], "rectSize": list(pg["gridSize"]),
                            "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]})
    p.set_data("Inventory", d)


def test_add_no_room(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    _fill_all_pages(p)
    before = p.data("Inventory")
    with pytest.raises(NoRoomError):
        add_item(p, cat.by_id(CAPSULE))
    assert p.data("Inventory") == before


def test_add_leaves_dumpqueue(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    d["DumpQueue"] = [{"marker": 1}]
    p.set_data("Inventory", d)
    add_item(p, cat.by_id(CAPSULE))
    assert p.data("Inventory")["DumpQueue"] == [{"marker": 1}]


def test_add_leaves_fixture_dumpqueue(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("Inventory")["DumpQueue"]
    add_item(p, cat.by_id(CAPSULE))
    assert p.data("Inventory")["DumpQueue"] == before


def test_any_storable_item_can_be_added_and_only_capsules_are_confirmed(fixture_profile, cat):
    assert can_add(cat.by_id(COACH)) and can_add(cat.by_id(CAPSULE))
    assert experimental(cat.by_id(COACH)) and not experimental(cat.by_id(CAPSULE))
    p = Profile.load(fixture_profile)
    page, at = add_item(p, cat.by_id(COACH))
    w = p.data("Inventory")["InventoryPages"][page]["items"][-1]
    assert w["rectSize"] == [4, 2] and w["contents"]["Objects"][0]["Components"] == []


def test_the_preorder_gloves_can_never_be_added(fixture_profile, cat):
    gloves = dataclasses.replace(cat.by_id(CAPSULE), id=next(iter(EXCLUDED_ITEMS)),
                                 kind="wearable", name="Preorder gloves")
    p = Profile.load(fixture_profile)
    assert can_add(gloves) is False
    with pytest.raises(ValueError):
        add_item(p, gloves)
    with pytest.raises(ValueError):
        buy_item(p, gloves, FREE, None)
    assert add_many(p, [gloves]).added == []
    assert p.dirty() == set()


def test_can_add_needs_storable_and_footprint(cat):
    capsule = cat.by_id(CAPSULE)
    assert can_add(dataclasses.replace(capsule, storable=False)) is False
    assert can_add(dataclasses.replace(capsule, footprint=None)) is False


def test_add_seed_is_reproducible(fixture_profile, cat):
    seeds = []
    for _ in range(2):
        p = Profile.load(fixture_profile)
        add_item(p, cat.by_id(CAPSULE), rng=random.Random(42))
        seeds.append(p.data("Inventory")["InventoryPages"][0]["items"][-1]
                     ["contents"]["Objects"][0]["InstanceSeed"])
    assert seeds[0] == seeds[1]


def test_semantic_round_trip(profile_copy, cat):
    p = Profile.load(profile_copy)
    original = p.data("Inventory")
    d = copy.deepcopy(original)
    p.set_data("Inventory", d)
    assert p.dirty() == set()  # unchanged copy is a no-op
    add_item(p, cat.by_id(CAPSULE), rng=random.Random(7))
    p.write(profile_copy)
    reloaded = Profile.load(profile_copy).data("Inventory")
    for i, page in enumerate(original["InventoryPages"]):
        got = reloaded["InventoryPages"][i]
        assert got["gridSize"] == page["gridSize"]
        assert got["items"][:len(page["items"])] == page["items"]
    assert reloaded["DumpQueue"] == original["DumpQueue"]
    assert sum(len(pg["items"]) for pg in reloaded["InventoryPages"]) == 23
    assert reloaded["InventoryPages"][0]["items"][-1]["contents"]["Objects"][0]["ItemDef"] == CAPSULE


# --- malformed data (final review I1) ------------------------------------------------------

def _with_pages(fixture_profile, change):
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    change(d)
    p.set_data("Inventory", d)
    return p


@pytest.mark.parametrize("bad", [
    {"contents": {"Objects": []}, "rectMin": "bad"},
    {"contents": {"Objects": [{"ItemDef": "x"}]}, "rectMin": [0], "rectSize": [1, 1]},
    {"contents": {"Objects": [{"ItemDef": "x"}]}, "rectMin": [0, 0]},
    {"contents": {"Objects": [{"ItemDef": "x"}]}, "rectMin": [0, None], "rectSize": [1, 1]},
    "not a wrapper",
])
def test_add_refuses_page_with_unreadable_item(fixture_profile, cat, bad):
    p = _with_pages(fixture_profile, lambda d: [pg["items"].append(bad) for pg in d["InventoryPages"]])
    before = p.data("Inventory")
    from h3vr2save.model.inventory import UnreadableInventoryError
    with pytest.raises(UnreadableInventoryError, match="cannot be read"):
        add_item(p, cat.by_id(CAPSULE))
    assert p.data("Inventory") == before
    assert issubclass(UnreadableInventoryError, ValueError)  # the Storage tab catches it


def test_add_skips_only_the_unreadable_page(fixture_profile, cat):
    p = _with_pages(fixture_profile, lambda d: d["InventoryPages"][0]["items"].append({"rectMin": None}))
    page, _ = add_item(p, cat.by_id(CAPSULE))
    assert page == 1


@pytest.mark.parametrize("data", [{"InventoryPages": "x"}, {}, {"InventoryPages": [{"gridSize": "x", "items": []}]}])
def test_add_refuses_unreadable_storage(fixture_profile, cat, data):
    p = Profile.load(fixture_profile)
    p.set_data("Inventory", data)
    from h3vr2save.model.inventory import UnreadableInventoryError
    with pytest.raises(UnreadableInventoryError):
        add_item(p, cat.by_id(CAPSULE))


def test_list_tolerates_malformed_wrappers(fixture_profile, cat):
    good = len(list_inventory(Profile.load(fixture_profile), cat))

    def mangle(d):
        pg = d["InventoryPages"][0]
        pg["items"] += ["junk", 5, None, {"contents": "junk"}, {"contents": {"Objects": "junk"}},
                        {"contents": {"Objects": [{"ItemDef": "extref://x/Odd", "Components": "junk"}]},
                         "rectMin": "bad", "rectSize": [1, 1]}]
        d["InventoryPages"].append("not a page")
        d["InventoryPages"].append({"items": "junk"})
    entries = list_inventory(_with_pages(fixture_profile, mangle), cat)
    assert len(entries) == good + 1
    odd = entries[-1] if entries[-1].item_id == "extref://x/Odd" else next(e for e in entries if e.item_id == "extref://x/Odd")
    assert odd.placed is False and odd.rect_size == (0, 0)


@pytest.mark.parametrize("data", [[], {"InventoryPages": "x"}, {"InventoryPages": [1, "a"]}])
def test_list_tolerates_malformed_top_level(fixture_profile, cat, data):
    p = Profile.load(fixture_profile)
    p.set_data("Inventory", data)
    assert list_inventory(p, cat) == []


# --- a page the game saved as 0x0 with no items (seen in-game, Task 10) --------------------

def test_unopened_page_is_recognised(profile_unopened_page, cat):
    from conftest import UNOPENED_PAGE
    from h3vr2save.model.inventory import inventory_pages, is_unopened_page
    pages = inventory_pages(Profile.load(profile_unopened_page))
    assert len(pages) == 6
    assert [is_unopened_page(pg) for pg in pages] == [n == UNOPENED_PAGE for n in range(6)]


@pytest.mark.parametrize("page", [
    {"gridSize": [0, 0], "items": [{"rectMin": [0, 0]}]},  # has items
    {"gridSize": "x", "items": []},  # unreadable size is not "not opened"
    {"items": []},
    {"gridSize": [0, 0]},
    {"gridSize": [0, 0], "items": "x"},
    {"gridSize": [12, 8], "items": []},
    "not a page",
])
def test_other_pages_are_not_unopened(page):
    from h3vr2save.model.inventory import is_unopened_page
    assert not is_unopened_page(page)


def test_list_inventory_with_unopened_page(profile_unopened_page, cat):
    from conftest import UNOPENED_PAGE
    entries = list_inventory(Profile.load(profile_unopened_page), cat)
    assert len(entries) == len(list_inventory(Profile.load(Path(__file__).parent / "fixtures" / "Profile0"), cat))
    assert not any(e.page == UNOPENED_PAGE for e in entries)


def test_add_never_lands_on_unopened_page(profile_unopened_page, cat):
    from conftest import UNOPENED_PAGE
    p = Profile.load(profile_unopened_page)
    d = p.data("Inventory")
    for n, pg in enumerate(d["InventoryPages"]):
        if n != UNOPENED_PAGE:
            pg["items"].append({"contents": {}, "rectMin": [0, 0], "rectSize": list(pg["gridSize"]),
                                "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]})
    p.set_data("Inventory", d)
    before = p.data("Inventory")
    with pytest.raises(NoRoomError):
        add_item(p, cat.by_id(CAPSULE))
    with pytest.raises(NoRoomError):
        add_item(p, cat.by_id(CAPSULE), page=UNOPENED_PAGE)
    assert p.data("Inventory") == before


def test_add_skips_unopened_page_to_the_next(profile_unopened_page, cat):
    from conftest import UNOPENED_PAGE
    p = Profile.load(profile_unopened_page)
    d = p.data("Inventory")
    for n in range(UNOPENED_PAGE):  # fill every page before it
        pg = d["InventoryPages"][n]
        pg["items"].append({"contents": {}, "rectMin": [0, 0], "rectSize": list(pg["gridSize"]),
                            "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]})
    p.set_data("Inventory", d)
    page, spot = add_item(p, cat.by_id(CAPSULE))
    assert (page, spot) == (UNOPENED_PAGE + 1, (0, 0))
    assert p.data("Inventory")["InventoryPages"][UNOPENED_PAGE] == {"gridSize": [0, 0], "items": [],
                                                                   "Version": d["InventoryPages"][0].get("Version", 0)}


# --- placing at a chosen spot (click-to-place in the Storage tab) ---------------------------

def test_add_at_chosen_spot(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    capsule = copy.copy(cat.by_id(CAPSULE))
    capsule.bounds_center = None
    taken = _occupied(p.data("Inventory")["InventoryPages"][1])
    spot = next((x, y) for y in range(7, -1, -1) for x in range(11, -1, -1) if (x, y) not in taken)
    assert add_item(p, capsule, page=1, spot=spot) == (1, spot)
    new = p.data("Inventory")["InventoryPages"][1]["items"][-1]
    assert new["rectMin"] == list(spot) and new["rectSize"] == [1, 1]
    assert new["position"] == pytest.approx([0.1 * (spot[0] + 0.5 - 6), 0.1 * (spot[1] + 0.5 - 4), 0.0])


@pytest.mark.parametrize("spot", [(-1, 0), (0, -1), (12, 0), (0, 8), (11, 8)])
def test_add_at_spot_off_the_page_is_refused(fixture_profile, cat, spot):
    p = Profile.load(fixture_profile)
    before = p.data("Inventory")
    with pytest.raises(NoRoomError, match="does not fit there"):
        add_item(p, cat.by_id(CAPSULE), page=1, spot=spot)
    assert p.data("Inventory") == before and p.dirty() == set()


def test_add_at_taken_spot_is_refused(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("Inventory")
    first = before["InventoryPages"][0]["items"][0]
    with pytest.raises(NoRoomError, match="does not fit there"):
        add_item(p, cat.by_id(CAPSULE), page=0, spot=tuple(first["rectMin"]))
    assert p.data("Inventory") == before


def test_add_at_spot_needs_page(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    with pytest.raises(ValueError, match="needs a page"):
        add_item(p, cat.by_id(CAPSULE), spot=(0, 0))


def test_add_at_spot_on_unreadable_page_is_refused(fixture_profile, cat):
    from h3vr2save.model.inventory import UnreadableInventoryError
    p = _with_pages(fixture_profile, lambda d: d["InventoryPages"][1]["items"].append({"rectMin": None}))
    before = p.data("Inventory")
    with pytest.raises(UnreadableInventoryError):
        add_item(p, cat.by_id(CAPSULE), page=1, spot=(11, 7))
    assert p.data("Inventory") == before


def test_add_at_spot_on_unopened_page_is_refused(profile_unopened_page, cat):
    from conftest import UNOPENED_PAGE
    p = Profile.load(profile_unopened_page)
    before = p.data("Inventory")
    with pytest.raises(NoRoomError):
        add_item(p, cat.by_id(CAPSULE), page=UNOPENED_PAGE, spot=(0, 0))
    assert p.data("Inventory") == before


def test_fits_matches_the_games_load_checks():
    from h3vr2save.model.inventory import fits
    taken = {(1, 1)}
    assert fits((3, 2), taken, 0, 0, 1, 2)
    assert not fits((3, 2), taken, 1, 0, 1, 2)  # overlaps (1, 1)
    assert not fits((3, 2), taken, 2, 0, 2, 1)  # runs off the right edge
    assert not fits((3, 2), taken, -1, 0, 1, 1)
    assert not fits((0, 0), set(), 0, 0, 1, 1)  # unopened page


def test_occupied_cells_clamps_zero_size_like_the_game():
    from h3vr2save.model.inventory import occupied_cells
    pg = {"gridSize": [4, 4], "items": [{"rectMin": [2, 3], "rectSize": [0, 0]}]}
    assert occupied_cells(pg) == {(2, 3)}


# --- Quick add: one of each ---------------------------------------------------------------

def _capsules(cat, n):
    base = cat.by_id(CAPSULE)
    out = []
    for k in range(n):
        c = copy.copy(base)
        c.id, c.name = f"{CAPSULE}_{k}", f"Capsule {k}"
        out.append(c)
    return out


def test_stored_ids_include_nested_items(fixture_profile):
    from h3vr2save.model.inventory import stored_ids
    ids = stored_ids(Profile.load(fixture_profile))
    assert "extref://footlong.base/PowerupCapsule_MuscleMeat" in ids  # on a page
    assert HELMET in ids  # inside the work pack
    assert "extref://footlong.base/M1911A1" in ids  # in a pocket


def test_add_many_skips_what_is_stored(fixture_profile, cat):
    from h3vr2save.model.inventory import add_many
    p = Profile.load(fixture_profile)
    have = cat.by_id(CAPSULE)
    new = _capsules(cat, 2)
    r = add_many(p, [have, *new], rng=random.Random(1))
    assert [i.id for i in r.already_stored] == [CAPSULE]
    assert [i.id for i, _, _ in r.added] == [new[0].id, new[1].id]
    assert r.no_room == [] and p.dirty() == {"Inventory"}
    spots = [(page, spot) for _, page, spot in r.added]
    assert len(set(spots)) == 2  # different cells
    r2 = add_many(p, new)
    assert r2.added == [] and len(r2.already_stored) == 2


def test_add_many_without_skipping_adds_duplicates(fixture_profile, cat):
    from h3vr2save.model.inventory import add_many
    p = Profile.load(fixture_profile)
    r = add_many(p, [cat.by_id(CAPSULE)], skip_stored=False)
    assert len(r.added) == 1 and r.already_stored == []


def test_add_many_reports_what_did_not_fit(fixture_profile, cat):
    from h3vr2save.model.inventory import add_many, occupied_cells
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    free = sum(pg["gridSize"][0] * pg["gridSize"][1] - len(occupied_cells(pg))
               for pg in d["InventoryPages"])
    r = add_many(p, _capsules(cat, free + 2))
    assert len(r.added) == free and len(r.no_room) == 2
    assert "no room" in r.reason


def test_add_many_on_unreadable_storage_adds_nothing(fixture_profile, cat):
    from h3vr2save.model.inventory import UnreadableInventoryError, add_many
    p = Profile.load(fixture_profile)
    p.set_data("Inventory", {"InventoryPages": "x"})
    with pytest.raises(UnreadableInventoryError):
        add_many(p, _capsules(cat, 1))


# --- moving -----------------------------------------------------------------------------------

def _wrapper(p, page, index):
    return p.data("Inventory")["InventoryPages"][page]["items"][index]


def test_move_shifts_rect_and_position_and_keeps_rotation(fixture_profile):
    p = Profile.load(fixture_profile)
    before = copy.deepcopy(_wrapper(p, 0, 0))
    move_item(p, 0, 0, (8, 7))  # the free column, 8 cells right and 7 up
    after = _wrapper(p, 0, 0)
    assert after["rectMin"] == [8, 7]
    assert after["position"] == pytest.approx([before["position"][0] + 0.8,
                                               before["position"][1] + 0.7, before["position"][2]])
    assert after["rotation"] == before["rotation"] and after["contents"] == before["contents"]
    assert p.dirty() == {"Inventory"}


def test_move_survives_save_and_load(profile_copy, cat):
    p = Profile.load(profile_copy)  # a copy: this test writes
    move_item(p, 0, 0, (8, 7))
    p.write(profile_copy)
    e = next(e for e in list_inventory(Profile.load(profile_copy), cat) if e.index == 0
             and e.page == 0)
    assert e.rect_min == (8, 7)


def test_move_may_overlap_its_own_old_cells(fixture_profile):
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    del d["InventoryPages"][0]["items"][13]  # the 1x1 at (8, 0): column 8 is then all free
    p._parsed["Inventory"]["Data"] = d
    move_item(p, 0, 8, (8, 0))  # the 3x8 at (9, 0) one column left: overlaps itself only
    assert _wrapper(p, 0, 8)["rectMin"] == [8, 0]


@pytest.mark.parametrize("to", [(0, 2), (11, 0), (-1, 0), (10, 7)])
def test_move_refuses_taken_or_off_page_spots(fixture_profile, to):
    p = Profile.load(fixture_profile)
    index = 3 if to != (0, 2) else 0  # (0, 2) is another item; the rest are off the page
    with pytest.raises(CannotMoveError):
        move_item(p, 0, index, to)
    assert p.dirty() == set()


def test_move_refuses_unreadable_places(fixture_profile):
    p = Profile.load(fixture_profile)
    d = p.data("Inventory")
    d["InventoryPages"][0]["items"][1]["rectMin"] = "?"
    p._parsed["Inventory"]["Data"] = d
    with pytest.raises(CannotMoveError, match="cannot be read"):
        move_item(p, 0, 0, (8, 7))  # another item's cells are unknown
    with pytest.raises(CannotMoveError, match="cannot be read"):
        move_item(p, 0, 1, (8, 7))


def test_moving_to_the_same_spot_changes_nothing(fixture_profile):
    p = Profile.load(fixture_profile)
    move_item(p, 0, 0, (0, 0))
    assert p.dirty() == set()


def test_listed_entries_know_their_place(fixture_profile, cat):
    es = list_inventory(Profile.load(fixture_profile), cat)
    assert [e.index for e in es if e.page == 0][:3] == [0, 1, 2]
    assert all(c.index == -1 for e in es for c in e.children)
