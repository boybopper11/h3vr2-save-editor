"""Build the save editor's item catalog from game data.

    python tools/build_catalog.py <footlong.base.hdog> <gameVersion> <out.json>

Build-time only. Run it in an environment with UnityPy (the h3vr2mod venv). The app never imports
this file or gamedata.py. The output holds IDs, names, folder paths, flags, footprints and bounds
centres only; no game art. See docs/research.md ("Item kinds", "Catalog contract").
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gamedata import GameData, load_core  # noqa: E402

NS = "Footlong.Content."
PREFIX = "extref://footlong.base/"
FOLDER_PREFIX = PREFIX + "ItemSpawnerFolder/"
FLAG_PREFIX = PREFIX + "FacilityFlag/"

WO_BACKPACK = 4096
WO_SECCARD = 4194304
KINDS = ("keycard", "capsule", "firearm", "magazine", "ammo", "attachment", "container", "wearable", "other")
RULE_CLASSES = ("ItemPowerupDef", "ItemFirearmDef", "ItemRoundContainerDef", "ItemRoundDef",
                "ItemAttachmentDef", "ItemResourceContainerDef", "ItemLootContainerDef",
                "ItemWearableDef", "ItemSosigWearableDef", "ItemWorkOrderMetadataDef",
                "ItemSpawnerDef", "ItemStorableDef", "ItemSpawnerFolder", "FacilityFlagDef",
                "BaseUpgradeDef")

# docs/research.md "Item kinds" expected counts (older OBB, ~20261116): (all ItemDefs, storable).
EXPECTED_KINDS = {
    "keycard": (9, 9), "capsule": (9, 9), "firearm": (54, 54), "magazine": (43, 43),
    "ammo": (136, 136), "attachment": (111, 111), "container": (27, 11),
    "wearable": (142, 105), "other": (314, 202),
}


def kind_matches(P: set[str], wo: int, ref_id: str) -> list[str]:
    """Every kind rule 1-8 that matches; the item's kind is the first, or 'other'."""
    wearable = NS + "ItemWearableDef" in P or NS + "ItemSosigWearableDef" in P
    rules = [
        ("keycard", bool(wo & WO_SECCARD) or ref_id.rsplit("/", 1)[-1].startswith("SecCard_")),
        ("capsule", NS + "ItemPowerupDef" in P),
        ("firearm", NS + "ItemFirearmDef" in P),
        ("magazine", NS + "ItemRoundContainerDef" in P),
        ("ammo", NS + "ItemRoundDef" in P),
        ("attachment", NS + "ItemAttachmentDef" in P),
        ("container", NS + "ItemResourceContainerDef" in P or NS + "ItemLootContainerDef" in P
         or (bool(wo & WO_BACKPACK) and not wearable)),
        ("wearable", wearable),
    ]
    return [k for k, hit in rules if hit]


# Developer placeholder flags in the game data that no BaseUpgradeDef drives; never shipped.
SKIP_FLAGS = {FLAG_PREFIX + "BaseUpgrade/ExampleFlag"}


def classify_flag(key: str, npc_flags: set[str] | frozenset[str] = frozenset()) -> tuple[str, str] | None:
    """(group, last segment) for flags the editor shows, or None for flags it leaves out.

    npc_flags are the flags a trapped-NPC rescue sets (trapped_npc_flags); those that are not
    merchants form the "NPC" group (today only CannedMeat: 1 = not rescued, 2 = in the hub)."""
    if key in SKIP_FLAGS or not key.startswith(FLAG_PREFIX):
        return None
    rest = key[len(FLAG_PREFIX):]
    if rest.startswith("BaseUpgrade/"):
        return "BaseUpgrade", rest[len("BaseUpgrade/"):]
    if rest.startswith("LevelUnlock_"):
        return "LevelUnlock", rest[len("LevelUnlock_"):]
    # Hub merchants: each hub Store's StoreDef.facilityFlag (1 = locked, 2 = found/unlocked).
    m = re.fullmatch(r"FoundMerchant_\d+_(\w+)", rest)
    if m:
        return "Merchant", m.group(1)
    # Facility loadouts: each FacilityLoadout.unlockFlag (0 = locked, 1 = unlocked).
    m = re.fullmatch(r"LoadoutUnlock_\d+_(\w+)", rest)
    if m:
        return "Loadout", m.group(1)
    if key in npc_flags:
        return "NPC", rest.rsplit("/", 1)[-1]
    return None


# (definition class, field holding the flag it uses). A flag only does something in the game if one of
# these points at it; HomeApartment, StoreB/StoreC and the Infected Reach level flag are referenced by
# nothing in the data or the hub/home/store scenes (checked 2026-12-04), so they stay out of the editor.
FLAG_USERS = [(NS + "BaseUpgradeDef", "_flag"), ("FacilityLevel", "unlockFlag"),
              (NS + "StoreDef", "facilityFlag"), ("FacilityLoadout", "unlockFlag")]


TRAPPED_NPC = "LevelLayoutModifierTrappedNPC"


