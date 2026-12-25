"""Storage tab: the inventory pages as grids plus a nested list, "Add item…" and "Quick add…".

Stored items are never removed; they can be dragged to another free spot on their page
(model.inventory.move_item). "Add item…" offers the catalog items can_add() allows, then the user
clicks where it goes (or puts it at the first free spot). Items other than capsules are marked
experimental. The grid is drawn with rectMin row 0 at the bottom: the game's cell centre is
0.1 * (rectMin.y + h/2 - gridSize.y/2) in the page's local space, where y points up
(docs/research.md, Step 3). Not yet compared against the game by eye (docs/verification.md).
"""
from __future__ import annotations

from .troubleshooting import explain
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..catalog import Catalog, CatalogItem
from ..model.inventory import (CannotMoveError, InvEntry, NoRoomError, UnreadableInventoryError,
                               add_many, can_add, experimental, fits, grid_size, inventory_pages,
                               is_unopened_page, list_inventory, move_item, occupied_cells,
                               stored_ids)
from ..model.profile import Profile
from ..model.purchase import (FREE, Cost, NotEnoughError, balance, buy_item, buy_many,
                              can_pay_from, check_can_pay, plan)
from ..wiki import Prices
from . import pay as paying
from . import sound, theme, workers
from .storage_grid import StorageGrid, Tile
from .widgets import no_wheel_unless_focused

UNOPENED_NOTE = "Empty page (not opened in the game yet)"
_COLOURS = ["#cfe8ff", "#ffe2c6", "#d8f5d0", "#f3d6f5", "#fff4b8", "#d9e0ff", "#ffd6d6"]
FITS_COLOUR, BLOCKED_COLOUR = QColor("#7fd18b"), QColor("#ff8a75")
PLACING_HINT = ("Placing {name} ({w}×{h}). Move over the grid and click where it goes: green "
                "fits, red doesn't. Esc stops.")
GRID_HINT = "Drag an item to move it. Click one to see what's inside."
EXPERIMENTAL_WARNING = ("Experimental: only capsules are confirmed to load in the game. Other "
                        "items go in with no extra parts (a gun has no magazine, a bag is empty). "
                        "Your save is backed up when you save; if it doesn't load right, use "
                        "Restore backup.")


def display_row(y: int, h: int, gh: int) -> int:
    """Table row of the top edge of an item at rectMin y, h rows tall (row 0 at the bottom)."""
    return gh - y - h


def save_y(row: int, h: int, gh: int) -> int:
    """rectMin y for an item h rows tall whose top edge is on table row `row`."""
    return gh - row - h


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


def quick_groups(cat: Catalog) -> list[tuple[str, list[CatalogItem]]]:
    """Groups for Quick add: each spawner folder (top level, then one level down) holding
    items that may be added, by label; items without a folder are grouped by kind. Hidden
    items are left out."""
    items = sorted((i for i in cat.items if can_add(i) and not i.hidden),
                   key=lambda i: i.name.casefold())
    paths: dict[str, list[CatalogItem]] = {}
    loose: dict[str, list[CatalogItem]] = {}
    for it in items:
        if not it.folders:
            loose.setdefault(it.kind, []).append(it)
        for f in it.folders:
            segs = [x for x in f.split("/") if x]
            for depth in (1, 2):
                if len(segs) >= depth:
                    group = paths.setdefault("/".join(segs[:depth]), [])
                    if it not in group:
                        group.append(it)
    out: list[tuple[str, list[CatalogItem]]] = []
    for top in sorted((p for p in paths if "/" not in p), key=lambda p: cat.folder_label(p).casefold()):
        out.append((cat.folder_label(top), paths[top]))
        for sub in sorted((p for p in paths if p.startswith(top + "/")),
                          key=lambda p: cat.folder_label(p).casefold()):
            out.append(("    " + cat.folder_label(sub), paths[sub]))
    for kind in sorted(loose):
        out.append((f"{kind.title()} (no spawner folder)", loose[kind]))
    return out


