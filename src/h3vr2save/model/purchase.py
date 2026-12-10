"""Paying for items added to storage, from the save's Economy (Money, Meat, Metal, Mustard).

Ported from the Venture edition's buyItem: everything is checked first, then the item is stored,
then only the resources being charged are taken off. If the item does not fit, nothing is paid;
if the save cannot pay, nothing is stored. VendOS is never touched (VendO costs are paid from the
Meat, Metal and Mustard counts in Economy, as in the game's own vending), and a save without an
Economy file cannot pay at all (the editor never creates files).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field, fields as dc_fields
from typing import Callable

from ..catalog import CatalogItem
from .fields import INT_MAX
from .inventory import NoRoomError, add_item
from .profile import Profile

ECONOMY = "Economy"
_KEYS = {"money": "Money", "meat": "Meat", "metal": "Metal", "mustard": "Mustard"}


@dataclass(frozen=True)
class Cost:
    money: int = 0
    meat: int = 0
    metal: int = 0
    mustard: int = 0

    def __post_init__(self):
        for f in dc_fields(self):
            v = getattr(self, f.name)
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= INT_MAX:
                raise ValueError(f"{f.name} cost must be a whole number from 0 to {INT_MAX}")

    def parts(self) -> list[tuple[str, int]]:
        """(field, amount) for every resource this costs, in Money, Meat, Metal, Mustard order."""
        return [(a, getattr(self, a)) for a in _KEYS if getattr(self, a)]

    @property
    def free(self) -> bool:
        return not self.parts()

    def __add__(self, other: "Cost") -> "Cost":
        return Cost(**{a: min(INT_MAX, getattr(self, a) + getattr(other, a)) for a in _KEYS})

    def describe(self) -> str:
        """"400 money" or "50 meat, 250 mustard"; "nothing" when free."""
        return ", ".join(f"{n:,} {a}" for a, n in self.parts()) or "nothing"


FREE = Cost()


class NotEnoughError(ValueError):
    """The save cannot pay: no Economy file, an unusual value, or too little of something."""


def can_pay_from(p: Profile) -> bool:
    """The save has an Economy file to pay from."""
    return ECONOMY in p.names()


def balance(p: Profile) -> dict[str, object]:
    """The saved Money, Meat, Metal and Mustard (as saved, even if unusual)."""
    d = p.data(ECONOMY)
    return {a: d.get(k) for a, k in _KEYS.items()}


def _usable(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= INT_MAX


def shortfalls(have: dict[str, object], cost: Cost) -> list[str]:
    """Why have cannot pay cost (empty when it can)."""
    out = []
    for a, n in cost.parts():
        v = have.get(a)
        if not _usable(v):
            out.append(f"{_KEYS[a]} (the save holds {v!r}, which the editor will not change)")
        elif v < n:
            out.append(f"{_KEYS[a]} (need {n:,}, have {v:,})")
    return out


def check_can_pay(p: Profile, cost: Cost) -> None:
    if cost.free:
        return
    if not can_pay_from(p):
        raise NotEnoughError("This save has no Economy file to pay from.")
    short = shortfalls(balance(p), cost)
    if short:
        raise NotEnoughError("Not enough resources: " + "; ".join(short) + ".")


def _pay(p: Profile, cost: Cost) -> None:
    d = p.data(ECONOMY)
    for a, n in cost.parts():
        d[_KEYS[a]] -= n  # only the fields being charged change
    p.set_data(ECONOMY, d)


def buy_item(p: Profile, item: CatalogItem, cost: Cost = FREE, page: int | None = None, *,
             spot: tuple[int, int] | None = None,
             rng: random.Random | None = None) -> tuple[int, tuple[int, int]]:
    """add_item, paying cost from Economy. Raises NotEnoughError (nothing changes) when the save
    cannot pay, and whatever add_item raises (nothing is paid) when the item cannot go in."""
    check_can_pay(p, cost)
    placed = add_item(p, item, page, spot=spot, rng=rng)
    if not cost.free:
        _pay(p, cost)
    return placed


@dataclass
class BuyManyResult:
    added: list[tuple[CatalogItem, int, tuple[int, int]]] = field(default_factory=list)
    no_room: list[CatalogItem] = field(default_factory=list)
    too_poor: list[CatalogItem] = field(default_factory=list)
    reason: str = ""  # why the no_room items were not added (the last refusal)
    paid: Cost = FREE


def plan(have: dict[str, object], items: list[CatalogItem],
         cost_of: Callable[[CatalogItem], Cost]) -> tuple[list[CatalogItem], list[CatalogItem], Cost]:
    """What buying items in order would do with this much to spend, before any room check:
    (affordable, too poor, total paid). Used to show the bill before anything changes."""
    left = dict(have)
    ok, poor, total = [], [], FREE
    for item in items:
        c = cost_of(item)
        if shortfalls(left, c):
            poor.append(item)
            continue
        for a, n in c.parts():
            left[a] -= n
        ok.append(item)
        total = total + c
    return ok, poor, total


def buy_many(p: Profile, items: list[CatalogItem], cost_of: Callable[[CatalogItem], Cost], *,
             rng: random.Random | None = None) -> BuyManyResult:
    """Buy one of each item at the first free spots, in order. Items the save can no longer pay
    for go in too_poor, items that do not fit in no_room; the rest stay bought."""
    rng = rng or random.Random()
    result = BuyManyResult()
    for item in items:
        c = cost_of(item)
        try:
            page, spot = buy_item(p, item, c, rng=rng)
        except NotEnoughError:
            result.too_poor.append(item)
            continue
        except (NoRoomError, ValueError) as e:  # UnreadableInventoryError is a ValueError
            result.no_room.append(item)
            result.reason = str(e)
            continue
        result.added.append((item, page, spot))
        result.paid = result.paid + c
    return result
