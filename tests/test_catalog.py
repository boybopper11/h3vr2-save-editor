import ast
import json
from pathlib import Path

import pytest

from h3vr2save.catalog import (EXCLUDED_ITEMS, ITEMS, NO_FOLDER, WEAR_SLOTS, Catalog, CatalogItem,
                               CatalogScannable, pick_catalog)

FIXTURE = Path(__file__).parent / "fixtures" / "catalog_small.json"
COACH = "extref://footlong.base/CoachGun12g"
KINDS = {"capsule", "keycard", "ammo", "magazine", "firearm", "container", "wearable", "attachment", "other"}


@pytest.fixture
def cat():
    return Catalog.load(FIXTURE)


def names(items):
    return [i.name for i in items]


def test_load(cat):
    assert cat.game_version == "20261119E"
    assert len(cat.items) == 15
    coach = cat.by_id(COACH)
    assert isinstance(coach, CatalogItem)
    assert coach.name == "Coach Gun 12ga"
    assert coach.folders == ["Firearms/Shotgun/BreakActionShotgun"]
    assert coach.footprint == (4, 2)
    assert coach.kind == "firearm"
    assert coach.bounds_center == (0.0, -0.0331, 0.0184)
    assert cat.by_id("extref://footlong.base/Item/Squoin_1").bounds_center is None
    assert cat.by_id("extref://footlong.base/NotReal") is None
    assert {i.kind for i in cat.items} <= KINDS


def test_tree_groups_by_folder(cat):
    t = cat.tree(spawnable_only=False, show_hidden=False)
    assert "Coach Gun 12ga" in names(t["Firearms"]["Shotgun"]["BreakActionShotgun"][ITEMS])


def test_tree_mixed_folder_holds_items_and_subfolders(cat):
    pistol = cat.tree(spawnable_only=False, show_hidden=True)["Firearms"]["Pistol"]
    assert names(pistol[ITEMS]) == ["Simple Gun"]
    assert names(pistol["MachinePistol"][ITEMS]) == ["Škorpion vz. 61"]


def test_tree_item_in_several_folders(cat):
    t = cat.tree(spawnable_only=False, show_hidden=False)
    assert "M9 Bayonet" in names(t["Attachments"]["Bayonet"][ITEMS])
    assert "M9 Bayonet" in names(t["MeleeWeapons"]["Bayonet"][ITEMS])


def test_tree_no_folder_node(cat):
    t = cat.tree(spawnable_only=False, show_hidden=True)
    assert set(names(t[NO_FOLDER][ITEMS])) == {"SecCard L0", "Squoin_1"}


def test_hidden_filtered(cat):
    hidden = cat.tree(spawnable_only=False, show_hidden=False)
    assert "SecCard L0" not in names(hidden[NO_FOLDER][ITEMS])
    shown = cat.tree(spawnable_only=False, show_hidden=True)
    assert "SecCard L0" in names(shown[NO_FOLDER][ITEMS])


def test_spawnable_only_prunes_empty_nodes(cat):
    t = cat.tree(spawnable_only=True, show_hidden=False)
    assert NO_FOLDER not in t  # keycard hidden, Squoin not spawnable
    t = cat.tree(spawnable_only=True, show_hidden=True)
    assert names(t[NO_FOLDER][ITEMS]) == ["SecCard L0"]
    assert ITEMS not in t["Firearms"]  # no items directly under Firearms


def test_search_case_insensitive(cat):
    assert names(cat.search("coach")) == ["Coach Gun 12ga"]
    assert names(cat.search("COACHGUN12")) == ["Coach Gun 12ga"]  # matches id too
    assert len(cat.search("bayonet")) == 1
    assert cat.search("zzz") == []


def test_unknown_ids_kept(cat):
    assert cat.name_for("extref://footlong.base/NotReal") == "NotReal (unknown)"
    assert cat.name_for("extref://footlong.base/Item/Gone") == "Gone (unknown)"
    assert cat.name_for(COACH) == "Coach Gun 12ga"


