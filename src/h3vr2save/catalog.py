"""The item catalog shipped with the app (catalog/<gameVersion>.json).

The catalog is built from game data at build time (tools/build_catalog.py). It holds IDs, names,
spawner folder paths, flags, footprints and bounds centres; no game art. Everything keys on the
item id (the ItemDef ref id). Ids the catalog doesn't know get a fallback name and are never dropped.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

# Tree node key holding the items that sit directly in a folder. Empty path segments are skipped,
# so it can't collide with a folder name.
ITEMS = ""
# Top-level tree node for items that have no spawner folder.
NO_FOLDER = "(No folder)"

# Wear slot names as the save stores them (ItemWearableDef.slot 0..7).
WEAR_SLOTS = ("Head", "Face", "Chest", "Belt", "Backpack", "Ears", "Gloves", "Outfit")

# Items the editor never offers, even if a catalog lists them: the preorder gloves are remapped
# to a paid module.
EXCLUDED_ITEMS = frozenset({"extref://footlong.base/Item/Gloves_SausageLeather_Preorder"})


@dataclass
class CatalogItem:
    id: str
    name: str
    kind: str
    folders: list[str]
    hidden: bool
    footprint: tuple[int, int] | None
    spawnable: bool
    storable: bool
    bounds_center: tuple[float, float, float] | None
    wear_slot: str | None = None  # one of WEAR_SLOTS for items the player can wear


@dataclass
class CatalogFlag:
    key: str
    group: str
    min: int | None
    max: int | None
    initial: int | None
    label: str


@dataclass
class CatalogScannable:
    id: str
    label: str


def _last_segment(ref_id: str) -> str:
    return ref_id.rstrip("/").rsplit("/", 1)[-1]


def _item(d: dict) -> CatalogItem:
    fp, bc = d.get("footprint"), d.get("boundsCenter")
    return CatalogItem(
        id=d["id"],
        name=d.get("name") or _last_segment(d["id"]),
        kind=d.get("kind", "other"),
        folders=list(d.get("folders", [])),
        hidden=bool(d.get("hidden", False)),
        footprint=tuple(fp) if fp is not None else None,
        spawnable=bool(d.get("spawnable", False)),
        storable=bool(d.get("storable", False)),
        bounds_center=tuple(bc) if bc is not None else None,
        wear_slot=d.get("wearSlot") if d.get("wearSlot") in WEAR_SLOTS else None,
    )


def _flag(d: dict) -> CatalogFlag:
    # max may be null and min/initial absent (older catalog schema); None means "not known".
    return CatalogFlag(key=d["key"], group=d["group"], min=d.get("min"), max=d.get("max"),
                       initial=d.get("initial"), label=d["label"])


class Catalog:
    def __init__(self, game_version: str, items: list[CatalogItem], flags: list[CatalogFlag],
                 folder_labels: dict[str, str], scannables: list[CatalogScannable] | None = None):
        self.game_version = game_version
        self.items = [i for i in items if i.id not in EXCLUDED_ITEMS]
        self.flags = flags
        self.folder_labels = folder_labels
        self.scannables = list(scannables or [])  # WienRpedia scannables, sorted by label
        self._by_id = {i.id: i for i in self.items}

    @classmethod
    def load(cls, path: str | Path) -> Catalog:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            game_version=d["gameVersion"],
            items=[_item(i) for i in d["items"]],
            flags=[_flag(f) for f in d.get("flags", [])],
            folder_labels=dict(d.get("folderLabels", {})),
            scannables=[CatalogScannable(id=s["id"], label=s.get("label") or _last_segment(s["id"]))
                        for s in d.get("scannables", [])],
        )

    def by_id(self, item_id: str) -> CatalogItem | None:
        return self._by_id.get(item_id)

    def name_for(self, item_id: str) -> str:
        item = self._by_id.get(item_id)
        if item is not None:
            return item.name
        return f"{_last_segment(item_id)} (unknown)"

    def folder_label(self, path: str) -> str:
        return self.folder_labels.get(path) or _last_segment(path)

    def tree(self, spawnable_only: bool, show_hidden: bool) -> dict[str, dict | list[CatalogItem]]:
        """Nested dicts keyed by folder path segment. A node's own items are a list under ITEMS.

        Items with several folders appear under each one; items with none under NO_FOLDER.
        Only nodes that hold at least one item (after filtering) are present.
        """
        root: dict = {}
        for item in self.items:
            if spawnable_only and not item.spawnable:
                continue
            if item.hidden and not show_hidden:
                continue
            paths = {tuple(s for s in path.split("/") if s) or (NO_FOLDER,)
                     for path in item.folders} or {(NO_FOLDER,)}
            for segs in sorted(paths):
                node = root
                for seg in segs:
                    node = node.setdefault(seg, {})
                node.setdefault(ITEMS, []).append(item)
        return root

    def search(self, text: str) -> list[CatalogItem]:
        needle = text.casefold()
        return [i for i in self.items if needle in i.name.casefold() or needle in i.id.casefold()]


_CATALOG_NAME = re.compile(r"^\d{8}[A-Z]?\.json$")


def pick_catalog(folder: str | Path, game_version: str | None) -> Path:
    """The catalog for game_version if there is one, otherwise the newest (by version name).

    Only files named like a game version (e.g. 20261119E.json) count; schema.json etc. are ignored.
    """
    files = sorted((p for p in Path(folder).glob("*.json") if _CATALOG_NAME.match(p.name)),
                   key=lambda p: p.stem)
    if not files:
        raise FileNotFoundError(f"no catalog in {folder}")
    for f in files:
        if f.stem == game_version:
            return f
    return files[-1]
