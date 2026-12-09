"""Pure logic of the build-time catalog builder. Needs neither UnityPy nor game data."""
import importlib.util
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).parent.parent / "tools"


@pytest.fixture
def bc(monkeypatch):
    # gamedata imports UnityPy only inside load_core, so loading the module is safe here.
    # monkeypatch restores sys.path; the modules this loads are removed from sys.modules after.
    monkeypatch.syspath_prepend(str(TOOLS))
    try:
        spec = importlib.util.spec_from_file_location("build_catalog", TOOLS / "build_catalog.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield mod
    finally:
        for name in ("gamedata", "build_catalog"):
            monkeypatch.delitem(sys.modules, name, raising=False)
            sys.modules.pop(name, None)


NS = "Footlong.Content."
REF = "extref://footlong.base/Item/Thing"


def test_kind_matches_each_rule(bc):
    assert bc.kind_matches(set(), bc.WO_SECCARD, REF) == ["keycard"]
    assert bc.kind_matches(set(), 0, "extref://footlong.base/SecCard_L0") == ["keycard"]
    assert bc.kind_matches({NS + "ItemPowerupDef"}, 0, REF) == ["capsule"]
    assert bc.kind_matches({NS + "ItemFirearmDef"}, 0, REF) == ["firearm"]
    assert bc.kind_matches({NS + "ItemRoundContainerDef"}, 0, REF) == ["magazine"]
    assert bc.kind_matches({NS + "ItemRoundDef"}, 0, REF) == ["ammo"]
    assert bc.kind_matches({NS + "ItemAttachmentDef"}, 0, REF) == ["attachment"]
    assert bc.kind_matches({NS + "ItemLootContainerDef"}, 0, REF) == ["container"]
    assert bc.kind_matches({NS + "ItemResourceContainerDef"}, 0, REF) == ["container"]
    assert bc.kind_matches({NS + "ItemSosigWearableDef"}, 0, REF) == ["wearable"]
    assert bc.kind_matches({NS + "ItemStorableDef"}, 0, REF) == []


def test_kind_matches_backpack_rule(bc):
    # A backpack bit makes a container, unless the item is also a wearable.
    assert bc.kind_matches(set(), bc.WO_BACKPACK, REF) == ["container"]
    assert bc.kind_matches({NS + "ItemWearableDef"}, bc.WO_BACKPACK, REF) == ["wearable"]


def test_kind_matches_order_is_rule_order(bc):
    # The builder takes the first match; the list keeps the research.md rule order.
    P = {NS + "ItemWearableDef", NS + "ItemFirearmDef", NS + "ItemPowerupDef"}
    assert bc.kind_matches(P, bc.WO_SECCARD, REF) == ["keycard", "capsule", "firearm", "wearable"]


@pytest.mark.parametrize("raw,label", [
    ("StoreDiscount", "Store Discount"),
    ("Bunker_3_Warehouses", "Bunker 3 Warehouses"),
    ("Bunker3Warehouses", "Bunker 3 Warehouses"),
    ("ScopeX2", "Scope X2"),  # no split between a capital and a digit
    ("  a__b ", "a b"),
])
def test_humanize(bc, raw, label):
    assert bc.humanize(raw) == label


def test_flags_in_use(bc):
    """Only flags a definition points at are real: placeholders (HomeApartment, StoreB, the
    Infected Reach level flag) are referenced by nothing and must not reach the catalog."""
    fp = "extref://footlong.base/FacilityFlag/"
    ref = lambda name: {"_refId": fp + name}
    g = bc.GameData(keys={}, cls={
        1: NS + "BaseUpgradeDef", 2: "Footlong.FacilityLevel", 3: "Footlong.FacilityLevel",
        4: NS + "StoreDef", 5: NS + "StoreDef", 6: "Footlong.FacilityLoadout", 7: "Footlong.FacilityLoadout",
        8: NS + "FacilityFlagDef"}, trees={
        1: {"_flag": ref("BaseUpgrade/MeatCapacity")},
        2: {"unlockFlag": ref("LevelUnlock_Bunker_2_Offices")},
        3: {"unlockFlag": {"_refId": ""}},                      # Infected Reach: no flag at all
        4: {"facilityFlag": ref("FoundMerchant_0_StarterMeat")},
        5: {"facilityFlag": {"_refId": ""}},                    # Festive Meat: no flag
        6: {"unlockFlag": ref("LoadoutUnlock_2_Sentry")},
        7: {"unlockFlag": {"_refId": ""}},                      # Scavenger: always available
        8: {"RefId": ref("BaseUpgrade/HomeApartment")}})        # a flag def is not a use of itself
    assert bc.flags_in_use(g) == {fp + "BaseUpgrade/MeatCapacity", fp + "LevelUnlock_Bunker_2_Offices",
                                  fp + "FoundMerchant_0_StarterMeat", fp + "LoadoutUnlock_2_Sentry"}


def test_classify_flag(bc):
    fp = "extref://footlong.base/FacilityFlag/"
    assert bc.classify_flag(fp + "BaseUpgrade/StoreA") == ("BaseUpgrade", "StoreA")
    assert bc.classify_flag(fp + "LevelUnlock_Bunker_2_Offices") == ("LevelUnlock", "Bunker_2_Offices")
    assert bc.classify_flag(fp + "CheatA") is None
    assert bc.classify_flag("extref://footlong.base/Other/BaseUpgrade/X") is None
    assert bc.classify_flag(fp + "BaseUpgrade/ExampleFlag") is None  # developer placeholder
    # hub merchants: FoundMerchant_<n>_<Name>, 1 = locked, 2 = found (hub Store components)
    assert bc.classify_flag(fp + "FoundMerchant_0_StarterMeat") == ("Merchant", "StarterMeat")
    assert bc.classify_flag(fp + "FoundMerchant_3_HoardingMeat") == ("Merchant", "HoardingMeat")
    assert bc.classify_flag(fp + "FoundMerchantX") is None
    # facility loadouts: LoadoutUnlock_<n>_<Name>, 0 = locked, 1 = unlocked
    assert bc.classify_flag(fp + "LoadoutUnlock_2_Sentry") == ("Loadout", "Sentry")
    assert bc.classify_flag(fp + "LoadoutUnlock_1_Maintence") == ("Loadout", "Maintence")
    # every loadout in the campaign menu, including Noisemaker (nothing in the game grants it)
    assert bc.classify_flag(fp + "LoadoutUnlock_3_Noisemaker") == ("Loadout", "Noisemaker")


FP = "extref://footlong.base/FacilityFlag/"


def _trapped(flag: str) -> dict:
    return {"type": {"class": "LevelLayoutModifierTrappedNPC", "ns": "Footlong", "asm": "Footlong"},
            "data": {"flag": {"_refId": FP + flag}, "probability": 0.25}}


def test_trapped_npc_flags(bc):
    """LevelLayoutModifierTrappedNPC entries in a FacilityLevel's serialized references name the
    flag the rescue sets (Canned Meat, and the merchants)."""
    g = bc.GameData(keys={}, cls={1: "Footlong.FacilityLevel", 2: "Footlong.FacilityLevel",
                                  3: "Footlong.FacilityLevel"}, trees={
        1: {"references": {"RefIds": [_trapped("CannedMeat"),
                                      {"type": {"class": "LevelLayoutModifierBonusExtract"},
                                       "data": {"flag": {"_refId": FP + "NotAnNpc"}}}]}},
        2: {"references": {"RefIds": [_trapped("FoundMerchant_2_FashionMeat")]}},
        3: {"unlockFlag": {"_refId": ""}}})                      # no references at all
    assert bc.trapped_npc_flags(g) == {FP + "CannedMeat", FP + "FoundMerchant_2_FashionMeat"}


def test_flags_in_use_covers_trapped_npcs(bc):
    g = bc.GameData(keys={}, cls={1: "Footlong.FacilityLevel"}, trees={
        1: {"unlockFlag": {"_refId": ""}, "references": {"RefIds": [_trapped("CannedMeat")]}}})
    assert bc.flags_in_use(g) == {FP + "CannedMeat"}


def test_classify_flag_npc(bc):
    npc = {FP + "CannedMeat", FP + "FoundMerchant_2_FashionMeat"}
    assert bc.classify_flag(FP + "CannedMeat", npc) == ("NPC", "CannedMeat")
    # merchants rescued the same way stay in the Merchant group
    assert bc.classify_flag(FP + "FoundMerchant_2_FashionMeat", npc) == ("Merchant", "FashionMeat")
    assert bc.classify_flag(FP + "CannedMeat") is None             # not trapped: unknown flag
    assert bc.classify_flag(FP + "CheatA", npc) is None


def _item_tree(ref: str, *props: int) -> dict:
    return {"RefId": {"_refId": ref}, "_propertiesList": [{"m_PathID": p} for p in props]}


def test_build_wear_slots_scannables_npc(bc):
    """End to end on synthetic game data: wearSlot per item, scannables from WikiPage refs
    (sets expanded, test scannables left out), the NPC flag group, and the preorder gloves
    left out by id."""
    I = "extref://footlong.base/Item/"
    S = "extref://footlong.base/Scannable/"
    storable = {"gridSize": {"x": 1, "y": 1}}
    cls = {
        10: NS + "ItemDef", 11: NS + "ItemWearableDef", 12: NS + "ItemStorableDef",
        20: NS + "ItemDef", 21: NS + "ItemWearableDef",
        30: NS + "ItemDef", 31: NS + "ItemSosigWearableDef",
        40: NS + "ItemDef", 41: NS + "ItemWearableDef",
        50: NS + "ItemDef", 51: NS + "ItemWearableDef",
        60: NS + "ScannableDef", 61: NS + "ScannableDef", 62: NS + "ScannableDef", 63: NS + "ScannableDef",
        64: NS + "ScannableSetDef", 65: "Footlong.VendOS.WienRpedia.WikiPage",
        66: "Footlong.VendOS.WienRpedia.WikiPage",
        67: NS + "ScannableDef", 68: NS + "ScannableDef", 69: NS + "ScannableSetDef",
        80: NS + "ItemDef", 81: NS + "ItemSpawnerDef",
        70: "Footlong.FacilityLevel", 71: NS + "FacilityFlagDef", 72: NS + "FacilityFlagDef",
    }
    trees = {
        10: _item_tree(I + "Gloves_Camo_7", 11, 12), 11: {"slot": 6}, 12: storable,
        20: _item_tree(I + "UtilityRig", 21, 12), 21: {"slot": 2},
        30: _item_tree(I + "SosigHat", 31, 12), 31: {},
        40: _item_tree(I + "Gloves_SausageLeather_Preorder", 41, 12), 41: {"slot": 6},
        50: _item_tree(I + "Weird", 51, 12), 51: {"slot": 99},
        60: {"RefId": {"_refId": S + "B"}, "displayName": "Bravo"},
        61: {"RefId": {"_refId": S + "A"}, "displayName": "Alpha"},
        62: {"RefId": {"_refId": S + "Guard"}, "displayName": "SoSec Guard"},
        63: {"RefId": {"_refId": S + "Test Scannable 1"}, "displayName": "Test"},
        64: {"RefId": {"_refId": "extref://footlong.base/ScannableSet/SoSec"},
             "scannables": [{"_refId": S + "Guard"}]},
        65: {"_scannables": [{"_refId": S + "B"}, {"_refId": "extref://footlong.base/ScannableSet/SoSec"}]},
        66: {"_scannables": [{"_refId": S + "A"}, {"_refId": S + "B"}]},
        67: {"RefId": {"_refId": S + "Scannable_Sosig_Infected"}, "displayName": "Infected"},  # on no page
        68: {"RefId": {"_refId": S + "Dummy"}, "displayName": "Dummy"},
        69: {"RefId": {"_refId": "extref://footlong.base/ScannableSet/Test Set"},
             "scannables": [{"_refId": S + "Dummy"}]},
        80: _item_tree(I + "Named_Thing", 81, 12), 81: {"_itemName": "Named_Thing Kept"},
        70: {"unlockFlag": {"_refId": ""}, "references": {"RefIds": [_trapped("CannedMeat")]}},
        71: {"RefId": {"_refId": FP + "CannedMeat"}, "_initialValue": 1, "_minValue": 1, "_maxValue": 2},
        72: {"RefId": {"_refId": FP + "HomeApartment"}, "_initialValue": 0, "_minValue": 0, "_maxValue": 1},
    }
    catalog, report = bc.build(bc.GameData(keys={}, cls=cls, trees=trees), "T")
    slots = {i["id"].rsplit("/", 1)[-1]: i["wearSlot"] for i in catalog["items"]}
    assert slots == {"Gloves_Camo_7": "Gloves", "UtilityRig": "Chest", "SosigHat": None, "Weird": None,
                     "Named_Thing": None}
    names = {i["id"].rsplit("/", 1)[-1]: i["name"] for i in catalog["items"]}
    assert names["Gloves_Camo_7"] == "Gloves Camo 7"          # no spawner name: humanized key
    assert names["Named_Thing"] == "Named_Thing Kept"         # a spawner name is kept as is
    assert list(catalog["items"][0])[-1] == "wearSlot"                     # appended last
    assert any("Weird" in line and "slot" in line for line in report)       # unknown slot reported
    # every ScannableDef except Test Set members and "Test ..." names, used by a page or not
    assert catalog["scannables"] == [{"id": S + "A", "label": "Alpha"}, {"id": S + "B", "label": "Bravo"},
                                     {"id": S + "Scannable_Sosig_Infected", "label": "Infected"},
                                     {"id": S + "Guard", "label": "SoSec Guard"}]
    assert list(catalog)[-1] == "scannables"
    assert catalog["flags"] == [{"key": FP + "CannedMeat", "group": "NPC", "min": 1, "max": 2,
                                 "initial": 1, "label": "Canned Meat"}]


def test_wear_slot_names(bc):
    assert bc.WEAR_SLOTS == ("Head", "Face", "Chest", "Belt", "Backpack", "Ears", "Gloves", "Outfit")