def test_folder_label(cat):
    assert cat.folder_label("Firearms/Shotgun/BreakActionShotgun") == "Break Action Shotgun"
    assert cat.folder_label("Props/Unlabelled") == "Unlabelled"


def test_flags(cat):
    keys = [f.key for f in cat.flags]
    assert "extref://footlong.base/FacilityFlag/BaseUpgrade/StoreA" in keys
    meat = cat.flags[0]
    assert (meat.group, meat.min, meat.max, meat.initial, meat.label) == (
        "BaseUpgrade", 0, 10, 0, "Meat Capacity")
    assert {f.group for f in cat.flags} == {"BaseUpgrade", "LevelUnlock", "Merchant", "Loadout", "NPC"}
    sentry = next(f for f in cat.flags if f.key.endswith("LoadoutUnlock_2_Sentry"))
    assert (sentry.group, sentry.min, sentry.max, sentry.initial, sentry.label) == (
        "Loadout", 0, 1, 0, "Sentry")
    starter = next(f for f in cat.flags if f.key.endswith("FoundMerchant_0_StarterMeat"))
    assert (starter.group, starter.min, starter.max, starter.initial, starter.label) == (
        "Merchant", 1, 2, 1, "Starter Meat")


def _catalog(tmp_path, items=(), flags=()) -> Catalog:
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"gameVersion": "x", "folderLabels": {}, "items": list(items),
                             "flags": list(flags)}))
    return Catalog.load(p)


def test_flag_schema_optional_fields(tmp_path):
    # The brief's schema: max may be null, min and initial may be absent.
    c = _catalog(tmp_path, flags=[{"key": "k", "group": "LevelUnlock", "max": None, "label": "L"}])
    f = c.flags[0]
    assert (f.key, f.group, f.min, f.max, f.initial, f.label) == ("k", "LevelUnlock", None, None, None, "L")


def test_tree_ignores_empty_path_segments(tmp_path):
    item = {"id": "extref://footlong.base/A", "name": "A",
            "folders": ["Firearms//Pistol/", "Firearms/Pistol", "/"]}
    t = _catalog(tmp_path, items=[item]).tree(spawnable_only=False, show_hidden=True)
    assert names(t["Firearms"]["Pistol"][ITEMS]) == ["A"]
    assert names(t[NO_FOLDER][ITEMS]) == ["A"]
    assert ITEMS not in t and ITEMS not in t["Firearms"]


def _write(dir_: Path, stem: str) -> Path:
    p = dir_ / f"{stem}.json"
    p.write_text(json.dumps({"gameVersion": stem, "folderLabels": {}, "items": [], "flags": []}))
    return p


def test_pick_catalog_fallback(tmp_path):
    a = _write(tmp_path, "20261119E")
    b = _write(tmp_path, "20270101A")
    assert pick_catalog(tmp_path, "20261119E") == a
    assert pick_catalog(tmp_path, "zzz") == b
    assert pick_catalog(tmp_path, None) == b


def test_pick_catalog_ignores_stray_json(tmp_path):
    a = _write(tmp_path, "20261119E")
    (tmp_path / "schema.json").write_text("{}")  # sorts after the digits, but is not a catalog
    assert pick_catalog(tmp_path, None) == a
    assert pick_catalog(tmp_path, "schema") == a
    (tmp_path / "schema.json").unlink()
    (tmp_path / "other.json").write_text("{}")
    assert pick_catalog(tmp_path, None) == a


def test_pick_catalog_empty_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        pick_catalog(tmp_path, "20261119E")
    (tmp_path / "schema.json").write_text("{}")
    with pytest.raises(FileNotFoundError):
        pick_catalog(tmp_path, None)


BANNED_IMPORTS = {"UnityPy", "gamedata", "tools", "build_catalog"}


