"""Dated backup folders, each holding one Profile<N> copy and a manifest.json next to it.

Layout: <root>/<YYYY-MM-DD_HHMMSS>[_k]/Profile<N>/ and <root>/<...>/manifest.json with the
source, device serial, game version, profile number and md5 of every file. A backup is built
in a hidden ".partial-*" folder and only renamed to its dated name once the copy is verified
and the manifest is on disk, so a dated folder is always complete.

Older hand-made backups (<root>/<date>/SaveData/Profile<N>/, no manifest) are listed as
source "legacy", one entry per Profile<N>, with md5s taken from the files as they are.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import copier

MANIFEST = "manifest.json"
FORMAT = 1
_STAMP = "%Y-%m-%d_%H%M%S"
_STAMPED = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{6})(?:_\d+)?$")
_PROFILE = re.compile(r"^Profile(\d+)$")


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _documents() -> Path:
    """The user's Documents folder. On Windows this asks the shell (it may be redirected to
    OneDrive or another drive), on Linux the XDG user dirs, elsewhere ~/Documents."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            from uuid import UUID

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

            u = UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")  # FOLDERID_Documents
            guid = GUID(u.fields[0], u.fields[1], u.fields[2],
                        (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            buf = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32
            shell32.SHGetKnownFolderPath.argtypes = [
                ctypes.POINTER(GUID),
                wintypes.DWORD,
                wintypes.HANDLE,
                ctypes.POINTER(ctypes.c_wchar_p),
            ]
            try:
                # the buffer must be freed whether or not the call succeeds
                hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf))
                if hr == 0 and buf.value:
                    return Path(buf.value)
            finally:
                if buf:
                    ctypes.windll.ole32.CoTaskMemFree(buf)
        except (OSError, AttributeError, ValueError):
            pass
    elif sys.platform.startswith("linux"):
        conf = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "user-dirs.dirs"
        try:
            for line in conf.read_text(encoding="utf-8").splitlines():
                m = re.match(r'^\s*XDG_DOCUMENTS_DIR="(.*)"\s*$', line)
                if m:
                    return Path(m.group(1).replace("$HOME", str(Path.home())))
        except OSError:
            pass
    return Path.home() / "Documents"


def default_root() -> Path:
    """<Documents>/My Games/H3VR2_SaveBackups. Not created here."""
    return _documents() / "My Games" / "H3VR2_SaveBackups"


@dataclass
class Backup:
    path: Path  # the dated folder
    created: datetime
    source: str  # "headset", "folder" or "legacy"
    serial: str | None
    game_version: str | None
    profile: int
    md5s: dict[str, str] = field(default_factory=dict)

    @property
    def profile_dir(self) -> Path:
        if self.source == "legacy":
            return self.path / "SaveData" / f"Profile{self.profile}"
        return self.path / f"Profile{self.profile}"


class BackupStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else default_root()

    def create(self, src_profile: Path, *, source: str, serial: str | None,
               game_version: str | None, profile: int) -> Backup:
        """Copy the folder src_profile into a new dated backup as Profile<profile> and write its
        manifest. Returns only once both are complete on disk."""
        if not isinstance(profile, int) or isinstance(profile, bool) or profile < 0:
            raise ValueError(f"bad profile number: {profile!r}")
        self.root.mkdir(parents=True, exist_ok=True)
        created = _now()
        partial = Path(tempfile.mkdtemp(prefix=".partial-", dir=self.root))
        try:
            sums = copier.copy_tree(src_profile, partial / f"Profile{profile}")
            manifest = {"format": FORMAT, "created": created.isoformat(), "source": source,
                        "serial": serial, "game_version": game_version, "profile": profile,
                        "md5s": sums}
            with open(partial / MANIFEST, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            final = self._claim_name(partial, created)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        return Backup(final, created, source, serial, game_version, profile, sums)

    def _claim_name(self, partial: Path, created: datetime) -> Path:
        stamp = created.strftime(_STAMP)
        for k in range(1, 1000):
            final = self.root / (stamp if k == 1 else f"{stamp}_{k}")
            if final.exists():  # POSIX rename would silently replace an empty folder
                continue
            for attempt in range(5):
                try:
                    os.rename(partial, final)
                    return final
                except FileExistsError:
                    break
                except PermissionError:
                    # a sync client or virus scanner may hold a just-written file briefly
                    if attempt == 4:
                        raise
                    time.sleep(0.2 * (attempt + 1))
        raise OSError(f"no free backup folder name for {stamp} in {self.root}")

    def list(self) -> list[Backup]:
        """All backups under root, oldest first. Folders that are not backups, half-written
        ones and ones with an unreadable manifest are left out."""
        if not self.root.is_dir():
            return []
        found: list[Backup] = []
        for d in sorted(self.root.iterdir()):
            if d.name.startswith(".") or not d.is_dir():
                continue
            if (d / MANIFEST).exists():
                b = _read_manifest(d)
                if b is not None:
                    found.append(b)
            else:
                found.extend(_legacy(d))
        return sorted(found, key=lambda b: (b.created, b.path.name, b.profile))


def _read_manifest(d: Path) -> Backup | None:
    try:
        m = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
        profile = m["profile"]
        sums = m["md5s"]
        if (not isinstance(profile, int) or isinstance(profile, bool) or profile < 0
                or not isinstance(sums, dict)
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in sums.items())):
            return None
        # Manifests written before the copier ignored OS metadata files may list them; leave
        # them out so the check compares the same files copier.md5s does (Ruling 22).
        sums = {k: v for k, v in sums.items() if not copier.is_os_metadata(k.rsplit("/", 1)[-1])}
        b = Backup(d, datetime.fromisoformat(m["created"]), str(m["source"]),
                   m.get("serial"), m.get("game_version"), profile, sums)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return b if b.profile_dir.is_dir() else None


def _legacy(d: Path) -> list[Backup]:
    save = d / "SaveData"
    if not save.is_dir():
        return []
    m = _STAMPED.match(d.name)
    try:
        created = (datetime.strptime(m.group(1), _STAMP) if m
                   else datetime.fromtimestamp(d.stat().st_mtime).replace(microsecond=0))
    except (ValueError, OSError):
        return []
    out = []
    for p in sorted(save.iterdir()):
        pm = _PROFILE.match(p.name)
        if not pm or not p.is_dir():
            continue
        try:
            sums = copier.md5s(p)
        except OSError:
            continue
        out.append(Backup(d, created, "legacy", None, None, int(pm.group(1)), sums))
    return out
