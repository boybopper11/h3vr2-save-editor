"""The All files tab's raw editing: every value in a save file, by its path.

Ported from the Venture edition's "All files" tab. Only single values change, never the shape of a
file (no keys or list entries are added or removed), and each value keeps its type. The files the
editor writes anyway (profile.WRITABLE) can be edited; every other file is shown read-only. Files
that hold run, score or statistics data are never listed or written, nor is any file whose name
looks like one (a newer game version may add more). The paid preorder gloves can never be put into
a save this way. Saving still goes through the usual guards (no save with a run in progress, or a
save that never ran), which read the run-state file directly.
"""
from __future__ import annotations

import math
import re

from ..catalog import EXCLUDED_ITEMS
from .profile import WRITABLE, Profile

# Run, score and statistics files are recognised by name only (this module never names them, as
# test_no_score_code requires): the run-state and run-history files both contain "Run", the
# play statistics file ends in "Stats". "stats", not "stat": PlayerHubState is written by the
# editor. Anything a newer game adds with such a name is hidden too.
_HIDDEN_LIKE = re.compile(r"run|score|stats|statistic|leader|daily", re.IGNORECASE)
INT64 = (-2**63, 2**63 - 1)
_EXCLUDED_NAMES = tuple(i.rstrip("/").rsplit("/", 1)[-1].lower() for i in EXCLUDED_ITEMS)


class RawEditError(ValueError):
    """The value cannot be set; the message is meant for the user."""


def hidden(name: str) -> bool:
    return bool(_HIDDEN_LIKE.search(name))


def shown_files(p: Profile) -> list[str]:
    """The save's files the All files tab lists, in name order."""
    return sorted(n for n in p.names() if not hidden(n))


def can_edit(name: str) -> bool:
    return name in WRITABLE and not hidden(name)


def leaves(o, path: tuple = ()) -> list[tuple[tuple, object]]:
    """Every value that is not an object or list, with its path (keys and list indexes)."""
    out: list[tuple[tuple, object]] = []
    stack = [(path, o)]
    while stack:
        p_, v = stack.pop()
        if isinstance(v, dict):
            stack.extend((p_ + (k,), v[k]) for k in reversed(list(v)))
        elif isinstance(v, list):
            stack.extend((p_ + (i,), v[i]) for i in reversed(range(len(v))))
        else:
            out.append((p_, v))
    return out


def kind(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true/false"
    if isinstance(v, int):
        return "whole number"
    if isinstance(v, float):
        return "number"
    return "text"


def show(v) -> str:
    """How a value is shown in the table (and typed back in)."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return v if isinstance(v, str) else repr(v) if isinstance(v, float) else str(v)


def parse(old, text: str):
    """text as a value of old's type, or RawEditError."""
    t = text.strip()
    if old is None:
        raise RawEditError("This value is empty (null) in the file, and the editor does not "
                           "change what kind of value it is.")
    if isinstance(old, bool):  # before int: True is an int in Python
        if t.lower() not in ("true", "false"):
            raise RawEditError("Enter true or false.")
        return t.lower() == "true"
    if isinstance(old, int):
        digits = t.replace(",", "").replace("_", "")
        if not re.fullmatch(r"[+-]?\d+", digits):
            raise RawEditError("Enter a whole number (this value has no decimals).")
        n = int(digits)
        if not INT64[0] <= n <= INT64[1]:
            raise RawEditError("That number is too large for the game.")
        return n
    if isinstance(old, float):
        try:
            x = float(t.replace(",", ""))
        except ValueError:
            raise RawEditError("Enter a number.") from None
        if not math.isfinite(x):
            raise RawEditError("Enter an ordinary number.")
        return x
    return text  # text is kept exactly as typed


def _excluded_count(data) -> int:
    """How often the excluded items' names appear in the file's text values, in any case."""
    return sum(v.lower().count(e) for _, v in leaves(data) if isinstance(v, str)
               for e in _EXCLUDED_NAMES)


def set_value(p: Profile, name: str, path: tuple, value) -> None:
    """Set one value. Refuses read-only and hidden files, paths that do not lead to a value,
    a different type, and anything that would add the paid preorder gloves."""
    if hidden(name):
        raise RawEditError(f"{name} is never changed by the editor.")
    if not can_edit(name):
        raise RawEditError(f"{name} is shown read-only: the editor never writes it.")
    data = p.data(name)
    parent = data
    try:
        for k in path[:-1]:
            parent = parent[k]
        old = parent[path[-1]]
    except (KeyError, IndexError, TypeError):
        raise RawEditError("That value is no longer in the file.") from None
    if isinstance(old, (dict, list)):
        raise RawEditError("Only single values can be changed here.")
    if kind(value) != kind(old):
        raise RawEditError(f"This value must stay a {kind(old)}.")
    if old == value and type(old) is type(value):
        return
    before = _excluded_count(data)
    parent[path[-1]] = value
    if _excluded_count(data) > before:
        raise RawEditError("The paid preorder gloves can't be added to a save.")
    p.set_data(name, data)
