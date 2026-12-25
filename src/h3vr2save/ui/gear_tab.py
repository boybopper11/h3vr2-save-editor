"""Worn gear tab: what the player wears in the hub (PlayerHubState.json.gz, Wearables only).

One picker per gear slot (Head, Face, Chest, Belt, Backpack, Ears) with "(none)" to take the
item off. A slot whose item holds anything in its pockets or grids cannot be changed (the
model refuses with GearNotEmptyError), so it is disabled here. A save without hub player state
(PlayerState null) shows a banner and nothing can be changed. Health, pockets and status
effects are never written.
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

POCKETS_NOTE = "Empty this item's pockets in the game first"
NO_GEAR = ("This save has no worn gear yet: the game saves it once you have been in the hub. "
           "Nothing here can be changed.")
NOTE = ("Pick what your character wears in the hub. New gear starts with empty pockets. A slot "
        "whose item still holds things in its pockets cannot be changed. Health, body pockets "
        "and status effects are never changed.")


class GearTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._read_only = False
        self._present = False
        self._locked: set[str] = set()
        self._combos: dict[str, QComboBox] = {}
        self._searches: dict[str, QLineEdit] = {}
        lay = QVBoxLayout(self)
        self.banner = QLabel(NO_GEAR)
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("padding: 4px; background: #fff1d6; color: #6b3d00;")
        self.banner.hide()
        lay.addWidget(self.banner)
        note = QLabel(NOTE)
        note.setWordWrap(True)
        lay.addWidget(note)
        form = QFormLayout()
        for slot in wearables.GEAR_SLOTS:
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

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        self._present = wearables.gear_state_present(p)
        self.banner.setVisible(not self._present)
        for slot in wearables.GEAR_SLOTS:
            self._refresh(slot)
        self._apply_enabled()

    def unload(self) -> None:
        """Show nothing (no save open, or it has no PlayerHubState file)."""
        self.profile, self.catalog = None, None
        self._present = False
        self._locked = set()
        self.banner.hide()
        for combo in self._combos.values():
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        self._apply_enabled()

    def _refresh(self, slot: str) -> None:
        current = wearables.get_gear(self.profile, slot)
        wear_combos.fill(self._combos[slot], wear_combos.slot_items(self.catalog, slot), current,
                         self.catalog, with_none=True, search=self._searches[slot].text())
        if wearables.gear_has_contents(self.profile, slot):
            self._locked.add(slot)
        else:
            self._locked.discard(slot)

    def _filter(self, slot: str) -> None:
        if self.profile is not None and self.catalog is not None:
            self._refresh(slot)
            self._apply_enabled()

    def _chosen(self, slot: str, index: int) -> None:
        if self.profile is None or self.catalog is None:
            return
        item_id = self._combos[slot].itemData(index)
        item = self.catalog.by_id(item_id) if item_id is not None else None
        current = wearables.get_gear(self.profile, slot)
        if self._read_only or not self._present or item_id == current or (
                item_id is not None and item is None):
            self._refresh(slot)  # nothing to write (an unknown row is only ever the saved one)
            self._apply_enabled()
            return
        try:
            wearables.set_gear(self.profile, slot, item)
        except Exception as e:  # noqa: BLE001 - shown to the user, the save stays as it was
            QMessageBox.warning(self, "Cannot change worn gear", explain("Cannot change worn gear", e))
            self._refresh(slot)
            self._apply_enabled()
            return
        self._refresh(slot)
        self._apply_enabled()
        self.edited.emit()

    def _apply_enabled(self) -> None:
        for slot, combo in self._combos.items():
            locked = slot in self._locked
            combo.setEnabled(not self._read_only and self._present and not locked
                             and self.profile is not None)
            combo.setToolTip(POCKETS_NOTE if locked else "")

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        self._apply_enabled()
