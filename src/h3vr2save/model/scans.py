"""WienRpedia scans (ScanData.json.gz): Data = {"ScannedScannables": [scannableRef...]}.

IDs the catalog doesn't know are kept as they are, and so are saved entries that are not strings.
"""
from __future__ import annotations

from ..catalog import Catalog
from .profile import Profile

NAME = "ScanData"
KEY = "ScannedScannables"


def _data(p: Profile) -> dict:
    if NAME not in p.names():
        raise ValueError("This save has no scan data")
    data = p.data(NAME)
    if not isinstance(data, dict):
        raise ValueError("The scan data in this save cannot be read")
    return data


def _saved(data: dict) -> list:
    v = data.get(KEY)
    return v if isinstance(v, list) else []


def get_scanned(p: Profile) -> list[str]:
    """The scanned ids (strings only; set_scanned keeps any other saved entry)."""
    if NAME not in p.names():
        return []
    data = p.data(NAME)
    return [i for i in _saved(data) if isinstance(i, str)] if isinstance(data, dict) else []


def set_scanned(p: Profile, ids: list[str]) -> None:
    """Save these ids, in the given order, without duplicates. Saved entries that are not strings
    are kept at their saved positions, so set_scanned(p, get_scanned(p)) changes nothing."""
    if isinstance(ids, (str, bytes)) or not isinstance(ids, (list, tuple)):
        raise ValueError("scanned ids must be a list of strings")
    for i in ids:
        if not isinstance(i, str) or not i:
            raise ValueError("scanned ids must be non-empty strings")
    data = _data(p)
    out: list = list(dict.fromkeys(ids))
    for n, x in enumerate(_saved(data)):
        if not isinstance(x, str):
            out.insert(min(n, len(out)), x)
    data[KEY] = out
    p.set_data(NAME, data)


def scan_all(p: Profile, cat: Catalog) -> None:
    """Mark every catalog scannable scanned, after the ids already saved (unknown ones kept)."""
    _data(p)
    current = get_scanned(p)
    set_scanned(p, current + [s.id for s in cat.scannables if s.id not in current])
