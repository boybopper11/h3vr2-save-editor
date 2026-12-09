"""What the player wears: cosmetics (Cosmetics.json.gz) and worn gear (PlayerHubState.json.gz).

Both files hold a list of slot entries in one shape (as the game writes them):
{"Slot", "GloveHand", "State": {"Objects": [{"ItemDef", "Transform", "InstanceSeed", "Components"}],
"Affixments", "GridSize", "Version"}}.

Cosmetics: Data = {"EquippedCosmetics": [entry...]} with slots Gloves and Outfit. Choosing an item
replaces Objects[0].ItemDef and keeps everything else; a missing entry is created.

Worn gear: Data = {"PlayerState": {..., "Wearables": [entry...], ...}} with slots Head..Ears.
PlayerState may be null (no hub state saved yet): then nothing can be changed. Only "Wearables"
is ever written; health, pockets, held items and status effects are left as saved. Rigs, belts and
backpacks carry pockets and grids in their Components; a slot whose item holds anything there
cannot be changed (GearNotEmptyError), so nothing the player owns is lost.
"""
from __future__ import annotations

import random

from ..catalog import EXCLUDED_ITEMS, CatalogItem
from .profile import Profile

COSMETICS = "Cosmetics"
HUB = "PlayerHubState"

COSMETIC_SLOTS = ("Gloves", "Outfit")
GEAR_SLOTS = ("Head", "Face", "Chest", "Belt", "Backpack", "Ears")

# GloveHand of a newly created entry, as the game saved it (fixture: Gloves "Right", the outfit
# and the chest rig "Left").
_NEW_HAND = {"Gloves": "Right"}
_DEFAULT_HAND = "Left"
IDENTITY = [0.0, 0.0, 0.0, 1.0]


class GearNotEmptyError(Exception):
    """The worn item in this slot holds items in its pockets or grids; empty them in-game first."""

    def __init__(self, slot: str):
        super().__init__(f"The {slot} item still holds items. Empty its pockets in the game first.")
        self.slot = slot


def _entries(container, key: str) -> list | None:
    v = container.get(key) if isinstance(container, dict) else None
    return v if isinstance(v, list) else None


def _find(entries: list, slot: str) -> int | None:
    for n, e in enumerate(entries):
        if isinstance(e, dict) and e.get("Slot") == slot:
            return n
    return None


def _item_def(entry) -> str | None:
    state = entry.get("State") if isinstance(entry, dict) else None
    objects = state.get("Objects") if isinstance(state, dict) else None
    if isinstance(objects, list) and objects and isinstance(objects[0], dict):
        v = objects[0].get("ItemDef")
        return v if isinstance(v, str) and v else None
    return None


def _check_item(slot: str, item: CatalogItem) -> None:
    if item.id in EXCLUDED_ITEMS:
        raise ValueError(f"{item.name} cannot be offered")
    if item.wear_slot != slot:
        raise ValueError(f"{item.name} is not worn in the {slot} slot")


def _footprint(item: CatalogItem) -> list[int]:
    return [int(v) for v in item.footprint] if item.footprint is not None else [1, 1]


def _new_state(item: CatalogItem, rng: random.Random | None) -> dict:
    rng = rng or random.Random()
    return {
        "Objects": [{
            "ItemDef": item.id,
            "Transform": {"Position": [0.0, 0.0, 0.0], "Rotation": list(IDENTITY)},
            "InstanceSeed": rng.randint(-2**31, 2**31 - 1),
            "Components": [],
        }],
        "Affixments": [],
        "GridSize": _footprint(item),
        "Version": 0,
    }


def _replace_item(entry: dict, item: CatalogItem, rng: random.Random | None) -> None:
    """Put a fresh object for item in entry's State, in place: only Objects, Affixments and
    GridSize change; Version and unknown State fields are kept. A State that is not an object
    is replaced whole."""
    new = _new_state(item, rng)
    old = entry.get("State")
    if not isinstance(old, dict):
        entry["State"] = new
        return
    for key in ("Objects", "Affixments", "GridSize"):
        old[key] = new[key]


def _new_entry(slot: str, item: CatalogItem, rng: random.Random | None) -> dict:
    return {"Slot": slot, "GloveHand": _NEW_HAND.get(slot, _DEFAULT_HAND), "State": _new_state(item, rng)}


# --- cosmetics ---------------------------------------------------------------------------------

def _cosmetic_slot(slot: str) -> None:
    if slot not in COSMETIC_SLOTS:
        raise ValueError(f"{slot!r} is not a cosmetic slot")


def get_cosmetic(p: Profile, slot: str) -> str | None:
    """The item worn in a cosmetic slot, or None when the save has none there."""
    _cosmetic_slot(slot)
    if COSMETICS not in p.names():
        return None
    entries = _entries(p.data(COSMETICS), "EquippedCosmetics") or []
    n = _find(entries, slot)
    return None if n is None else _item_def(entries[n])


