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
