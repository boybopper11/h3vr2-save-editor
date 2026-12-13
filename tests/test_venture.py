"""Venture (the Quest emulator for PC): finding its H3VR2 saves, the running check, and the
guards that keep writes off a live Venture save while a game is running."""
import gzip
import json
import shutil
from pathlib import Path

import pytest

from conftest import FIXTURES
from h3vr2save import service
from h3vr2save.backups.copier import md5s
from h3vr2save.backups.store import BackupStore
from h3vr2save.devices import venture
from h3vr2save.devices.venture import VentureSave, data_roots, find_saves, venture_root_of
from h3vr2save.model.fields import Economy, set_economy
from h3vr2save.model.profile import Profile

PKG = "com.rustltd.h3vr2"


def save_root(data: Path, account="1234567890", pkg=PKG) -> Path:
    return data / "data" / "users" / account / pkg / "external-data" / "files" / "SaveData"


@pytest.fixture
def vdata(tmp_path, monkeypatch):
    """A Venture data folder with one account holding Profile0, set as VENTURE_DATA_DIR."""
    data = tmp_path / "Venture"
    shutil.copytree(FIXTURES / "Profile0", save_root(data) / "Profile0")
    monkeypatch.setenv("VENTURE_DATA_DIR", str(data))
    return data


@pytest.fixture
def running(monkeypatch):
    """Control what the process list says: set state["names"], or an exception to raise."""
    state = {"names": ["explorer.exe"]}

    def names():
        if isinstance(state["names"], Exception):
            raise state["names"]
        return state["names"]
    monkeypatch.setattr(venture, "process_names", names)
    monkeypatch.setattr(venture, "is_venture_running",
                        lambda names=names: any(n.lower() in venture.RUNTIME_NAMES for n in names()))
    return state


# --- where Venture keeps saves -------------------------------------------------------------

def test_data_roots_windows_and_linux():
    env = {"LOCALAPPDATA": r"C:\Users\x\AppData\Local"}
    assert data_roots(env, "win32") == [Path(r"C:\Users\x\AppData\Local") / "Venture",
                                        Path(r"C:\Users\x\AppData\Local") / "QuestPort"]
    assert data_roots({"XDG_DATA_HOME": "/xdg"}, "linux") == [Path("/xdg/venture"), Path("/xdg/questport")]
    assert data_roots({"XDG_DATA_HOME": "relative"}, "linux")[0] == Path.home() / ".local/share/venture"
    assert data_roots({"VENTURE_DATA_DIR": "/v", "LOCALAPPDATA": "C:/x"}, "win32") == [Path("/v")]
    assert data_roots({"QUESTPORT_DATA_DIR": "/q"}, "linux") == [Path("/q")]


def test_find_saves(tmp_path):
    data = tmp_path / "Venture"
    (save_root(data, "111") / "Profile0").mkdir(parents=True)
    (save_root(data, "local", f"{PKG}@20261203O") / "Profile2").mkdir(parents=True)
    (save_root(data, "111", "com.other.game")).mkdir(parents=True)  # another game: ignored
    (data / "data" / "users" / "migration.json").write_text("{}")  # files are skipped
    (data / "data" / "users" / "222" / PKG).mkdir(parents=True)  # no SaveData yet: ignored
    found = find_saves([data, tmp_path / "missing"])
    assert found == [VentureSave("111", None, save_root(data, "111")),
                     VentureSave("local", "20261203O", save_root(data, "local", f"{PKG}@20261203O"))]
    assert found[0].label == "Venture, account 111"
    assert found[1].label == "Venture, local account, version 20261203O"
    assert found[1].short_label == "Local account, version 20261203O"


def test_find_saves_none_when_venture_missing(tmp_path):
    assert find_saves([tmp_path / "nothing"]) == []


def test_venture_root_of(vdata, tmp_path):
    assert venture_root_of(save_root(vdata) / "Profile0") == vdata
    assert venture_root_of(vdata) == vdata
    assert venture_root_of(tmp_path / "elsewhere" / "Profile0") is None


def test_is_venture_running():
    assert venture.is_venture_running(lambda: ["explorer.exe", "Venture-Runtime.exe"])
    assert venture.is_venture_running(lambda: ["systemd", "venture-runtime"])
    assert not venture.is_venture_running(lambda: ["venture.exe", "python.exe"])  # launcher only

    def fails():
        raise venture.VentureError("tasklist failed")
    with pytest.raises(venture.VentureError):
        venture.is_venture_running(fails)


