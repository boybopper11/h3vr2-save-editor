"""Shared pieces of the Cosmetics and Worn gear tabs: one filterable combo box per wear slot.

A combo lists the catalog items worn in its slot, sorted by name. The item in the save is always
listed and selected, even when the catalog doesn't know it ("<name> (unknown)") or lists it for
another slot ("<name> (other slot)"), so nothing is lost just by looking. The filter rebuilds the
combo with only the matching rows (plus the saved item and "(none)"), so arrow keys and the wheel
cannot land on a row the filter excludes. Filtering never changes the selection and never writes.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLineEdit

from ..catalog import Catalog, CatalogItem

NONE = "(none)"


def slot_items(cat: Catalog, slot: str) -> list[CatalogItem]:
    return sorted((i for i in cat.items if i.wear_slot == slot), key=lambda i: i.name.casefold())


def current_label(cat: Catalog, item_id: str) -> str:
    """The name of a saved item that is not one of the slot's catalog items."""
    item = cat.by_id(item_id)
    return cat.name_for(item_id) if item is None else f"{item.name} (other slot)"


def _matches(needle: str, name: str, item_id: str) -> bool:
    return not needle or needle in name.casefold() or needle in item_id.casefold()


def fill(combo: QComboBox, items: list[CatalogItem], current: str | None, cat: Catalog,
         with_none: bool, search: str = "") -> None:
    """Rebuild combo's rows and select `current`, without emitting signals.

    with_none adds a "(none)" row (item data None); without it, "(none)" is only shown while
    nothing is saved. `search` keeps only the items whose name or id contains it; the saved item
    and "(none)" are always kept."""
    needle = search.strip().casefold()
    combo.blockSignals(True)
    combo.clear()
    if with_none or current is None:
        combo.addItem(NONE, None)
    for it in items:
        if it.id == current or _matches(needle, it.name, it.id):
            combo.addItem(it.name, it.id)
            combo.setItemData(combo.count() - 1, it.id, Qt.ItemDataRole.ToolTipRole)
    if current is not None and current not in {it.id for it in items}:
        combo.addItem(current_label(cat, current), current)
        combo.setItemData(combo.count() - 1, current, Qt.ItemDataRole.ToolTipRole)
    combo.setCurrentIndex(max(0, combo.findData(current)) if combo.count() else -1)
    combo.blockSignals(False)


def visible_ids(combo: QComboBox, search: QLineEdit) -> list:
    """Ids of the rows that match the search (the saved item only if it matches too)."""
    needle = search.text().strip().casefold()
    out = []
    for i in range(combo.count()):
        data = combo.itemData(i)
        if data is not None and _matches(needle, combo.itemText(i), str(data)):
            out.append(data)
    return out


def make_search(placeholder: str = "Filter by name") -> QLineEdit:
    s = QLineEdit()
    s.setPlaceholderText(placeholder)
    s.setClearButtonEnabled(True)
    return s
