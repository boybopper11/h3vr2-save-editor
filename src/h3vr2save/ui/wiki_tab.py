"""Wiki tab: every item in the open save's catalog, by category, with pictures from the H3VR2
Wiki and a button to add the item to storage.

It reads the catalog only and never changes the save itself; "Add to storage…" hands over to the
Storage tab's placing mode. Pictures are off until the user turns them on (here or in Settings).
They are loaded only for items on screen, a few at a time; after a few failures in a row loading
stops until the user clicks Retry.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSplitter, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .. import wiki
from ..catalog import ITEMS, NO_FOLDER, Catalog, CatalogItem
from . import workers
from .settings import AppSettings, wiki_cache_dir

NO_SAVE_NOTE = "Open a save to browse its items."
CONSENT_TEXT = ("Item pictures (and prices, when paying for items in Storage) come from the "
                "H3VR2 Wiki (wiki.h3vr2.com). Turning this on sends only each item's game id "
                "or name to the wiki.")
SOURCE_NOTE = "Pictures and item pages: the H3VR2 Wiki (wiki.h3vr2.com), a community site."
MAX_IN_FLIGHT = 3
STOP_AFTER_FAILURES = 3
ICON = QSize(96, 72)
DETAIL_WIDTH = 300
_KIND_COLOURS = {"firearm": "#d9442b", "ammo": "#c9a043", "magazine": "#8a8d92",
                 "attachment": "#5fa8d3", "capsule": "#f2b705", "keycard": "#d9442b",
                 "container": "#c48b5a", "wearable": "#9b7bd1"}
_KIND_LABELS = {"firearm": "Firearms", "ammo": "Ammo", "magazine": "Magazines",
                "attachment": "Attachments", "capsule": "Capsules", "keycard": "Keycards",
                "container": "Containers", "wearable": "Wearables", "other": "Everything else"}
_OTHER_ITEMS = "Items without a spawner folder"


def _placeholder(kind: str) -> QIcon:
    """A plain tile in the kind's colour with its first letter (no game art)."""
    pix = QPixmap(ICON)
    pix.fill(QColor("#2a2620"))
    p = QPainter(pix)
    p.setPen(QColor(_KIND_COLOURS.get(kind, "#a39a87")))
    f = QFont()
    f.setPixelSize(30)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, (kind[:1] or "?").upper())
    p.end()
    return QIcon(pix)


def _scaled(pix: QPixmap, size: QSize) -> QPixmap:
    return pix.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def category_path(cat: Catalog, folder: str) -> str:
    segs = [s for s in folder.split("/") if s]
    return " › ".join(cat.folder_label("/".join(segs[:i + 1])) for i in range(len(segs)))