def banned_imports(source: str) -> set[str]:
    """Top-level module names imported by source that the app package must not use."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        found |= {n.split(".")[0] for n in names} & BANNED_IMPORTS
    return found


def test_import_guard_itself():
    assert banned_imports("import functools, itertools\nfrom functools import partial\n") == set()
    assert banned_imports("x = 'UnityPy tools.gamedata'\n") == set()
    assert banned_imports("import UnityPy\n") == {"UnityPy"}
    assert banned_imports("from tools.gamedata import load_core\n") == {"tools"}
    assert banned_imports("def f():\n    import gamedata\n") == {"gamedata"}


def test_app_does_not_import_build_tools():
    src = Path(__file__).parent.parent / "src" / "h3vr2save"
    for path in src.rglob("*.py"):
        assert banned_imports(path.read_text(encoding="utf-8")) == set(), path


def test_wear_slot(cat):
    assert cat.by_id("extref://footlong.base/Shooting Gloves").wear_slot == "Gloves"
    assert cat.by_id("extref://footlong.base/Item/UtilityRig").wear_slot == "Chest"
    assert cat.by_id(COACH).wear_slot is None
    assert {i.wear_slot for i in cat.items} <= set(WEAR_SLOTS) | {None}


def test_scannables(cat):
    assert cat.scannables[0] == CatalogScannable(
        id="extref://footlong.base/Scannable/Scannable_Facility_AlarmButton", label="Alarm Button")
    assert [s.label for s in cat.scannables] == ["Alarm Button", "Extruder", "SoSec Guard", "Tesla Weenie"]


def test_npc_flag(cat):
    canned = next(f for f in cat.flags if f.group == "NPC")
    assert (canned.key, canned.min, canned.max, canned.initial, canned.label) == (
        "extref://footlong.base/FacilityFlag/CannedMeat", 1, 2, 1, "Canned Meat")


def test_old_schema_has_no_wear_slots_or_scannables(tmp_path):
    c = _catalog(tmp_path, items=[{"id": "extref://footlong.base/A", "name": "A"}])
    assert c.items[0].wear_slot is None
    assert c.scannables == []


def test_excluded_items_dropped_on_load(tmp_path):
    preorder = "extref://footlong.base/Item/Gloves_SausageLeather_Preorder"
    assert preorder in EXCLUDED_ITEMS
    c = _catalog(tmp_path, items=[{"id": preorder, "name": "P", "wearSlot": "Gloves"},
                                  {"id": "extref://footlong.base/A", "name": "A"}])
    assert [i.id for i in c.items] == ["extref://footlong.base/A"]
    assert c.by_id(preorder) is None


SHIPPED = Path(__file__).parent.parent / "catalog"


@pytest.mark.parametrize("version", ["20261119E", "20261124C", "20261203K", "20261203O"])
def test_shipped_catalogs(version):
    """The regenerated catalogs: wear slots, real scannables, no preorder gloves, and (K, O)
    the Canned Meat switch."""
    raw = json.loads((SHIPPED / f"{version}.json").read_text(encoding="utf-8"))
    assert all("wearSlot" in i for i in raw["items"])
    assert not any("Gloves_SausageLeather_Preorder" in i["id"] for i in raw["items"])
    c = Catalog.load(SHIPPED / f"{version}.json")
    gloves = [i for i in c.items if i.wear_slot == "Gloves"]
    assert len(gloves) >= 40
    assert any(i.wear_slot == "Outfit" for i in c.items)
    ids = {s.id for s in c.scannables}
    assert "extref://footlong.base/Scannable/Scannable_Sosig_SoSecGuard" in ids   # through a ScannableSet
    assert not any("Test" in s.id for s in c.scannables)
    for name in ("Scannable_Sosig_Infected", "Scannable_Sosig_Greydog", "Scannable_Sosig_Greydog_Fast"):
        assert "extref://footlong.base/Scannable/" + name in ids
    assert c.by_id("extref://footlong.base/Item/Gloves_Camo_7").name == "Gloves Camo 7"
    npc = [f for f in c.flags if f.group == "NPC"]
    if version in ("20261203K", "20261203O"):
        assert [(f.key, f.min, f.max, f.initial, f.label) for f in npc] == [
            ("extref://footlong.base/FacilityFlag/CannedMeat", 1, 2, 1, "Canned Meat")]
    assert all(f.group == "Merchant" for f in c.flags if "FoundMerchant_" in f.key)
