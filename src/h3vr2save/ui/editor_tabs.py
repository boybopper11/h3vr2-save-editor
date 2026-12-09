"""Economy, Progress and Base & Levels tabs.

Each tab shows a Profile and writes edits straight into it through model.fields; `edited` fires
after every write so the window can update its "*". Loading never writes: widget signals are
blocked while values are filled in, and a value the widget cannot show as-is is left alone.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..catalog import Catalog
from ..levels import HAS_LEVELS, MAX_LEVEL, XP_LIMIT, level_for_xp, xp_for_level
from ..model import fields
from ..model.fields import INT_MAX, Economy
from ..model.profile import Profile
from .widgets import no_wheel_unless_focused


# Storage capacity per BaseUpgrade/<Res>Capacity level (docs/research.md, Step 4); 500 at level 0.
CAPACITY = [500, 1000, 1500, 2000, 3000, 4000, 5000, 7500, 10000, 20000, 30000]
_CAP_FLAG = "extref://footlong.base/FacilityFlag/BaseUpgrade/{}Capacity"


def capacity_warnings(p: Profile, e: Economy) -> list[str]:
    """Resources above the base's storage capacity. Whether the game cuts them back is not
    confirmed, so this only warns. Nothing to warn about when the save has no Flags file."""
    if "Flags" not in p.names():
        return []
    flags = fields.get_flags(p)
    out = []
    for name, value in (("Meat", e.meat), ("Metal", e.metal), ("Mustard", e.mustard)):
        level = flags.get(_CAP_FLAG.format(name), 0)
        if isinstance(level, int) and 0 <= level < len(CAPACITY) and value > CAPACITY[level]:
            out.append(f"{name} {value:,} is above your base's {name.lower()} capacity of "
                       f"{CAPACITY[level]:,} (upgrade level {level}).")
    return out


def _spin(lo: int, hi: int) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setGroupSeparatorShown(True)
    s.setKeyboardTracking(False)  # write when typing is finished, not per keystroke
    no_wheel_unless_focused(s)  # a wheel tick while scrolling the page must not write
    return s


_ECONOMY_ATTRS = ("money", "meat", "metal", "mustard")


class EconomyTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        form = QFormLayout(self)
        self.money, self.meat, self.metal, self.mustard = (_spin(0, INT_MAX) for _ in range(4))
        self._unshown: dict[str, object] = {}  # attr -> saved value the box cannot show
        for label, box in (("Money", self.money), ("Meat", self.meat), ("Metal", self.metal),
                           ("Mustard", self.mustard)):
            form.addRow(label + ":", box)
            box.valueChanged.connect(lambda v, attr=label.lower(): self._write(attr, v))
        self.note = QLabel("")
        self.note.setWordWrap(True)
        form.addRow(self.note)
        self.warning = QLabel("")
        self.warning.setWordWrap(True)
        form.addRow(self.warning)

    def boxes(self) -> list[QSpinBox]:
        return [self.money, self.meat, self.metal, self.mustard]

    def load(self, p: Profile) -> None:
        self.profile = p
        e = fields.get_economy(p)
        self._unshown = {}
        for attr, box in zip(_ECONOMY_ATTRS, self.boxes()):
            v = getattr(e, attr)
            ok = isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= INT_MAX
            if not ok:
                # Shown as 0, but never written back unless the user sets this box.
                self._unshown[attr] = v
            box.blockSignals(True)
            box.setValue(v if ok else 0)
            box.blockSignals(False)
        self._show_note()
        self.update_warning()

    def unload(self) -> None:
        """Show nothing (the open save has no Economy file)."""
        self.profile = None
        self._unshown = {}
        for box in self.boxes():
            box.blockSignals(True)
            box.setValue(0)
            box.blockSignals(False)
        self.note.setText("")
        self.warning.setText("")

    def _show_note(self) -> None:
        self.note.setText("\n".join(
            f"The saved {attr.capitalize()} ({v!r}) is outside 0..{INT_MAX:,}; it is left unchanged "
            f"unless you set a new value." for attr, v in self._unshown.items()))

    def update_warning(self) -> None:
        if self.profile is None:
            return
        msgs = capacity_warnings(self.profile, Economy(*(b.value() for b in self.boxes())))
        self.warning.setText("" if not msgs else
                             "\n".join(msgs) + "\nThe game may cut these back; this is not "
                             "confirmed yet, so the values are saved as entered.")

    def _write(self, attr: str, value: int) -> None:
        if self.profile is None:
            return
        fields.set_economy_value(self.profile, attr, value)  # only the box that was edited
        self._unshown.pop(attr, None)
        self._show_note()
        self.update_warning()
        self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        for b in self.boxes():
            b.setEnabled(not ro)


class ProgressTab(QWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.profile: Profile | None = None
        form = QFormLayout(self)
        self.xp = _spin(0, XP_LIMIT - 1)
        self.xp.valueChanged.connect(self._write_xp)
        form.addRow("XP:", self.xp)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        form.addRow(self.note)
        self.level_label = QLabel("—")
        self.set_level = _spin(1, MAX_LEVEL)
        self.set_level_button = QPushButton("Set level")
        self.set_level_button.clicked.connect(self._apply_level)
        if HAS_LEVELS:
            form.addRow("Level:", self.level_label)
            row = QHBoxLayout()
            row.addWidget(self.set_level)
            row.addWidget(self.set_level_button)
            row.addStretch(1)
            form.addRow("Set level to:", row)
            form.addRow(QLabel(f"Setting a level writes the least XP for it. Levels go up to "
                               f"{MAX_LEVEL} here; a higher level already in the save is shown as it is."))

    def load(self, p: Profile) -> None:
        self.profile = p
        xp = fields.get_xp(p)
        level = fields.get_level(p)
        self.xp.blockSignals(True)
        if level is None:
            # Outside what the game handles: show it, but don't let the clamped box write it back.
            self.note.setText(f"The saved XP ({xp!r}) is outside 0..{XP_LIMIT - 1}; it is left "
                              f"unchanged unless you set a new value.")
            self.xp.setValue(0)
        else:
            self.note.setText("")
            self.xp.setValue(xp)
        self.xp.blockSignals(False)
        self._show_level(level)
        if level is not None:
            self.set_level.setValue(max(1, min(MAX_LEVEL, level)))

    def unload(self) -> None:
        """Show nothing (the open save has no Experience file)."""
        self.profile = None
        self.xp.blockSignals(True)
        self.xp.setValue(0)
        self.xp.blockSignals(False)
        self.note.setText("")
        self._show_level(None)

    def _show_level(self, level: int | None) -> None:
        self.level_label.setText("—" if level is None else str(level))

    def _write_xp(self, value: int) -> None:
        if self.profile is None:
            return
        fields.set_xp(self.profile, value)
        self.note.setText("")
        self._show_level(level_for_xp(value))
        self.edited.emit()

    def _apply_level(self) -> None:
        self.xp.setValue(xp_for_level(self.set_level.value()))  # writes via valueChanged

    def set_read_only(self, ro: bool) -> None:
        for w in (self.xp, self.set_level, self.set_level_button):
            w.setEnabled(not ro)


_GROUP_TITLES = {"BaseUpgrade": "Base upgrades", "LevelUnlock": "Facility level unlocks",
                 "Merchant": "Hub merchants", "Loadout": "Facility loadouts", "NPC": "Story NPCs"}
# Groups shown as an "Unlocked" checkbox: (locked value, unlocked value).
# Hub merchants: 1 = locked (the game's initial value), 2 = found, so the merchant shows in the hub.
# Facility loadouts: 0 = locked, 1 = unlocked, so the loadout can be chosen before a run.
# Story NPCs (e.g. Canned Meat): 1 = not rescued (initial), 2 = rescued, so the NPC is in the hub.
_UNLOCK_VALUES = {"Merchant": (1, 2), "Loadout": (0, 1), "NPC": (1, 2)}
# The checkbox text per group (default "Unlocked").
_CHECK_TEXT = {"NPC": "Rescued"}


class FlagsTab(QScrollArea):
    """One row per catalog flag, grouped. A flag missing from the save shows its initial value
    and is only written once the user changes it (keys are never deleted)."""

    edited = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.profile: Profile | None = None
        self._spins: dict[str, QSpinBox] = {}
        self._checks: dict[str, QCheckBox] = {}
        self.setWidget(QWidget())

    def spin_for(self, key: str) -> QSpinBox:
        return self._spins[key]

    def check_for(self, key: str) -> QCheckBox:
        return self._checks[key]

    def load(self, p: Profile, cat: Catalog) -> None:
        self.profile = p
        saved = fields.get_flags(p)
        self._spins = {}
        self._checks = {}
        body = QWidget()
        outer = QVBoxLayout(body)
        groups: dict[str, QFormLayout] = {}
        for f in cat.flags:
            if f.group not in groups:
                box = QGroupBox(_GROUP_TITLES.get(f.group, f.group))
                groups[f.group] = QFormLayout(box)
                outer.addWidget(box)
            if f.group in _UNLOCK_VALUES:
                locked, unlocked = _UNLOCK_VALUES[f.group]
                value = saved.get(f.key)
                check = QCheckBox(_CHECK_TEXT.get(f.group, "Unlocked"))
                check.setChecked(isinstance(value, int) and not isinstance(value, bool)
                                 and value >= unlocked)
                check.setToolTip(f.key + ("" if f.key in saved else "\n(not in this save yet)"))
                check.toggled.connect(lambda on, key=f.key, lo=locked, hi=unlocked: self._write(
                    key, hi if on else lo))
                groups[f.group].addRow(f.label + ":", check)
                self._checks[f.key] = check
                continue
            lo = f.min if f.min is not None else 0
            hi = f.max if f.max is not None else INT_MAX
            value = saved.get(f.key)
            shown = value if isinstance(value, int) and not isinstance(value, bool) else (
                f.initial if f.initial is not None else lo)
            # widen the range so a saved value outside it is shown, not clamped and rewritten
            spin = _spin(max(0, min(lo, shown)), min(INT_MAX, max(hi, shown)))
            spin.setValue(shown)
            spin.setToolTip(f.key + ("" if f.key in saved else "\n(not in this save yet)"))
            spin.valueChanged.connect(lambda v, key=f.key: self._write(key, v))
            label = f.label + ("" if f.key in saved else " (not set)")
            groups[f.group].addRow(label + ":", spin)
            self._spins[f.key] = spin
        if not cat.flags:
            outer.addWidget(QLabel("This catalog lists no base upgrades, level unlocks, hub merchants or loadouts."))
        outer.addStretch(1)
        self.setWidget(body)

    def unload(self) -> None:
        """Show nothing (the open save has no Flags file)."""
        self.profile = None
        self._spins = {}
        self._checks = {}
        self.setWidget(QWidget())

    def _write(self, key: str, value: int) -> None:
        if self.profile is None:
            return
        fields.set_flag(self.profile, key, value)
        self.edited.emit()

    def set_read_only(self, ro: bool) -> None:
        for w in (*self._spins.values(), *self._checks.values()):
            w.setEnabled(not ro)
