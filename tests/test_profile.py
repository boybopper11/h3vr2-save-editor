import gzip
import json
import shutil
import pytest

from h3vr2save.model.errors import NotWritableError, ProfileNotFoundError
from h3vr2save.model.profile import WRITABLE, Profile


def test_load_lists_17_files(fixture_profile):
    names = Profile.load(fixture_profile).names()
    assert len(names) == 17
    assert "Economy" in names


def test_economy_values(fixture_profile):
    p = Profile.load(fixture_profile)
    assert p.data("Economy") == {"Money": 7341, "Meat": 1132, "Metal": 1934, "Mustard": 1348}


def test_write_without_edits_writes_nothing(tmp_path, fixture_profile):
    assert Profile.load(fixture_profile).write(tmp_path) == []


def test_edit_writes_only_that_file(tmp_path, fixture_profile):
    p = Profile.load(fixture_profile)
    d = p.data("Economy")
    d["Money"] = 50000
    p.set_data("Economy", d)
    assert p.dirty() == {"Economy"}
    written = p.write(tmp_path)
    assert written == [tmp_path / "footlong.base" / "Economy.json.gz"]
    q = Profile.load(tmp_path)
    assert q.data("Economy")["Money"] == 50000
    obj = json.loads(gzip.decompress(written[0].read_bytes()))
    assert obj["Version"] == 0


def test_not_writable(fixture_profile):
    p = Profile.load(fixture_profile)
    for n in ("FacilityRunHistory", "PlayStats", "FacilityRunInProgress"):
        with pytest.raises(NotWritableError):
            p.set_data(n, {})
    for n in ("Settings", "Activities", "HubItemsAutosave", "WorkOrders", "Lessons"):
        with pytest.raises(NotWritableError):
            p.set_data(n, {})
    assert WRITABLE == {"Economy", "Experience", "VendOS", "Flags", "Inventory",
                        "Cosmetics", "ScanData", "Stores", "PlayerHubState"}


def test_unknown_file_and_fields_survive(tmp_path, fixture_profile):
    src = tmp_path / "src" / "Profile0"
    shutil.copytree(fixture_profile, src)
    base = src / "footlong.base"
    (base / "Future.json.gz").write_bytes(gzip.compress(b'{"Version":0,"Data":{"x":1}}'))
    eco = base / "Economy.json.gz"
    obj = json.loads(gzip.decompress(eco.read_bytes()))
    obj["Data"]["Gems"] = 5
    eco.write_bytes(gzip.compress(json.dumps(obj, separators=(",", ":")).encode()))

    p = Profile.load(src)
    assert "Future" in p.names()
    d = p.data("Economy")
    d["Money"] = 1
    p.set_data("Economy", d)
    out = tmp_path / "out"
    written = p.write(out)
    assert [w.name for w in written] == ["Economy.json.gz"]
    assert not (out / "footlong.base" / "Future.json.gz").exists()
    assert Profile.load(out).data("Economy")["Gems"] == 5


def test_compact_json(tmp_path, fixture_profile):
    p = Profile.load(fixture_profile)
    d = p.data("Economy")
    d["Money"] = 50000
    p.set_data("Economy", d)
    (path,) = p.write(tmp_path)
    text = gzip.decompress(path.read_bytes()).decode("utf-8")
    assert '": "' not in text and '", "' not in text
    assert ": " not in text and ", " not in text


def test_load_missing_folder_raises_clear_error(tmp_path):
    with pytest.raises(ProfileNotFoundError, match="footlong.base"):
        Profile.load(tmp_path / "nope")


def test_load_empty_base_raises(tmp_path):
    (tmp_path / "footlong.base").mkdir()
    with pytest.raises(ProfileNotFoundError):
        Profile.load(tmp_path)


def test_nan_is_rejected_on_write(tmp_path, fixture_profile):
    p = Profile.load(fixture_profile)
    p.set_data("Economy", {"Money": float("nan")})
    with pytest.raises(ValueError):
        p.write(tmp_path)


def test_write_clears_dirty(tmp_path, fixture_profile):
    p = Profile.load(fixture_profile)
    d = p.data("Economy")
    d["Money"] = 5
    p.set_data("Economy", d)
    p.write(tmp_path)
    assert p.dirty() == set()
    assert p.write(tmp_path) == []