def test_process_names_lists_this_computer():
    names = venture.process_names()
    assert names and all(isinstance(x, str) for x in names)


def test_tasklist_output_with_other_languages(monkeypatch):
    """tasklist output is decoded leniently: a name it cannot decode must not break the check."""
    class R:
        returncode, stderr = 0, b""
        stdout = (b'"explorer.exe","1","Console","1","10 K"\r\n'
                  b'"\xff\xfe.exe","2"\r\n'
                  b'"venture-runtime.exe","3"\r\n')
    monkeypatch.setattr(venture.subprocess, "run", lambda *a, **k: R())
    names = venture._windows_process_names()
    assert names[0] == "explorer.exe" and names[-1] == "venture-runtime.exe" and len(names) == 3


# --- saving and restoring Venture saves ----------------------------------------------------

def _edited(folder: Path) -> Profile:
    p = Profile.load(folder)
    set_economy(p, Economy(111, 222, 333, 444))
    return p


def test_save_to_venture_folder(vdata, running, tmp_path):
    folder = save_root(vdata) / "Profile0"
    result = service.save_to_folder(folder, _edited(folder), BackupStore(tmp_path / "Backups"))
    assert result.ok and result.backup is not None


@pytest.mark.parametrize("names, message", [
    (["venture-runtime.exe"], "A game is running in Venture"),
    (venture.VentureError("tasklist failed"), "Cannot tell whether a game is running in Venture"),
])
def test_save_to_venture_folder_refused_while_running(vdata, running, tmp_path, names, message):
    folder = save_root(vdata) / "Profile0"
    before = md5s(folder)
    edited = _edited(folder)
    running["names"] = names
    store = BackupStore(tmp_path / "Backups")
    with pytest.raises(service.GuardError, match=message):
        service.save_to_folder(folder, edited, store)
    assert md5s(folder) == before and store.list() == []


def test_folder_outside_venture_ignores_venture(profile_copy, running, tmp_path):
    running["names"] = ["venture-runtime.exe"]  # a Venture game is running, but not this folder
    result = service.save_to_folder(profile_copy, _edited(profile_copy), BackupStore(tmp_path / "B"))
    assert result.ok


def _backup_of(folder: Path, store: BackupStore):
    return store.create(folder, source="folder", serial=None, game_version=None, profile=0)


def test_restore_into_venture_refused_while_running(vdata, running, tmp_path):
    store = BackupStore(tmp_path / "Backups")
    backup = _backup_of(FIXTURES / "Profile0", store)
    running["names"] = ["venture-runtime.exe"]
    with pytest.raises(service.GuardError, match="running in Venture"):
        service.restore(backup, save_root(vdata), 0, store)


def test_restore_into_venture_checks_run_state(vdata, running, tmp_path):
    store = BackupStore(tmp_path / "Backups")
    backup = _backup_of(FIXTURES / "Profile0", store)
    live = save_root(vdata) / "Profile0"
    f = live / "footlong.base" / "FacilityRunInProgress.json.gz"
    obj = json.loads(gzip.decompress(f.read_bytes()))
    obj["Data"]["run"] = {"level": 1}  # a run in progress in the live save
    f.write_bytes(gzip.compress(json.dumps(obj).encode()))
    before = md5s(live)
    with pytest.raises(service.GuardError, match="run in progress"):
        service.restore(backup, save_root(vdata), 0, store)
    assert md5s(live) == before


def test_restore_into_venture(vdata, running, tmp_path):
    store = BackupStore(tmp_path / "Backups")
    backup = _backup_of(FIXTURES / "Profile0", store)
    result = service.restore(backup, save_root(vdata), 0, store)
    assert result.ok and result.backup is not None  # the live slot was backed up first


def test_find_saves_accepts_prefixed_package_name(tmp_path):
    """Newer installs may name the game with a prefix, e.g. mr.com.rustltd.h3vr2."""
    data = tmp_path / "Venture"
    (save_root(data, "111", f"mr.{PKG}") / "Profile0").mkdir(parents=True)
    (save_root(data, "111", f"{PKG}x") / "Profile0").mkdir(parents=True)  # look-alike: ignored
    assert find_saves([data]) == [VentureSave("111", None, save_root(data, "111", f"mr.{PKG}"))]
