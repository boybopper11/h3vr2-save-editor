"""The "Pay with" controls for adding items to storage (placing and Quick add).

Free is always the default. Picking Money or VendO shows a warning that the save's resources go
down as items go in; the Storage tab also asks before the first payment (see inventory_tab).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QVBoxLayout,
                               QWidget)

from ..model.fields import INT_MAX
from ..model.purchase import FREE, Cost
from ..wiki import Prices
from . import theme
from .widgets import no_wheel_unless_focused

FREE_MODE, MONEY, VENDO = "free", "money", "vendo"
MODES = ((FREE_MODE, "Free (nothing is taken)"),
         (MONEY, "Money (the wiki's sell price)"),
         (VENDO, "VendO cost (meat, metal, mustard)"))
MODE_TIPS = {
    FREE_MODE: "The item goes in and the save's Money, Meat, Metal and Mustard stay as they are.",
    MONEY: "Takes Money from this save. The wiki lists this amount under Sellable, so the "
           "game's own store may charge a different amount. You can change it.",
    VENDO: "Takes Meat, Metal and Mustard from this save, the cost the wiki lists for getting "
           "the item from a VendO machine. You can change it.",
}
WARNING = ("Paying takes these resources from this save's Economy as each item goes in. They "
           "come back only if you don't save, or with Restore backup.")
NO_WIKI_NOTE = ("Prices from the wiki are off (Settings, Wiki). Type a price, or pick Free.")
FETCHING_NOTE = "Getting prices from the wiki…"
FOUND_NOTE = "Prices from the H3VR2 Wiki. You can change them."
MISSING_NOTE = "The wiki has no price for this item. Type one in, or pick Free."
FAILED_NOTE = "Could not reach the wiki for prices. Type one in, or pick Free."
FIELDS = (("money", "Money"), ("meat", "Meat"), ("metal", "Metal"), ("mustard", "Mustard"))


class PayBox(QWidget):
    """Mode, the cost boxes (when editable) with what the save has, a note and the warning."""

    def __init__(self, editable: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.editable = editable
        self.mode = no_wheel_unless_focused(QComboBox())
        for key, label in MODES:
            self.mode.addItem(label, key)
            self.mode.setItemData(self.mode.count() - 1, MODE_TIPS[key],
                                  Qt.ItemDataRole.ToolTipRole)
        self.mode.setToolTip("How to pay for items as they go into storage. "
                             "Free leaves the save's resources alone.")
        self.boxes: dict[str, QSpinBox] = {}
        self.have: dict[str, QLabel] = {}
        self._labels: dict[str, QLabel] = {}
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(QLabel("Pay with:"))
        top.addWidget(self.mode)
        top.addStretch(1)
        costs = QHBoxLayout()  # the cost boxes side by side on one row, so the grid keeps height
        costs.setContentsMargins(0, 0, 0, 0)
        for attr, label in FIELDS:
            box = no_wheel_unless_focused(QSpinBox())
            box.setRange(0, INT_MAX)
            box.setGroupSeparatorShown(True)
            have = QLabel()
            have.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
            self.boxes[attr], self.have[attr] = box, have
            self._labels[attr] = QLabel(label + ":")
            costs.addWidget(self._labels[attr])
            costs.addWidget(box, 1)
            costs.addWidget(have)
            costs.addSpacing(12)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.warning = QLabel(WARNING)
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(theme.WARNING_STYLE)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addLayout(costs)
        lay.addWidget(self.note)
        lay.addWidget(self.warning)
        self.mode.currentIndexChanged.connect(self._update)
        self._update()

    def current_mode(self) -> str:
        return self.mode.currentData()

    def set_mode(self, mode: str) -> None:
        self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))

    def cost(self) -> Cost:
        """What one item costs as the boxes stand (FREE in Free mode)."""
        m = self.current_mode()
        if m == MONEY:
            return Cost(money=self.boxes["money"].value())
        if m == VENDO:
            return Cost(meat=self.boxes["meat"].value(), metal=self.boxes["metal"].value(),
                        mustard=self.boxes["mustard"].value())
        return FREE

    def set_prices(self, prices: Prices | None) -> None:
        """Fill the boxes from the wiki's prices (0 where it has none)."""
        p = prices or Prices(None, None)
        self.boxes["money"].setValue(p.price or 0)
        for attr, v in zip(("meat", "metal", "mustard"), p.vend or (0, 0, 0)):
            self.boxes[attr].setValue(v)

    def set_balance(self, have: dict[str, object] | None) -> None:
        for attr, label in self.have.items():
            v = (have or {}).get(attr)
            label.setText(f"you have {v:,}" if isinstance(v, int) and not isinstance(v, bool)
                          else "the save has none" if have is None else f"saved as {v!r}")

    def set_note(self, text: str) -> None:
        self.note.setText(text)
        self._update()

    def _update(self) -> None:
        m = self.current_mode()
        show = {MONEY: ("money",), VENDO: ("meat", "metal", "mustard")}.get(m, ())
        for attr in self.boxes:
            visible = self.editable and attr in show
            for w in (self.boxes[attr], self.have[attr], self._labels[attr]):
                w.setVisible(visible)
        self.note.setVisible(m != FREE_MODE and bool(self.note.text()))
        self.warning.setVisible(m != FREE_MODE)
        self.mode.setToolTip(MODE_TIPS[m])
