"""Store stock tab: the boxes on each hub store's shelves (Stores.json.gz).

One section per store in the save, one row per box: shelf section, item and price. A price is
written when the user changes it (0..INT_MAX); "Change item…" swaps the box's item for any
storable catalog item. Boxes are never added or removed. A saved price the box cannot show is
shown as 0 and left as saved unless the user sets that price.
"""
from __future__ import annotations

from .troubleshooting import explain
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QGroupBox, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..catalog import EXCLUDED_ITEMS, Catalog, CatalogItem
from ..model import stores
from ..model.fields import INT_MAX
from ..model.profile import Profile
from .editor_tabs import _spin
from .inventory_tab import CatalogPicker

UNSHOWN = "The saved price ({!r}) is outside 0..{:,}; it is left unchanged unless you set a new value."
RESTOCK = "The game restocks shops after you complete a facility level, which replaces edited stock."
NO_STOCK = "This save has no store stock yet."


def store_title(store_ref: str) -> str:
    """"extref://footlong.base/Store/Store_Starter" -> "Starter"."""
    name = store_ref.rstrip("/").rsplit("/", 1)[-1]
    if name.startswith("Store_"):
        name = name[len("Store_"):]
    return name.replace("_", " ") or store_ref


class _Row:
    def __init__(self, section: QLabel, item: QLabel, price: QSpinBox, button: QPushButton):
        self.section, self.item, self.price, self.button = section, item, price, button


class StoresTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._read_only = False
        self._rows: dict[tuple[str, int], _Row] = {}
        self._titles: list[str] = []
        lay = QVBoxLayout(self)
        self.note = QLabel(RESTOCK)
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(QWidget())
        lay.addWidget(self.scroll)

    # --- queries (also used by tests) ----------------------------------------------------

    def store_titles(self) -> list[str]:
        return list(self._titles)

    def row_count(self, store: str) -> int:
        return sum(1 for s, _ in self._rows if s == store)

    def section_text(self, store: str, index: int) -> str:
        return self._rows[(store, index)].section.text()

    def item_text(self, store: str, index: int) -> str:
        return self._rows[(store, index)].item.text()

    def price_spin(self, store: str, index: int) -> QSpinBox:
        return self._rows[(store, index)].price

    def change_button(self, store: str, index: int) -> QPushButton:
        return self._rows[(store, index)].button

    def storable_items(self) -> list[CatalogItem]:
        if self.catalog is None:
            return []
        return sorted((i for i in self.catalog.items if i.storable and i.id not in EXCLUDED_ITEMS),
                      key=lambda i: i.name.casefold())

    # --- loading -------------------------------------------------------------------------

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        self._build(stores.list_boxes(p), _raw_prices(p))

    def unload(self) -> None:
        """Show nothing (no save open, or it has no Stores file)."""
        self.profile, self.catalog = None, None
        self._rows, self._titles = {}, []
        self.scroll.setWidget(QWidget())

    def _build(self, boxes: list[stores.StoreBox], raw: dict[tuple[str, int], object]) -> None:
        self._rows, self._titles = {}, []
        body = QWidget()
        outer = QVBoxLayout(body)
        grids: dict[str, QGridLayout] = {}
        for box in boxes:
            if box.store not in grids:
                title = store_title(box.store)
                group = QGroupBox(title)
                group.setToolTip(box.store)
                grid = QGridLayout(group)
                for col, head in enumerate(("Section", "Item", "Price", "")):
                    label = QLabel(f"<b>{head}</b>")
                    grid.addWidget(label, 0, col)
                grid.setColumnStretch(1, 1)
                grids[box.store] = grid
                self._titles.append(title)
                outer.addWidget(group)
            grid = grids[box.store]
            r = grid.rowCount()
            section = QLabel(box.section)
            item = QLabel(self._name(box.item))
            item.setToolTip(box.item)
            price = _spin(0, INT_MAX)
            saved = raw.get((box.store, box.index))
            if _showable(saved):
                price.setValue(saved)
            else:  # shown as 0, but never written back unless the user sets this price
                price.setValue(0)
                price.setToolTip(UNSHOWN.format(saved, INT_MAX))
            price.valueChanged.connect(lambda v, s=box.store, n=box.index: self._set_price(s, n, v))
            button = QPushButton("Change item…")
            button.clicked.connect(lambda _=False, s=box.store, n=box.index: self._change_item(s, n))
            for col, w in enumerate((section, item, price, button)):
                grid.addWidget(w, r, col)
            self._rows[(box.store, box.index)] = _Row(section, item, price, button)
        if not boxes:
            empty = QLabel(NO_STOCK)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            outer.addWidget(empty)
        outer.addStretch(1)
        self.scroll.setWidget(body)
        self.set_read_only(self._read_only)

    def _name(self, item_id: str) -> str:
        if not item_id:
            return "(empty)"
        return self.catalog.name_for(item_id) if self.catalog is not None else item_id

    def _saved_box(self, store: str, index: int) -> stores.StoreBox | None:
        for b in stores.list_boxes(self.profile):
            if b.store == store and b.index == index:
                return b
        return None

    # --- editing -------------------------------------------------------------------------

    def _set_price(self, store: str, index: int, price: int) -> None:
        if self.profile is None or self._read_only:
            return
        try:
            stores.set_box_price(self.profile, store, index, price)
        except Exception as e:  # noqa: BLE001 - shown to the user, the save stays as it was
            QMessageBox.warning(self, "Cannot change store stock", explain("Cannot change store stock", e))
            saved = self._saved_box(store, index)
            spin = self._rows[(store, index)].price
            spin.blockSignals(True)
            spin.setValue(saved.price if saved is not None and _showable(saved.price) else 0)
            spin.blockSignals(False)
            return
        self._rows[(store, index)].price.setToolTip("")
        self.edited.emit()

    def pick_item(self) -> CatalogItem | None:
        picker = CatalogPicker(self.storable_items(), self, title="Change store item",
                               note="Pick the item this box will sell. Its section and price stay.")
        return picker.selected() if picker.exec() else None

    def _change_item(self, store: str, index: int) -> None:
        if self.profile is None or self._read_only:
            return
        item = self.pick_item()
        if item is None:
            return
        try:
            stores.set_box_item(self.profile, store, index, item)
        except Exception as e:  # noqa: BLE001 - shown to the user, the save stays as it was
            QMessageBox.warning(self, "Cannot change store stock", explain("Cannot change store stock", e))
            return
        row = self._rows[(store, index)]
        row.item.setText(self._name(item.id))
        row.item.setToolTip(item.id)
        self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        for row in self._rows.values():
            row.price.setEnabled(not ro)
            row.button.setEnabled(not ro)


def _showable(price) -> bool:
    return isinstance(price, int) and not isinstance(price, bool) and 0 <= price <= INT_MAX


def _raw_prices(p: Profile) -> dict[tuple[str, int], object]:
    """The saved price of every box, as saved (list_boxes reads a non-int price as 0)."""
    data = p.data(stores.NAME) if stores.NAME in p.names() else None
    states = data.get("storeStates") if isinstance(data, dict) else None
    out: dict[tuple[str, int], object] = {}
    for store, state in (states or {}).items() if isinstance(states, dict) else ():
        boxes = state.get("boxes") if isinstance(state, dict) else None
        for n, box in enumerate(boxes if isinstance(boxes, list) else []):
            if isinstance(box, dict):
                out[(store, n)] = box.get("price")
    return out
