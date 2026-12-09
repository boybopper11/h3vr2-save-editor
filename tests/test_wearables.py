"""Cosmetics (gloves, outfit) and worn gear (PlayerHubState) on the fixture save."""
import copy
import random
from pathlib import Path

import pytest

from h3vr2save.catalog import Catalog, CatalogItem
from h3vr2save.model import wearables as wr
from h3vr2save.model.profile import Profile

CATALOG = Path(__file__).parent / "fixtures" / "catalog_small.json"
B = "extref://footlong.base/"


@pytest.fixture
def cat():
    return Catalog.load(CATALOG)


def item(cat, ref):
    i = cat.by_id(B + ref)
    assert i is not None, ref
    return i


def entries(p, name, key):
    d = p.data(name)
    return d[key] if name == "Cosmetics" else d["PlayerState"][key]


# --- cosmetics ---------------------------------------------------------------------------------

def test_slot_names():
    assert wr.COSMETIC_SLOTS == ("Gloves", "Outfit")
    assert wr.GEAR_SLOTS == ("Head", "Face", "Chest", "Belt", "Backpack", "Ears")


def test_get_cosmetic(fixture_profile):
    p = Profile.load(fixture_profile)
    assert wr.get_cosmetic(p, "Gloves") == B + "Shooting Gloves"
    assert wr.get_cosmetic(p, "Outfit") == B + "Item/Outfit_Handy"


