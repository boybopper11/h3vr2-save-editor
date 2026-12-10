"""Storage inventory (Inventory.json.gz): listing what is stored and adding catalog items.

Layout (docs/research.md, Step 3): Data = {InventoryPages: [{gridSize, items, Version}],
DumpQueue}. Each page item is a SavedItem wrapper {contents: CompoundObjectState, rectMin,
rectSize, position, rotation}; the stored objects are contents.Objects[]. Containers hold more
items in their Components: grid storages as State.items (wrappers with their own rect, relative to
that container's grid) and pockets as State.contents (a bare CompoundObjectState, no rect).

Any storable item with a footprint may be added (as the Venture edition allows), except the paid
preorder gloves. Only capsules are confirmed to load in the game; other kinds go in with no extra
parts (a gun has no magazine, a bag is empty), so experimental() marks them and the UI warns.
Top-level items can be moved to another free spot on their page (move_item); nothing is removed.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..catalog import EXCLUDED_ITEMS, Catalog, CatalogItem
from .profile import Profile

NAME = "Inventory"
CELL = 0.1  # metres per grid cell on the player inventory pages (research.md, Step 3)
IDENTITY = [0.0, 0.0, 0.0, 1.0]

# Item kinds confirmed to load in the game when added (others are experimental).
CONFIRMED_KINDS: frozenset[str] = frozenset({"capsule"})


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
    index: int = -1  # place in its page's items list (top-level entries only; -1 for children)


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
        for n, wrapper in enumerate(page_items(pg)):
            if isinstance(wrapper, dict) and (e := _from_wrapper(cat, wrapper, page)):
                e.index = n
                entries.append(e)
    return entries


def can_add(item: CatalogItem) -> bool:
    return (item.storable and item.footprint is not None and item.id not in EXCLUDED_ITEMS
            and all(int(v) > 0 for v in item.footprint))


def experimental(item: CatalogItem) -> bool:
    """True for kinds not yet confirmed to load in the game when added."""
    return item.kind not in CONFIRMED_KINDS


class CannotMoveError(ValueError):
    """The item cannot be moved there (or at all); nothing was changed."""


def move_item(p: Profile, page: int, index: int, to: tuple[int, int]) -> None:
    """Move the top-level item at pages[page].items[index] so its rectMin is `to`. Only rectMin
    and position change; position is shifted by the same number of cells, so the item's
    rotation and any offset it had are kept, and whatever is inside it moves with it. Raises
    CannotMoveError (nothing changed) when the page or the item's place cannot be read, the item
    is in a pocket (no grid place), or the spot is off the page or overlaps another item."""
    data = p.data(NAME)
    pages = data.get("InventoryPages") if isinstance(data, dict) else None
    if not isinstance(pages, list) or not 0 <= page < len(pages):
        raise CannotMoveError("That storage page cannot be read.")
    pg = pages[page]
    items = pg.get("items") if isinstance(pg, dict) else None
    if not isinstance(items, list) or not 0 <= index < len(items) or not isinstance(items[index], dict):
        raise CannotMoveError("That item is no longer there.")
    w = items[index]
    rect_min, rect_size = _pair(w.get("rectMin")), _pair(w.get("rectSize"))
    pos = w.get("position")
    if (rect_min is None or rect_size is None or not isinstance(pos, list) or len(pos) != 3
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pos)):
        raise CannotMoveError("This item's place in storage cannot be read, so it is not moved.")
    if rect_size == (0, 0):
        raise CannotMoveError("This item has no place on the grid, so it cannot be moved.")
    if (to[0], to[1]) == rect_min:
        return
    sw, sh = max(rect_size[0], 1), max(rect_size[1], 1)
    try:
        grid = _readable_grid(pg)
        others = occupied_cells({"items": [x for i, x in enumerate(items) if i != index]})
    except UnreadableInventoryError as e:
        raise CannotMoveError("Another item on this page cannot be read, so nothing is moved: "
                              "it could end up on top of it.") from e
    if not fits(grid, others, to[0], to[1], sw, sh):
        raise CannotMoveError("It doesn't fit there: the spot is taken or runs off the page.")
    dx, dy = to[0] - rect_min[0], to[1] - rect_min[1]
    w["rectMin"] = [to[0], to[1]]
    w["position"] = [float(pos[0] + CELL * dx), float(pos[1] + CELL * dy), float(pos[2])]
    p.set_data(NAME, data)


def occupied_cells(pg) -> set[tuple[int, int]]:
    """Every (x, y) cell an item on the page covers. Raises UnreadableInventoryError when the
    page's items or any item's place cannot be read (its cells would be unknown)."""
    items = pg.get("items") if isinstance(pg, dict) else None
    if not isinstance(items, list):
        raise UnreadableInventoryError("the page cannot be read")
    taken: set[tuple[int, int]] = set()
    for it in items:
        rect_min = _pair(it.get("rectMin")) if isinstance(it, dict) else None
        rect_size = _pair(it.get("rectSize")) if isinstance(it, dict) else None
        if rect_min is None or rect_size is None:
            raise UnreadableInventoryError("an item's place cannot be read")
        (x0, y0), (rw, rh) = rect_min, rect_size
        # the game clamps a saved size up to at least 1 (research.md, RestoreState)
        taken.update((x, y) for x in range(x0, x0 + max(rw, 1)) for y in range(y0, y0 + max(rh, 1)))
    return taken


def fits(grid: tuple[int, int], taken: set[tuple[int, int]], x: int, y: int, w: int, h: int) -> bool:
    """True when a w x h item at rectMin (x, y) passes the game's own load checks: no negative
    rectMin, inside the grid, and no overlap with taken cells. The game silently drops an item
    that fails them (research.md, RestoreState)."""
    gw, gh = grid
    if x < 0 or y < 0 or x + w > gw or y + h > gh:
        return False
    return all((x + i, y + j) not in taken for i in range(w) for j in range(h))


def _readable_grid(pg) -> tuple[int, int]:
    grid = _pair(pg.get("gridSize")) if isinstance(pg, dict) else None
    if grid is None:
        raise UnreadableInventoryError("the page cannot be read")
    return grid


def _first_fit(pg, w: int, h: int) -> tuple[int, int] | None:
    """Lowest-row, leftmost free spot (row 0 is the bottom of the page in the game), or None.
    Raises UnreadableInventoryError when the page's grid or any item's place cannot be read."""
    grid = _readable_grid(pg)
    taken = occupied_cells(pg)
    for y in range(grid[1] - h + 1):  # rows outer, columns inner
        for x in range(grid[0] - w + 1):
            if fits(grid, taken, x, y, w, h):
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
             spot: tuple[int, int] | None = None,
             rng: random.Random | None = None) -> tuple[int, tuple[int, int]]:
    """Store one new item. With spot (rectMin x, y; needs page) it goes exactly there or not at
    all; otherwise at the first free spot (lowest row first, then leftmost; page 0, then 1, ...
    unless a page is given). Returns (page, rectMin). Raises ValueError if can_add(item) is False
    or spot is given without page, IndexError for a page that does not exist, NoRoomError when
    nothing fits (or the item does not fit at spot), and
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
    if spot is not None and page is None:
        raise ValueError("a spot needs a page")
    w, h = (int(v) for v in item.footprint)
    unreadable: list[int] = []
    for n in ([page] if page is not None else range(len(pages))):
        pg = pages[n]
        try:
            if spot is None:
                at = _first_fit(pg, w, h)
            else:
                at = spot if fits(_readable_grid(pg), occupied_cells(pg), *spot, w, h) else None
        except UnreadableInventoryError:
            unreadable.append(n)
            continue
        if at is None:
            if spot is not None:
                raise NoRoomError(f"{item.name} ({w}x{h}) does not fit there: the spot is taken "
                                  "or runs off the page.")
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
            "rectMin": [at[0], at[1]],
            "rectSize": [w, h],
            "position": _position(pg["gridSize"], at, (w, h), item.bounds_center),
            "rotation": list(IDENTITY),
        })
        p.set_data(NAME, data)
        return n, at
    if unreadable:
        raise UnreadableInventoryError(
            f"No room for {item.name} ({w}x{h}) on the pages that can be read. Page "
            + ", ".join(str(n + 1) for n in unreadable)
            + " holds an item whose place cannot be read, so nothing is added there: the new "
            "item could land on top of it.")
    raise NoRoomError(f"no room for {item.name} ({w}x{h})"
                      + (f" on page {page}" if page is not None else ""))


