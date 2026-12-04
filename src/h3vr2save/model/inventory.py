"""Storage inventory (Inventory.json.gz): listing what is stored and adding catalog items.

Layout (docs/research.md, Step 3): Data = {InventoryPages: [{gridSize, items, Version}],
DumpQueue}. Each page item is a SavedItem wrapper {contents: CompoundObjectState, rectMin,
rectSize, position, rotation}; the stored objects are contents.Objects[]. Containers hold more
items in their Components: grid storages as State.items (wrappers with their own rect, relative to
that container's grid) and pockets as State.contents (a bare CompoundObjectState, no rect).

Adding is limited to ADDABLE_KINDS until an in-game test confirms the game accepts other kinds.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..catalog import Catalog, CatalogItem
from .profile import Profile

NAME = "Inventory"
CELL = 0.1  # metres per grid cell on the player inventory pages (research.md, Step 3)
IDENTITY = [0.0, 0.0, 0.0, 1.0]

# Item kinds that may be added; widened only after an in-game test (Task 10).
ADDABLE_KINDS: set[str] = {"capsule"}


class NoRoomError(Exception):
    """No free rectangle big enough for the item on the page(s) tried."""


class UnreadableInventoryError(ValueError):
    """The storage data (or an item's place in it) cannot be read, so nothing is added: a new
    item could otherwise land on top of an item whose cells are unknown."""


@dataclass
class InvEntry:
    item_id: str
    name: str
    page: int
    rect_min: tuple[int, int]
    rect_size: tuple[int, int]
    children: list[InvEntry] = field(default_factory=list)
    placed: bool = True  # False when the saved rect cannot be read (rects are then (0, 0))


def _pair(v) -> tuple[int, int] | None:
    """(a, b) for a saved [a, b] of two integers, else None."""
    if (isinstance(v, (list, tuple)) and len(v) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) for x in v)):
        return v[0], v[1]
    return None


def _list(v) -> list:
    return v if isinstance(v, list) else []


def inventory_pages(p: Profile) -> list:
    """The saved InventoryPages list; [] when the save has no Inventory or it is not a list.
    Entries are as saved (they may not be dicts)."""
    if NAME not in p.names():
        return []
    data = p.data(NAME)
    return _list(data.get("InventoryPages") if isinstance(data, dict) else None)


def grid_size(page) -> tuple[int, int]:
    """A page's (width, height) in cells; (0, 0) when it cannot be read."""
    g = _pair(page.get("gridSize")) if isinstance(page, dict) else None
    return g if g is not None and g[0] >= 0 and g[1] >= 0 else (0, 0)


def is_unopened_page(page) -> bool:
    """True for a page saved with gridSize exactly [0, 0] and an empty items list. The game
    writes such pages (seen in-game at Inventory Capacity 5: 6 pages, one of them 0x0),
    apparently for a page not opened yet. A page whose size cannot be read is not one of
    these. Nothing is ever added to it: no item fits a 0x0 grid."""
    return (isinstance(page, dict) and _pair(page.get("gridSize")) == (0, 0)
            and page.get("items") == [])


def page_items(page) -> list:
    return _list(page.get("items")) if isinstance(page, dict) else []


def _entry(cat: Catalog, objects, page: int, rect_min, rect_size,
           placed: bool = True) -> InvEntry | None:
    objects = [o for o in _list(objects) if isinstance(o, dict)]
    if not objects:
        return None
    item_id = objects[0].get("ItemDef", "")
    item_id = item_id if isinstance(item_id, str) else ""
    return InvEntry(item_id=item_id, name=cat.name_for(item_id), page=page,
                    rect_min=tuple(rect_min), rect_size=tuple(rect_size),
                    children=_children(cat, objects, page), placed=placed)


def _from_wrapper(cat: Catalog, wrapper: dict, page: int) -> InvEntry | None:
    contents = wrapper.get("contents")
    contents = contents if isinstance(contents, dict) else {}
    rect_min, rect_size = _pair(wrapper.get("rectMin")), _pair(wrapper.get("rectSize"))
    if rect_min is None or rect_size is None:
        return _entry(cat, contents.get("Objects"), page, (0, 0), (0, 0), placed=False)
    return _entry(cat, contents.get("Objects"), page, rect_min, rect_size)


def _children(cat: Catalog, objects: list, page: int) -> list[InvEntry]:
    out: list[InvEntry] = []
    for obj in objects:
        for comp in _list(obj.get("Components")):
            state = comp.get("State") if isinstance(comp, dict) else None
            if not isinstance(state, dict):
                continue
            for wrapper in _list(state.get("items")):
                if isinstance(wrapper, dict) and (e := _from_wrapper(cat, wrapper, page)):
                    out.append(e)
            contents = state.get("contents")
            if isinstance(contents, dict):
                # pocket: no rect in the save; (0, 0)/(0, 0) marks "not in a grid"
                if e := _entry(cat, contents.get("Objects"), page, (0, 0), (0, 0)):
                    out.append(e)
    return out


def list_inventory(p: Profile, cat: Catalog) -> list[InvEntry]:
    """Top-level stored items of every page, in save order, each with nested contents as
    children. Children carry their top-level item's page; a grid child's rect is relative to its
    container's grid, and a pocket child's rect is (0, 0)/(0, 0). Parts of the data that are not
    in the expected shape are skipped; an item whose rect cannot be read is listed with
    placed=False."""
    entries: list[InvEntry] = []
    for page, pg in enumerate(inventory_pages(p)):
        for wrapper in page_items(pg):
            if isinstance(wrapper, dict) and (e := _from_wrapper(cat, wrapper, page)):
                entries.append(e)
    return entries


def can_add(item: CatalogItem) -> bool:
    return item.storable and item.footprint is not None and item.kind in ADDABLE_KINDS


def _first_fit(pg, w: int, h: int) -> tuple[int, int] | None:
    """Top-left first free spot, or None. Raises UnreadableInventoryError when the page's grid
    or any item's place on it cannot be read (its cells would be unknown)."""
    grid = _pair(pg.get("gridSize")) if isinstance(pg, dict) else None
    items = pg.get("items") if isinstance(pg, dict) else None
    if grid is None or not isinstance(items, list):
        raise UnreadableInventoryError("the page cannot be read")
    gw, gh = grid
    taken: set[tuple[int, int]] = set()
    for it in items:
        rect_min = _pair(it.get("rectMin")) if isinstance(it, dict) else None
        rect_size = _pair(it.get("rectSize")) if isinstance(it, dict) else None
        if rect_min is None or rect_size is None:
            raise UnreadableInventoryError("an item's place cannot be read")
        (x0, y0), (rw, rh) = rect_min, rect_size
        taken.update((x, y) for x in range(x0, x0 + max(rw, 1)) for y in range(y0, y0 + max(rh, 1)))
    for y in range(gh - h + 1):  # top-left first: rows outer, columns inner
        for x in range(gw - w + 1):
            if all((x + i, y + j) not in taken for i in range(w) for j in range(h)):
                return x, y
    return None


def _position(grid: list, rect_min: tuple[int, int], size: tuple[int, int],
              bounds_center) -> list[float]:
    """Cell centre minus the item's bounds centre (identity rotation), research.md Step 3."""
    cx = CELL * (rect_min[0] + size[0] / 2 - grid[0] / 2)
    cy = CELL * (rect_min[1] + size[1] / 2 - grid[1] / 2)
    bx, by, bz = bounds_center if bounds_center is not None else (0.0, 0.0, 0.0)
    return [float(cx - bx), float(cy - by), float(0.0 - bz)]


def add_item(p: Profile, item: CatalogItem, page: int | None = None, *,
             rng: random.Random | None = None) -> tuple[int, tuple[int, int]]:
    """Store one new item at the first free spot (top-left first; page 0, then 1, ... unless a
    page is given). Returns (page, rectMin). Raises ValueError if can_add(item) is False,
    IndexError for a page that does not exist, NoRoomError when nothing fits, and
    UnreadableInventoryError (a ValueError) when the storage data cannot be read or nothing fits
    on the pages that can; the profile is then unchanged. A page holding an item whose place
    cannot be read is never added to. The item is placed unrotated: rectSize = footprint,
    identity rotation. DumpQueue is left as it is."""
    if not can_add(item):
        raise ValueError(f"{item.id} ({item.kind}) cannot be added to the inventory")
    data = p.data(NAME)
    pages = data.get("InventoryPages") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        raise UnreadableInventoryError("The storage data in this save cannot be read, so "
                                       "nothing can be added to it.")
    if page is not None and not 0 <= page < len(pages):
        raise IndexError(f"no inventory page {page}")
    w, h = (int(v) for v in item.footprint)
    unreadable: list[int] = []
    for n in ([page] if page is not None else range(len(pages))):
        pg = pages[n]
        try:
            spot = _first_fit(pg, w, h)
        except UnreadableInventoryError:
            unreadable.append(n)
            continue
        if spot is None:
            continue
        rng = rng or random.Random()
        pg["items"].append({
            "contents": {
                "Objects": [{
                    "ItemDef": item.id,
                    "Transform": {"Position": [0.0, 0.0, 0.0], "Rotation": list(IDENTITY)},
                    "InstanceSeed": rng.randint(-2**31, 2**31 - 1),
                    "Components": [],
                }],
                "Affixments": [],
                "GridSize": [w, h],
                "Version": 0,
            },
            "rectMin": [spot[0], spot[1]],
            "rectSize": [w, h],
            "position": _position(pg["gridSize"], spot, (w, h), item.bounds_center),
            "rotation": list(IDENTITY),
        })
        p.set_data(NAME, data)
        return n, spot
    if unreadable:
        raise UnreadableInventoryError(
            f"No room for {item.name} ({w}x{h}) on the pages that can be read. Page "
            + ", ".join(str(n + 1) for n in unreadable)
            + " holds an item whose place cannot be read, so nothing is added there: the new "
            "item could land on top of it.")
    raise NoRoomError(f"no room for {item.name} ({w}x{h})"
                      + (f" on page {page}" if page is not None else ""))