def test_glove_swap_changes_only_item_def(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("Cosmetics")
    wr.set_cosmetic(p, "Gloves", item(cat, "Item/Gloves_Camo_7"))
    after = p.data("Cosmetics")
    assert wr.get_cosmetic(p, "Gloves") == B + "Item/Gloves_Camo_7"
    expected = copy.deepcopy(before)
    expected["EquippedCosmetics"][0]["State"]["Objects"][0]["ItemDef"] = B + "Item/Gloves_Camo_7"
    assert after == expected
    assert p.dirty() == {"Cosmetics"}


def test_same_cosmetic_is_a_no_op(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    wr.set_cosmetic(p, "Gloves", item(cat, "Shooting Gloves"))
    assert p.dirty() == set()


def test_outfit_created_when_missing(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("Cosmetics")
    gloves = d["EquippedCosmetics"][0]
    d["EquippedCosmetics"] = [gloves]
    p.set_data("Cosmetics", d)
    assert wr.get_cosmetic(p, "Outfit") is None
    wr.set_cosmetic(p, "Outfit", item(cat, "Outfit Security"), rng=random.Random(1))
    got = p.data("Cosmetics")["EquippedCosmetics"]
    assert got[0] == gloves
    new = got[1]
    assert new["Slot"] == "Outfit" and new["GloveHand"] == "Left"
    assert set(new["State"]) == {"Objects", "Affixments", "GridSize", "Version"}
    obj = new["State"]["Objects"][0]
    assert obj["ItemDef"] == B + "Outfit Security"
    assert obj["Transform"] == {"Position": [0.0, 0.0, 0.0], "Rotation": [0.0, 0.0, 0.0, 1.0]}
    assert isinstance(obj["InstanceSeed"], int) and obj["Components"] == []
    assert new["State"]["GridSize"] == [2, 2] and new["State"]["Affixments"] == []
    assert new["State"]["Version"] == 0
    assert wr.get_cosmetic(p, "Outfit") == B + "Outfit Security"


def test_gloves_created_with_right_hand(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("Cosmetics")
    d["EquippedCosmetics"] = []
    p.set_data("Cosmetics", d)
    wr.set_cosmetic(p, "Gloves", item(cat, "Item/Gloves_Camo_7"))
    new = p.data("Cosmetics")["EquippedCosmetics"][0]
    assert (new["Slot"], new["GloveHand"], new["State"]["GridSize"]) == ("Gloves", "Right", [1, 1])


def test_cosmetic_wrong_slot_rejected(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    with pytest.raises(ValueError):
        wr.set_cosmetic(p, "Gloves", item(cat, "Outfit Security"))
    with pytest.raises(ValueError):
        wr.set_cosmetic(p, "Gloves", item(cat, "CoachGun12g"))
    with pytest.raises(ValueError):
        wr.set_cosmetic(p, "Chest", item(cat, "Item/UtilityRig"))   # gear, not a cosmetic slot
    assert p.dirty() == set()


def test_preorder_gloves_refused(fixture_profile):
    p = Profile.load(fixture_profile)
    pre = CatalogItem(id=B + "Item/Gloves_SausageLeather_Preorder", name="P", kind="wearable", folders=[],
                      hidden=False, footprint=(1, 1), spawnable=False, storable=True, bounds_center=None,
                      wear_slot="Gloves")
    with pytest.raises(ValueError):
        wr.set_cosmetic(p, "Gloves", pre)
    assert p.dirty() == set()


def test_cosmetic_write_round_trip(profile_copy, cat):
    p = Profile.load(profile_copy)
    wr.set_cosmetic(p, "Gloves", item(cat, "Item/Gloves_Camo_7"))
    p.write(profile_copy)
    assert wr.get_cosmetic(Profile.load(profile_copy), "Gloves") == B + "Item/Gloves_Camo_7"


# --- worn gear ---------------------------------------------------------------------------------

def _empty_pockets(p):
    d = p.data("PlayerHubState")
    for comp in d["PlayerState"]["Wearables"][0]["State"]["Objects"][0]["Components"]:
        comp["State"]["contents"] = None
    p.set_data("PlayerHubState", d)


def test_gear_read(fixture_profile):
    p = Profile.load(fixture_profile)
    assert wr.gear_state_present(p)
    assert wr.get_gear(p, "Chest") == B + "Item/UtilityRig"
    assert wr.get_gear(p, "Belt") is None
    assert wr.gear_has_contents(p, "Chest") is True
    assert wr.gear_has_contents(p, "Belt") is False


def test_full_pockets_block_change(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    with pytest.raises(wr.GearNotEmptyError) as e:
        wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))
    assert "Chest" in str(e.value) and e.value.slot == "Chest"
    with pytest.raises(wr.GearNotEmptyError):
        wr.set_gear(p, "Chest", None)
    assert p.dirty() == set()


def test_nested_grid_item_counts_as_contents(fixture_profile):
    p = Profile.load(fixture_profile)
    _empty_pockets(p)
    assert wr.gear_has_contents(p, "Chest") is False
    d = p.data("PlayerHubState")
    comps = d["PlayerState"]["Wearables"][0]["State"]["Objects"][0]["Components"]
    comps.append({"Id": "Grid", "State": {"items": [{"contents": {"Objects": [{"ItemDef": B + "SimpleGun"}]}}]}})
    p.set_data("PlayerHubState", d)
    assert wr.gear_has_contents(p, "Chest") is True


def test_gear_swap_with_empty_pockets(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    _empty_pockets(p)
    before = p.data("PlayerHubState")["PlayerState"]
    wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"), rng=random.Random(2))
    after = p.data("PlayerHubState")["PlayerState"]
    for key in before:
        if key != "Wearables":
            assert after[key] == before[key], key
    assert len(after["Wearables"]) == 1
    chest = after["Wearables"][0]
    assert (chest["Slot"], chest["GloveHand"]) == ("Chest", before["Wearables"][0]["GloveHand"])
    obj = chest["State"]["Objects"]
    assert len(obj) == 1 and obj[0]["ItemDef"] == B + "Item/ScoutRig" and obj[0]["Components"] == []
    assert chest["State"]["GridSize"] == [3, 3]
    assert wr.get_gear(p, "Chest") == B + "Item/ScoutRig"


def test_gear_added_and_removed(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("PlayerHubState")
    wr.set_gear(p, "Belt", item(cat, "Item/Belt_Tac_Rookie"))
    wearables = p.data("PlayerHubState")["PlayerState"]["Wearables"]
    assert [w["Slot"] for w in wearables] == ["Chest", "Belt"]
    assert wearables[0] == before["PlayerState"]["Wearables"][0]
    assert wearables[1]["State"]["GridSize"] == [4, 2]
    wr.set_gear(p, "Belt", None)
    assert p.data("PlayerHubState") == before
    assert p.dirty() == set()


def test_gear_wrong_slot_rejected(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    with pytest.raises(ValueError):
        wr.set_gear(p, "Head", item(cat, "Item/Belt_Tac_Rookie"))
    with pytest.raises(ValueError):
        wr.set_gear(p, "Gloves", item(cat, "Item/Gloves_Camo_7"))
    assert p.dirty() == set()


def test_null_player_state(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("PlayerHubState")
    d["PlayerState"] = None
    p.set_data("PlayerHubState", d)
    assert wr.gear_state_present(p) is False
    assert wr.get_gear(p, "Chest") is None
    with pytest.raises(ValueError):
        wr.set_gear(p, "Head", item(cat, "SosigHeadwear_HardHat"))
    assert p.data("PlayerHubState") == d


def test_gear_swap_keeps_unknown_state_fields(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    _empty_pockets(p)
    d = p.data("PlayerHubState")
    chest = d["PlayerState"]["Wearables"][0]
    chest["State"]["FutureField"] = {"x": 1}
    chest["State"]["Version"] = 3
    chest["Extra"] = "kept"
    p.set_data("PlayerHubState", d)
    wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))
    got = p.data("PlayerHubState")["PlayerState"]["Wearables"][0]
    assert got["Extra"] == "kept"
    assert got["State"]["FutureField"] == {"x": 1} and got["State"]["Version"] == 3
    assert got["State"]["Objects"][0]["ItemDef"] == B + "Item/ScoutRig"
    assert got["State"]["Affixments"] == [] and got["State"]["GridSize"] == [3, 3]


@pytest.mark.parametrize("change", ["second_object", "affixment"])
def test_extra_objects_or_affixments_block_change(fixture_profile, cat, change):
    p = Profile.load(fixture_profile)
    _empty_pockets(p)
    d = p.data("PlayerHubState")
    state = d["PlayerState"]["Wearables"][0]["State"]
    if change == "second_object":
        state["Objects"].append({"ItemDef": B + "SimpleGun", "Components": []})
    else:
        state["Affixments"].append({"Parent": 0, "Child": 1})
    p.set_data("PlayerHubState", d)
    with pytest.raises(wr.GearNotEmptyError):
        wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))


def test_gear_and_scan_write_round_trip(profile_copy, cat):
    from h3vr2save.model import scans as sc
    p = Profile.load(profile_copy)
    _empty_pockets(p)
    p.write(profile_copy)
    base = profile_copy / "footlong.base"
    before = {f.name: f.read_bytes() for f in base.iterdir()}
    p = Profile.load(profile_copy)
    state_before = p.data("PlayerHubState")["PlayerState"]
    wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))
    sc.scan_all(p, cat)
    written = p.write(profile_copy)
    assert sorted(f.name for f in written) == ["PlayerHubState.json.gz", "ScanData.json.gz"]
    for f in base.iterdir():
        if f.name not in ("PlayerHubState.json.gz", "ScanData.json.gz"):
            assert f.read_bytes() == before[f.name], f.name
    q = Profile.load(profile_copy)
    state_after = q.data("PlayerHubState")["PlayerState"]
    assert {k: v for k, v in state_after.items() if k != "Wearables"} == \
        {k: v for k, v in state_before.items() if k != "Wearables"}
    assert wr.get_gear(q, "Chest") == B + "Item/ScoutRig"
    assert set(sc.get_scanned(q)) >= {s.id for s in cat.scannables}


# --- fix round 1: what counts as "holds something" ---------------------------------------------

def _workpack_components(fixture_profile):
    """The Components of the SosigBackpack_WorkPack stored in the fixture Inventory: a real grid
    (GridStorage0.items[].contents.Objects[].ItemDef)."""
    inv = Profile.load(fixture_profile).data("Inventory")
    found = []

    def walk(v):
        if isinstance(v, dict):
            if "WorkPack" in str(v.get("ItemDef", "")):
                found.append(v["Components"])
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(inv)
    assert found and any(c.get("Id") == "GridStorage0" for c in found[0])
    return found[0]


def _chest_components(p, components):
    _empty_pockets(p)
    d = p.data("PlayerHubState")
    d["PlayerState"]["Wearables"][0]["State"]["Objects"][0]["Components"] = components
    p.set_data("PlayerHubState", d)


def test_real_grid_shape_blocks_change(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    _chest_components(p, _workpack_components(fixture_profile))
    assert wr.gear_has_contents(p, "Chest") is True
    with pytest.raises(wr.GearNotEmptyError):
        wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))


@pytest.mark.parametrize("state", [
    {"gridSize": [3, 3], "items": ["extref://footlong.base/SimpleGun"]},       # bare ref string
    {"gridSize": [3, 3], "items": [{"item": "extref://footlong.base/SimpleGun"}]},
    {"gridSize": [3, 3], "items": [{"item": "SimpleGun"}]},                     # not a ref, still an entry
    {"contents": {"Objects": [{}]}},                                            # an object without ItemDef
    {"contents": {"Something": 1}},                                             # unknown contents shape
])
def test_unknown_contents_shapes_block_change(fixture_profile, cat, state):
    p = Profile.load(fixture_profile)
    _chest_components(p, [{"Id": "GridStorage0", "State": state}])
    assert wr.gear_has_contents(p, "Chest") is True
    with pytest.raises(wr.GearNotEmptyError):
        wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))


