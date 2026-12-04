"""Spawner tab: the VendO vault unlock list as a checkable folder tree.

The unlock list is kept as an ordered list of ids. Ids the tree does not show (unknown to the
catalog, hidden, not spawnable) are never dropped by a toggle; unknown ones are also listed under
"Unknown items" so they can be unchecked. An item in several folders has one row per folder, and
all its rows follow each other. A folder toggle writes the list once.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..catalog import ITEMS, Catalog
from ..model import fields
from ..model.profile import Profile

ROLE_ID = Qt.ItemDataRole.UserRole  # item id on item rows; None on folder rows
UNKNOWN = "Unknown items"
C = Qt.CheckState
# The game creates VendOS.json.gz at the first VendO upload; the editor never creates it.
NO_UNLOCK_LIST = ("No unlock list yet. Upload any design at the VendO terminal once, then the "
                  "editor can unlock items here.")


class SpawnerTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._unlocks: list[str] = []
        self._rows: dict[str, list[QTreeWidgetItem]] = {}
        self._folders: list[QTreeWidgetItem] = []  # in creation order (parents before children)
        self._updating = False
        self._read_only = False

        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search items by name or id")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        self.show_hidden = QCheckBox("Show hidden items")
        self.show_hidden.toggled.connect(self._rebuild)
        self.all_button = QPushButton("All in folder")
        self.none_button = QPushButton("None in folder")
        self.all_button.clicked.connect(lambda: self._set_current_folder(C.Checked))
        self.none_button.clicked.connect(lambda: self._set_current_folder(C.Unchecked))
        for w in (self.search, self.show_hidden, self.all_button, self.none_button):
            top.addWidget(w)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Item", "Id"])
        self.tree.setColumnWidth(0, 340)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.note = QLabel(NO_UNLOCK_LIST)
        self.note.setWordWrap(True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.hide()
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.tree)
        lay.addWidget(self.note)

    # --- loading -------------------------------------------------------------------------

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        self._unlocks = fields.get_unlocks(p)
        self._show_note(False)
        self._rebuild()

    def unload(self) -> None:
        """Show nothing (no save open)."""
        self.profile, self.catalog = None, None
        self._unlocks = []
        self._updating = True
        self.tree.clear()
        self._rows, self._folders = {}, []
        self._updating = False
        self._show_note(False)

    def show_no_unlock_list(self) -> None:
        """The open save has no VendOS file: show nothing to edit, only how to get one."""
        self.unload()
        self._show_note(True)

    def _show_note(self, on: bool) -> None:
        self.note.setVisible(on)
        for w in (self.tree, self.search, self.show_hidden, self.all_button, self.none_button):
            w.setVisible(not on)

    def _rebuild(self) -> None:
        if self.catalog is None:
            return
        self._updating = True
        self.tree.clear()
        self._rows, self._folders = {}, []
        unlocked = set(self._unlocks)
        tree = self.catalog.tree(spawnable_only=True, show_hidden=self.show_hidden.isChecked())
        self._add_nodes(self.tree.invisibleRootItem(), tree, "", unlocked)
        unknown = [i for i in self._unlocks if self.catalog.by_id(i) is None]
        if unknown:
            node = self._folder_row(self.tree.invisibleRootItem(), UNKNOWN)
            for i in unknown:
                self._item_row(node, i, self.catalog.name_for(i), True)
        self._refresh_folder_states()
        self._updating = False
        self._apply_filter()
        self.set_read_only(self._read_only)

    def _add_nodes(self, parent: QTreeWidgetItem, node: dict, prefix: str, unlocked: set) -> None:
        for key in sorted(k for k in node if k != ITEMS):
            path = f"{prefix}/{key}" if prefix else key
            row = self._folder_row(parent, self.catalog.folder_label(path))
            self._add_nodes(row, node[key], path, unlocked)
        for item in sorted(node.get(ITEMS, []), key=lambda i: i.name.casefold()):
            self._item_row(parent, item.id, item.name + (" (hidden)" if item.hidden else ""),
                           item.id in unlocked)

    def _folder_row(self, parent: QTreeWidgetItem, label: str) -> QTreeWidgetItem:
        row = QTreeWidgetItem(parent, [label])
        row.setData(0, ROLE_ID, None)
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, C.Unchecked)
        self._folders.append(row)
        return row

    def _item_row(self, parent: QTreeWidgetItem, item_id: str, name: str, checked: bool) -> None:
        row = QTreeWidgetItem(parent, [name, item_id])
        row.setData(0, ROLE_ID, item_id)
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, C.Checked if checked else C.Unchecked)
        self._rows.setdefault(item_id, []).append(row)

    # --- queries (also used by tests) ----------------------------------------------------

    def rows_for(self, item_id: str) -> list[QTreeWidgetItem]:
        return list(self._rows.get(item_id, []))

    def visible_item_ids(self) -> list[str]:
        """Ids with at least one row shown (row and all its folders not hidden), in tree order."""
        out: list[str] = []
        for item_id, rows in self._rows.items():
            if any(_shown(r) for r in rows):
                out.append(item_id)
        return out

    # --- editing -------------------------------------------------------------------------

    def _on_item_changed(self, row: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != 0 or self.profile is None:
            return
        item_id = row.data(0, ROLE_ID)
        on = row.checkState(0) != C.Unchecked
        if item_id is not None:
            self._set_ids({item_id: on})
        else:
            self._set_ids({i: on for i in _descendant_ids(row, visible_only=True)})

    def _set_current_folder(self, state: C) -> None:
        row = self.tree.currentItem()
        while row is not None and row.data(0, ROLE_ID) is not None:
            row = row.parent()
        if row is None or self.profile is None or self._read_only:
            return
        self._set_ids({i: state == C.Checked for i in _descendant_ids(row, visible_only=True)})

    def _set_ids(self, changes: dict[str, bool]) -> None:
        on = [i for i, v in changes.items() if v]
        off = {i for i, v in changes.items() if not v}
        current = set(self._unlocks)
        self._unlocks = [i for i in self._unlocks if i not in off] + \
                        [i for i in dict.fromkeys(on) if i not in current]
        unlocked = set(self._unlocks)
        self._updating = True
        for item_id in changes:
            for r in self._rows.get(item_id, []):
                r.setCheckState(0, C.Checked if item_id in unlocked else C.Unchecked)
        self._refresh_folder_states()
        self._updating = False
        fields.set_unlocks(self.profile, self._unlocks)
        self.edited.emit()

    def _refresh_folder_states(self) -> None:
        for row in reversed(self._folders):  # children before parents
            states = {row.child(i).checkState(0) for i in range(row.childCount())}
            if states == {C.Checked}:
                s = C.Checked
            elif states <= {C.Unchecked}:
                s = C.Unchecked
            else:
                s = C.PartiallyChecked
            row.setCheckState(0, s)

    # --- search and read-only ------------------------------------------------------------

    def _apply_filter(self) -> None:
        needle = self.search.text().strip().casefold()
        for item_id, rows in self._rows.items():
            for r in rows:
                r.setHidden(bool(needle) and needle not in r.text(0).casefold()
                            and needle not in item_id.casefold())
        for row in reversed(self._folders):
            row.setHidden(not any(not row.child(i).isHidden() for i in range(row.childCount())))
        if needle:
            self.tree.expandAll()
        else:
            self.tree.collapseAll()

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        flag = Qt.ItemFlag.ItemIsUserCheckable
        self._updating = True
        for rows in [*self._rows.values(), self._folders]:
            for r in rows:
                r.setFlags(r.flags() & ~flag if ro else r.flags() | flag)
        self._updating = False
        self.all_button.setEnabled(not ro)
        self.none_button.setEnabled(not ro)


def _shown(row: QTreeWidgetItem) -> bool:
    while row is not None:
        if row.isHidden():
            return False
        row = row.parent()
    return True


def _descendant_ids(row: QTreeWidgetItem, visible_only: bool) -> list[str]:
    out: list[str] = []
    for i in range(row.childCount()):
        child = row.child(i)
        if visible_only and child.isHidden():
            continue
        item_id = child.data(0, ROLE_ID)
        if item_id is None:
            out.extend(_descendant_ids(child, visible_only))
        else:
            out.append(item_id)
    return out
