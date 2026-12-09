"""In-memory model of one H3VR2 profile (SaveData/Profile<N>/footlong.base)."""
from __future__ import annotations

import copy
import gzip
import json
import os
import shutil
import tempfile
from pathlib import Path

from .errors import NotWritableError, ProfileNotFoundError

WRITABLE: frozenset[str] = frozenset({"Economy", "Experience", "VendOS", "Flags", "Inventory",
                                      "Cosmetics", "ScanData", "Stores", "PlayerHubState"})

SUBDIR = "footlong.base"
SUFFIX = ".json.gz"


class Profile:
    def __init__(self, raw: dict[str, bytes]):
        self._raw = raw  # name -> original gzip bytes, never re-encoded unless edited
        self._parsed: dict[str, dict] = {}  # lazily parsed envelopes
        self._orig: dict[str, object] = {}  # "Data" as last loaded/written, for no-op detection
        self._dirty: set[str] = set()

    @classmethod
    def load(cls, folder: Path) -> "Profile":
        base = Path(folder) / SUBDIR
        files = sorted(base.glob("*" + SUFFIX)) if base.is_dir() else []
        if not files:
            raise ProfileNotFoundError(f"No profile data found: {base} is missing or has no {SUFFIX} files")
        raw = {f.name[: -len(SUFFIX)]: f.read_bytes() for f in files}
        return cls(raw)

    def names(self) -> list[str]:
        return list(self._raw)

    def _envelope(self, name: str) -> dict:
        if name not in self._parsed:
            env = json.loads(gzip.decompress(self._raw[name]).decode("utf-8"))
            self._parsed[name] = env
            if isinstance(env, dict) and "Data" in env:
                self._orig[name] = copy.deepcopy(env["Data"])
        return self._parsed[name]

    def data(self, name: str) -> dict:
        """Return a copy of the parsed "Data" object; use set_data to apply edits."""
        return copy.deepcopy(self._envelope(name)["Data"])

    def set_data(self, name: str, data: dict) -> None:
        if name not in WRITABLE:
            raise NotWritableError(f"{name} is not editable")
        if name not in self._raw:
            raise KeyError(name)
        self._envelope(name)["Data"]  # raises like data() would on a bad envelope
        if self._orig[name] == data:
            # same as the loaded/written data (also an edit that was reverted): keep original bytes
            self._envelope(name)["Data"] = copy.deepcopy(self._orig[name])
            self._dirty.discard(name)
            return
        self._envelope(name)["Data"] = copy.deepcopy(data)
        self._dirty.add(name)

    def dirty(self) -> set[str]:
        return set(self._dirty)

    def base_bytes(self, name: str) -> bytes:
        """The file's bytes as last loaded or written: what the current edits were made on.
        Used to tell whether the file on the target has changed since then."""
        return self._raw[name]

    def write(self, folder: Path) -> list[Path]:
        """Write dirty files. All are encoded and staged to temp files first, then
        moved into place. If a move fails part-way, files already moved are restored
        from their previous contents (best effort) and the error is re-raised; dirty
        is kept so the write can be retried.

        Temp files are staged in a private folder next to the profile folder (same
        volume, so moves stay atomic), never inside it: nothing but save files ever
        appears in footlong.base, so a later copy or push cannot pick up temp junk.
        The staging folder is always removed."""
        folder = Path(folder)
        base = folder / SUBDIR
        blobs: dict[Path, bytes] = {}
        for name in sorted(self._dirty):
            text = json.dumps(self._envelope(name), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            blobs[base / (name + SUFFIX)] = gzip.compress(text.encode("utf-8"), mtime=0)
        if not blobs:
            return []
        base.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".h3vr2save-write-", dir=folder.resolve().parent))
        try:
            staged: list[tuple[Path, Path]] = []
            previous: dict[Path, bytes | None] = {}
            replaced: list[Path] = []
            for i, (path, blob) in enumerate(blobs.items()):
                tmp = stage / f"{i}.tmp"
                tmp.write_bytes(blob)
                staged.append((tmp, path))
                previous[path] = path.read_bytes() if path.exists() else None
            try:
                for tmp, path in staged:
                    os.replace(tmp, path)
                    replaced.append(path)
            except BaseException:
                for i, path in enumerate(reversed(replaced)):
                    self._restore(path, previous[path], stage / f"{i}.restore")
                raise
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        for path, blob in blobs.items():
            name = path.name[: -len(SUFFIX)]
            self._raw[name] = blob
            self._orig[name] = copy.deepcopy(self._envelope(name)["Data"])
        self._dirty.clear()
        return list(blobs)

    @staticmethod
    def _restore(path: Path, old: bytes | None, tmp: Path) -> None:
        try:
            if old is None:
                path.unlink(missing_ok=True)
            else:
                tmp.write_bytes(old)
                os.replace(tmp, path)
        except OSError:
            pass  # best effort; the original error is what gets reported
        finally:
            tmp.unlink(missing_ok=True)
