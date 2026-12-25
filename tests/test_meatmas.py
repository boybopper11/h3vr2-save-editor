from pathlib import Path

from h3vr2save.catalog import Catalog
from h3vr2save.model.inventory import add_item, can_add
from h3vr2save.model.profile import Profile
from h3vr2save.model.wearables import get_cosmetic, set_cosmetic


def test_meatmas_catalog_and_save_entries(fixture_profile):
    root = Path(__file__).resolve().parents[1] / "catalog"
    old = Catalog.load(root / "20261204F.json")
    new = Catalog.load(root / "20261221A.json")
    added = [item for item in new.items if old.by_id(item.id) is None]
    assert len(new.items) == len({item.id for item in new.items}) == 772
    assert len(added) == 21 and sum(item.spawnable for item in added) == 15
    assert sum(item.wear_slot == "Gloves" for item in added) == 5
    assert new.name_for("extref://footlong.base/CoachGun12g") == "Coach Gun 12ga Short"
    assert new.by_id("extref://footlong.base/SPAS12InstructionPlate") is None
    assert any(scan.id.endswith("/Scannable_Sosig_Greydog_Heavy") for scan in new.scannables)
    assert new.flags == old.flags
    for item in added:
        assert can_add(item) and not item.hidden
        profile = Profile.load(fixture_profile)
        inventory = profile.data("Inventory")
        inventory["InventoryPages"][0]["items"] = []
        profile.set_data("Inventory", inventory)
        page, _ = add_item(profile, item)
        entry = profile.data("Inventory")["InventoryPages"][page]["items"][-1]
        assert entry["rectSize"] == list(item.footprint)
        assert entry["contents"]["Objects"][0]["ItemDef"] == item.id
        if item.wear_slot:
            set_cosmetic(profile, "Gloves", item)
            assert get_cosmetic(profile, "Gloves") == item.id
