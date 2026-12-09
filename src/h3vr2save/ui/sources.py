"""Sources sidebar: headsets and their profiles, PC backups, and folders the user opened.

Each selectable row carries a source object (HeadsetSource, FolderSource or BackupSource) in
its UserRole data; status and warning rows carry None. listing_headsets() gathers what the tree
shows for every connected headset and is meant to run in a worker.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from ..backups.store import Backup
from ..devices.adb import Runner, list_devices
from ..devices.headset import SAVE_ROOT, AdbError, Headset, locked_text

ROLE = Qt.ItemDataRole.UserRole


@dataclass
class HeadsetInfo:
    headset: Headset
    model: str
    installed: bool = False
    game_version: str | None = None
    profiles: list[int] = field(default_factory=list)
    orphans: list[int] = field(default_factory=list)
    locked: list[int] = field(default_factory=list)  # profiles adb may not open
    error: str | None = None

    @property
    def label(self) -> str:
        return f"Headset ({self.model} {self.headset.serial})"


@dataclass(frozen=True)
class HeadsetSource:
    info: HeadsetInfo
    n: int

    @property
    def key(self):
        return ("headset", self.info.headset.serial, self.n)

    @property
    def label(self) -> str:
        return f"{self.info.label} Profile {self.n}"

    @property
    def save_blocked(self) -> str | None:
        if self.info.orphans:
            return orphan_text(self.info.orphans[0])
        return None


@dataclass(frozen=True)
class FolderSource:
    path: Path

    @property
    def key(self):
        return ("folder", str(self.path))

    @property
    def label(self) -> str:
        return str(self.path)

    save_blocked = None


@dataclass(frozen=True)
class BackupSource:
    backup: Backup

    @property
    def key(self):
        return ("backup", str(self.backup.path), self.backup.profile)

    @property
    def label(self) -> str:
        return f"Backup: {backup_label(self.backup)}"

    save_blocked = "Backups are never changed. Use Restore… to put one back."


def orphan_text(n: int) -> str:
    path = f"{SAVE_ROOT}/.Profile{n}.h3vr2save_old"
    return (f"Profile {n} has a leftover safety copy at {path} — saving to this headset is "
            f"blocked until it is resolved.")


def backup_label(b: Backup) -> str:
    when = b.created.strftime("%Y-%m-%d %H:%M:%S")
    if b.source == "legacy":
        origin = "(legacy, unverified)"
    elif b.source == "headset":
        origin = f"from headset {b.serial or '?'}"
    else:
        origin = "from a folder"
    return f"{when} — Profile {b.profile} {origin}"


def listing_headsets(run: Runner) -> list[HeadsetInfo]:
    """Every connected headset with its profiles and leftover safety copies. Blocking (adb);
    per-headset adb failures are kept in HeadsetInfo.error instead of raised."""
    out = []
    for dev in list_devices(run):
        info = HeadsetInfo(Headset(run, dev.serial), dev.model)
        try:
            info.installed = info.headset.game_installed()
            if info.installed:
                info.game_version = info.headset.game_version()
                info.profiles = info.headset.profiles()
                info.orphans = info.headset.orphaned_profiles()
                info.locked = info.headset.locked_profiles()
        except AdbError as e:
            info.error = str(e)
        out.append(info)
    return out


def _status(parent, text: str, warn: bool = False) -> QTreeWidgetItem:
    row = QTreeWidgetItem(parent, [text])
    row.setData(0, ROLE, None)
    row.setToolTip(0, text)
    if warn:
        row.setForeground(0, QBrush(QColor("#b35c00")))
    return row


class SourcesPanel(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setMinimumWidth(280)
        self._headsets: list[HeadsetInfo] = []
        self._headset_note: str | None = "Looking for headsets…"
        self._backups: list[Backup] = []
        self._backup_note: str | None = None
        self._folders: list[Path] = []
        self._rebuild()

    # --- content -------------------------------------------------------------------------

    def set_headsets(self, infos: list[HeadsetInfo], note: str | None = None) -> None:
        self._headsets, self._headset_note = list(infos), note
        self._rebuild()

    def set_backups(self, backups: list[Backup], note: str | None = None) -> None:
        self._backups, self._backup_note = list(backups), note
        self._rebuild()

    def headsets(self) -> list[HeadsetInfo]:
        return list(self._headsets)

    def add_folder(self, path: Path) -> QTreeWidgetItem:
        path = Path(path)
        if path not in self._folders:
            self._folders.append(path)
            self._rebuild()
        return self.find_key(FolderSource(path).key)

    def find_key(self, key) -> QTreeWidgetItem | None:
        for row in self._all_rows():
            src = row.data(0, ROLE)
            if src is not None and src.key == key:
                return row
        return None

    def _all_rows(self):
        stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while stack:
            row = stack.pop(0)
            yield row
            stack[0:0] = [row.child(i) for i in range(row.childCount())]

    def _rebuild(self) -> None:
        current = self.currentItem()
        key = current.data(0, ROLE).key if current is not None and current.data(0, ROLE) else None
        self.blockSignals(True)
        self.clear()
        if self._headset_note:
            _status(self, self._headset_note, warn=True)
        for info in self._headsets:
            head = _status(self, info.label)
            if info.error:
                _status(head, info.error, warn=True)
            elif not info.installed:
                _status(head, "H3VR2 is not installed on this headset.", warn=True)
            else:
                for n in info.orphans:
                    _status(head, orphan_text(n), warn=True)
                if not info.profiles:
                    _status(head, "No profiles yet (start the game once).")
                for n in info.profiles:
                    if n in info.locked:  # adb may not open it: shown, never selectable
                        row = _status(head, f"Profile {n}: can't be read over adb (permission denied)",
                                      warn=True)
                        row.setToolTip(0, locked_text(n))
                        continue
                    row = QTreeWidgetItem(head, [f"Profile {n}"])
                    row.setData(0, ROLE, HeadsetSource(info, n))
            head.setExpanded(True)
        pcb = _status(self, "PC backups")
        if self._backup_note:
            _status(pcb, self._backup_note, warn=True)
        for b in reversed(self._backups):  # newest first
            row = QTreeWidgetItem(pcb, [backup_label(b)])
            row.setData(0, ROLE, BackupSource(b))
            row.setToolTip(0, str(b.profile_dir))
        pcb.setExpanded(True)
        if self._folders:
            folders = _status(self, "Folders")
            for p in self._folders:
                row = QTreeWidgetItem(folders, [f"{p.parent.name}/{p.name}"])
                row.setData(0, ROLE, FolderSource(p))
                row.setToolTip(0, str(p))
            folders.setExpanded(True)
        if key is not None and (row := self.find_key(key)) is not None:
            self.setCurrentItem(row)
        self.blockSignals(False)

    def current_source(self):
        row = self.currentItem()
        return row.data(0, ROLE) if row is not None else None
