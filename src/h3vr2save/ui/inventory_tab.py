"""Storage tab: the inventory pages as read-only grids plus a nested list, and "Add item…".

Existing items are never edited or removed. "Add item…" offers only catalog items that
can_add() allows and places one at the first free spot.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..catalog import Catalog, CatalogItem
from ..model.inventory import (InvEntry, NoRoomError, add_item, can_add, grid_size,
                               inventory_pages, is_unopened_page, list_inventory)
from ..model.profile import Profile
from .widgets import no_wheel_unless_focused

UNOPENED_NOTE = "Empty page (not opened in the game yet)"
_COLOURS = ["#cfe8ff", "#ffe2c6", "#d8f5d0", "#f3d6f5", "#fff4b8", "#d9e0ff", "#ffd6d6"]


class CatalogPicker(QDialog):
    """Pick one item from a searchable list."""

    def __init__(self, items: list[CatalogItem], parent: QWidget | None = None, *,
                 title: str = "Add item to storage",
                 note: str = "Only item kinds confirmed to load in-game can be added for now."):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.list = QListWidget()
        for it in items:
            size = f"  ({it.footprint[0]}×{it.footprint[1]})" if it.footprint else ""
            row = QListWidgetItem(it.name + size)
            row.setData(Qt.ItemDataRole.UserRole, it)
            row.setToolTip(it.id)
            self.list.addItem(row)
        self.search.textChanged.connect(self._filter)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(note))
        lay.addWidget(self.search)
        lay.addWidget(self.list)
        lay.addWidget(buttons)

    def _filter(self, text: str) -> None:
        t = text.casefold()
        for i in range(self.list.count()):
            row = self.list.item(i)
            it = row.data(Qt.ItemDataRole.UserRole)
            row.setHidden(bool(t) and t not in it.name.casefold() and t not in it.id.casefold())

    def selected(self) -> CatalogItem | None:
        row = self.list.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row is not None and not row.isHidden() else None


class InventoryTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._entries: list[InvEntry] = []
        self._read_only = False

        self.page = no_wheel_unless_focused(QComboBox())
        self.page.currentIndexChanged.connect(self._show_page)
        self.add_button = QPushButton("Add item…")
        self.add_button.clicked.connect(self._add)
        top = QHBoxLayout()
        top.addWidget(QLabel("Page:"))
        top.addWidget(self.page)
        top.addStretch(1)
        top.addWidget(self.add_button)

        self.grid = QTableWidget()
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.setWordWrap(True)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Item", "Position", "Size"])
        self.list.setColumnWidth(0, 300)
        self.empty_note = QLabel(UNOPENED_NOTE)
        self.empty_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_note.hide()
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.grid)
        split.addWidget(self.empty_note)
        split.addWidget(self.list)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split)

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile, self.catalog = p, cat
        self._reload(keep_page=False)

    def unload(self) -> None:
        """Show nothing (the open save has no storage file)."""
        self.profile, self.catalog = None, None
        self._reload(keep_page=False)

    def _pages(self) -> list:
        return inventory_pages(self.profile) if self.profile is not None else []

    def page_count(self) -> int:
        return self.page.count()

    def _reload(self, keep_page: bool) -> None:
        current = self.page.currentIndex() if keep_page else 0
        pages = self._pages()
        self._entries = list_inventory(self.profile, self.catalog) if pages else []
        self.page.blockSignals(True)
        self.page.clear()
        for i, pg in enumerate(pages):
            gw, gh = grid_size(pg)
            self.page.addItem(f"Page {i + 1} (empty, not opened yet)" if is_unopened_page(pg)
                              else f"Page {i + 1} ({gw}×{gh})")
        self.page.blockSignals(False)
        self.page.setCurrentIndex(min(max(current, 0), len(pages) - 1) if pages else -1)
        self._show_page(self.page.currentIndex())
        self.add_button.setEnabled(bool(pages) and not self._read_only)

    def _show_page(self, index: int) -> None:
        self.grid.clear()
        self.grid.clearSpans()
        self.list.clear()
        pages = self._pages()
        unopened = 0 <= index < len(pages) and is_unopened_page(pages[index])
        self.empty_note.setVisible(unopened)
        self.grid.setVisible(not unopened)
        if unopened or not 0 <= index < len(pages):
            self.grid.setRowCount(0)
            self.grid.setColumnCount(0)
            return
        gw, gh = grid_size(pages[index])
        self.grid.setRowCount(gh)
        self.grid.setColumnCount(gw)
        taken: set[tuple[int, int]] = set()
        top = [e for e in self._entries if e.page == index]
        for n, e in enumerate(top):
            (x, y), (w, h) = e.rect_min, e.rect_size
            w, h = max(w, 1), max(h, 1)
            cells = {(cx, cy) for cx in range(x, x + w) for cy in range(y, y + h)}
            cell = QTableWidgetItem(e.name + (f" (+{_count(e.children)})" if e.children else ""))
            cell.setBackground(QColor(_COLOURS[n % len(_COLOURS)]))
            cell.setToolTip("\n".join([e.name, e.item_id] + [f"  · {c.name}" for c in e.children]))
            if e.placed and 0 <= y < gh and 0 <= x < gw:
                self.grid.setItem(y, x, cell)
                if (w > 1 or h > 1) and not cells & taken and x + w <= gw and y + h <= gh:
                    self.grid.setSpan(y, x, h, w)
            if e.placed:
                taken |= cells
            self._list_row(self.list.invisibleRootItem(), e)
        self.list.expandToDepth(0)

    def _list_row(self, parent: QTreeWidgetItem, e: InvEntry) -> None:
        if not e.placed:
            pos, size = "position unreadable", ""
        elif e.rect_size == (0, 0):
            pos, size = "in pocket", ""
        else:
            pos, size = f"{e.rect_min[0]}, {e.rect_min[1]}", f"{e.rect_size[0]}×{e.rect_size[1]}"
        row = QTreeWidgetItem(parent, [e.name, pos, size])
        row.setToolTip(0, e.item_id)
        for c in e.children:
            self._list_row(row, c)

    def listed_names(self) -> list[str]:
        """Names of every listed entry on all pages, nested ones included."""
        out: list[str] = []

        def walk(es):
            for e in es:
                out.append(e.name)
                walk(e.children)
        walk(self._entries)
        return out

    def addable_items(self) -> list[CatalogItem]:
        if self.catalog is None:
            return []
        return sorted((i for i in self.catalog.items if can_add(i)), key=lambda i: i.name.casefold())

    def pick_item(self) -> CatalogItem | None:
        picker = CatalogPicker(self.addable_items(), self)
        return picker.selected() if picker.exec() else None

    def _add(self) -> None:
        if self.profile is None or self._read_only:
            return
        item = self.pick_item()
        if item is None:
            return
        try:
            page, spot = add_item(self.profile, item)
        except (NoRoomError, ValueError) as e:
            QMessageBox.warning(self, "Cannot add item", str(e))
            return
        self._reload(keep_page=True)
        self.page.setCurrentIndex(page)
        self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        self.add_button.setEnabled(not ro and self.page.count() > 0)


def _count(es: list[InvEntry]) -> int:
    return sum(1 + _count(e.children) for e in es)
