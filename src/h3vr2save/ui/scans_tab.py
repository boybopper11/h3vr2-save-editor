"""Scans tab: the WienRpedia entries the player has scanned (ScanData.json.gz).

One checkbox per catalog scannable, sorted by name, then the saved ids the catalog doesn't
know under "Unknown" (kept unless the user unchecks them). A toggle keeps the saved order:
checking adds the id at the end, unchecking removes it. "Mark all scanned" adds every catalog
scannable that is missing.
"""
from __future__ import annotations

from .troubleshooting import explain
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from ..catalog import Catalog
from ..model import scans
from ..model.profile import Profile

ROLE_ID = Qt.ItemDataRole.UserRole
UNKNOWN = "Unknown"
C = Qt.CheckState


def _short(ref: str) -> str:
    return ref.rstrip("/").rsplit("/", 1)[-1]


class ScansTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._read_only = False
        self._updating = False
        self._rows: dict[str, QListWidgetItem] = {}
        self._known: list[str] = []
        self._unknown: list[str] = []
        top = QHBoxLayout()
        self.count_label = QLabel("")
        self.mark_all_button = QPushButton("Mark all scanned")
        self.mark_all_button.clicked.connect(self._mark_all)
        top.addWidget(self.count_label)
        top.addStretch(1)
        top.addWidget(self.mark_all_button)
        self.list = QListWidget()
        self.list.itemChanged.connect(self._on_changed)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.list)

    # --- queries (also used by tests) ----------------------------------------------------

    def known_labels(self) -> list[str]:
        return [self._rows[i].text() for i in self._known]

    def unknown_ids(self) -> list[str]:
        return list(self._unknown)

    def is_checked(self, scan_id: str) -> bool:
        return self._rows[scan_id].checkState() == C.Checked

    def is_checkable(self, scan_id: str) -> bool:
        return bool(self._rows[scan_id].flags() & Qt.ItemFlag.ItemIsUserCheckable)

    def set_checked(self, scan_id: str, on: bool) -> None:
        """As if the user clicked the checkbox."""
        self._rows[scan_id].setCheckState(C.Checked if on else C.Unchecked)

    # --- loading -------------------------------------------------------------------------

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        self._rebuild()

    def unload(self) -> None:
        """Show nothing (no save open, or it has no ScanData file)."""
        self.profile, self.catalog = None, None
        self._updating = True
        self.list.clear()
        self._updating = False
        self._rows, self._known, self._unknown = {}, [], []
        self.count_label.setText("")
        self.set_read_only(self._read_only)

    def _rebuild(self) -> None:
        saved = scans.get_scanned(self.profile)
        scanned = set(saved)
        known = sorted(self.catalog.scannables, key=lambda s: s.label.casefold())
        known_ids = {s.id for s in known}
        self._updating = True
        self.list.clear()
        self._rows = {}
        self._known = [s.id for s in known]
        self._unknown = [i for i in dict.fromkeys(saved) if i not in known_ids]
        for s in known:
            self._add_row(s.id, s.label, s.id in scanned)
        if self._unknown:
            head = QListWidgetItem(UNKNOWN)
            font = QFont()
            font.setBold(True)
            head.setFont(font)
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            head.setToolTip("Scans this catalog does not know. They are kept unless you uncheck them.")
            self.list.addItem(head)
            for i in self._unknown:
                self._add_row(i, _short(i), True)
        self._updating = False
        self._show_count()
        self.set_read_only(self._read_only)

    def _add_row(self, scan_id: str, label: str, checked: bool) -> None:
        row = QListWidgetItem(label)
        row.setData(ROLE_ID, scan_id)
        row.setToolTip(scan_id)
        row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(C.Checked if checked else C.Unchecked)
        self.list.addItem(row)
        self._rows[scan_id] = row

    def _show_count(self) -> None:
        if self.profile is None:
            self.count_label.setText("")
            return
        scanned = set(scans.get_scanned(self.profile))
        n = sum(1 for i in self._known if i in scanned)
        extra = sum(1 for i in self._unknown if i in scanned)
        text = f"{n} of {len(self._known)} scanned"
        if extra:
            text += f" (plus {extra} not in the catalog)"
        self.count_label.setText(text)

    # --- editing -------------------------------------------------------------------------

    def _on_changed(self, row: QListWidgetItem) -> None:
        scan_id = row.data(ROLE_ID)
        if self._updating or scan_id is None or self.profile is None:
            return
        on = row.checkState() == C.Checked
        if self._read_only:
            self._set_state(row, not on)
            return
        current = scans.get_scanned(self.profile)
        if on and scan_id not in current:
            new = current + [scan_id]
        elif not on:
            new = [i for i in current if i != scan_id]
        else:
            return
        try:
            scans.set_scanned(self.profile, new)
        except Exception as e:  # noqa: BLE001 - shown to the user, the save stays as it was
            QMessageBox.warning(self, "Cannot change scans", explain("Cannot change scans", e))
            self._set_state(row, scan_id in current)
            return
        self._show_count()
        self.edited.emit()

    def _set_state(self, row: QListWidgetItem, on: bool) -> None:
        self._updating = True
        row.setCheckState(C.Checked if on else C.Unchecked)
        self._updating = False

    def _mark_all(self) -> None:
        if self.profile is None or self.catalog is None or self._read_only:
            return
        before = scans.get_scanned(self.profile)
        try:
            scans.scan_all(self.profile, self.catalog)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot change scans", explain("Cannot change scans", e))
            return
        self._rebuild()
        if scans.get_scanned(self.profile) != before:
            self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        self.mark_all_button.setEnabled(not ro and self.profile is not None)
        flag = Qt.ItemFlag.ItemIsUserCheckable
        self._updating = True
        for row in self._rows.values():
            row.setFlags(row.flags() & ~flag if ro else row.flags() | flag)
        self._updating = False