@pytest.mark.parametrize("state", [
    {"gridSize": [3, 3], "items": [], "Version": 0},
    {"contents": None, "harness": True},
    {"contents": {"Objects": [], "Affixments": [], "GridSize": [1, 1], "Version": 0}},
])
def test_empty_containers_allow_change(fixture_profile, cat, state):
    p = Profile.load(fixture_profile)
    _chest_components(p, [{"Id": "Pocket", "State": state}])
    assert wr.gear_has_contents(p, "Chest") is False
    wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))
    assert wr.get_gear(p, "Chest") == B + "Item/ScoutRig"


def test_cosmetic_unreadable_entry_keeps_unknown_state_fields(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("Cosmetics")
    d["EquippedCosmetics"][1]["State"]["Objects"] = []
    d["EquippedCosmetics"][1]["State"]["FutureField"] = 5
    p.set_data("Cosmetics", d)
    wr.set_cosmetic(p, "Outfit", item(cat, "Outfit Security"))
    state = p.data("Cosmetics")["EquippedCosmetics"][1]["State"]
    assert state["FutureField"] == 5
    assert state["Objects"][0]["ItemDef"] == B + "Outfit Security"


@pytest.mark.parametrize("state", [
    {"contents": {"Objects": [], "Affixments": [{"Parent": 0, "Child": 1}], "GridSize": [1, 1],
                  "Version": 0}},
    {"gridSize": [3, 3], "items": {"Objects": [], "Affixments": [{"Parent": 0, "Child": 1}]}},
    {"contents": {"Objects": [], "Affixments": "unreadable"}},
])
def test_container_with_affixments_counts_as_holding(fixture_profile, cat, state):
    """Fail safe: an empty Objects list with any Affixments left is not an empty container."""
    p = Profile.load(fixture_profile)
    _chest_components(p, [{"Id": "Pocket", "State": state}])
    assert wr.gear_has_contents(p, "Chest") is True
    with pytest.raises(wr.GearNotEmptyError):
        wr.set_gear(p, "Chest", item(cat, "Item/ScoutRig"))