def trapped_npc_flags(g: GameData) -> set[str]:
    """Flags set by rescuing a trapped NPC: LevelLayoutModifierTrappedNPC entries in a
    FacilityLevel's serialized references (CannedMeat in Bunker 3, and the hub merchants)."""
    out = set()
    for pid in g.of_class("FacilityLevel"):
        for entry in (g.trees[pid].get("references") or {}).get("RefIds") or []:
            if (entry.get("type") or {}).get("class") != TRAPPED_NPC:
                continue
            ref = ((entry.get("data") or {}).get("flag") or {}).get("_refId", "")
            if ref:
                out.add(ref)
    return out


def flags_in_use(g: GameData) -> set[str]:
    """Every flag ref id that a base upgrade, level, store, loadout or trapped-NPC rescue points at."""
    used = trapped_npc_flags(g)
    for script, field in FLAG_USERS:
        for pid in g.of_class(script):
            ref = (g.trees[pid].get(field) or {}).get("_refId", "")
            if ref:
                used.add(ref)
    return used


# ItemWearableDef.slot (enum ItemWearableDef.Slot); the save stores the slot by name.
WEAR_SLOTS = ("Head", "Face", "Chest", "Belt", "Backpack", "Ears", "Gloves", "Outfit")

# Items the editor must never offer. The preorder gloves are remapped to the paid
# footlong.preorder_meta module (its manifest's RefIdRemaps, which load_core cannot see).
EXCLUDED_ITEMS = {PREFIX + "Item/Gloves_SausageLeather_Preorder"}


TEST_SCANNABLE_SET = PREFIX + "ScannableSet/Test Set"


def scannables(g: GameData) -> list[dict]:
    """[{id, label}] for every ScannableDef except test entries (members of ScannableSet/Test Set,
    or a name starting with "Test "), sorted by label. Infected and the Greydogs are on no
    WienRpedia page but are real enemies the game records scans of, so they are included."""
    test = set()
    for pid in g.of_class(NS + "ScannableSetDef"):
        t = g.trees[pid]
        if (t.get("RefId") or {}).get("_refId", "") == TEST_SCANNABLE_SET:
            test.update(r.get("_refId", "") for r in t.get("scannables") or [])
    out = []
    for pid in g.of_class(NS + "ScannableDef"):
        t = g.trees[pid]
        ref = (t.get("RefId") or {}).get("_refId", "")
        name = ref.rsplit("/", 1)[-1]
        if not ref or ref in test or name.startswith("Test ") or (t.get("m_Name") or "").startswith("Test "):
            continue
        out.append({"id": ref, "label": t.get("displayName") or humanize(name)})
    out.sort(key=lambda s: (s["label"].casefold(), s["id"]))
    return out


def humanize(name: str) -> str:
    name = name.replace("_", " ")
    name = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Za-z])", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def _props(g: GameData, pid: int) -> dict[str, dict]:
    out = {}
    for p in g.trees[pid].get("_propertiesList", []):
        c = g.cls.get(p["m_PathID"])
        if c is not None and c not in out:
            out[c] = g.trees[p["m_PathID"]]
    return out


