"""Store stock (Stores.json.gz): the boxes on each hub store's shelves.

Data = {"storeStates": {storeRef: {"boxes": [{"item", "sectionID", "price"}], "Version"}}}. A box
sits on a physical shelf, so boxes are never added or removed; only a box's price or item changes.
The game restocks a store after a completed facility level (StoreDef.restockWhen).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..catalog import EXCLUDED_ITEMS, CatalogItem
from .fields import INT_MAX, _check_int
from .profile import Profile

NAME = "Stores"

__all__ = ["INT_MAX", "NAME", "StoreBox", "list_boxes", "set_box_item", "set_box_price"]


@dataclass
class StoreBox:
    store: str
    index: int  # position in the store's saved boxes list
    item: str
    section: str
    price: int


def _stores(data) -> dict:
    v = data.get("storeStates") if isinstance(data, dict) else None
    return v if isinstance(v, dict) else {}


def _boxes(state) -> list:
    v = state.get("boxes") if isinstance(state, dict) else None
    return v if isinstance(v, list) else []


def list_boxes(p: Profile) -> list[StoreBox]:
    """Every box of every store in the save, in save order. Boxes not saved as an object are
    skipped (their index is still counted)."""
    if NAME not in p.names():
        return []
    out = []
    for store, state in _stores(p.data(NAME)).items():
        for n, box in enumerate(_boxes(state)):
            if not isinstance(box, dict):
                continue
            item, section, price = box.get("item"), box.get("sectionID"), box.get("price")
            out.append(StoreBox(store=store, index=n,
                                item=item if isinstance(item, str) else "",
                                section=section if isinstance(section, str) else "",
                                price=price if isinstance(price, int) and not isinstance(price, bool) else 0))
    return out


def _data(p: Profile):
    if NAME not in p.names():
        raise ValueError("This save has no store data")
    return p.data(NAME)


def _box(data, store: str, index: int) -> dict:
    stores = _stores(data)
    if store not in stores:
        raise KeyError(store)
    boxes = _boxes(stores[store])
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(boxes):
        raise IndexError(f"{store} has no box {index}")
    if not isinstance(boxes[index], dict):
        raise ValueError(f"box {index} of {store} cannot be read")
    return boxes[index]


def set_box_price(p: Profile, store: str, index: int, price: int) -> None:
    """Set one box's price (0..INT_MAX). Raises KeyError for an unknown store, IndexError for an
    unknown box, and ValueError for a bad price or a save without store data."""
    _check_int(price, "price")
    data = _data(p)
    _box(data, store, index)["price"] = price
    p.set_data(NAME, data)


def set_box_item(p: Profile, store: str, index: int, item: CatalogItem) -> None:
    """Put a different (storable) catalog item in one box; its section and price stay."""
    if not item.storable or item.id in EXCLUDED_ITEMS:
        raise ValueError(f"{item.name} cannot be sold in a store")
    data = _data(p)
    _box(data, store, index)["item"] = item.id
    p.set_data(NAME, data)
