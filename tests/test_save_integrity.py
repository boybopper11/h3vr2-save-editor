"""Integrity of the save writer: an edit changes what it says it changes, and nothing else.

These are the checks behind "the editor wrote my save and now the game will not load it": every
write is compared with the file it replaces, key by key and type by type, and the files the edit
did not touch must come out byte for byte identical. A save with no edits must not be written at
all, so an untouched file is never even re-encoded.
"""
import gzip
import json
import shutil
from pathlib import Path

import pytest

from h3vr2save.model import fields
from h3vr2save.model.profile import SUBDIR, SUFFIX, WRITABLE, Profile


def envelope(path: Path):
    """The parsed gzip JSON a save file holds."""
    return json.loads(gzip.decompress(Path(path).read_bytes()).decode("utf-8"))


def read_all(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (Path(folder) / SUBDIR).glob("*" + SUFFIX)}


def strict_diff(a, b, path=(), out=None):
    """Every difference between two parsed JSON values, keeping int, float and bool apart."""
    if out is None:
        out = []
    if type(a) is not type(b):
        out.append((path, f"{type(a).__name__} {a!r}", f"{type(b).__name__} {b!r}"))
    elif isinstance(a, dict):
        for k in a.keys() - b.keys():
            out.append((path + (k,), "present", "MISSING"))
        for k in b.keys() - a.keys():
            out.append((path + (k,), "MISSING", "present"))
        for k in a.keys() & b.keys():
            strict_diff(a[k], b[k], path + (k,), out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((path, f"len {len(a)}", f"len {len(b)}"))
        for i, (x, y) in enumerate(zip(a, b)):
            strict_diff(x, y, path + (i,), out)
    elif a != b:
        out.append((path, repr(a), repr(b)))
    return out


def first_int(node, path=()):
    """Path of the first integer leaf, for a harmless edit that is certainly valid."""
    if isinstance(node, dict):
        for k, v in node.items():
            found = first_int(v, path + (k,))
            if found:
                return found
    elif isinstance(node, list):
        for i, v in enumerate(node):
            found = first_int(v, path + (i,))
            if found:
                return found
    elif isinstance(node, int) and not isinstance(node, bool):
        return path
    return None


def at(node, path):
    for p in path:
        node = node[p]
    return node


def put(node, path, value):
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value


def test_a_save_with_no_edits_writes_nothing(profile_copy):
    """An opened-then-saved save must not be rewritten: only edited files are ever encoded."""
    before = read_all(profile_copy)
    p = Profile.load(profile_copy)
    assert p.write(profile_copy) == []
    assert read_all(profile_copy) == before


def test_one_field_edit_changes_only_that_field(profile_copy):
    before = read_all(profile_copy)
    original = envelope(profile_copy / SUBDIR / ("Economy" + SUFFIX))

    p = Profile.load(profile_copy)
    data = p.data("Economy")
    old = data["Money"]
    data["Money"] = old + 1
    p.set_data("Economy", data)
    written = [w.name for w in p.write(profile_copy)]

    after = read_all(profile_copy)
    assert written == ["Economy" + SUFFIX]
    assert sorted(k for k in before if before[k] != after[k]) == ["Economy" + SUFFIX]

    diff = strict_diff(original, envelope(profile_copy / SUBDIR / ("Economy" + SUFFIX)))
    assert diff == [(("Data", "Money"), repr(old), repr(old + 1))]


@pytest.mark.parametrize("name", sorted(WRITABLE))
def test_one_field_edit_per_writable_file(profile_copy, name):
    """The same guarantee for every file the editor can write, not just the ones with money."""
    key = name + SUFFIX
    before = read_all(profile_copy)
    if key not in before:
        pytest.skip(f"{name} is not in this profile")
    original = envelope(profile_copy / SUBDIR / key)

    p = Profile.load(profile_copy)
    data = p.data(name)
    path = first_int(data)
    if path is None:
        pytest.skip(f"{name} has no integer field to edit")

    old = at(data, path)
    put(data, path, old + 1)
    p.set_data(name, data)
    p.write(profile_copy)

    after = read_all(profile_copy)
    others = [k for k in before if k != key and before[k] != after[k]]
    assert others == [], f"editing {name} also rewrote {others}"

    diff = strict_diff(original, envelope(profile_copy / SUBDIR / key))
    assert [d[0] for d in diff] == [("Data",) + tuple(path)]
    assert [d[1] for d in diff] == [repr(old)]


def test_a_save_from_the_fixture_only_changes_the_edited_path(profile_copy):
    """End to end on a copy of the shipped fixture: read every file, edit one, compare all."""
    before = {n: envelope(profile_copy / SUBDIR / n) for n in read_all(profile_copy)}

    p = Profile.load(profile_copy)
    data = p.data("Experience")
    data["Experience"] = data["Experience"] + 7
    p.set_data("Experience", data)
    p.write(profile_copy)

    after = {n: envelope(profile_copy / SUBDIR / n) for n in read_all(profile_copy)}
    changed = {n: strict_diff(before[n], after[n]) for n in before}
    changed = {n: d for n, d in changed.items() if d}
    assert list(changed) == ["Experience" + SUFFIX]
    assert [d[0] for d in changed["Experience" + SUFFIX]] == [("Data", "Experience")]


def test_the_editor_never_creates_a_file_the_save_lacks(profile_copy):
    """VendOS and ScanData are only ever edited where the game already wrote them."""
    target = profile_copy / SUBDIR / ("VendOS" + SUFFIX)
    target.unlink()
    p = Profile.load(profile_copy)
    with pytest.raises(KeyError):
        fields.set_unlocks(p, ["extref://footlong.base/G17Gen3"])
    assert p.write(profile_copy) == []
    assert not target.exists()


def test_a_written_save_does_not_change_again(profile_copy):
    """Loading a save the editor itself wrote and saving it again must write nothing."""
    p = Profile.load(profile_copy)
    data = p.data("Economy")
    data["Money"] = data["Money"] + 1
    p.set_data("Economy", data)
    p.write(profile_copy)
    once = read_all(profile_copy)

    again = Profile.load(profile_copy)
    assert again.write(profile_copy) == []
    assert read_all(profile_copy) == once


def test_the_same_edit_writes_the_same_bytes(profile_copy, tmp_path):
    """Two runs of the same edit produce identical files (gzip is written with mtime 0)."""
    second = tmp_path / "second" / "Profile0"
    shutil.copytree(profile_copy, second)

    def edit(folder):
        p = Profile.load(folder)
        data = p.data("Economy")
        data["Money"] = 424242
        p.set_data("Economy", data)
        p.write(folder)
        return read_all(folder)["Economy" + SUFFIX]

    assert edit(profile_copy) == edit(second)