def build(g: GameData, game_version: str) -> tuple[dict, list[str]]:
    report: list[str] = []
    present = set(g.cls.values())
    missing = [c for c in RULE_CLASSES if NS + c not in present]
    report.append("rule classes missing from data: " + (", ".join(missing) if missing else "none"))

    # Folders: keyed by ref-id path after ItemSpawnerFolder/. Root (empty name) is left out.
    folder_labels = {}
    for pid in g.of_class(NS + "ItemSpawnerFolder"):
        t = g.trees[pid]
        ref = t["RefId"]["_refId"]
        if ref.startswith(FOLDER_PREFIX) and ref != FOLDER_PREFIX + "Root":
            folder_labels[ref[len(FOLDER_PREFIX):]] = t.get("_name") or ref.rsplit("/", 1)[-1]

    items, all_kinds, storable_kinds, overlaps = [], Counter(), Counter(), []
    n_item_defs = 0
    for pid in g.of_class(NS + "ItemDef"):
        n_item_defs += 1
        t = g.trees[pid]
        ref_id = t["RefId"]["_refId"]
        P = _props(g, pid)
        wo_def = P.get(NS + "ItemWorkOrderMetadataDef")
        wo = int(wo_def.get("_category", 0)) if wo_def else 0
        matches = kind_matches(set(P), wo, ref_id)
        if len(matches) > 1:
            overlaps.append(f"{ref_id}: {matches}")
        kind = matches[0] if matches else "other"
        spawner = P.get(NS + "ItemSpawnerDef")
        storable = P.get(NS + "ItemStorableDef")
        all_kinds[kind] += 1
        if storable is not None:
            storable_kinds[kind] += 1
        if spawner is None and storable is None:
            continue
        if ref_id in EXCLUDED_ITEMS:
            report.append(f"excluded {ref_id}")
            continue
        wear_slot = None
        wearable_def = P.get(NS + "ItemWearableDef")
        if wearable_def is not None:
            slot = wearable_def.get("slot")
            if isinstance(slot, int) and 0 <= slot < len(WEAR_SLOTS):
                wear_slot = WEAR_SLOTS[slot]
            else:
                report.append(f"WARNING {ref_id}: unknown wearable slot {slot!r}")
        key = g.key_of(pid) or ref_id[len(PREFIX):]
        name = (spawner.get("_itemName") or "").strip() if spawner else ""
        folders = []
        if spawner:
            for f in spawner.get("_folders", []):
                ref = f.get("_refId", "")
                if ref.startswith(FOLDER_PREFIX):
                    folders.append(ref[len(FOLDER_PREFIX):])
                elif ref:
                    report.append(f"WARNING {ref_id}: folder outside ItemSpawnerFolder: {ref}")
        bounds = t.get("_bounds", {}).get("m_Center")
        items.append({
            "id": ref_id,
            "name": name or humanize(key.rsplit("/", 1)[-1] or t.get("m_Name", "")),
            "kind": kind,
            "folders": folders,
            "hidden": bool(spawner and spawner.get("_isHidden")),
            "footprint": [storable["gridSize"]["x"], storable["gridSize"]["y"]] if storable else None,
            "spawnable": spawner is not None,
            "storable": storable is not None,
            "boundsCenter": [round(bounds[a], 6) for a in "xyz"] if bounds else None,
            "wearSlot": wear_slot,
        })
    items.sort(key=lambda i: i["id"])

    # Flags: BaseUpgrade/*, LevelUnlock_*, FoundMerchant_*, LoadoutUnlock_* and trapped-NPC flags only,
    # minus SKIP_FLAGS and flags nothing uses.
    upgrade_for = {}
    for pid in g.of_class(NS + "BaseUpgradeDef"):
        t = g.trees[pid]
        upgrade_for[t.get("_flag", {}).get("_refId", "")] = t.get("m_Name", "")
    # A loadout flag is labelled with its loadout's display name (the flag key misspells
    # "Maintence"; the loadout shows "Maintenance").
    loadout_for = {}
    for pid in g.of_class("FacilityLoadout"):
        t = g.trees[pid]
        flag = t.get("unlockFlag", {}).get("_refId", "")
        if flag and t.get("displayName"):
            loadout_for[flag] = t["displayName"]
    flags = []
    used = flags_in_use(g)
    npc = trapped_npc_flags(g)
    for pid in g.of_class(NS + "FacilityFlagDef"):
        t = g.trees[pid]
        key = t["RefId"]["_refId"]
        classified = classify_flag(key, npc)
        if classified is None or key not in used:
            continue
        group, last = classified
        flags.append({
            "key": key, "group": group,
            "min": int(t["_minValue"]), "max": int(t["_maxValue"]), "initial": int(t["_initialValue"]),
            "label": loadout_for.get(key) or humanize(upgrade_for.get(key) or last),
        })
    flags.sort(key=lambda f: (f["group"], f["key"]))

    # Report.
    spawnable = sum(1 for i in items if i["spawnable"])
    storable_n = sum(1 for i in items if i["storable"])
    report.append(f"ItemDefs {n_item_defs}; catalog items {len(items)} "
                  f"(spawnable {spawnable}, storable {storable_n}, "
                  f"storable-only {sum(1 for i in items if not i['spawnable'])}); "
                  f"folders {len(folder_labels)}; flags {len(flags)}")
    wear = Counter(i["wearSlot"] for i in items if i["wearSlot"])
    report.append("wearSlot: " + ", ".join(f"{s} {wear[s]}" for s in WEAR_SLOTS))
    scans = scannables(g)
    report.append(f"scannables {len(scans)}; NPC flags: "
                  + (", ".join(f["key"] for f in flags if f["group"] == "NPC") or "none"))
    report.append("items matching more than one kind rule: " + (str(len(overlaps)) if overlaps else "none"))
    report.extend("  " + o for o in overlaps)
    report.append("kind counts vs docs/research.md (all ItemDefs | storable ItemDefs):")
    drift = False
    for k in KINDS:
        ea, es = EXPECTED_KINDS[k]
        a, s = all_kinds[k], storable_kinds[k]
        mark = "" if (a, s) == (ea, es) else "   <-- drift"
        drift |= bool(mark)
        report.append(f"  {k:<10} {a:>4} (expected {ea:>4}, {a - ea:+d}) | "
                      f"{s:>4} (expected {es:>4}, {s - es:+d}){mark}")
    report.append("kind counts: " + ("DRIFT from the research table (newer game data?)" if drift
                                     else "match the research table"))
    if spawnable < 628:
        report.append(f"WARNING: only {spawnable} spawnable items (expected 628 or more)")

    catalog = {"gameVersion": game_version, "folderLabels": dict(sorted(folder_labels.items())),
               "items": items, "flags": flags, "scannables": scans}
    return catalog, report


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    hdog, version, out = argv[1], argv[2], Path(argv[3])
    catalog, report = build(load_core(hdog), version)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(catalog, indent=1, ensure_ascii=False) + "\n"
    out.write_text(text, encoding="utf-8", newline="\n")
    print("\n".join(report))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
