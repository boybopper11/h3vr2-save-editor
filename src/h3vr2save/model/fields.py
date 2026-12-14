"""Typed accessors for the editable profile files (economy, XP, unlocks, flags)."""
from __future__ import annotations

from dataclasses import dataclass

from ..catalog import EXCLUDED_ITEMS, Catalog
from ..levels import XP_LIMIT, level_for_xp
from .profile import Profile

INT_MAX = 2_147_483_647


def _check_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an integer")
    if not 0 <= value <= INT_MAX:
        raise ValueError(f"{what} must be between 0 and {INT_MAX}")
    return value


@dataclass
class Economy:
    money: int
    meat: int
    metal: int
    mustard: int


_ECONOMY_KEYS = (("Money", "money"), ("Meat", "meat"), ("Metal", "metal"), ("Mustard", "mustard"))


def get_economy(p: Profile) -> Economy:
    d = p.data("Economy")
    return Economy(**{attr: d[key] for key, attr in _ECONOMY_KEYS})


def set_economy(p: Profile, e: Economy) -> None:
    values = {key: _check_int(getattr(e, attr), key) for key, attr in _ECONOMY_KEYS}
    d = p.data("Economy")
    d.update(values)
    p.set_data("Economy", d)


def set_economy_value(p: Profile, attr: str, value: int) -> None:
    """Set one economy field ("money", "meat", "metal" or "mustard"), leaving the others exactly
    as saved (even a value set_economy would refuse)."""
    keys = {a: k for k, a in _ECONOMY_KEYS}
    if attr not in keys:
        raise ValueError(f"unknown economy field {attr!r}")
    _check_int(value, keys[attr])
    d = p.data("Economy")
    d[keys[attr]] = value
    p.set_data("Economy", d)


def get_xp(p: Profile) -> int:
    return p.data("Experience")["Experience"]


def set_xp(p: Profile, xp: int) -> None:
    _check_int(xp, "Experience")
    if xp >= XP_LIMIT:
        # The game computes xp << 2 in int32; from 2**29 that wraps and the level is garbage.
        raise ValueError(f"Experience must be below {XP_LIMIT}")
    d = p.data("Experience")
    d["Experience"] = xp
    p.set_data("Experience", d)


def get_level(p: Profile) -> int | None:
    """The level the game derives from the saved XP, or None if the XP is outside 0..XP_LIMIT-1."""
    xp = get_xp(p)
    if isinstance(xp, bool) or not isinstance(xp, int) or not 0 <= xp < XP_LIMIT:
        return None
    return level_for_xp(xp)


def get_unlocks(p: Profile) -> list[str]:
    return list(p.data("VendOS")["UploadedItems"])


def set_unlocks(p: Profile, ids: list[str]) -> list[str]:
    """Set the VendO spawner unlock list, keeping first-seen order.

    Ids go in as given, including ones no shipped catalog knows. A catalog cannot tell a mod's
    custom item, an item added by a newer game build, and a mistyped id apart, so refusing unknown
    ids would break mods and break the editor on the first game update that adds an item. Instead
    the caller can ask `not_in_catalog` which ids this build has no data for and say so.

    The one id never added is a paid preorder glove, which `catalog.EXCLUDED_ITEMS` lists. Those
    are returned and left out, unless the save already had them: an entry the game wrote itself is
    never removed, so no save loses data. Returns the ids that were refused.
    """
    if isinstance(ids, (str, bytes)) or not isinstance(ids, (list, tuple)):
        raise ValueError("unlock ids must be a list of strings")
    for i in ids:
        if not isinstance(i, str) or not i:
            raise ValueError("unlock ids must be non-empty strings")
    unique = list(dict.fromkeys(ids))  # keeps first-seen order
    d = p.data("VendOS")
    current = d.get("UploadedItems")
    already = set(current) if isinstance(current, list) else set()
    refused = [i for i in unique if i in EXCLUDED_ITEMS and i not in already]
    if refused:
        unique = [i for i in unique if i not in set(refused)]
    d["UploadedItems"] = unique
    p.set_data("VendOS", d)
    return refused


def not_in_catalog(ids: list[str], catalog: Catalog) -> list[str]:
    """The ids this build's item data has no entry for: a mod's own items, items from a newer
    game build, or a mistyped id. For a note in the UI; nothing is refused on this basis."""
    return [i for i in dict.fromkeys(ids) if catalog.by_id(i) is None]


def get_flags(p: Profile) -> dict[str, int]:
    return dict(p.data("Flags")["Flags"])


def set_flag(p: Profile, key: str, value: int) -> None:
    if not isinstance(key, str) or not key:
        raise ValueError("flag key must be a non-empty string")
    _check_int(value, key)
    d = p.data("Flags")
    d["Flags"][key] = value  # written as given, 0 included; keys are never deleted
    p.set_data("Flags", d)
