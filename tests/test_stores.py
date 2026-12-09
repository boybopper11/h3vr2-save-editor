"""Store stock (Stores.json): listing boxes, editing a price or an item."""
import copy
from pathlib import Path

import pytest

from h3vr2save.catalog import Catalog
from h3vr2save.model import stores as st
from h3vr2save.model.profile import Profile

CATALOG = Path(__file__).parent / "fixtures" / "catalog_small.json"
B = "extref://footlong.base/"
STARTER = B + "Store/Store_Starter"


@pytest.fixture
def cat():
    return Catalog.load(CATALOG)


def test_list_boxes(fixture_profile):
    boxes = st.list_boxes(Profile.load(fixture_profile))
    assert len(boxes) == 12
    assert boxes[0] == st.StoreBox(store=STARTER, index=0, item=B + "Item/MapR", section="basics", price=350)
    assert boxes[11] == st.StoreBox(store=STARTER, index=11, item=B + "USAS12_DrumMagazine",
                                    section="supershotgun", price=308)


def test_set_price_changes_only_that_box(fixture_profile):
    p = Profile.load(fixture_profile)
    before = p.data("Stores")
    st.set_box_price(p, STARTER, 1, 0)
    expected = copy.deepcopy(before)
    expected["storeStates"][STARTER]["boxes"][1]["price"] = 0
    assert p.data("Stores") == expected
    st.set_box_price(p, STARTER, 1, st.INT_MAX)
    assert st.list_boxes(p)[1].price == st.INT_MAX


@pytest.mark.parametrize("bad", [-1, st.INT_MAX + 1, 1.5, True, "5"])
def test_bad_price_rejected(fixture_profile, bad):
    p = Profile.load(fixture_profile)
    with pytest.raises(ValueError):
        st.set_box_price(p, STARTER, 0, bad)
    assert p.dirty() == set()


def test_unknown_store_or_box(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    with pytest.raises(KeyError):
        st.set_box_price(p, B + "Store/Nope", 0, 1)
    with pytest.raises(IndexError):
        st.set_box_price(p, STARTER, 12, 1)
    with pytest.raises(IndexError):
        st.set_box_item(p, STARTER, -1, cat.by_id(B + "SimpleGun"))


def test_set_item_changes_only_that_box(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    before = p.data("Stores")
    st.set_box_item(p, STARTER, 4, cat.by_id(B + "Item/ScoutRig"))
    expected = copy.deepcopy(before)
    expected["storeStates"][STARTER]["boxes"][4]["item"] = B + "Item/ScoutRig"
    assert p.data("Stores") == expected


def test_item_must_be_storable(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    gun = cat.by_id(B + "SimpleGun")
    gun.storable = False
    with pytest.raises(ValueError):
        st.set_box_item(p, STARTER, 0, gun)
    assert p.dirty() == set()


def test_write_round_trip(profile_copy):
    p = Profile.load(profile_copy)
    st.set_box_price(p, STARTER, 0, 1)
    p.write(profile_copy)
    assert st.list_boxes(Profile.load(profile_copy))[0].price == 1


def _without(profile_copy, name):
    (profile_copy / "footlong.base" / f"{name}.json.gz").unlink()
    return Profile.load(profile_copy)


def test_missing_stores_file(profile_copy, cat):
    p = _without(profile_copy, "Stores")
    assert st.list_boxes(p) == []
    with pytest.raises(ValueError, match="no store data"):
        st.set_box_price(p, STARTER, 0, 1)
    with pytest.raises(ValueError, match="no store data"):
        st.set_box_item(p, STARTER, 0, cat.by_id(B + "SimpleGun"))