def test_in_place_write_leaves_other_files_byte_identical(profile_copy):
    base = profile_copy / "footlong.base"
    before = {f.name: f.read_bytes() for f in base.glob("*.json.gz")}
    p = Profile.load(profile_copy)
    d = p.data("Economy")
    d["Money"] = 123
    p.set_data("Economy", d)
    p.write(profile_copy)
    after = {f.name: f.read_bytes() for f in base.glob("*.json.gz")}
    assert after.keys() == before.keys()
    for name in before:
        if name == "Economy.json.gz":
            assert after[name] != before[name]
        else:
            assert after[name] == before[name], name
    assert Profile.load(profile_copy).data("Economy")["Money"] == 123


def test_set_data_missing_writable_name_raises_keyerror(profile_copy):
    (profile_copy / "footlong.base" / "Flags.json.gz").unlink()
    p = Profile.load(profile_copy)
    with pytest.raises(KeyError):
        p.set_data("Flags", {"Flags": {}})
    assert p.dirty() == set()


def _dirty_two(pr):
    for n in ("Economy", "Experience"):
        d = pr.data(n)
        k = next(iter(d))
        d[k] = d[k] + 1
        pr.set_data(n, d)


def _snapshot(folder):
    return {f.name: f.read_bytes() for f in (folder / "footlong.base").iterdir()}


@pytest.mark.parametrize("fail_on", [1, 2])
def test_write_failure_leaves_save_untouched(profile_copy, monkeypatch, fail_on):
    """Failure on the first or a later move: nothing is left half-committed."""
    import os
    from h3vr2save.model import profile as prof
    pr = prof.Profile.load(profile_copy)
    _dirty_two(pr)
    before = _snapshot(profile_copy)
    real = os.replace
    count = {"n": 0}

    def flaky(a, b):
        count["n"] += 1
        if count["n"] == fail_on:
            raise OSError("disk")
        return real(a, b)
    monkeypatch.setattr(prof.os, "replace", flaky)
    with pytest.raises(OSError):
        pr.write(profile_copy)
    assert _snapshot(profile_copy) == before
    assert pr.dirty() == {"Economy", "Experience"}
    monkeypatch.setattr(prof.os, "replace", real)
    assert sorted(p.name for p in pr.write(profile_copy)) == ["Economy.json.gz", "Experience.json.gz"]
    assert pr.dirty() == set()


def test_edit_then_revert_keeps_original_bytes(profile_copy):
    pr = Profile.load(profile_copy)
    orig = pr.data("Economy")
    d = pr.data("Economy")
    d["Money"] = orig["Money"] + 1
    pr.set_data("Economy", d)
    assert pr.dirty() == {"Economy"}
    pr.set_data("Economy", orig)
    assert pr.dirty() == set()
    before = _snapshot(profile_copy)
    assert pr.write(profile_copy) == []
    assert _snapshot(profile_copy) == before


def _all_entries(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def _only_profile_files(root):
    """root holds Profile0/footlong.base/*.json.gz and nothing else."""
    for rel in _all_entries(root):
        assert rel in ("Profile0", "Profile0/footlong.base") or (
            rel.startswith("Profile0/footlong.base/") and rel.endswith(".json.gz")
            and rel.count("/") == 2), rel


def test_write_never_stages_inside_save_folder(profile_copy, monkeypatch):
    """No temp file ever appears in footlong.base, not even mid-write, so none can be copied."""
    import os
    from h3vr2save.model import profile as prof
    pr = prof.Profile.load(profile_copy)
    _dirty_two(pr)
    real = os.replace
    seen = []

    def spy(a, b):
        seen.append(sorted(os.listdir(profile_copy / "footlong.base")))
        seen.append(sorted(os.listdir(profile_copy)))
        return real(a, b)
    monkeypatch.setattr(prof.os, "replace", spy)
    pr.write(profile_copy)
    assert seen
    for names in seen:
        assert all(n.endswith(".json.gz") or n == "footlong.base" for n in names), names
    _only_profile_files(profile_copy.parent)


@pytest.mark.parametrize("fail_on", [(2,), (2, 3)])
def test_write_failure_leaves_no_temp_files(profile_copy, monkeypatch, fail_on):
    """A failed move, and a failed rollback move too, leave no .tmp or .restore anywhere."""
    import os
    from h3vr2save.model import profile as prof
    pr = prof.Profile.load(profile_copy)
    _dirty_two(pr)
    real = os.replace
    count = {"n": 0}

    def flaky(a, b):
        count["n"] += 1
        if count["n"] in fail_on:
            raise OSError("disk")
        return real(a, b)
    monkeypatch.setattr(prof.os, "replace", flaky)
    with pytest.raises(OSError):
        pr.write(profile_copy)
    assert pr.dirty() == {"Economy", "Experience"}
    _only_profile_files(profile_copy.parent)