class QuickAddDialog(QDialog):
    """Search for items by name (or show a spawner group) and tick the ones to add; each goes to
    the first free spot. Picking a group ticks all of its items."""

    def __init__(self, groups: list[tuple[str, list[CatalogItem]]], stored: set[str],
                 parent: QWidget | None = None, items: list[CatalogItem] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Quick add to storage")
        self.resize(520, 560)
        self._groups, self._stored = groups, stored
        if items is None:
            items = list({i.id: i for _, g in groups for i in g}.values())
        self._items = sorted(items, key=lambda i: i.name.casefold())
        self._checked: set[str] = set()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search items by name…")
        self.search.setClearButtonEnabled(True)
        self.group = QComboBox()
        self.group.addItem(f"All items ({len(self._items)})")
        for label, g in groups:
            self.group.addItem(f"{label.rstrip()} ({len(g)})" if not label.startswith(" ")
                               else f"{label} ({len(g)})")
        self.list = QListWidget()
        for it in self._items:
            size = f"  ({it.footprint[0]}×{it.footprint[1]})" if it.footprint else ""
            row = QListWidgetItem(it.name + size + ("  · in storage" if it.id in stored else ""))
            row.setData(Qt.ItemDataRole.UserRole, it)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Unchecked)
            row.setToolTip(it.id)
            self.list.addItem(row)
        self.check_shown = QPushButton("Check all shown")
        self.uncheck = QPushButton("Uncheck all")
        self.skip = QCheckBox("Skip items already in storage")
        self.skip.setChecked(True)
        self.experimental_note = QLabel(EXPERIMENTAL_WARNING)
        self.experimental_note.setWordWrap(True)
        self.experimental_note.setStyleSheet(theme.WARNING_STYLE)
        self.pay = paying.PayBox(editable=False)  # Quick add pays each item's wiki price
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.search.textChanged.connect(self._filter)
        self.group.currentIndexChanged.connect(self._group_picked)
        self.list.itemChanged.connect(self._ticked)
        self.list.itemDoubleClicked.connect(self._toggle)
        self.check_shown.clicked.connect(lambda: self._set_shown(True))
        self.uncheck.clicked.connect(self._uncheck_all)
        self.skip.toggled.connect(self._update)
        find = QHBoxLayout()
        find.addWidget(self.search, 1)
        find.addWidget(self.group)
        ticks = QHBoxLayout()
        ticks.addWidget(self.check_shown)
        ticks.addWidget(self.uncheck)
        ticks.addStretch(1)
        ticks.addWidget(self.skip)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Tick the items to add. Each goes to the first free spot in "
                             "storage. Picking a group ticks all of its items."))
        lay.addLayout(find)
        lay.addWidget(self.list, 1)
        lay.addLayout(ticks)
        lay.addWidget(self.experimental_note)
        lay.addWidget(self.pay)
        lay.addWidget(self.summary)
        lay.addWidget(self.buttons)
        self._update()

    def pay_mode(self) -> str:
        return self.pay.current_mode()

    def _rows(self):
        return (self.list.item(n) for n in range(self.list.count()))

    def _filter(self) -> None:
        t = self.search.text().strip().casefold()
        g = self.group.currentIndex()
        in_group = ({i.id for i in self._groups[g - 1][1]} if 1 <= g <= len(self._groups)
                    else None)
        for row in self._rows():
            it = row.data(Qt.ItemDataRole.UserRole)
            row.setHidden((bool(t) and t not in it.name.casefold() and t not in it.id.casefold())
                          or (in_group is not None and it.id not in in_group))

    def _group_picked(self) -> None:
        self._filter()
        if self.group.currentIndex() > 0:
            self._set_shown(True)

    def _set_shown(self, on: bool) -> None:
        self.list.blockSignals(True)
        for row in self._rows():
            if not row.isHidden():
                it = row.data(Qt.ItemDataRole.UserRole)
                row.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                (self._checked.add if on else self._checked.discard)(it.id)
        self.list.blockSignals(False)
        self._update()

    def _uncheck_all(self) -> None:
        self.list.blockSignals(True)
        for row in self._rows():
            row.setCheckState(Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self._checked.clear()
        self._update()

    def _toggle(self, row: QListWidgetItem) -> None:
        row.setCheckState(Qt.CheckState.Unchecked if row.checkState() == Qt.CheckState.Checked
                          else Qt.CheckState.Checked)

    def _ticked(self, row: QListWidgetItem) -> None:
        it = row.data(Qt.ItemDataRole.UserRole)
        if row.checkState() == Qt.CheckState.Checked:
            self._checked.add(it.id)
        else:
            self._checked.discard(it.id)
        self._update()

    def tick(self, item_id: str, on: bool = True) -> None:
        """Tick an item by id, as if the user had (for tests)."""
        for row in self._rows():
            if row.data(Qt.ItemDataRole.UserRole).id == item_id:
                row.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def chosen(self) -> list[CatalogItem]:
        """The ticked items that will be added (after skipping stored ones, if asked)."""
        return [i for i in self._items if i.id in self._checked
                and not (self.skip.isChecked() and i.id in self._stored)]

    def _update(self) -> None:
        todo = self.chosen()
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(f"Add {len(todo)}")
        ok.setEnabled(bool(todo))
        self.experimental_note.setVisible(any(experimental(i) for i in todo))
        if todo:
            names = ", ".join(i.name for i in todo[:12])
            self.summary.setText(names + (f" and {len(todo) - 12} more" if len(todo) > 12 else ""))
        elif self._checked:
            self.summary.setText("Everything ticked is already in storage.")
        else:
            self.summary.setText("Nothing ticked yet.")


class InventoryTab(QWidget):
    edited = Signal()
    placed = Signal()  # items went into storage (the Facility hot-dog burst)
    paid = Signal()  # resources were taken from Economy (the Economy tab reloads)

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self.catalog: Catalog | None = None
        self._entries: list[InvEntry] = []
        self._read_only = False
        self.placing: CatalogItem | None = None
        self._taken: set[tuple[int, int]] | None = None  # None: the page cannot be placed on
        self._grid_wh = (0, 0)
        self._tile_entries: list[InvEntry] = []  # tile number -> entry
        self._tile_rows: list[QTreeWidgetItem] = []  # tile number -> list row
        # picture_source(item) gives the item's wiki picture bytes (on a worker thread); it is
        # used only while wiki_on() says the user has turned the wiki on
        self.picture_source = None
        self._pix: dict[str, QPixmap | None] = {}
        self._pix_in_flight: set[str] = set()
        # price_lookup finds an item's wiki prices (on a worker thread); it is used only while
        # wiki_on() says the user has turned the wiki on
        self.price_lookup = None
        self.wiki_on = lambda: False
        self._price_token = 0  # a price answer for an item no longer being placed is ignored
        self._confirmed: tuple[str, Cost] | None = None  # (item id, cost) already agreed to
        self._priced_for: str | None = None  # the item whose wiki prices were asked for
        self.quick_pay_mode = paying.FREE_MODE

        self.page = no_wheel_unless_focused(QComboBox())
        self.page.currentIndexChanged.connect(self._show_page)
        self.add_button = QPushButton("Add item…")
        self.add_button.clicked.connect(self._add)
        self.quick_button = QPushButton("Quick add…")
        self.quick_button.setToolTip("Search for items by name, or pick a group, and add them "
                                     "to the first free spots.")
        self.quick_button.clicked.connect(self._quick_add)
        top = QHBoxLayout()
        top.addWidget(QLabel("Page:"))
        top.addWidget(self.page)
        top.addStretch(1)
        top.addWidget(self.quick_button)
        top.addWidget(self.add_button)

        self.placing_bar = QFrame()
        self.placing_bar.setFrameShape(QFrame.Shape.StyledPanel)
        self.placing_label = QLabel()
        self.placing_label.setWordWrap(True)
        self.first_free_button = QPushButton("Put at first free spot")
        self.first_free_button.clicked.connect(self._place_first_free)
        self.keep_placing = QCheckBox("Keep placing")
        self.keep_placing.setToolTip("Stay in placing mode after each item, to add several.")
        self.stop_button = QPushButton("Stop placing")
        self.stop_button.clicked.connect(self.stop_placing)
        self.pay = paying.PayBox()
        self.pay.mode.currentIndexChanged.connect(self._pay_mode_changed)
        bar = QHBoxLayout()
        bar.addWidget(self.placing_label, 1)
        bar.addWidget(self.keep_placing)
        bar.addWidget(self.first_free_button)
        bar.addWidget(self.stop_button)
        self.experimental_note = QLabel(EXPERIMENTAL_WARNING)
        self.experimental_note.setWordWrap(True)
        self.experimental_note.setStyleSheet(theme.WARNING_STYLE)
        bar_lay = QVBoxLayout(self.placing_bar)
        bar_lay.addLayout(bar)
        bar_lay.addWidget(self.experimental_note)
        bar_lay.addWidget(self.pay)
        self.placing_bar.hide()

        self.grid = StorageGrid()
        self.grid.picture = self._picture
        self.grid.hovered.connect(self._hover)
        self.grid.left.connect(self._clear_ghost)
        self.grid.clicked.connect(self._clicked)
        self.grid.drag_moved.connect(self._drag_moved)
        self.grid.dropped.connect(self._dropped)
        self.grid_hint = QLabel(GRID_HINT)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Item", "Position", "Size"])
        self.list.setColumnWidth(0, 300)
        self.empty_note = QLabel(UNOPENED_NOTE)
        self.empty_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_note.hide()
        self.list.currentItemChanged.connect(self._list_picked)
        grid_box = QWidget()
        gl = QVBoxLayout(grid_box)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.addWidget(self.grid, 1)
        gl.addWidget(self.grid_hint)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(grid_box)
        split.addWidget(self.empty_note)
        split.addWidget(self.list)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(2, 1)
        self.grid_box = grid_box
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.placing_bar)
        lay.addWidget(split)

    def load(self, p: Profile, cat: Catalog) -> None:
        self.stop_placing()
        self.profile, self.catalog = p, cat
        self._reload(keep_page=False)

    def unload(self) -> None:
        """Show nothing (the open save has no storage file)."""
        self.stop_placing()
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
        self.quick_button.setEnabled(bool(pages) and not self._read_only)

    def restyle(self) -> None:
        """Redraw the page after a theme change (the cell colours depend on it)."""
        if self.page.count():
            self._show_page(self.page.currentIndex())

    def _show_page(self, index: int) -> None:
        self._tile_entries, self._tile_rows = [], []
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        pages = self._pages()
        unopened = 0 <= index < len(pages) and is_unopened_page(pages[index])
        self.empty_note.setVisible(unopened)
        self.grid_box.setVisible(not unopened)
        if unopened or not 0 <= index < len(pages):
            self._grid_wh, self._taken = (0, 0), None
            self.grid.set_page(0, 0, [])
            return
        gw, gh = grid_size(pages[index])
        self._grid_wh = (gw, gh)
        try:
            self._taken = occupied_cells(pages[index])
        except UnreadableInventoryError:
            self._taken = None
        facility = theme.current() == "facility"
        colours, text = ((theme.FACILITY_CELLS, theme.FACILITY_CELL_TEXT) if facility
                         else (_COLOURS, theme.CELL_TEXT))
        self.grid.grid_colour = QColor("#3a352c") if facility else QColor("#b8b8b8")
        tiles: list[Tile] = []
        drawn: set[tuple[int, int]] = set()
        top = [e for e in self._entries if e.page == index]
        self.list.blockSignals(True)
        for n, e in enumerate(top):
            (x, y), (w, h) = e.rect_min, e.rect_size
            w, h = max(w, 1), max(h, 1)
            cells = {(cx, cy) for cx in range(x, x + w) for cy in range(y, y + h)}
            row = self._list_row(self.list.invisibleRootItem(), e)
            if e.placed and 0 <= x < gw and 0 <= y < gh:
                whole = x + w <= gw and y + h <= gh and not cells & drawn
                # an item that overlaps another or runs off the page (a damaged save) is drawn
                # on its rectMin cell only, so the cells it holds do not look empty; it stays put
                tw, th = (w, h) if whole else (1, 1)
                tiles.append(Tile(
                    number=len(tiles), top=display_row(y, th, gh), col=x, w=tw, h=th,
                    name=e.name + (f" (+{_count(e.children)})" if e.children and tw * th == 1 else ""),
                    item_id=e.item_id,
                    tip="\n".join([e.name, e.item_id, f"Position {x}, {y} · {w}×{h}"]
                                  + [f"  · {c.name}" for c in e.children]),
                    colour=QColor(colours[n % len(colours)]), text=text,
                    kids=_count(e.children),
                    movable=whole and e.index >= 0 and e.rect_size != (0, 0)))
                self._tile_entries.append(e)
                self._tile_rows.append(row)
            if e.placed:
                drawn |= cells
        self.list.blockSignals(False)
        self.list.expandToDepth(0)
        self.grid.set_page(gw, gh, tiles)
        self._want_pictures()

    def _list_row(self, parent: QTreeWidgetItem, e: InvEntry) -> QTreeWidgetItem:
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
        return row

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

    # --- placing ------------------------------------------------------------------------

    def _add(self) -> None:
        if self.profile is None or self._read_only:
            return
        item = self.pick_item()
        if item is not None:
            self.start_placing(item)

    def can_start_placing(self, item: CatalogItem) -> bool:
        """A save with storage pages is open, it is not read-only, and item may be added."""
        return (self.profile is not None and not self._read_only and self.page_count() > 0
                and can_add(item))

    def ask_quick_add(self, groups, stored) -> list[CatalogItem] | None:
        """The items to add, or None if the user cancelled (tests replace this)."""
        d = QuickAddDialog(groups, stored, self, items=self.addable_items())
        d.pay.mode.setEnabled(self.profile is not None and can_pay_from(self.profile))
        d.pay.set_note("" if self.price_source() is not None else
                       "Paying in Quick add uses the wiki's prices, which are off (Settings, "
                       "Wiki).")
        try:
            if not d.exec():
                return None
            self.quick_pay_mode = d.pay_mode()
            return d.chosen()
        finally:
            d.deleteLater()

    def _quick_add(self) -> None:
        if self.profile is None or self._read_only or self.catalog is None:
            return
        groups = quick_groups(self.catalog)
        if not groups:
            QMessageBox.information(self, "Quick add", "No items can be added to storage yet.")
            return
        self.stop_placing()
        try:
            stored = stored_ids(self.profile)
        except Exception:  # noqa: BLE001 - listing never fails, but adding must not crash
            stored = set()
        self.quick_pay_mode = paying.FREE_MODE
        todo = self.ask_quick_add(groups, stored)
        if not todo:
            return
        mode = self.quick_pay_mode
        if mode == paying.FREE_MODE:
            try:
                r = add_many(self.profile, todo, skip_stored=False)  # the dialog already skipped
            except ValueError as e:
                QMessageBox.warning(self, "Cannot add items", explain("Cannot add items", e))
                return
            self._quick_added(todo, r.added, r.no_room, r.reason, [], [], FREE)
            return
        source = self.price_source()
        if source is None:
            QMessageBox.warning(self, "Quick add", "Paying in Quick add uses the wiki's prices. "
                                "Turn the wiki on in Settings, or pick Free.")
            return
        profile = self.profile
        self.quick_button.setEnabled(False)

        def fetch() -> dict[str, Prices | None]:
            out = {}
            for item in todo:
                try:
                    out[item.id] = source(item)
                except Exception:  # noqa: BLE001 - one unreachable price must not stop the rest
                    out[item.id] = None
            return out

        def done(prices: dict[str, Prices | None]) -> None:
            self.quick_button.setEnabled(not self._read_only)
            if self.profile is not profile:
                return  # another save was opened meanwhile
            self._quick_buy(todo, mode, prices)

        def failed(e) -> None:
            self.quick_button.setEnabled(not self._read_only)
            QMessageBox.warning(self, "Quick add", explain("wiki", f"Could not get prices from the wiki: {e}"))
        workers.run(fetch, done, failed)

    def _quick_buy(self, todo: list[CatalogItem], mode: str,
                   prices: dict[str, Prices | None]) -> None:
        """Show the bill, then buy (Quick add with Money or VendO)."""
        def cost_of(item: CatalogItem) -> Cost:
            p = prices.get(item.id)
            if mode == paying.MONEY:
                return Cost(money=p.price) if p is not None and p.price is not None else FREE
            return (Cost(meat=p.vend[0], metal=p.vend[1], mustard=p.vend[2])
                    if p is not None and p.vend is not None else FREE)

        unpriced = [i for i in todo if cost_of(i).free]
        ok, poor, total = plan(balance(self.profile), todo, cost_of)
        have = balance(self.profile)
        lines = [f"Pay {total.describe()} for {len(ok)} of {len(todo)} items?"]
        if not total.free:
            lines.append("This save will have " + ", ".join(
                f"{have[a] - n:,} {a}" for a, n in total.parts()) + " left (if they all fit).")
        if poor:
            lines.append(f"{len(poor)} can't be paid for and will be skipped: "
                         + ", ".join(i.name for i in poor) + ".")
        if unpriced:
            lines.append(f"{len(unpriced)} have no wiki price and go in free: "
                         + ", ".join(i.name for i in unpriced) + ".")
        lines.append("The resources come out of the save open in the editor now; nothing is "
                     "written until you click Save to source, and Restore backup undoes a save.")
        if not ok or not self.confirm_payment("Pay for Quick add", "\n\n".join(lines)):
            return
        try:
            r = buy_many(self.profile, ok, cost_of)
        except ValueError as e:
            QMessageBox.warning(self, "Cannot add items", explain("Cannot add items", e))
            return
        self._quick_added(todo, r.added, r.no_room, r.reason, poor + r.too_poor,
                          [i for i in unpriced if any(a[0] is i for a in r.added)], r.paid)

    def _quick_added(self, todo, added, no_room, reason, poor, unpriced, paid: Cost) -> None:
        self._reload(keep_page=True)
        if added:
            self.page.setCurrentIndex(added[0][1])
            self.edited.emit()
            if not paid.free:
                self.paid.emit()
            self.placed.emit()
        parts = [f"Added {len(added)} of {len(todo)}."
                 + (f" Paid {paid.describe()}." if not paid.free else "")]
        if no_room:
            parts.append(f"{len(no_room)} did not fit: " + ", ".join(i.name for i in no_room)
                         + f".\n({reason}) More pages come with Inventory Capacity on "
                         "Base & Levels.")
        if poor:
            parts.append(f"{len(poor)} skipped: not enough resources.")
        if unpriced:
            parts.append(f"{len(unpriced)} had no wiki price and went in free.")
        if added:
            parts.append("Save to keep them.")
        box = QMessageBox.warning if (no_room or poor) else QMessageBox.information
        box(self, "Quick add", "\n".join(parts))

    def start_placing(self, item: CatalogItem) -> None:
        """Enter placing mode for item: the next click on a grid cell adds it there."""
        if not self.can_start_placing(item):
            return
        self._clear_ghost()
        self.grid.cancel_drag()
        self.placing = item
        self.grid.placing = True
        self.grid.select(None)
        w, h = item.footprint
        self.placing_label.setText(PLACING_HINT.format(name=item.name, w=w, h=h))
        self.experimental_note.setVisible(experimental(item))
        self._confirmed = None
        self.pay.set_mode(paying.FREE_MODE)  # paying is always chosen again, never carried over
        self.pay.mode.setEnabled(can_pay_from(self.profile))
        self.pay.mode.setToolTip("" if can_pay_from(self.profile) else
                                 "This save has no Economy file, so items can only go in free.")
        self._show_balance()
        self.pay.set_prices(None)
        self._priced_for = None  # the wiki is asked only once a paid choice is picked
        self._price_token += 1
        self.pay.set_note("")
        self.placing_bar.show()
        self.grid.setCursor(Qt.CursorShape.CrossCursor)
        self.grid_hint.setText("")
        self.grid.setFocus()  # so Esc reaches this tab (macOS buttons do not take focus)

    def stop_placing(self) -> None:
        self._clear_ghost()
        self.placing = None
        self.grid.placing = False
        self._price_token += 1
        self.placing_bar.hide()
        self.grid.unsetCursor()
        self.grid_hint.setText(GRID_HINT)

    # --- paying ---------------------------------------------------------------------------

    def price_source(self):
        """The wiki price lookup, or None while the wiki is off."""
        return self.price_lookup if self.wiki_on() else None

    def _show_balance(self) -> None:
        p = self.profile
        self.pay.set_balance(balance(p) if p is not None and can_pay_from(p) else None)

    def _fetch_prices(self, item: CatalogItem) -> None:
        """Fill the cost boxes from the wiki in the background (only when the wiki is on)."""
        self._price_token += 1
        token = self._price_token
        source = self.price_source()
        if source is None:
            self.pay.set_note(paying.NO_WIKI_NOTE)
            return
        self.pay.set_note(paying.FETCHING_NOTE)

        def done(prices: Prices) -> None:
            if token != self._price_token:
                return  # placing stopped or moved on to another item
            self.pay.set_prices(prices)
            self.pay.set_note(paying.FOUND_NOTE if prices.known else paying.MISSING_NOTE)

        def failed(_e) -> None:
            if token == self._price_token:
                self.pay.set_note(paying.FAILED_NOTE)
        workers.run(lambda: source(item), done, failed)

    def _pay_mode_changed(self) -> None:
        self._confirmed = None
        item = self.placing
        if (item is not None and self.pay.current_mode() != paying.FREE_MODE
                and self._priced_for != item.id):
            self._priced_for = item.id
            self._fetch_prices(item)

    def confirm_payment(self, title: str, text: str) -> bool:
        """Ask before resources are taken (tests replace this)."""
        answer = QMessageBox.question(self, title, text,
                                      QMessageBox.StandardButton.Yes
                                      | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _agree_to_pay(self, item: CatalogItem, cost: Cost) -> bool:
        """Ask once per item and cost while placing; True when it may be paid."""
        if self._confirmed == (item.id, cost):
            return True
        have = balance(self.profile)
        left = ", ".join(f"{have[a] - n:,} {a}" for a, n in cost.parts())
        text = (f"Pay {cost.describe()} for {item.name}?\n\n"
                f"This save will have {left} left. The resources come out of the save open in "
                "the editor now; nothing is written until you click Save to source, and Restore "
                "backup undoes a save.")
        if self.keep_placing.isChecked():
            text += "\n\nYou won't be asked again for more of these at this price."
        if not self.confirm_payment("Pay for item", text):
            return False
        self._confirmed = (item.id, cost)
        return True

    def spot_at(self, row: int, col: int) -> tuple[int, int] | None:
        """rectMin for the placing item with its top-left corner on the hovered cell, kept on
        the page; None when not placing or the page is too small for it."""
        if self.placing is None:
            return None
        gw, gh = self._grid_wh
        w, h = (int(v) for v in self.placing.footprint)
        if w > gw or h > gh:
            return None
        x, row = min(col, gw - w), min(row, gh - h)
        return x, save_y(row, h, gh)

    def spot_fits(self, spot: tuple[int, int] | None) -> bool:
        if spot is None or self.placing is None or self._taken is None:
            return False
        w, h = (int(v) for v in self.placing.footprint)
        return fits(self._grid_wh, self._taken, *spot, w, h)

    def _clear_ghost(self) -> None:
        self.grid.clear_ghost()

    def placing_spot(self, row: int, col: int) -> tuple[int, int] | None:
        """spot_at with the placing item centred on the cell under the mouse."""
        if self.placing is None:
            return None
        w, h = (int(v) for v in self.placing.footprint)
        return self.spot_at(max(0, row - (h - 1) // 2), max(0, col - (w - 1) // 2))

    def _hover(self, row: int, col: int) -> None:
        spot = self.placing_spot(row, col)
        if spot is None:
            self._clear_ghost()
            return
        w, h = (int(v) for v in self.placing.footprint)
        self.grid.set_ghost(display_row(spot[1], h, self._grid_wh[1]), spot[0], w, h,
                            self.spot_fits(spot))

    def _clicked(self, row: int, col: int) -> None:
        if self.placing is None:
            tile = self.grid.tile_at(row, col)
            self.grid.select(tile.number if tile is not None else None)
            if tile is not None:
                self.list.blockSignals(True)
                self.list.setCurrentItem(self._tile_rows[tile.number])
                self.list.blockSignals(False)
            return
        spot = self.placing_spot(row, col)
        if spot is None:
            QMessageBox.warning(self, "Cannot add item",
                                explain("Cannot add item", f"{self.placing.name} does not fit on this page."))
            return
        self._place(self.page.currentIndex(), spot)

    def _list_picked(self, current, _previous) -> None:
        self.grid.select(self._tile_rows.index(current) if current in self._tile_rows else None)

    # --- moving ---------------------------------------------------------------------------

    def move_spot(self, number: int, top: int, col: int) -> tuple[int, int, bool]:
        """(x, y, fits) for tile `number` dragged so its top-left cell is at (top, col), kept
        on the page. fits is False when the page cannot be read or the spot is taken by another
        item (the tile's own cells do not count)."""
        e = self._tile_entries[number]
        gw, gh = self._grid_wh
        w, h = max(e.rect_size[0], 1), max(e.rect_size[1], 1)
        col = max(0, min(col, gw - w))
        top = max(0, min(top, gh - h))
        x, y = col, save_y(top, h, gh)
        if self._taken is None:
            return x, y, False
        own = {(cx, cy) for cx in range(e.rect_min[0], e.rect_min[0] + w)
               for cy in range(e.rect_min[1], e.rect_min[1] + h)}
        return x, y, fits(self._grid_wh, self._taken - own, x, y, w, h)

    def _drag_moved(self, number: int, top: int, col: int) -> None:
        e = self._tile_entries[number]
        x, y, ok = self.move_spot(number, top, col)
        w, h = max(e.rect_size[0], 1), max(e.rect_size[1], 1)
        self.grid.set_ghost(display_row(y, h, self._grid_wh[1]), x, w, h, ok)

    def _dropped(self, number: int, top: int, col: int) -> None:
        self._clear_ghost()
        if self.profile is None or self._read_only or not 0 <= number < len(self._tile_entries):
            return
        e = self._tile_entries[number]
        x, y, ok = self.move_spot(number, top, col)
        if (x, y) == e.rect_min:
            return
        if not ok:
            sound.play("error")
            return  # the red outline already said so; the item stays where it was
        try:
            move_item(self.profile, e.page, e.index, (x, y))
        except CannotMoveError as err:
            QMessageBox.warning(self, "Cannot move item", explain("Cannot move item", err))
            return
        self._reload(keep_page=True)
        moved = next((t for t, te in zip(self.grid.tiles, self._tile_entries)
                      if te.index == e.index), None)
        if moved is not None:
            self._clicked(moved.top, moved.col)
        sound.play("place")
        self.edited.emit()

    # --- pictures -------------------------------------------------------------------------

    def _picture(self, item_id: str) -> QPixmap | None:
        return self._pix.get(item_id) if self.wiki_on() else None

    def _want_pictures(self) -> None:
        """Fetch the wiki pictures of the items on the shown page (only with the wiki on)."""
        # like the Wiki tab, the wiki is contacted only while this tab is on screen
        if (self.picture_source is None or not self.wiki_on() or self.catalog is None
                or not self.isVisible()):
            return
        for e in self._tile_entries:
            iid = e.item_id
            if not iid or iid in self._pix or iid in self._pix_in_flight:
                continue
            item = self.catalog.by_id(iid)
            if item is None:
                continue
            self._pix_in_flight.add(iid)
            source = self.picture_source
            workers.run(lambda it=item, s=source: s(it),
                        lambda data, i=iid: self._picture_loaded(i, data),
                        lambda _e, i=iid: self._pix_in_flight.discard(i))

    def _picture_loaded(self, item_id: str, data: bytes | None) -> None:
        self._pix_in_flight.discard(item_id)
        pix = None
        if data:
            pix = QPixmap()
            if not pix.loadFromData(data):
                pix = None
        self._pix[item_id] = pix
        self.grid.update()

    def pictures_changed(self) -> None:
        """The wiki was turned on or off in Settings."""
        self._want_pictures()
        self.grid.update()

    def _place_first_free(self) -> None:
        self._place(None, None)

    def _place(self, page: int | None, spot: tuple[int, int] | None) -> None:
        if self.profile is None or self._read_only or self.placing is None:
            return
        item = self.placing
        self._clear_ghost()
        cost = self.pay.cost()
        if not cost.free:
            try:
                check_can_pay(self.profile, cost)
            except NotEnoughError as e:
                QMessageBox.warning(self, "Cannot pay", explain("Cannot pay", e))
                return
            if not self._agree_to_pay(item, cost):
                return
        try:
            page, _ = buy_item(self.profile, item, cost, page, spot=spot)
        except (NoRoomError, ValueError) as e:  # NotEnoughError too: nothing changed
            QMessageBox.warning(self, "Cannot add item", explain("Cannot add item", e))
            return
        self._reload(keep_page=True)
        self.page.setCurrentIndex(page)
        self._show_balance()
        if not self.keep_placing.isChecked():
            self.stop_placing()
        self.edited.emit()
        if not cost.free:
            self.paid.emit()
        self.placed.emit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._want_pictures()

    def keyPressEvent(self, event) -> None:
        # the grid and buttons pass an unused Esc up to here
        if event.key() == Qt.Key.Key_Escape and self.grid.dragging is not None:
            self.grid.cancel_drag()
            return
        if event.key() == Qt.Key.Key_Escape and self.placing is not None:
            self.stop_placing()
            return
        super().keyPressEvent(event)

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        self.grid.movable = not ro
        if ro:
            self.stop_placing()
            self.grid.cancel_drag()
        self.add_button.setEnabled(not ro and self.page.count() > 0)
        self.quick_button.setEnabled(not ro and self.page.count() > 0)


def _count(es: list[InvEntry]) -> int:
    return sum(1 + _count(e.children) for e in es)
