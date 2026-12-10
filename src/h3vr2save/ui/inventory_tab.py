"""Storage tab: the inventory pages as grids plus a nested list, and "Add item…".

Existing items are never edited or removed. "Add item…" offers only catalog items that
can_add() allows, then the user clicks a free cell to place it (or puts it at the first free
spot). The grid is drawn with rectMin row 0 at the bottom: the game's cell centre is
0.1 * (rectMin.y + h/2 - gridSize.y/2) in the page's local space, where y points up
(docs/research.md, Step 3). Not yet compared against the game by eye (docs/verification.md).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..catalog import Catalog, CatalogItem
from ..model.inventory import (InvEntry, NoRoomError, UnreadableInventoryError, add_many,
                               can_add, fits, grid_size, inventory_pages, is_unopened_page,
                               list_inventory, occupied_cells, stored_ids)
from ..model.profile import Profile
from ..model.purchase import (FREE, Cost, NotEnoughError, balance, buy_item, buy_many,
                              can_pay_from, check_can_pay, plan)
from ..wiki import Prices
from . import pay as paying
from . import theme, workers
from .widgets import no_wheel_unless_focused

UNOPENED_NOTE = "Empty page (not opened in the game yet)"
_COLOURS = ["#cfe8ff", "#ffe2c6", "#d8f5d0", "#f3d6f5", "#fff4b8", "#d9e0ff", "#ffd6d6"]
FITS_COLOUR, BLOCKED_COLOUR = QColor("#7fd18b"), QColor("#ff8a75")
PLACING_HINT = ("Placing {name} ({w}×{h}). Click a cell on the grid: green fits, red does not. "
                "Esc stops.")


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
    """Pick a group; one of each of its items goes to the first free spots."""

    def __init__(self, groups: list[tuple[str, list[CatalogItem]]], stored: set[str],
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Quick add to storage")
        self._groups, self._stored = groups, stored
        self.group = QComboBox()
        for label, items in groups:
            self.group.addItem(f"{label.rstrip()} ({len(items)})" if not label.startswith(" ")
                               else f"{label} ({len(items)})")
        self.skip = QCheckBox("Skip items already in storage")
        self.skip.setChecked(True)
        self.pay = paying.PayBox(editable=False)  # Quick add pays each item's wiki price
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.group.currentIndexChanged.connect(self._update)
        self.skip.toggled.connect(self._update)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Adds one of every item in a group to the first free spots. "
                             "Only item kinds confirmed to load in-game are offered."))
        lay.addWidget(self.group)
        lay.addWidget(self.skip)
        lay.addWidget(self.pay)
        lay.addWidget(self.summary)
        lay.addWidget(self.buttons)
        self._update()

    def pay_mode(self) -> str:
        return self.pay.current_mode()

    def chosen(self) -> list[CatalogItem]:
        """The items that will be added (after skipping stored ones, if asked)."""
        n = self.group.currentIndex()
        if not 0 <= n < len(self._groups):
            return []
        items = self._groups[n][1]
        return [i for i in items if not (self.skip.isChecked() and i.id in self._stored)]

    def _update(self) -> None:
        todo = self.chosen()
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(f"Add {len(todo)}")
        ok.setEnabled(bool(todo))
        self.summary.setText("You already have one of each in storage." if not todo
                             else ", ".join(i.name for i in todo))


class _LeaveFilter(QObject):
    """Calls back when the mouse leaves the grid, so the placing outline does not linger."""

    def __init__(self, on_leave):
        super().__init__()
        self._on_leave = on_leave

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Leave:
            self._on_leave()
        return False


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
        self._ghost: list[tuple] = []  # (row, col, background before, foreground before)
        self._rows: dict[tuple[int, int], QTreeWidgetItem] = {}  # anchor cell -> list row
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
        self.quick_button.setToolTip("Add one of every item in a group, such as every capsule.")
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
        bar_lay = QVBoxLayout(self.placing_bar)
        bar_lay.addLayout(bar)
        bar_lay.addWidget(self.pay)
        self.placing_bar.hide()

        self.grid = QTableWidget()
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.setWordWrap(True)
        self.grid.setMouseTracking(True)
        self.grid.cellEntered.connect(self._hover)
        self.grid.cellClicked.connect(self._clicked)
        self._leave_filter = _LeaveFilter(self._clear_ghost)
        self.grid.viewport().installEventFilter(self._leave_filter)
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
        self._ghost = []
        self._rows = {}
        self.grid.clear()
        self.grid.clearSpans()
        self.list.clear()
        pages = self._pages()
        unopened = 0 <= index < len(pages) and is_unopened_page(pages[index])
        self.empty_note.setVisible(unopened)
        self.grid.setVisible(not unopened)
        if unopened or not 0 <= index < len(pages):
            self._grid_wh, self._taken = (0, 0), None
            self.grid.setRowCount(0)
            self.grid.setColumnCount(0)
            return
        gw, gh = grid_size(pages[index])
        self._grid_wh = (gw, gh)
        try:
            self._taken = occupied_cells(pages[index])
        except UnreadableInventoryError:
            self._taken = None
        self.grid.setRowCount(gh)
        self.grid.setColumnCount(gw)
        # headers show the save's own rectMin numbers: x left to right, y bottom to top
        self.grid.setHorizontalHeaderLabels([str(x) for x in range(gw)])
        self.grid.setVerticalHeaderLabels([str(gh - 1 - r) for r in range(gh)])
        taken: set[tuple[int, int]] = set()
        top = [e for e in self._entries if e.page == index]
        colours, text = ((theme.FACILITY_CELLS, theme.FACILITY_CELL_TEXT)
                         if theme.current() == "facility" else (_COLOURS, theme.CELL_TEXT))
        for n, e in enumerate(top):
            (x, y), (w, h) = e.rect_min, e.rect_size
            w, h = max(w, 1), max(h, 1)
            cells = {(cx, cy) for cx in range(x, x + w) for cy in range(y, y + h)}
            row = self._list_row(self.list.invisibleRootItem(), e)
            if e.placed and 0 <= x < gw and 0 <= y < gh:
                cell = QTableWidgetItem(e.name + (f" (+{_count(e.children)})" if e.children else ""))
                cell.setBackground(QColor(colours[n % len(colours)]))
                cell.setForeground(text)  # fixed pairs: readable in any theme
                cell.setToolTip("\n".join([e.name, e.item_id] + [f"  · {c.name}" for c in e.children]))
                if x + w <= gw and y + h <= gh and not cells & taken:
                    r = display_row(y, h, gh)
                    self.grid.setItem(r, x, cell)
                    if w > 1 or h > 1:
                        self.grid.setSpan(r, x, h, w)
                else:
                    # overlaps another item or runs off the page (a damaged save): show its
                    # rectMin cell only, so the cells it holds do not look empty
                    r = display_row(y, 1, gh)
                    if self.grid.item(r, x) is None:
                        self.grid.setItem(r, x, cell)
                self._rows.setdefault((r, x), row)
            if e.placed:
                taken |= cells
        self.list.expandToDepth(0)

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
        d = QuickAddDialog(groups, stored, self)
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
                QMessageBox.warning(self, "Cannot add items", str(e))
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
            QMessageBox.warning(self, "Quick add", f"Could not get prices from the wiki: {e}")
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
            QMessageBox.warning(self, "Cannot add items", str(e))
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
        self.placing = item
        w, h = item.footprint
        self.placing_label.setText(PLACING_HINT.format(name=item.name, w=w, h=h))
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
        self.grid.setFocus()  # so Esc reaches this tab (macOS buttons do not take focus)

    def stop_placing(self) -> None:
        self._clear_ghost()
        self.placing = None
        self._price_token += 1
        self.placing_bar.hide()
        self.grid.unsetCursor()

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
        for r, c, before, fg in self._ghost:
            if before is None:
                self.grid.takeItem(r, c)
            elif (cell := self.grid.item(r, c)) is not None:
                cell.setBackground(before)
                cell.setForeground(fg)
        self._ghost = []

    def _hover(self, row: int, col: int) -> None:
        self._clear_ghost()
        spot = self.spot_at(row, col)
        if spot is None:
            return
        colour = FITS_COLOUR if self.spot_fits(spot) else BLOCKED_COLOUR
        w, h = (int(v) for v in self.placing.footprint)
        top = display_row(spot[1], h, self._grid_wh[1])
        for r in range(top, top + h):
            for c in range(spot[0], spot[0] + w):
                cell = self.grid.item(r, c)
                if cell is None:
                    cell = QTableWidgetItem("")
                    self.grid.setItem(r, c, cell)
                    self._ghost.append((r, c, None, None))
                else:
                    self._ghost.append((r, c, cell.background().color(), cell.foreground()))
                cell.setBackground(colour)
                cell.setForeground(theme.CELL_TEXT)  # the light green/red preview: dark text

    def _clicked(self, row: int, col: int) -> None:
        if self.placing is None:
            if (item := self._rows.get((row, col))) is not None:
                self.list.setCurrentItem(item)
            return
        spot = self.spot_at(row, col)
        if spot is None:
            QMessageBox.warning(self, "Cannot add item",
                                f"{self.placing.name} does not fit on this page.")
            return
        self._place(self.page.currentIndex(), spot)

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
                QMessageBox.warning(self, "Cannot pay", str(e))
                return
            if not self._agree_to_pay(item, cost):
                return
        try:
            page, _ = buy_item(self.profile, item, cost, page, spot=spot)
        except (NoRoomError, ValueError) as e:  # NotEnoughError too: nothing changed
            QMessageBox.warning(self, "Cannot add item", str(e))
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

    def keyPressEvent(self, event) -> None:
        # the grid and buttons pass an unused Esc up to here
        if event.key() == Qt.Key.Key_Escape and self.placing is not None:
            self.stop_placing()
            return
        super().keyPressEvent(event)

    def set_read_only(self, ro: bool) -> None:
        self._read_only = ro
        if ro:
            self.stop_placing()
        self.add_button.setEnabled(not ro and self.page.count() > 0)
        self.quick_button.setEnabled(not ro and self.page.count() > 0)


def _count(es: list[InvEntry]) -> int:
    return sum(1 + _count(e.children) for e in es)
