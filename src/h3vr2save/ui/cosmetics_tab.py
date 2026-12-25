"""Cosmetics tab: what the player wears on their hands and body (Cosmetics.json.gz).

One filterable picker per cosmetic slot (Gloves, Outfit). Choosing an item writes it through
model.wearables.set_cosmetic, which changes only that slot's item. The pickers are rebuilt from
the save after every write, so they always show what will be saved.
"""
from __future__ import annotations

from .troubleshooting import explain
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QVBoxLayout, QWidget)

from ..catalog import Catalog
from ..model import wearables
from ..model.profile import Profile
from . import wear_combos
from .widgets import no_wheel_unless_focused

NOTE = ("Pick the gloves and outfit your character wears in the hub. The game shows the "
        "change the next time the save is loaded.")


class CosmeticsTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._read_only = False
        self._combos: dict[str, QComboBox] = {}
        self._searches: dict[str, QLineEdit] = {}
        lay = QVBoxLayout(self)
        note = QLabel(NOTE)
        note.setWordWrap(True)
        lay.addWidget(note)
        form = QFormLayout()
        for slot in wearables.COSMETIC_SLOTS:
            combo = no_wheel_unless_focused(QComboBox())
            combo.setMinimumContentsLength(28)
            combo.currentIndexChanged.connect(lambda i, s=slot: self._chosen(s, i))
            search = wear_combos.make_search()
            search.textChanged.connect(lambda _t, s=slot: self._filter(s))
            row = QHBoxLayout()
            row.addWidget(combo, 2)
            row.addWidget(search, 1)
            form.addRow(slot + ":", row)
            self._combos[slot], self._searches[slot] = combo, search
        lay.addLayout(form)
        lay.addStretch(1)

    def combo_for(self, slot: str) -> QComboBox:
        return self._combos[slot]

    def search_for(self, slot: str) -> QLineEdit:
        return self._searches[slot]

    def visible_ids(self, slot: str) -> list:
        return wear_combos.visible_ids(self._combos[slot], self._searches[slot])

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        for slot in wearables.COSMETIC_SLOTS:
            self._refresh(slot)

    def unload(self) -> None:
        """Show nothing (no save open, or it has no Cosmetics file)."""
        self.profile, self.catalog = None, None
        for combo in self._combos.values():
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)

    def _refresh(self, slot: str) -> None:
        current = wearables.get_cosmetic(self.profile, slot)
        wear_combos.fill(self._combos[slot], wear_combos.slot_items(self.catalog, slot), current,
                         self.catalog, with_none=False, search=self._searches[slot].text())

    def _filter(self, slot: str) -> None:
        if self.profile is not None and self.catalog is not None:
            self._refresh(slot)

    def _chosen(self, slot: str, index: int) -> None:
        if self.profile is None or self.catalog is None:
            return
        item_id = self._combos[slot].itemData(index)
        item = self.catalog.by_id(item_id) if item_id is not None else None
        current = wearables.get_cosmetic(self.profile, slot)
        if self._read_only or item is None or item_id == current:
            self._refresh(slot)  # a placeholder or unknown row: nothing to write
            return
        try:
            wearables.set_cosmetic(self.profile, slot, item)
        except Exception as e:  # noqa: BLE001 - shown to the user, the save stays as it was
            QMessageBox.warning(self, "Cannot change cosmetics", explain("Cannot change cosmetics", e))
            self._refresh(slot)
            return
        self._refresh(slot)
        self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        for combo in self._combos.values():
            combo.setEnabled(not ro)