class WikiTab(QWidget):
    add_to_storage = Signal(str)  # item id
    wiki_turned_on = Signal()  # the consent button was clicked

    def __init__(self, settings: AppSettings):
        super().__init__()
        self.settings = settings
        self.catalog: Catalog | None = None
        self.can_store: Callable[[CatalogItem], bool] = lambda item: False
        self._cache: wiki.PictureCache | None = None
        self._pix: dict[str, QPixmap | None] = {}  # loaded pictures; None: the wiki has none
        self._rows: dict[str, QListWidgetItem] = {}  # item id -> grid row (current filter)
        self._queue: list[str] = []
        self._in_flight: set[str] = set()
        self._failures = 0
        self._stopped = False
        self._pumping = False
        self._placeholders: dict[str, QIcon] = {}
        self._shown: CatalogItem | None = None

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all items by name or id")
        self.search.textChanged.connect(self._filter)
        self.show_hidden = QCheckBox("Show hidden items")
        self.show_hidden.toggled.connect(self._rebuild)
        self.count = QLabel("")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.show_hidden)
        top.addWidget(self.count)

        self.consent_bar = QFrame()
        self.consent_bar.setFrameShape(QFrame.Shape.StyledPanel)
        self.consent_button = QPushButton("Use the wiki")
        self.consent_button.clicked.connect(self.turn_pictures_on)
        consent_label = QLabel(CONSENT_TEXT)
        consent_label.setWordWrap(True)
        bar = QHBoxLayout(self.consent_bar)
        bar.addWidget(consent_label, 1)
        bar.addWidget(self.consent_button)

        self.retry_bar = QFrame()
        self.retry_bar.setFrameShape(QFrame.Shape.StyledPanel)
        self.retry_label = QLabel("")
        self.retry_label.setWordWrap(True)
        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(self.retry)
        rbar = QHBoxLayout(self.retry_bar)
        rbar.addWidget(self.retry_label, 1)
        rbar.addWidget(self.retry_button)
        self.retry_bar.hide()

        self.categories = QTreeWidget()
        self.categories.setHeaderHidden(True)
        self.categories.currentItemChanged.connect(lambda *_: self._filter())

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(ICON)
        self.grid.setGridSize(QSize(ICON.width() + 40, ICON.height() + 48))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.currentItemChanged.connect(self._selected)
        self._visible_timer = QTimer(self)
        self._visible_timer.setSingleShot(True)
        self._visible_timer.setInterval(150)
        self._visible_timer.timeout.connect(self._load_visible)
        self.grid.verticalScrollBar().valueChanged.connect(lambda *_: self._visible_timer.start())

        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setMinimumHeight(180)
        self.name = QLabel("")
        self.name.setWordWrap(True)
        f = self.name.font()
        f.setPointSize(f.pointSize() + 3)
        f.setBold(True)
        self.name.setFont(f)
        self.facts = QFormLayout()
        self.open_button = QPushButton("Open on the H3VR2 Wiki")
        self.open_button.clicked.connect(self._open_page)
        self.store_button = QPushButton("Add to storage…")
        self.store_button.setToolTip("Switch to the Storage tab and click where it goes.")
        self.store_button.clicked.connect(self._store)
        buttons = QHBoxLayout()
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.store_button)
        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.addWidget(self.picture)
        dl.addWidget(self.name)
        dl.addLayout(self.facts)
        dl.addLayout(buttons)
        dl.addStretch(1)
        self.detail_hint = QLabel("Click an item to see it.")
        self.detail_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.addWidget(self.detail_hint)
        sl.addWidget(self.detail)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(side)
        scroll.setMinimumWidth(DETAIL_WIDTH + 40)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.categories)
        split.addWidget(self.grid)
        split.addWidget(scroll)
        split.setStretchFactor(1, 1)
        split.setSizes([220, 600, DETAIL_WIDTH + 40])

        self.note = QLabel(NO_SAVE_NOTE)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        source = QLabel(SOURCE_NOTE)
        source.setStyleSheet("color: gray;")
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(top)
        bl.addWidget(split, 1)
        bl.addWidget(source)
        lay = QVBoxLayout(self)
        lay.addWidget(self.consent_bar)
        lay.addWidget(self.retry_bar)
        lay.addWidget(self.note)
        lay.addWidget(self.body, 1)
        self.set_catalog(None)

    # --- catalog and filtering -------------------------------------------------------------

    def set_catalog(self, cat: Catalog | None) -> None:
        """Show this catalog's items (None: no save open)."""
        if cat is self.catalog and cat is not None:
            self.update_actions()
            return
        self.catalog = cat
        self._queue.clear()
        self.note.setVisible(cat is None)
        self.body.setVisible(cat is not None)
        self._update_bars()
        self._rebuild()

    def _items(self) -> list[CatalogItem]:
        if self.catalog is None:
            return []
        return [i for i in self.catalog.items if self.show_hidden.isChecked() or not i.hidden]

    def _rebuild(self) -> None:
        """Rebuild the category list (it depends on Show hidden), then the grid."""
        self.categories.blockSignals(True)
        self.categories.clear()
        items = self._items()
        if self.catalog is not None:
            everything = QTreeWidgetItem(self.categories, [f"All items ({len(items)})"])
            everything.setData(0, Qt.ItemDataRole.UserRole, ("all", ""))
            tree = self.catalog.tree(spawnable_only=False, show_hidden=self.show_hidden.isChecked())
            for seg in sorted((k for k in tree if k not in (ITEMS, NO_FOLDER)),
                              key=lambda k: self.catalog.folder_label(k).casefold()):
                self._category(self.categories.invisibleRootItem(), tree[seg], seg, items)
            loose = [i for i in items if not i.folders]
            if loose:
                node = QTreeWidgetItem(self.categories, [f"{_OTHER_ITEMS} ({len(loose)})"])
                node.setData(0, Qt.ItemDataRole.UserRole, ("loose", ""))
                kinds = sorted({i.kind for i in loose}, key=lambda k: _KIND_LABELS.get(k, k))
                for k in kinds:
                    n = sum(i.kind == k for i in loose)
                    child = QTreeWidgetItem(node, [f"{_KIND_LABELS.get(k, k.title())} ({n})"])
                    child.setData(0, Qt.ItemDataRole.UserRole, ("kind", k))
            self.categories.setCurrentItem(everything)
        self.categories.blockSignals(False)
        self._filter()

    def _category(self, parent: QTreeWidgetItem, node: dict, path: str, items: list) -> None:
        n = sum(any(f == path or f.startswith(path + "/") for f in i.folders) for i in items)
        row = QTreeWidgetItem(parent, [f"{self.catalog.folder_label(path)} ({n})"])
        row.setData(0, Qt.ItemDataRole.UserRole, ("folder", path))
        if path.count("/") < 1:  # two levels are enough to find things
            for seg in sorted((k for k in node if k != ITEMS),
                              key=lambda k: self.catalog.folder_label(f"{path}/{k}").casefold()):
                self._category(row, node[seg], f"{path}/{seg}", items)

    def shown_items(self) -> list[CatalogItem]:
        """The items the grid shows for the current search or category, by name."""
        items = self._items()
        text = self.search.text().strip().casefold()
        if text:
            shown = [i for i in items if text in i.name.casefold() or text in i.id.casefold()]
        else:
            cur = self.categories.currentItem()
            what, value = cur.data(0, Qt.ItemDataRole.UserRole) if cur is not None else ("all", "")
            if what == "folder":
                shown = [i for i in items
                         if any(f == value or f.startswith(value + "/") for f in i.folders)]
            elif what == "loose":
                shown = [i for i in items if not i.folders]
            elif what == "kind":
                shown = [i for i in items if not i.folders and i.kind == value]
            else:
                shown = items
        return sorted(shown, key=lambda i: i.name.casefold())

    def _filter(self, *_) -> None:
        current = self._shown.id if self._shown is not None else None
        self.grid.blockSignals(True)
        self.grid.clear()
        self._rows = {}
        self._queue.clear()
        shown = self.shown_items()
        for it in shown:
            row = QListWidgetItem(self._icon_for(it), it.name)
            row.setData(Qt.ItemDataRole.UserRole, it.id)
            row.setToolTip(f"{it.name}\n{it.id}")
            self.grid.addItem(row)
            self._rows[it.id] = row
        self.grid.blockSignals(False)
        self.count.setText(f"{len(shown)} item{'' if len(shown) == 1 else 's'}")
        if current in self._rows:
            self.grid.setCurrentItem(self._rows[current])
        else:
            self._show_detail(None)
        self._visible_timer.start()

    def _icon_for(self, it: CatalogItem) -> QIcon:
        pix = self._pix.get(it.id)
        if pix is not None:
            return QIcon(_scaled(pix, ICON))
        if it.kind not in self._placeholders:
            self._placeholders[it.kind] = _placeholder(it.kind)
        return self._placeholders[it.kind]

    # --- detail ----------------------------------------------------------------------------

    def _selected(self, row: QListWidgetItem | None, _prev=None) -> None:
        item = (self.catalog.by_id(row.data(Qt.ItemDataRole.UserRole))
                if row is not None and self.catalog is not None else None)
        self._show_detail(item)

    def _show_detail(self, item: CatalogItem | None) -> None:
        self._shown = item
        self.detail.setVisible(item is not None)
        self.detail_hint.setVisible(item is None)
        while self.facts.rowCount():
            self.facts.removeRow(0)
        if item is None:
            return
        self.name.setText(item.name)

        def fact(label: str, value: str) -> None:
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.facts.addRow(label, v)
        cats = "\n".join(category_path(self.catalog, f) for f in item.folders)
        fact("Category:", cats or _KIND_LABELS.get(item.kind, item.kind))
        fact("Type:", item.kind)
        fact("Grid size:", f"{item.footprint[0]} × {item.footprint[1]}" if item.footprint else "—")
        if item.wear_slot:
            fact("Worn on:", item.wear_slot)
        fact("Spawner:", "Can be unlocked in the VendO spawner" if item.spawnable
             else "Not in the spawner")
        fact("Storage:", "Can be stored" if item.storable else "Cannot be stored")
        if item.hidden:
            fact("Hidden:", "Yes (not shown in the game's lists)")
        fact("Game ID:", item.id)
        self._show_picture()
        self.update_actions()
        if self.settings.wiki_pictures and item.id not in self._pix:
            self._enqueue(item.id, first=True)

    def _show_picture(self) -> None:
        item = self._shown
        if item is None:
            return
        pix = self._pix.get(item.id)
        if pix is not None:
            self.picture.setPixmap(_scaled(pix, QSize(DETAIL_WIDTH - 20, DETAIL_WIDTH - 20)))
        else:
            self.picture.setPixmap(self._icon_for(item).pixmap(ICON))

    def update_actions(self) -> None:
        """Enable "Add to storage…" only when the Storage tab can place the shown item now."""
        item = self._shown
        self.store_button.setEnabled(item is not None and self.can_store(item))

    def _open_page(self) -> None:
        if self._shown is not None:
            QDesktopServices.openUrl(QUrl(wiki.page_url(self._shown)))

    def _store(self) -> None:
        if self._shown is not None and self.can_store(self._shown):
            self.add_to_storage.emit(self._shown.id)

    # --- pictures --------------------------------------------------------------------------

    def _update_bars(self) -> None:
        self.consent_bar.setVisible(self.catalog is not None and not self.settings.wiki_pictures)
        self.retry_bar.setVisible(self.catalog is not None and self.settings.wiki_pictures
                                  and self._stopped)

    def turn_pictures_on(self) -> None:
        self.settings.wiki_pictures = True
        self.wiki_turned_on.emit()
        self.pictures_changed()

    def pictures_changed(self) -> None:
        """The setting changed (here or in Settings)."""
        if not self.settings.wiki_pictures:
            self._queue.clear()
        self._stopped, self._failures = False, 0
        self._update_bars()
        self._load_visible()
        if self._shown is not None and self.settings.wiki_pictures and self._shown.id not in self._pix:
            self._enqueue(self._shown.id, first=True)

    def retry(self) -> None:
        self._stopped, self._failures = False, 0
        self._update_bars()
        self._load_visible()
        if self._shown is not None and self._shown.id not in self._pix:
            self._enqueue(self._shown.id, first=True)

    def visible_ids(self) -> list[str]:
        view = self.grid.viewport().rect()
        out = []
        for n in range(self.grid.count()):
            row = self.grid.item(n)
            if self.grid.visualItemRect(row).intersects(view):
                out.append(row.data(Qt.ItemDataRole.UserRole))
        return out

    def _may_load(self) -> bool:
        """Pictures are on, loading has not stopped, and this tab is on screen (an opened save
        never contacts the wiki while the user is on another tab)."""
        return (self.settings.wiki_pictures and not self._stopped and self.catalog is not None
                and self.isVisible())

    def _load_visible(self) -> None:
        if not self._may_load():
            return
        # what is on screen now replaces what was queued for an earlier scroll position
        shown = self._shown.id if self._shown is not None else None
        want = ([shown] if shown is not None else []) + self.visible_ids()
        self._queue = [i for i in dict.fromkeys(want)
                       if i not in self._pix and i not in self._in_flight]
        self._pump()

    def _enqueue(self, item_id: str, first: bool = False) -> None:
        if not self._may_load() or item_id in self._in_flight or item_id in self._pix:
            return
        if item_id in self._queue:
            self._queue.remove(item_id)
        if first:
            self._queue.insert(0, item_id)
        else:
            self._queue.append(item_id)
        self._pump()

    def _pump(self) -> None:
        if self._pumping:  # a result delivered inline (tests) lands here: the loop below goes on
            return
        self._pumping = True
        try:
            self._pump_loop()
        finally:
            self._pumping = False

    def _pump_loop(self) -> None:
        while self._queue and len(self._in_flight) < MAX_IN_FLIGHT and not self._stopped:
            item_id = self._queue.pop(0)
            item = self.catalog.by_id(item_id) if self.catalog is not None else None
            if item is None:
                continue
            if self._cache is None:
                self._cache = wiki.PictureCache(wiki_cache_dir())
            self._in_flight.add(item_id)
            cache = self._cache
            workers.run(lambda it=item, c=cache: _fetch(c, it),
                        lambda data, i=item_id: self._loaded(i, data),
                        lambda e, i=item_id: self._failed(i, e))

    def _loaded(self, item_id: str, data: bytes | None) -> None:
        self._in_flight.discard(item_id)
        self._failures = 0
        pix = None
        if data is not None:
            pix = QPixmap()
            if not pix.loadFromData(data):
                pix = None
        self._pix[item_id] = pix
        if pix is not None and (row := self._rows.get(item_id)) is not None:
            row.setIcon(QIcon(_scaled(pix, ICON)))
        if self._shown is not None and self._shown.id == item_id:
            self._show_picture()
        self._pump()

    def _failed(self, item_id: str, e: BaseException) -> None:
        self._in_flight.discard(item_id)
        self._failures += 1
        if self._failures >= STOP_AFTER_FAILURES:
            self._stopped = True
            self._queue.clear()
            self.retry_label.setText(f"Pictures stopped loading: {e}")
            self._update_bars()
        # otherwise it stays unloaded until it is on screen again (no retry loop)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._visible_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._visible_timer.start()


def _fetch(cache: wiki.PictureCache, item: CatalogItem) -> bytes | None:
    """Worker thread: the cached picture, or fetch and cache it."""
    hit = cache.get(item.id)
    if hit is not None:
        return hit.data
    data = wiki.fetch_picture(item)
    cache.put(item.id, data)
    return data
