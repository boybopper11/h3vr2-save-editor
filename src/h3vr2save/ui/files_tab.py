"""All files tab: every value of every save file, searchable, editable in the files the editor
writes anyway (see model/rawedit.py for what is refused and why)."""
from __future__ import annotations

from .troubleshooting import explain
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..model import rawedit
from ..model.profile import Profile
from . import theme
from .widgets import no_wheel_unless_focused

MAX_ROWS = 2000
EDITABLE_NOTE = ("Advanced: a change here goes straight into the file, with only its kind of "
                 "value checked. The other tabs check values for you, so use them where you can. "
                 "Nothing is written until you click Save to source.")
READ_ONLY_NOTE = "The editor never writes this file, so it is shown read-only."
PATH, KIND, VALUE = range(3)


class FilesTab(QWidget):
    edited = Signal()
    raw_edited = Signal(str)  # a file changed here (other tabs showing it should reload)

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        self._read_only = True
        self._leaves: dict[str, list[tuple[tuple, object]]] = {}  # per file, until changed
        self.undo: tuple[str, dict] | None = None  # (file, data before the last edit)
        self._paths: list[tuple] = []  # the real path of each shown row, never read from text

        self.file = no_wheel_unless_focused(QComboBox())
        self.file.currentIndexChanged.connect(self._fill)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names or values…")
        self.search.setClearButtonEnabled(True)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self._fill)
        self.search.textChanged.connect(self._debounce.start)
        self.numbers = QCheckBox("Numbers only")
        self.numbers.toggled.connect(self._fill)
        self.count = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("File:"))
        top.addWidget(self.file)
        top.addWidget(self.search, 1)
        top.addWidget(self.numbers)
        top.addWidget(self.count)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Name", "Kind", "Value"])
        self.table.verticalHeader().hide()
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(PATH, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(KIND, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(VALUE, QHeaderView.ResizeMode.Interactive)  # names need the room
        self.table.setColumnWidth(VALUE, 300)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # keep the end of long names
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.itemChanged.connect(self._changed)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.note)
        lay.addWidget(self.table)
        self.unload()

    # --- loading ---------------------------------------------------------------------------

    def load(self, p: Profile) -> None:
        self.profile = p
        self.refresh()

    def unload(self) -> None:
        self.profile = None
        self._leaves = {}
        self.file.blockSignals(True)
        self.file.clear()
        self.file.blockSignals(False)
        self._fill()

    def refresh(self) -> None:
        """Read the files again (another tab may have changed them)."""
        self._leaves = {}
        self._list_files()
        self._fill()

    def set_read_only(self, ro: bool) -> None:
        if ro != self._read_only:
            self._read_only = ro
            self._fill()

    def current_file(self) -> str | None:
        return self.file.currentData()

    def _list_files(self) -> None:
        keep = self.current_file()
        p = self.profile
        names = rawedit.shown_files(p) if p is not None else []
        dirty = p.dirty() if p is not None else set()
        self.file.blockSignals(True)
        self.file.clear()
        for n in names:
            label = n + ("" if rawedit.can_edit(n) else " (read-only)") + (" *" if n in dirty else "")
            self.file.addItem(label, n)
        if keep in names:
            self.file.setCurrentIndex(names.index(keep))
        self.file.blockSignals(False)

    def _values(self, name: str) -> list[tuple[tuple, object]] | None:
        if name not in self._leaves:
            try:
                self._leaves[name] = rawedit.leaves(self.profile.data(name))
            except Exception:  # noqa: BLE001 - a damaged file is shown as unreadable
                return None
        return self._leaves[name]

    def editable(self) -> bool:
        name = self.current_file()
        return name is not None and rawedit.can_edit(name) and not self._read_only

    def _fill(self) -> None:
        name = self.current_file()
        self.table.blockSignals(True)  # filling must never count as an edit
        self.table.setRowCount(0)
        self._paths = []
        if self.profile is None or name is None:
            self.note.setText("Open a save to see its files.")
            self.note.setStyleSheet("")
            self.count.setText("")
            self.table.blockSignals(False)
            return
        values = self._values(name)
        if values is None:
            self.note.setText(f"{name} cannot be read.")
            self.note.setStyleSheet(theme.ERROR_STYLE)
            self.count.setText("")
            self.table.blockSignals(False)
            return
        can = self.editable()
        self.note.setText(EDITABLE_NOTE if rawedit.can_edit(name) else READ_ONLY_NOTE)
        self.note.setStyleSheet(theme.WARNING_STYLE if rawedit.can_edit(name) else "")
        text = self.search.text().strip().lower()
        rows = [(path, v) for path, v in values
                if (not self.numbers.isChecked()
                    or (isinstance(v, (int, float)) and not isinstance(v, bool)))
                and (not text or text in _path_text(path).lower()
                     or text in rawedit.show(v).lower())]
        self.count.setText(f"{len(rows):,} of {len(values):,} values")
        shown = rows[:MAX_ROWS]
        self.table.setRowCount(len(shown) + (1 if len(rows) > MAX_ROWS else 0))
        for r, (path, v) in enumerate(shown):
            key = QTableWidgetItem(_path_text(path))
            key.setToolTip(key.text())
            self._paths.append(path)
            key.setFlags(key.flags() & ~Qt.ItemFlag.ItemIsEditable)
            kind = QTableWidgetItem(rawedit.kind(v))
            kind.setFlags(kind.flags() & ~Qt.ItemFlag.ItemIsEditable)
            val = QTableWidgetItem(rawedit.show(v))
            if not (can and v is not None):
                val.setFlags(val.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, PATH, key)
            self.table.setItem(r, KIND, kind)
            self.table.setItem(r, VALUE, val)
        if len(rows) > MAX_ROWS:
            more = QTableWidgetItem(f"Showing {MAX_ROWS:,} of {len(rows):,}. Search to narrow "
                                    "it down.")
            more.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(MAX_ROWS, PATH, more)
            self.table.setSpan(MAX_ROWS, 0, 1, 3)
        self.table.blockSignals(False)

    # --- editing ---------------------------------------------------------------------------

    def _changed(self, item: QTableWidgetItem) -> None:
        if item.column() != VALUE or self.profile is None:
            return
        name = self.current_file()
        if item.row() >= len(self._paths):
            return
        path = self._paths[item.row()]
        old = dict(self._values(name)).get(path)
        before = self.profile.data(name)
        try:
            new = rawedit.parse(old, item.text())
            rawedit.set_value(self.profile, name, path, new)
        except rawedit.RawEditError as e:
            QMessageBox.warning(self, "Can't change this value", explain("Can't change this value", e))
            self._set_text(item, rawedit.show(old))
            return
        self.undo = (name, before)
        self._leaves.pop(name, None)
        self._set_text(item, rawedit.show(new))
        self._list_files()  # the * on changed files
        self.raw_edited.emit(name)
        self.edited.emit()

    def _set_text(self, item: QTableWidgetItem, text: str) -> None:
        self.table.blockSignals(True)
        item.setText(text)
        self.table.blockSignals(False)

    def set_value_at(self, row: int, text: str) -> None:
        """Type text into a value cell, as if the user had (for tests)."""
        self.table.item(row, VALUE).setText(text)

    def row_of(self, path: tuple) -> int | None:
        return self._paths.index(path) if path in self._paths else None


def _path_text(path: tuple) -> str:
    return " › ".join(f"[{k}]" if isinstance(k, int) else str(k) for k in path)
