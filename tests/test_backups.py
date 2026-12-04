import ast
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from h3vr2save.backups import copier
from h3vr2save.backups.copier import copy_tree, md5s, replace_tree
from h3vr2save.backups.store import Backup, BackupStore, default_root

COPIER = Path(__file__).parent.parent / "src" / "h3vr2save" / "backups" / "copier.py"


def _md5s_of(files):
    return {k: hashlib.md5(v).hexdigest() for k, v in files.items()}


def test_copier_has_no_json_or_gzip():
    tree = ast.parse(COPIER.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add("." * node.level + (node.module or ""))
    tops = {name.split(".")[0] for name in imported}
    assert "json" not in tops and "gzip" not in tops, imported
    # nothing from the package either: h3vr2save.model pulls in json and gzip
    assert not any(name.startswith((".", "h3vr2save")) for name in imported), imported


def test_copy_tree_md5_identical(tmp_path, fixture_profile):
    dst = tmp_path / "with spaces" / "Profile0"
    got = copy_tree(fixture_profile, dst)
    assert got == md5s(fixture_profile) == md5s(dst)
    assert len(got) == 17
    assert "footlong.base/Economy.json.gz" in got
    for rel in got:
        assert (dst / rel).read_bytes() == (fixture_profile / rel).read_bytes()


def test_copy_tree_copies_everything_including_dotfiles(tmp_path, fixture_profile):
    src = tmp_path / "src"
    copy_tree(fixture_profile, src)
    (src / ".hidden").write_bytes(b"x")
    (src / "footlong.base" / "odd.bin").write_bytes(b"\x00\xff")
    (src / "empty dir").mkdir()
    got = copy_tree(src, tmp_path / "dst")
    assert ".hidden" in got and "footlong.base/odd.bin" in got
    assert len(got) == 19
    assert (tmp_path / "dst" / "empty dir").is_dir()


def test_copy_tree_into_empty_folder(tmp_path, fixture_profile):
    dst = tmp_path / "Profile0"
    dst.mkdir()
    assert copy_tree(fixture_profile, dst) == md5s(fixture_profile)


def test_copy_tree_refuses_non_empty_destination(tmp_path, fixture_profile):
    dst = tmp_path / "Profile0"
    dst.mkdir()
    (dst / "keep").write_bytes(b"k")
    with pytest.raises(FileExistsError):
        copy_tree(fixture_profile, dst)
    assert (dst / "keep").read_bytes() == b"k"
    assert sorted(p.name for p in dst.iterdir()) == ["keep"]


def test_copy_tree_refuses_missing_source(tmp_path):
    with pytest.raises(FileNotFoundError):
        copy_tree(tmp_path / "nope", tmp_path / "dst")
    assert not (tmp_path / "dst").exists()


def test_replace_tree_replaces_rather_than_merges(tmp_path, fixture_profile):
    root = tmp_path / "Save Data"
    dst = root / "Profile0"
    copy_tree(fixture_profile, dst)
    (dst / "footlong.base" / "Extra.json.gz").write_bytes(b"extra")
    (dst / "footlong.base" / "Economy.json.gz").write_bytes(b"changed")
    got = replace_tree(fixture_profile, dst)
    assert got == md5s(dst) == md5s(fixture_profile)
    assert sorted(p.name for p in root.iterdir()) == ["Profile0"]


def test_replace_tree_creates_missing_destination(tmp_path, fixture_profile):
    dst = tmp_path / "Profile3"
    assert replace_tree(fixture_profile, dst) == md5s(fixture_profile)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Profile3"]


def test_replace_tree_failure_keeps_old_folder(tmp_path, fixture_profile, monkeypatch):
    root = tmp_path / "SaveData"
    dst = root / "Profile0"
    dst.mkdir(parents=True)
    (dst / "old").write_bytes(b"old")
    real = os.replace
    calls = {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] == 2:  # moving the new copy in, after the old one was moved aside
            raise OSError("busy")
        return real(a, b)
    monkeypatch.setattr(copier.os, "replace", flaky)
    with pytest.raises(OSError):
        replace_tree(fixture_profile, dst)
    assert md5s(dst) == _md5s_of({"old": b"old"})
    assert sorted(p.name for p in root.iterdir()) == ["Profile0"]


def test_backup_manifest(tmp_path, fixture_profile):
    store = BackupStore(tmp_path / "My Backups")
    b = store.create(fixture_profile, source="headset", serial="1WMHH8", game_version="1.0.5", profile=0)
    assert isinstance(b, Backup)
    assert b.path.parent == store.root
    assert (b.path / "Profile0").is_dir()
    m = json.loads((b.path / "manifest.json").read_text(encoding="utf-8"))
    assert m["source"] == "headset"
    assert m["profile"] == 0
    assert m["serial"] == "1WMHH8"
    assert m["game_version"] == "1.0.5"
    assert m["md5s"] == md5s(fixture_profile)
    assert b.md5s == md5s(fixture_profile) == md5s(b.profile_dir)
    assert b.profile_dir == b.path / "Profile0"
    assert store.list() == [b]
    assert sorted(p.name for p in store.root.iterdir()) == [b.path.name]


def test_backup_name_is_dated(tmp_path, fixture_profile):
    b = BackupStore(tmp_path).create(fixture_profile, source="folder", serial=None,
                                     game_version=None, profile=2)
    assert datetime.strptime(b.path.name[:17], "%Y-%m-%d_%H%M%S")
    assert (b.path / "Profile2").is_dir()
    assert b.created.replace(microsecond=0) == b.created


def test_backups_in_same_second_get_distinct_folders(tmp_path, fixture_profile, monkeypatch):
    from h3vr2save.backups import store as st
    monkeypatch.setattr(st, "_now", lambda: datetime(2026, 11, 23, 14, 12, 22))
    store = BackupStore(tmp_path)
    a = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    assert a.path != b.path
    assert sorted(x.path for x in store.list()) == sorted([a.path, b.path])


def test_list_missing_root_is_empty(tmp_path):
    assert BackupStore(tmp_path / "nope").list() == []


def test_list_skips_partial_and_corrupt(tmp_path, fixture_profile):
    store = BackupStore(tmp_path)
    good = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    (tmp_path / ".partial-xyz" / "Profile0").mkdir(parents=True)
    bad = tmp_path / "2026-01-01_000000"
    (bad / "Profile0").mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    odd = tmp_path / "2026-01-02_000000"
    odd.mkdir()
    (odd / "manifest.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "loose.txt").write_text("x", encoding="utf-8")
    (tmp_path / "unrelated folder").mkdir()
    assert store.list() == [good]


def test_list_legacy_folder(tmp_path):
    """A hand-made backup folder (SaveData/Profile<N>, txt files, a tar, no manifest)."""
    legacy = tmp_path / "2026-11-23_141222"
    for n in (0, 2):
        base = legacy / "SaveData" / f"Profile{n}" / "footlong.base"
        base.mkdir(parents=True)
        (base / "Economy.json.gz").write_bytes(b"econ%d" % n)
    (legacy / "headset_md5.txt").write_text("abc  ./x\n", encoding="utf-8")
    (legacy / "listing_on_headset.txt").write_text("Profile0\n", encoding="utf-8")
    (legacy / "h3vr2_private_data.tar").write_bytes(b"\x00" * 64)
    got = BackupStore(tmp_path).list()
    assert [(b.source, b.profile) for b in got] == [("legacy", 0), ("legacy", 2)]
    for b in got:
        assert b.path == legacy
        assert b.created == datetime(2026, 11, 23, 14, 12, 22)
        assert b.serial is None and b.game_version is None
        assert b.profile_dir == legacy / "SaveData" / f"Profile{b.profile}"
        assert b.md5s == md5s(b.profile_dir)


def test_default_root_is_under_documents_my_games(monkeypatch, tmp_path):
    root = default_root()
    assert root.name == "H3VR2_SaveBackups"
    assert root.parent.name == "My Games"
    assert root.is_absolute()
    from h3vr2save.backups import store as st
    docs = tmp_path / "My Documents"
    monkeypatch.setattr(st, "_documents", lambda: docs)
    assert default_root() == docs / "My Games" / "H3VR2_SaveBackups"
    assert BackupStore().root == docs / "My Games" / "H3VR2_SaveBackups"
    assert not (docs / "My Games").exists()  # resolving never creates it


def test_copy_tree_flushes_every_file_to_disk(tmp_path, fixture_profile, monkeypatch):
    synced = []
    real = copier.os.fsync
    monkeypatch.setattr(copier.os, "fsync", lambda fd: (synced.append(fd), real(fd)))
    sums = copy_tree(fixture_profile, tmp_path / "copy")
    assert len(synced) == len(sums) == 17


def test_replace_tree_retries_transient_permission_error(tmp_path, fixture_profile, monkeypatch):
    root = tmp_path / "SaveData"
    dst = root / "Profile0"
    dst.mkdir(parents=True)
    (dst / "old").write_bytes(b"old")
    real = os.replace
    calls = {"n": 0}

    def locked_once(a, b):
        calls["n"] += 1
        if calls["n"] == 1:  # a scanner briefly holds the folder
            raise PermissionError("in use")
        return real(a, b)
    monkeypatch.setattr(copier.os, "replace", locked_once)
    monkeypatch.setattr(copier.time, "sleep", lambda s: None)
    assert replace_tree(fixture_profile, dst) == md5s(fixture_profile)
    assert md5s(dst) == md5s(fixture_profile)
    assert sorted(p.name for p in root.iterdir()) == ["Profile0"]


# --- known folders, nesting, letter case ----------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows known-folder lookup")
def test_documents_asks_the_windows_shell(monkeypatch, tmp_path):
    from h3vr2save.backups import store as st
    bogus = tmp_path / "no-such-home"
    monkeypatch.setattr(st.Path, "home", classmethod(lambda cls: bogus))
    docs = st._documents()
    assert docs.is_absolute() and docs.is_dir()
    assert bogus not in docs.parents and docs != bogus / "Documents"


def test_copy_tree_refuses_destination_inside_source(tmp_path, fixture_profile):
    src = tmp_path / "Profile0"
    copy_tree(fixture_profile, src)
    before = md5s(src)
    with pytest.raises(OSError, match="inside"):
        copy_tree(src, src / "nested" / "copy")
    assert md5s(src) == before


def test_copy_tree_writes_each_file_through_one_handle(tmp_path, fixture_profile, monkeypatch):
    """Each copy is written and flushed through the handle that wrote it: no second open for
    writing (a scanner may hold a just-written file, and a reopen would then fail)."""
    import builtins
    dst = tmp_path / "copy"
    writes = []
    real_open = builtins.open

    def spy(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+") and dst in Path(file).parents:
            writes.append((Path(file), mode))
            if "+" in mode:
                raise PermissionError("held by a scanner")
        return real_open(file, mode, *a, **k)
    monkeypatch.setattr(copier, "open", spy, raising=False)
    monkeypatch.setattr(copier.shutil, "copyfile", lambda *a, **k: pytest.fail("copyfile reopens"))
    sums = copy_tree(fixture_profile, dst)
    assert sums == md5s(fixture_profile)
    assert len(writes) == len(set(p for p, _ in writes)) == 17
    assert all("+" not in m for _, m in writes)


def test_is_inside(tmp_path):
    root = tmp_path / "store"
    (root / "a").mkdir(parents=True)
    assert copier.is_inside(root / "a", root)
    assert copier.is_inside(root, root)
    assert copier.is_inside(root / "a" / "not-yet", root)
    assert not copier.is_inside(tmp_path, root)
    assert not copier.is_inside(tmp_path / "storeX", root)
    assert not copier.is_inside(tmp_path / "x", tmp_path / "missing")


def _case_insensitive(folder: Path) -> bool:
    """Whether the volume holding folder ignores letter case (checked with a probe folder
    that is removed again)."""
    probe = folder / "case-probe"
    probe.mkdir()
    try:
        return (folder / "CASE-PROBE").exists()
    finally:
        probe.rmdir()


def test_is_inside_ignores_case_on_case_insensitive_volumes(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("volume is case-sensitive")
    root = tmp_path / "Store"
    (root / "Sub").mkdir(parents=True)
    swapped = Path(str(root).swapcase())
    assert copier.is_inside(swapped / "SUB", root)
    assert copier.is_inside(root / "sub", swapped)


def test_is_inside_ignores_zero_inode_numbers(tmp_path):
    """Some file systems report st_ino 0 for everything; samestat would then match any two
    entries on the volume."""
    a = os.stat_result((0o40755, 0, 7, 1, 0, 0, 0, 0, 0, 0))
    b = os.stat_result((0o40755, 0, 7, 1, 0, 0, 0, 0, 0, 0))
    assert os.path.samestat(a, b)  # what the bare check would have said
    assert not copier._same_folder(a, b)
    real = os.stat(tmp_path)
    assert copier._same_folder(real, os.stat(tmp_path)) == (real.st_ino != 0)


def test_is_inside_with_zero_inode_numbers_does_not_match_siblings(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    real_stat = os.stat

    def no_inodes(p, *args, **kwargs):
        st = real_stat(p, *args, **kwargs)
        return os.stat_result((st.st_mode, 0, 7, 1, 0, 0, 0, 0, 0, 0))

    monkeypatch.setattr(copier.os, "stat", no_inodes)
    assert not copier.is_inside(a, b)
    assert copier.is_inside(a / "x", a)  # path comparison still works


# --- OS metadata files (Ruling 22) ---------------------------------------------------------

IGNORED = [".DS_Store", "._Economy.json.gz", "._", "Thumbs.db", "desktop.ini", ".directory"]
NEAR_MISSES = ["Thumbs.db.bak", "x.DS_Store", "desktop.ini.txt", "_.foo", ".directoryx",
               ".DS_Store2", "a._b"]


def _with_metadata(tmp_path, fixture_profile):
    src = tmp_path / "src" / "Profile0"
    copy_tree(fixture_profile, src)
    for name in IGNORED:
        (src / name).write_bytes(b"os junk")
        (src / "footlong.base" / name).write_bytes(b"os junk")
    return src


@pytest.mark.parametrize("name", IGNORED)
def test_copier_ignores_os_metadata_name(name):
    assert copier.is_os_metadata(name)


@pytest.mark.parametrize("name", NEAR_MISSES + ["Economy.json.gz", "footlong.base"])
def test_copier_keeps_near_misses(name):
    assert not copier.is_os_metadata(name)


def test_copy_tree_and_md5s_skip_os_metadata(tmp_path, fixture_profile):
    src = _with_metadata(tmp_path, fixture_profile)
    for name in NEAR_MISSES:
        (src / name).write_bytes(b"kept")
    want = md5s(fixture_profile)
    assert set(md5s(src)) == set(want) | set(NEAR_MISSES)
    dst = tmp_path / "dst" / "Profile0"
    got = copy_tree(src, dst)
    assert got == md5s(src) == md5s(dst)
    names = {p.name for p in dst.rglob("*")}
    assert not names & set(IGNORED)
    assert set(NEAR_MISSES) <= names


def test_replace_tree_leaves_no_os_metadata(tmp_path, fixture_profile):
    src = _with_metadata(tmp_path, fixture_profile)
    dst = tmp_path / "dst" / "Profile0"
    copy_tree(fixture_profile, dst)
    (dst / "Thumbs.db").write_bytes(b"old junk")
    replace_tree(src, dst)
    assert md5s(dst) == md5s(fixture_profile)
    assert not {p.name for p in dst.rglob("*")} & set(IGNORED)


def test_ignored_link_is_skipped_not_refused(tmp_path, fixture_profile):
    src = tmp_path / "src" / "Profile0"
    copy_tree(fixture_profile, src)
    try:
        (src / ".DS_Store").symlink_to(src / "footlong.base")
    except OSError:
        pytest.skip("symlinks not available")
    assert md5s(src) == md5s(fixture_profile)


def test_diff_text_names_files():
    text = copier.describe_differences({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "9", "d": "4"})
    assert "changed: b" in text and "missing: c" in text and "extra: d" in text
    assert copier.describe_differences({"a": "1"}, {"a": "1"}) == ""
