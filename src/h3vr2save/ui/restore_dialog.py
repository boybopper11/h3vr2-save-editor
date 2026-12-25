"""Restore dialog: choose where a backup goes.

Only Profile<N> slots that already exist on the target are offered, with the backup's own slot
number selected when it is there. "Experimental: restore into a new slot" unlocks 0..9 (spec:
the game may keep a profile index we must not touch, so new slots stay behind this toggle).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .troubleshooting import explain
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QWidget)

from ..backups.store import Backup
from ..devices.headset import Headset, RemoteHeadset
from . import theme, workers

MAX_SLOT = 9
NO_SLOTS_HINT = ("No save slots on this headset yet — start the game once, or tick Experimental "
                 "to restore into a new slot.")
_PROFILE = re.compile(r"^Profile(\d+)$")


@dataclass
class RestoreTarget:
    label: str
    target: RemoteHeadset | Path  # a headset, or the folder that holds the Profile<N> folders
    slots: list[int]
    blocked: str | None = None  # why nothing may be restored here (a leftover safety copy)


def folder_slots(folder: Path) -> list[int]:
    """Profile<N> folders directly inside folder."""
    found = (_PROFILE.match(p.name) for p in Path(folder).iterdir() if p.is_dir())
    return sorted(int(m.group(1)) for m in found if m)


def _describe(b: Backup) -> str:
    when = b.created.strftime("%Y-%m-%d %H:%M:%S") if b.created else "?"
    return f"Profile {b.profile} from {when}"


class RestoreDialog(QDialog):
    def __init__(self, backup: Backup, targets: list[RestoreTarget], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Restore backup")
        self.backup = backup
        self._targets = list(targets)
        form = QFormLayout(self)
        form.addRow(QLabel(f"Restore {_describe(backup)}. What is in the chosen slot now is "
                           f"backed up first, then replaced by the backup's files unchanged."))
        self.target_combo = QComboBox()
        for t in self._targets:
            self.target_combo.addItem(t.label)
        self.target_combo.currentIndexChanged.connect(self._fill_slots)
        folder = QPushButton("Folder…")
        folder.clicked.connect(self._pick_folder)
        row = QHBoxLayout()
        row.addWidget(self.target_combo, 1)
        row.addWidget(folder)
        form.addRow("Target:", row)
        self.slot_combo = QComboBox()
        form.addRow("Profile slot:", self.slot_combo)
        self.experimental = QCheckBox("Experimental: restore into a new slot")
        self.experimental.setToolTip("Not yet tested in-game: the game may not pick up a "
                                     "Profile folder it did not create.")
        self.experimental.toggled.connect(self._fill_slots)
        form.addRow(self.experimental)
        self.hint_label = QLabel(NO_SLOTS_HINT)
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(False)
        form.addRow(self.hint_label)
        self.blocked_label = QLabel("")
        self.blocked_label.setWordWrap(True)
        self.blocked_label.setStyleSheet(theme.WARNING_STYLE + " padding: 2px 4px;")
        form.addRow(self.blocked_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Restore")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.slot_combo.currentIndexChanged.connect(self._update_ok)
        self._fill_slots()

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Folder that holds the Profile folders (for example SaveData)")
        if not path:
            return
        if _PROFILE.match(Path(path).name):
            path = str(Path(path).parent)  # a Profile<N> folder itself: use the folder holding it

        def done(slots: list[int]) -> None:
            self._targets.append(RestoreTarget(path, Path(path), slots))
            self.target_combo.addItem(path)
            self.target_combo.setCurrentIndex(self.target_combo.count() - 1)

        workers.run(lambda: folder_slots(Path(path)), done,
                    lambda e: QMessageBox.critical(self, "Cannot read folder", explain("Cannot read folder", e)))

    def current_target(self) -> RestoreTarget | None:
        i = self.target_combo.currentIndex()
        return self._targets[i] if 0 <= i < len(self._targets) else None

    def slot_numbers(self) -> list[int]:
        return [self.slot_combo.itemData(i) for i in range(self.slot_combo.count())]

    def _fill_slots(self, *_):
        t = self.current_target()
        previous = self.slot_combo.currentData()
        slots = list(range(MAX_SLOT + 1)) if self.experimental.isChecked() else (t.slots if t else [])
        self.slot_combo.clear()
        for n in slots:
            exists = t is not None and n in t.slots
            self.slot_combo.addItem(f"Profile {n}" + ("" if exists else " (new)"), n)
        want = previous if previous in slots else self.backup.profile
        # Never fall back to another slot: if the backup's own slot is not there, the user picks.
        self.slot_combo.setCurrentIndex(slots.index(want) if want in slots else -1)
        no_slots = (t is not None and isinstance(t.target, RemoteHeadset) and not t.slots
                    and not self.experimental.isChecked())
        self.hint_label.setVisible(no_slots)
        self._update_ok()

    def _update_ok(self, *_):
        t = self.current_target()
        blocked = t.blocked if t is not None else None
        self.blocked_label.setText(blocked or "")
        self.blocked_label.setVisible(bool(blocked))
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok) if hasattr(self, "buttons") else None
        if ok is not None:
            ok.setEnabled(blocked is None and self.slot_combo.currentIndex() >= 0)

    def chosen(self) -> tuple[RemoteHeadset | Path, int] | tuple[None, None]:
        t = self.current_target()
        n = self.slot_combo.currentData()
        if t is None or n is None or t.blocked is not None or self.slot_combo.currentIndex() < 0:
            return None, None
        return t.target, n