def set_cosmetic(p: Profile, slot: str, item: CatalogItem, *, rng: random.Random | None = None) -> None:
    """Wear item in a cosmetic slot. An existing entry keeps every field but Objects[0].ItemDef;
    a missing entry is added in the shape the game saves. Raises ValueError for the wrong slot,
    an excluded item, or a Cosmetics file that cannot be read."""
    _cosmetic_slot(slot)
    _check_item(slot, item)
    if COSMETICS not in p.names():
        raise ValueError("This save has no cosmetics file")
    data = p.data(COSMETICS)
    if not isinstance(data, dict):
        raise ValueError("The cosmetics data in this save cannot be read")
    entries = data.get("EquippedCosmetics")
    if entries is None:
        entries = data["EquippedCosmetics"] = []
    if not isinstance(entries, list):
        raise ValueError("The cosmetics data in this save cannot be read")
    n = _find(entries, slot)
    if n is None:
        entries.append(_new_entry(slot, item, rng))
    elif _item_def(entries[n]) is not None:
        entries[n]["State"]["Objects"][0]["ItemDef"] = item.id
    else:
        _replace_item(entries[n], item, rng)  # an entry with no readable item: give it one
    p.set_data(COSMETICS, data)


# --- worn gear ---------------------------------------------------------------------------------

def _gear_slot(slot: str) -> None:
    if slot not in GEAR_SLOTS:
        raise ValueError(f"{slot!r} is not a gear slot")


def _player_state(p: Profile) -> tuple[dict, dict] | None:
    """(Data, PlayerState) when the hub state is saved and its Wearables can be read, else None."""
    if HUB not in p.names():
        return None
    data = p.data(HUB)
    state = data.get("PlayerState") if isinstance(data, dict) else None
    if not isinstance(state, dict) or _entries(state, "Wearables") is None:
        return None
    return data, state


def gear_state_present(p: Profile) -> bool:
    """False when the save has no hub player state (missing file or PlayerState null)."""
    return _player_state(p) is not None


def get_gear(p: Profile, slot: str) -> str | None:
    _gear_slot(slot)
    found = _player_state(p)
    if found is None:
        return None
    entries = found[1]["Wearables"]
    n = _find(entries, slot)
    return None if n is None else _item_def(entries[n])


REF_PREFIX = "extref://"


def _empty_container(value) -> bool:
    """An empty pocket or grid: null, [], {}, or a CompoundObjectState whose Objects is empty and
    which has no Affixments (missing, null or [])."""
    if value is None or value == [] or value == {}:
        return True
    return isinstance(value, dict) and value.get("Objects", 0) == [] and \
        value.get("Affixments") in (None, []) and not any(
        _holds_item(v) for k, v in value.items() if k != "Objects")


def _holds_item(value) -> bool:
    """Fail safe: True if value holds (a) a dict with an ItemDef key, (b) any `items` or `contents`
    that is not an empty container, or (c) any "extref://" string (a bare item reference)."""
    if isinstance(value, str):
        return value.startswith(REF_PREFIX)
    if isinstance(value, dict):
        if "ItemDef" in value:
            return True
        for key in ("items", "contents"):
            if key in value and not _empty_container(value[key]):
                return True
        return any(_holds_item(v) for v in value.values())
    if isinstance(value, list):
        return any(_holds_item(v) for v in value)
    return False


def _entry_has_contents(entry) -> bool:
    """True if the worn object carries an item anywhere in its Components (pocket contents, grid
    items, or any shape not seen yet), if the entry holds more than one object or any affixment,
    or if it cannot be read: fail closed."""
    state = entry.get("State") if isinstance(entry, dict) else None
    objects = state.get("Objects") if isinstance(state, dict) else None
    if not isinstance(objects, list) or len(objects) > 1 or state.get("Affixments") not in (None, []):
        return True
    for obj in objects:
        if not isinstance(obj, dict):
            return True
        if _holds_item(obj.get("Components")):
            return True
    return False


def gear_has_contents(p: Profile, slot: str) -> bool:
    _gear_slot(slot)
    found = _player_state(p)
    if found is None:
        return False
    entries = found[1]["Wearables"]
    n = _find(entries, slot)
    return n is not None and _entry_has_contents(entries[n])


def set_gear(p: Profile, slot: str, item: CatalogItem | None, *, rng: random.Random | None = None) -> None:
    """Wear item in a gear slot, or take the slot's item off with None. New gear starts with empty
    Components and GridSize = its footprint. An existing entry keeps its Slot, GloveHand, place in
    the list and every other field; only its State's Objects, Affixments and GridSize are replaced.
    Raises GearNotEmptyError when the current item holds anything, and ValueError for the wrong
    slot or when the save has no hub player state. Only Wearables is written."""
    _gear_slot(slot)
    if item is not None:
        _check_item(slot, item)
    found = _player_state(p)
    if found is None:
        raise ValueError("This save has no worn gear to edit yet (no hub player state)")
    data, state = found
    entries = state["Wearables"]
    n = _find(entries, slot)
    current = None if n is None else _item_def(entries[n])
    if item is not None and current == item.id:
        return
    if item is None and n is None:
        return
    if n is not None and _entry_has_contents(entries[n]):
        raise GearNotEmptyError(slot)
    if item is None:
        del entries[n]
    elif n is None:
        entries.append(_new_entry(slot, item, rng))
    else:
        _replace_item(entries[n], item, rng)
    p.set_data(HUB, data)
