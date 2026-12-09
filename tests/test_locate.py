"""Finding the Profile folders a path on this computer points at (manual mode)."""
import shutil
from pathlib import Path

import pytest

from h3vr2save.model.locate import NotASaveError, clean_path, profile_folders


@pytest.fixture
def save_data(tmp_path, fixture_profile) -> Path:
    """files/SaveData with Profile0 and Profile2, as copied from a headset."""
    root = tmp_path / "files" / "SaveData"
    for n in (2, 0):
        shutil.copytree(fixture_profile, root / f"Profile{n}")
    return root


def test_save_file_opens_its_profile(save_data):
    f = save_data / "Profile2" / "footlong.base" / "Economy.json.gz"
    assert profile_folders(f) == [save_data / "Profile2"]


def test_footlong_base_folder_opens_its_profile(save_data):
    assert profile_folders(save_data / "Profile0" / "footlong.base") == [save_data / "Profile0"]


def test_profile_folder(save_data):
    assert profile_folders(save_data / "Profile2") == [save_data / "Profile2"]


def test_renamed_profile_copy_is_recognised(tmp_path, fixture_profile):
    copy = tmp_path / "Save 2 before edits"
    shutil.copytree(fixture_profile, copy)
    assert profile_folders(copy) == [copy]


def test_save_data_folder_lists_profiles_in_order(save_data):
    assert profile_folders(save_data) == [save_data / "Profile0", save_data / "Profile2"]


def test_folder_holding_save_data(save_data):
    assert profile_folders(save_data.parent) == [save_data / "Profile0", save_data / "Profile2"]


def test_missing_path(tmp_path):
    with pytest.raises(NotASaveError, match="does not exist"):
        profile_folders(tmp_path / "nope")


def test_other_file(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("x")
    with pytest.raises(NotASaveError, match="not an H3VR2 save file"):
        profile_folders(f)


def test_loose_save_file_needs_its_profile(tmp_path, fixture_profile):
    f = tmp_path / "Economy.json.gz"
    shutil.copy(fixture_profile / "footlong.base" / "Economy.json.gz", f)
    with pytest.raises(NotASaveError, match="whole Profile folder"):
        profile_folders(f)


def test_unrelated_folder(tmp_path):
    (tmp_path / "stuff").mkdir()
    with pytest.raises(NotASaveError, match="holds none"):
        profile_folders(tmp_path / "stuff")


@pytest.mark.parametrize("text", ['  "C:\\Saves\\Profile2"  ', "'C:\\Saves\\Profile2'", "C:\\Saves\\Profile2"])
def test_clean_path_strips_quotes(text):
    assert clean_path(text) == Path("C:\\Saves\\Profile2")


@pytest.mark.parametrize("text", ["", "   ", '""'])
def test_clean_path_empty(text):
    with pytest.raises(NotASaveError, match="Enter the path"):
        clean_path(text)