def stored_ids(p: Profile) -> set[str]:
    """Every item id in storage, items inside containers and pockets included."""
    out: set[str] = set()

    def walk(entries: list[InvEntry]) -> None:
        for e in entries:
            if e.item_id:
                out.add(e.item_id)
            walk(e.children)
    walk(list_inventory(p, Catalog("", [], [], {})))
    return out


@dataclass
class AddManyResult:
    added: list[tuple[CatalogItem, int, tuple[int, int]]] = field(default_factory=list)
    already_stored: list[CatalogItem] = field(default_factory=list)
    no_room: list[CatalogItem] = field(default_factory=list)
    reason: str = ""  # why the no_room items were not added (the last refusal)


def add_many(p: Profile, items: list[CatalogItem], *, skip_stored: bool = True,
             rng: random.Random | None = None) -> AddManyResult:
    """Add one of each item at the first free spots, in the order given. Items already in
    storage are skipped when skip_stored is set. Items that do not fit (or cannot be added) are
    reported in no_room; the ones that fit stay added. Raises UnreadableInventoryError when the
    storage data cannot be read at all (nothing is added then)."""
    data = p.data(NAME)
    if not isinstance(data.get("InventoryPages") if isinstance(data, dict) else None, list):
        raise UnreadableInventoryError("The storage data in this save cannot be read, so "
                                       "nothing can be added to it.")
    have = stored_ids(p) if skip_stored else set()
    rng = rng or random.Random()
    result = AddManyResult()
    for item in items:
        if item.id in have:
            result.already_stored.append(item)
            continue
        try:
            page, spot = add_item(p, item, rng=rng)
        except (NoRoomError, ValueError) as e:  # UnreadableInventoryError is a ValueError
            result.no_room.append(item)
            result.reason = str(e)
            continue
        result.added.append((item, page, spot))
    return result
