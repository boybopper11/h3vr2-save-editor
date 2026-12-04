"""The opaque copier: copies a whole Profile<N> folder byte for byte.

It never opens a file as anything but bytes and never parses or changes one. Every regular
file and folder is copied, hidden ones included, except the operating-system metadata files
named in OS_METADATA (Finder, Explorer and KDE write them into folders they show; none is a
game file): those are never copied, never pushed and never part of an md5 comparison
(controller Ruling 22). Anything else it cannot copy faithfully (a symlink, a device, a
socket) is an error, not a silent omission. This is what backups and restores use, so a
restore brings back every save file exactly as it was saved.

md5 keys are paths relative to the copied folder with forward slashes, the same form the
headset reports (for example "footlong.base/Economy.json.gz").
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

_CHUNK = 1 << 20

# Exactly these names, plus any name starting with "._" (macOS AppleDouble files).
OS_METADATA = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", ".directory"})


def is_os_metadata(name: str) -> bool:
    """True for a file name the copier ignores: .DS_Store, ._*, Thumbs.db, desktop.ini,
    .directory (exact, case-sensitive)."""
    return name in OS_METADATA or name.startswith("._")


def describe_differences(expected: dict[str, str], actual: dict[str, str]) -> str:
    """Which files differ between two md5 maps, e.g. "changed: a; missing: b; extra: c"
    ("" when they match). missing = expected but not there, extra = there but not expected."""
    changed = sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k])
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    parts = [f"{what}: {', '.join(names)}" for what, names in
             (("changed", changed), ("missing", missing), ("extra", extra)) if names]
    return "; ".join(parts)


def _md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _walk(folder: Path) -> tuple[list[Path], list[Path]]:
    """(folders, files) under folder, relative to it, sorted. OS metadata files (by name, any
    kind of entry but a folder) are left out. Raises on anything else that is not a plain
    folder or regular file."""
    dirs: list[Path] = []
    files: list[Path] = []
    for root, dirnames, filenames in os.walk(folder, followlinks=False):
        for name in dirnames + filenames:
            p = Path(root) / name
            mode = os.lstat(p).st_mode
            if is_os_metadata(name) and not stat.S_ISDIR(mode):
                continue  # never copied, pushed or compared (Ruling 22)
            rel = p.relative_to(folder)
            if stat.S_ISLNK(mode):
                raise OSError(f"refusing to copy {p}: it is a link")
            if stat.S_ISDIR(mode):
                dirs.append(rel)
            elif stat.S_ISREG(mode):
                files.append(rel)
            else:
                raise OSError(f"refusing to copy {p}: not a regular file or folder")
    return sorted(dirs), sorted(files)


def _copy_file(src: Path, dst: Path) -> None:
    """Copy one file's bytes and make sure they are on disk, not only in the OS cache, using
    the one handle that wrote them (no reopen, which a scanner holding the file could refuse).
    dst must not exist yet."""
    with open(src, "rb") as fin, open(dst, "xb") as fout:
        shutil.copyfileobj(fin, fout, _CHUNK)
        fout.flush()
        os.fsync(fout.fileno())


def _same_folder(a: os.stat_result, b: os.stat_result) -> bool:
    """os.path.samestat, but never a match on file systems that report no inode numbers
    (st_ino 0, as some network and FAT volumes do), where every entry would look the same."""
    return a.st_ino != 0 and os.path.samestat(a, b)


def is_inside(path: Path, root: Path) -> bool:
    """True if path is root or lies under it (path need not exist yet). Folders are compared
    as the file system sees them (os.path.samefile), so a different spelling of the same
    folder, such as different letter case on a case-insensitive volume, still counts."""
    path, root = Path(path).resolve(), Path(root).resolve()
    if path == root or root in path.parents:
        return True
    try:
        root_stat = os.stat(root)
    except OSError:
        return False  # a folder that does not exist holds nothing
    for p in (path, *path.parents):
        try:
            if _same_folder(os.stat(p), root_stat):
                return True
        except OSError:
            continue  # not created yet
    return False


def _replace(src: Path, dst: Path) -> None:
    """os.replace, retried a few times on PermissionError: a sync client or virus scanner may
    hold a just-written file or folder briefly (common in OneDrive folders on Windows)."""
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2 * (attempt + 1))


def md5s(folder: Path) -> dict[str, str]:
    """md5 of every file under folder (OS metadata files left out), keyed by its relative path
    (forward slashes)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} is not a folder")
    _, files = _walk(folder)
    return {rel.as_posix(): _md5_file(folder / rel) for rel in files}


def has_os_metadata(folder: Path) -> bool:
    """True if any file under folder is an OS metadata file (which copy_tree leaves out)."""
    return any(is_os_metadata(name) for _, _, names in os.walk(folder) for name in names)


def copy_tree(src: Path, dst: Path) -> dict[str, str]:
    """Copy every file and folder under src (but OS metadata files) into dst, byte for byte,
    and return the md5s of
    the copy (relative path -> md5). dst must not exist or must be an empty folder. Each file
    is flushed to disk, then re-read from dst and checked against the source; a difference
    raises."""
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        raise FileNotFoundError(f"{src} is not a folder")
    if dst.exists() and (not dst.is_dir() or any(dst.iterdir())):
        raise FileExistsError(f"{dst} already exists and is not an empty folder")
    if is_inside(dst, src):
        raise OSError(f"refusing to copy {src} into {dst}: the destination is inside the source")
    dirs, files = _walk(src)
    want = {rel.as_posix(): _md5_file(src / rel) for rel in files}
    dst.mkdir(parents=True, exist_ok=True)
    for rel in dirs:
        (dst / rel).mkdir(parents=True, exist_ok=True)
    got: dict[str, str] = {}
    for rel in files:
        _copy_file(src / rel, dst / rel)
        key = rel.as_posix()
        got[key] = _md5_file(dst / rel)
        if got[key] != want[key]:
            raise OSError(f"copy of {src / rel} does not match the original (md5 differs)")
    return got


def replace_tree(src: Path, dst: Path) -> dict[str, str]:
    """Make dst an exact byte copy of src (files in dst that src lacks are gone afterwards),
    and return its md5s.

    src is copied to a new folder next to dst first. Only when that copy is complete and
    verified is the old dst moved aside, the copy moved into its place, and the old one
    deleted. If moving the copy in fails, the old dst is moved back and the error re-raised;
    the temporary folders are always removed except an old dst that could not be moved back,
    which is named in the error."""
    src, dst = Path(src), Path(dst)
    parent = dst.parent
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{dst.name}.h3vr2save-", dir=parent))
    fresh, old = work / "new", work / "old"
    keep_work = False
    try:
        got = copy_tree(src, fresh)
        had_old = dst.exists()
        if had_old:
            _replace(dst, old)
        try:
            _replace(fresh, dst)
        except BaseException as e:
            if had_old:
                try:
                    _replace(old, dst)
                except OSError:
                    keep_work = True
                    raise OSError(f"could not put {dst} back after a failed replace; the previous "
                                  f"contents are in {old}") from e
            raise
        return got
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)
