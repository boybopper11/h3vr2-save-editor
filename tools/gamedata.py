# Copied from h3vr2mod/re/tools/cheatmod/gamedata.py (unchanged below this header).
# Build-time only: needs UnityPy. The h3vr2save app package must never import this module.
"""The game's core definitions bundle as a plain data model.

The core bundle is the first UnityFS bundle inside footlong.base.hdog. It holds every content
definition (items, stores, loot, work orders, upgrades). The H3VR2 Mod Manager patches this bundle.
"""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

SIG = b'UnityFS\x00'


def _matches(cls_name: str | None, script: str) -> bool:
    return cls_name is not None and (cls_name == script or cls_name.endswith('.' + script))


def _mentions(value, needle: str) -> bool:
    if isinstance(value, str):
        return value == needle
    if isinstance(value, dict):
        return any(_mentions(v, needle) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_mentions(v, needle) for v in value)
    return False


@dataclass
class GameData:
    keys: dict[str, int]
    trees: dict[int, dict]
    cls: dict[int, str]

    def __post_init__(self):
        self._key_of = {pid: k for k, pid in self.keys.items()}

    def key(self, k: str) -> int:
        return self.keys[k]

    def key_of(self, pid: int) -> str | None:
        return self._key_of.get(pid)

    def prop_of(self, item_key: str, script: str) -> int | None:
        for p in self.trees[self.key(item_key)].get('_propertiesList', []):
            pid = p['m_PathID']
            if _matches(self.cls.get(pid), script):
                return pid
        return None

    def of_class(self, script: str) -> list[int]:
        return [pid for pid in self.trees if _matches(self.cls.get(pid), script)]

    def where(self, script: str, needle: str) -> list[int]:
        return [pid for pid in self.of_class(script) if _mentions(self.trees[pid], needle)]


def _core_bytes(hdog_path: str) -> bytes:
    with open(hdog_path, 'rb') as f:
        start = f.read(1 << 24).find(SIG)
        if start < 0:
            raise ValueError(f'{hdog_path}: no UnityFS bundle in the first 16 MB')
        f.seek(start)
        head = f.read(256)
        p = len(SIG) + 4                       # signature, u32 BE format version
        p = head.index(b'\0', p) + 1           # unity version string
        p = head.index(b'\0', p) + 1           # unity revision string
        size = struct.unpack_from('>Q', head, p)[0]
        f.seek(start)
        return f.read(size)


def load_core(hdog_path: str) -> GameData:
    import UnityPy
    env = UnityPy.load(_core_bytes(hdog_path))
    scripts, behaviours, keys = {}, [], {}
    for obj in env.objects:
        tn = obj.type.name
        if tn == 'MonoScript':
            d = obj.read()
            scripts[obj.path_id] = (d.m_Namespace + '.' if d.m_Namespace else '') + d.m_ClassName
        elif tn == 'MonoBehaviour':
            behaviours.append(obj)
        elif tn == 'AssetBundle':
            for entry in obj.read_typetree()['m_Container']:
                k, info = entry if isinstance(entry, (list, tuple)) else (entry['first'], entry['second'])
                keys[k] = info['asset']['m_PathID']
    trees, cls = {}, {}
    for obj in behaviours:
        tree = obj.read_typetree()
        trees[obj.path_id] = tree
        cls[obj.path_id] = scripts.get(tree.get('m_Script', {}).get('m_PathID'))
    return GameData(keys={k: v for k, v in keys.items() if v in trees}, trees=trees, cls=cls)


def fingerprint(hdog_path: str) -> dict:
    import os
    return {'hdog_size': os.path.getsize(hdog_path),
            'core_sha256': hashlib.sha256(_core_bytes(hdog_path)).hexdigest()}
