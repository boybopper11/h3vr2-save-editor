import gzip
import hashlib
import inspect
import json
import shutil
from pathlib import Path

import pytest

from fake_adb import FakeRunner
from h3vr2save.backups import copier
from h3vr2save.backups.copier import copy_tree, md5s
from h3vr2save.backups.store import BackupStore
from h3vr2save.devices.headset import Headset, ProfileLockedError
from h3vr2save.model.fields import Economy, get_economy, set_economy
from h3vr2save import service
from h3vr2save.model.profile import Profile
from h3vr2save.service import GuardError, PushResult, restore, save_to_folder, save_to_headset

ECON = "footlong.base/Economy.json.gz"


class FakeQuest:
    """A FakeRunner wired up like a headset holding one profile folder per slot.

    pull copies the slot folder out, push records the pushed folder, and md5sum reports md5s
    of the folder that was pushed last (or of the slot, before any push)."""

    def __init__(self, slots: dict[int, Path], running: bool = False):
        self.slots = dict(slots)
        self.pushed: Path | None = None
        self.pushed_snapshot: dict[str, str] | None = None
        self.bad_md5: dict[str, str] = {}
        self.drop_md5: set[str] = set()  # files the md5sum listing leaves out
        self.drop_on_pull: set[str] = set()  # files a pull silently leaves out
        self.running = running
        self.running_answers: list[bool] = []  # answers to the next pidof calls, then `running`
        self.before_push = []  # callbacks run when a push arrives
        self.runner = FakeRunner()
        self.runner.on("versionName", 0, "    versionName=1.0.5\n")
        self.runner.on("ls -a ", 0, "".join(f"Profile{n}\n" for n in self.slots))
        self.runner.on("ls /sdcard", 0, "".join(f"Profile{n}\n" for n in self.slots))
        self.runner.hook(self._hook)
        self.headset = Headset(self.runner, "FAKE123")

    def _hook(self, args):
        verb = args[2]
        if verb == "shell" and "pidof" in args[3]:
            running = self.running_answers.pop(0) if self.running_answers else self.running
            return (0, "4242\n", "") if running else (1, "", "")
        if verb == "pull":
            n = int(args[3].rsplit("Profile", 1)[1])
            dst = Path(args[4]) / f"Profile{n}"
            shutil.copytree(self.slots[n], dst)
            for rel in self.drop_on_pull:
                (dst / rel).unlink(missing_ok=True)
            return 0, "1 file pulled\n", ""
        if verb == "push":
            for cb in self.before_push:
                cb(args)
            self.pushed = Path(args[3])
            self.pushed_snapshot = md5s(self.pushed)
            return 0, "pushed\n", ""
        if verb == "shell" and "md5sum" in args[3]:
            if self.pushed_snapshot is not None:
                sums = dict(self.pushed_snapshot)
            else:  # nothing pushed yet: what the slot holds
                sums = md5s(self.slots[int(args[3].split("Profile", 1)[1].split("'")[0].split()[0])])
            sums.update(self.bad_md5)
            if self.pushed_snapshot is not None:  # dropped files only matter to the post-push check
                for k in self.drop_md5:
                    sums.pop(k, None)
            return 0, "".join(f"{v}  ./{k}\n" for k, v in sums.items()), ""
        return None

    def pushes(self):
        return [c for c in self.runner.calls if c[2] == "push"]

    def pulls(self):
        return [c for c in self.runner.calls if c[2] == "pull"]


def _set_run(folder: Path, run):
    f = folder / "footlong.base" / "FacilityRunInProgress.json.gz"
    obj = json.loads(gzip.decompress(f.read_bytes()))
    obj["Data"]["run"] = run
    f.write_bytes(gzip.compress(json.dumps(obj).encode()))


@pytest.fixture
def store(tmp_path):
    return BackupStore(tmp_path / "My Backups")


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "work dir"
    w.mkdir()
    return w


@pytest.fixture
def edited(fixture_profile):
    p = Profile.load(fixture_profile)
    set_economy(p, Economy(111, 222, 333, 444))
    return p


def test_save_refuses_when_running(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile}, running=True)
    with pytest.raises(GuardError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert "running" in str(e.value)
    assert q.pushes() == [] and q.pulls() == []
    assert store.list() == []


def test_save_refuses_during_run(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "slot" / "Profile0"
    copy_tree(fixture_profile, slot)
    _set_run(slot, {"level": 1})
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert "run in progress" in str(e.value)
    assert "is running" not in str(e.value)
    assert q.pushes() == []
    assert store.list() == []
    assert list(workdir.iterdir()) == []


def test_backup_before_push(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile})
    seen = []

    def check(args):
        backups = store.list()
        seen.append(backups)
        assert len(backups) == 1
        assert (backups[0].path / "manifest.json").is_file()
        # the backup is the unedited pull: it was taken before the edits were written
        assert backups[0].md5s == md5s(fixture_profile)
        assert md5s(backups[0].profile_dir) == md5s(fixture_profile)
    q.before_push.append(check)
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert seen, "push never happened"
    assert isinstance(result, PushResult)
    assert result.ok and result.mismatched == []
    assert result.backup == store.list()[0]
    assert result.backup.source == "headset"
    assert result.backup.serial == "FAKE123"
    assert result.backup.game_version == "1.0.5"
    assert result.backup.profile == 0


def test_save_pushes_edits_onto_fresh_pull(fixture_profile, edited, workdir, store):
    q = FakeQuest({0: fixture_profile})
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert result.ok
    got = q.pushed_snapshot
    want = md5s(fixture_profile)
    assert set(got) == set(want)
    assert {k for k in got if got[k] != want[k]} == {ECON}
    # the caller's profile is left as it was, so a retry would re-apply the edits
    assert edited.dirty() == {"Economy"}
    assert get_economy(edited) == Economy(111, 222, 333, 444)
    # the pulled working copy is cleaned up
    assert list(workdir.iterdir()) == []


def test_push_reports_partial_on_md5_mismatch(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile})
    q.bad_md5[ECON] = "0" * 32
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert result == PushResult(ok=False, backup=store.list()[0], mismatched=[ECON])


def test_push_reports_missing_remote_files(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile})
    q.drop_md5.add("footlong.base/Flags.json.gz")
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert not result.ok
    assert result.mismatched == ["footlong.base/Flags.json.gz"]


def test_save_to_folder(profile_copy, edited, store):
    before = md5s(profile_copy)
    result = save_to_folder(profile_copy, edited, store)
    assert result.ok and result.mismatched == []
    assert result.backup.source == "folder"
    assert result.backup.profile == 0
    assert result.backup.md5s == before
    after = md5s(profile_copy)
    assert {k for k in after if after[k] != before[k]} == {ECON}
    assert set(after) == set(before)
    assert get_economy(Profile.load(profile_copy)) == Economy(111, 222, 333, 444)
    assert sorted(p.name for p in profile_copy.parent.iterdir()) == ["My Backups", "Profile0"]


def test_restore_into_folder_byte_identical(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial="X", game_version="1", profile=0)
    target = tmp_path / "Save Data"
    (target / "Profile0").mkdir(parents=True)
    result = restore(b, target, 0, store)
    assert result.ok and result.mismatched == []
    assert md5s(target / "Profile0") == b.md5s
    assert json.loads((b.path / "manifest.json").read_text(encoding="utf-8"))["md5s"] == b.md5s
    # the slot was empty: no zero-file backup (restore() would refuse one anyway)
    assert result.backup is None
    assert store.list() == [b]


def test_restore_replaces_existing_folder_and_backs_it_up(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    target = tmp_path / "SaveData"
    slot = target / "Profile2"
    copy_tree(fixture_profile, slot)
    (slot / "footlong.base" / "Economy.json.gz").write_bytes(b"newer")
    (slot / "footlong.base" / "Extra.json.gz").write_bytes(b"extra")
    old = md5s(slot)
    result = restore(b, target, 2, store)
    assert result.ok
    assert md5s(slot) == b.md5s
    assert result.backup.md5s == old
    assert result.backup.profile == 2
    assert sorted(p.name for p in target.iterdir()) == ["Profile2"]


def test_restore_into_new_folder_slot(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    target = tmp_path / "SaveData"
    target.mkdir()
    result = restore(b, target, 5, store)
    assert result.ok and result.backup is None
    assert md5s(target / "Profile5") == b.md5s


def test_restore_refuses_damaged_backup(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    (b.profile_dir / ECON).write_bytes(b"rot")
    target = tmp_path / "SaveData"
    (target / "Profile0").mkdir(parents=True)
    with pytest.raises(GuardError):
        restore(b, target, 0, store)
    assert list((target / "Profile0").iterdir()) == []
    assert len(store.list()) == 1


def test_restore_to_headset(tmp_path, fixture_profile, store):
    current = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, current)
    (current / "footlong.base" / "Economy.json.gz").write_bytes(b"lost save")
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    q = FakeQuest({0: current})
    seen = []
    q.before_push.append(lambda args: seen.append(len(store.list())))
    result = restore(b, q.headset, 0, store)
    assert seen == [2], "target was not backed up before the push"
    assert result.ok and result.mismatched == []
    assert q.pushed == b.profile_dir
    assert q.pushed_snapshot == b.md5s
    assert result.backup.md5s == md5s(current)
    assert result.backup.serial == "FAKE123"


def test_restore_to_headset_refuses_when_running(fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    q = FakeQuest({0: fixture_profile}, running=True)
    with pytest.raises(GuardError):
        restore(b, q.headset, 0, store)
    assert q.pushes() == []
    assert len(store.list()) == 1


def test_restore_to_headset_refuses_during_run(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    _set_run(slot, {"level": 3})
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError):
        restore(b, q.headset, 0, store)
    assert q.pushes() == []
    assert len(store.list()) == 1


def test_restore_legacy_backup_into_folder(tmp_path, fixture_profile, store):
    legacy = store.root / "2026-11-23_141222"
    copy_tree(fixture_profile, legacy / "SaveData" / "Profile2")
    (b,) = store.list()
    assert b.source == "legacy"
    target = tmp_path / "SaveData"
    (target / "Profile2").mkdir(parents=True)
    assert restore(b, target, 2, store).ok
    assert md5s(target / "Profile2") == md5s(fixture_profile)


# --- stale loads, the backup store, empty targets -------------------------------------------

def _economy_changed_in_game(slot: Path) -> None:
    """Simulate the game saving new progress into Economy after the profile was loaded."""
    p = Profile.load(slot)
    e = get_economy(p)
    set_economy(p, Economy(e.money + 5000, e.meat, e.metal, e.mustard))
    p.write(slot)


def test_save_refuses_when_headset_slot_changed_since_load(tmp_path, fixture_profile, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    edited = Profile.load(slot)
    set_economy(edited, Economy(111, 222, 333, 444))
    _economy_changed_in_game(slot)  # played in the game after loading
    before = md5s(slot)
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert "not what this profile was loaded from" in str(e.value) and "Economy" in str(e.value)
    assert q.pushes() == []
    assert store.list() == []
    assert md5s(slot) == before
    assert list(workdir.iterdir()) == []


def test_save_keeps_newer_files_it_does_not_edit(tmp_path, fixture_profile, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    edited = Profile.load(slot)
    set_economy(edited, Economy(111, 222, 333, 444))
    flags = slot / "footlong.base" / "Flags.json.gz"
    flags.write_bytes(gzip.compress(gzip.decompress(flags.read_bytes()), mtime=12345))
    q = FakeQuest({0: slot})
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert result.ok
    assert q.pushed_snapshot["footlong.base/Flags.json.gz"] == hashlib.md5(flags.read_bytes()).hexdigest()


def test_save_to_folder_refuses_when_changed_since_load(profile_copy, store):
    edited = Profile.load(profile_copy)
    set_economy(edited, Economy(111, 222, 333, 444))
    _economy_changed_in_game(profile_copy)
    before = md5s(profile_copy)
    with pytest.raises(GuardError, match="not what this profile was loaded from"):
        save_to_folder(profile_copy, edited, store)
    assert md5s(profile_copy) == before
    assert store.list() == []


def test_save_to_folder_refuses_a_backup_in_the_store(fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    edited = Profile.load(b.profile_dir)
    set_economy(edited, Economy(111, 222, 333, 444))
    with pytest.raises(GuardError, match="backup folder"):
        save_to_folder(b.profile_dir, edited, store)
    assert store.list() == [b]
    assert md5s(b.profile_dir) == b.md5s


def test_edited_copy_of_backup_leaves_backup_restorable(tmp_path, fixture_profile, store):
    """The supported flow: open a backup, save the edits to a copy outside the store."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    work = tmp_path / "work"
    copy_tree(b.profile_dir, work / "Profile0")
    edited = Profile.load(work / "Profile0")
    set_economy(edited, Economy(111, 222, 333, 444))
    assert save_to_folder(work / "Profile0", edited, store).ok
    target = tmp_path / "SaveData"
    (target / "Profile0").mkdir(parents=True)
    assert restore(b, target, 0, store).ok
    assert md5s(target / "Profile0") == b.md5s


def test_restore_refuses_target_inside_store(fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    with pytest.raises(GuardError, match="backup folder"):
        restore(b, b.path, 0, store)
    assert md5s(b.profile_dir) == b.md5s
    assert store.list() == [b]


def test_save_to_folder_refuses_folder_without_save_data(tmp_path, edited, store):
    empty = tmp_path / "Profile3"
    empty.mkdir()
    with pytest.raises(GuardError, match="no save data"):
        save_to_folder(empty, edited, store)
    assert list(empty.iterdir()) == []
    assert store.list() == []


def test_save_with_no_edits_writes_nothing(fixture_profile, profile_copy, store, workdir):
    q = FakeQuest({0: fixture_profile})
    unchanged = Profile.load(fixture_profile)
    assert save_to_headset(q.headset, 0, unchanged, store, workdir) == PushResult(True, None, [])
    assert q.runner.calls == []
    before = md5s(profile_copy)
    assert save_to_folder(profile_copy, Profile.load(profile_copy), store) == PushResult(True, None, [])
    assert md5s(profile_copy) == before
    assert store.list() == []


def test_save_refuses_when_game_started_during_backup(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile})
    q.running_answers = [False, True]  # not running at the start, running right before the push
    with pytest.raises(GuardError, match="running"):
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert q.pushes() == []
    assert len(store.list()) == 1  # the backup was taken; nothing was written


def test_restore_to_headset_empty_slot_makes_no_backup(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    empty = tmp_path / "live" / "Profile0"
    empty.mkdir(parents=True)
    q = FakeQuest({0: empty})
    result = restore(b, q.headset, 0, store)
    assert result.ok and result.backup is None
    assert store.list() == [b]


# --- store placement, retries, refusal messages ---------------------------------------------

def test_save_to_folder_refuses_store_inside_target(profile_copy, tmp_path):
    store = BackupStore(profile_copy / "backups")
    edited = Profile.load(profile_copy)
    set_economy(edited, Economy(111, 222, 333, 444))
    before = md5s(profile_copy)
    with pytest.raises(GuardError, match="backup folder"):
        save_to_folder(profile_copy, edited, store)
    assert md5s(profile_copy) == before
    assert not (profile_copy / "backups").exists()


def test_restore_refuses_store_inside_target_slot(tmp_path, fixture_profile):
    target = tmp_path / "SaveData"
    copy_tree(fixture_profile, target / "Profile0")
    store = BackupStore(target / "Profile0" / "backups")
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    with pytest.raises(GuardError, match="backup folder"):
        restore(b, target, 0, store)
    assert store.list() == [b]  # the backups were not moved aside and deleted
    assert md5s(b.profile_dir) == b.md5s


def _slot_takes_pushes(q: FakeQuest, slot: Path) -> None:
    """Make the fake headset's slot hold whatever was pushed last, like a real push."""
    def cb(args):
        shutil.rmtree(slot)
        shutil.copytree(args[3], slot)
    q.before_push.append(cb)


def test_save_can_be_retried_after_partial_push(tmp_path, fixture_profile, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    edited = Profile.load(slot)
    set_economy(edited, Economy(111, 222, 333, 444))
    q = FakeQuest({0: slot})
    _slot_takes_pushes(q, slot)
    q.bad_md5 = {ECON: "0" * 32}
    assert not save_to_headset(q.headset, 0, edited, store, workdir).ok
    q.bad_md5 = {}
    retry = save_to_headset(q.headset, 0, edited, store, workdir)
    assert retry.ok
    assert get_economy(Profile.load(slot)) == Economy(111, 222, 333, 444)


def test_save_to_folder_twice_without_reload(profile_copy, store):
    edited = Profile.load(profile_copy)
    set_economy(edited, Economy(111, 222, 333, 444))
    assert save_to_folder(profile_copy, edited, store).ok
    again = save_to_folder(profile_copy, edited, store)
    assert again.ok
    assert get_economy(Profile.load(profile_copy)) == Economy(111, 222, 333, 444)


def test_stale_refusal_does_not_blame_the_game_for_a_different_profile(tmp_path, fixture_profile, store):
    """Edits loaded from one profile, saved onto another one: the message must not claim the
    game was played; it must say the target is not what was loaded, and to reload."""
    edited = Profile.load(fixture_profile)
    set_economy(edited, Economy(111, 222, 333, 444))
    other = tmp_path / "other" / "Profile1"
    copy_tree(fixture_profile, other)
    _economy_changed_in_game(other)
    with pytest.raises(GuardError) as e:
        save_to_folder(other, edited, store)
    msg = str(e.value)
    assert "Economy" in msg and "not what this profile was loaded from" in msg
    assert "different profile" in msg and "Reload" in msg
    assert "probably because the game was played" not in msg


def test_stale_refusal_names_a_missing_file(profile_copy, store):
    edited = Profile.load(profile_copy)
    set_economy(edited, Economy(111, 222, 333, 444))
    (profile_copy / ECON).unlink()
    with pytest.raises(GuardError, match="missing.*Economy|Economy.*missing"):
        save_to_folder(profile_copy, edited, store)


def test_has_files_does_not_hash(tmp_path, fixture_profile, monkeypatch):
    from h3vr2save import service
    monkeypatch.setattr(copier, "_md5_file", lambda p: pytest.fail("hashed a file"))
    empty = tmp_path / "Profile0"
    (empty / "footlong.base" / "deeper").mkdir(parents=True)
    assert not service._has_files(empty)
    assert service._has_files(fixture_profile)


# --- restoring over a damaged slot --------------------------------------------------------

RUN_FILE = "footlong.base/FacilityRunInProgress.json.gz"


def _damage_run_state(slot: Path, how: str) -> None:
    f = slot / RUN_FILE
    if how == "missing":
        f.unlink()
    elif how == "truncated":
        f.write_bytes(f.read_bytes()[:10])
    elif how in ("no run key", "renamed run key", "not gzipped"):
        obj = json.loads(gzip.decompress(f.read_bytes()))
        if how == "no run key":
            obj["Data"] = {}
        elif how == "renamed run key":
            obj["Data"] = {"Run": {"floor": 3}}
        raw = json.dumps(obj).encode()
        f.write_bytes(raw if how == "not gzipped" else gzip.compress(raw))
    elif how == "folder renamed":
        f.parent.rename(f.parent.with_name("newer.base"))
    else:
        raise AssertionError(how)


UNREADABLE = ["truncated", "no run key", "renamed run key", "not gzipped", "folder renamed"]


def _broken_slot(tmp_path, fixture_profile, how):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / ECON).write_bytes(b"lost save")
    _damage_run_state(slot, how)
    return slot


@pytest.mark.parametrize("how", UNREADABLE)
def test_restore_to_headset_refuses_unreadable_run_state_by_default(tmp_path, fixture_profile, store, how):
    """A run state in a shape we do not recognise (a newer game version, say) is not taken
    to mean "no run": restore refuses unless the caller says to replace the slot anyway."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = _broken_slot(tmp_path, fixture_profile, how)
    q = FakeQuest({0: slot})
    with pytest.raises(service.RunStateUnreadableError, match="could not be read"):
        restore(b, q.headset, 0, store)
    assert q.pushes() == []
    assert store.list() == [b]


def test_run_state_unreadable_error_is_a_guard_error():
    assert issubclass(service.RunStateUnreadableError, GuardError)


@pytest.mark.parametrize("how", UNREADABLE)
def test_restore_to_headset_over_unreadable_run_state_with_override(tmp_path, fixture_profile, store, how):
    """A slot left broken (reinstall, failed cloud restore, truncated pull) is what restore is
    for: once the user confirms, it is backed up and then replaced."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = _broken_slot(tmp_path, fixture_profile, how)
    q = FakeQuest({0: slot})
    seen = []
    q.before_push.append(lambda args: seen.append(len(store.list())))
    result = restore(b, q.headset, 0, store, replace_unreadable_run_state=True)
    assert seen == [2], "the damaged slot was not backed up before the push"
    assert result.ok and q.pushed == b.profile_dir
    assert result.backup.md5s == md5s(slot)


def test_restore_override_never_unlocks_a_known_run(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    _set_run(slot, {"floor": 2})
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError, match="run in progress") as e:
        restore(b, q.headset, 0, store, replace_unreadable_run_state=True)
    assert not isinstance(e.value, service.RunStateUnreadableError)
    assert q.pushes() == []
    assert store.list() == [b]


def test_restore_override_is_keyword_only_and_off_by_default():
    param = inspect.signature(restore).parameters["replace_unreadable_run_state"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is False


def test_restore_override_cannot_be_passed_positionally(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    with pytest.raises(TypeError):
        restore(b, tmp_path, 0, store, True)


def test_restore_to_headset_into_empty_slot_needs_no_override(tmp_path, fixture_profile, store):
    """A slot with no files has nothing to be mid-run, so no run state is needed."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    slot.mkdir(parents=True)
    q = FakeQuest({0: slot})
    result = restore(b, q.headset, 0, store)
    assert result.ok and result.backup is None and q.pushed == b.profile_dir


@pytest.mark.parametrize("how", ["truncated", "no run key"])
def test_save_to_headset_still_refuses_unreadable_run_state(tmp_path, fixture_profile, edited, store,
                                                            workdir, how):
    """Saving edits merges into the slot's files, so it keeps failing closed."""
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    _damage_run_state(slot, how)
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError, match="run in progress"):
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert q.pushes() == []


def test_restore_into_folder_refuses_a_file_named_like_the_slot(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    target = tmp_path / "SaveData"
    target.mkdir()
    (target / "Profile0").write_bytes(b"not a folder")
    with pytest.raises(GuardError, match="is a file"):
        restore(b, target, 0, store)
    assert (target / "Profile0").read_bytes() == b"not a folder"
    assert store.list() == [b]


# --- final review fixes --------------------------------------------------------------------

def test_restore_refuses_when_pull_is_empty_but_slot_is_not(tmp_path, fixture_profile, store):
    """I3: an empty pull of a slot the headset says holds files must not skip the run check
    and the backup, then replace the slot."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    empty = tmp_path / "pulled nothing" / "Profile0"
    empty.mkdir(parents=True)
    q = FakeQuest({0: empty})
    q.bad_md5 = {"footlong.base/Economy.json.gz": "0" * 32}  # the headset lists a file
    with pytest.raises(GuardError, match="footlong.base/Economy.json.gz"):
        restore(b, q.headset, 0, store)
    assert q.pushes() == []
    assert len(store.list()) == 1


def test_restore_into_truly_empty_headset_slot(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    empty = tmp_path / "empty" / "Profile0"
    empty.mkdir(parents=True)
    q = FakeQuest({0: empty})
    result = restore(b, q.headset, 0, store)
    assert result.ok and result.backup is None and len(q.pushes()) == 1


def _raw_names(folder: Path) -> set[str]:
    return {p.name for p in Path(folder).rglob("*")}


OS_JUNK = (".DS_Store", "._Economy.json.gz", "Thumbs.db", "desktop.ini", ".directory")


def test_manifest_backup_with_os_metadata_still_restores(tmp_path, fixture_profile, store):
    """I4: Finder/Explorer files added to a good backup do not make it "damaged"."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    for name in OS_JUNK:
        (b.profile_dir / name).write_bytes(b"os junk")
        (b.profile_dir / "footlong.base" / name).write_bytes(b"os junk")
    target = tmp_path / "SaveData"
    result = restore(b, target, 0, store)
    assert result.ok
    assert md5s(target / "Profile0") == md5s(fixture_profile)
    assert not _raw_names(target / "Profile0") & set(OS_JUNK)


def test_legacy_backup_never_pushes_os_metadata(tmp_path, fixture_profile, store):
    """I4: a legacy backup's OS files are not pushed to the headset."""
    legacy = store.root / "2025-01-01_000000"
    copy_tree(fixture_profile, legacy / "SaveData" / "Profile0")
    for name in OS_JUNK:
        (legacy / "SaveData" / "Profile0" / name).write_bytes(b"os junk")
    (b,) = store.list()
    assert b.source == "legacy"
    empty = tmp_path / "empty" / "Profile0"
    empty.mkdir(parents=True)
    q = FakeQuest({0: empty})
    seen = []
    q.before_push.append(lambda args: seen.append(_raw_names(args[3])))
    result = restore(b, q.headset, 0, store)
    assert result.ok
    assert seen and not seen[0] & set(OS_JUNK)
    assert "Economy.json.gz" in seen[0]


def test_save_to_headset_never_pushes_os_metadata(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    for name in OS_JUNK:
        (slot / name).write_bytes(b"os junk")
    q = FakeQuest({0: slot})
    seen = []
    q.before_push.append(lambda args: seen.append(_raw_names(args[3])))
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert result.ok
    assert seen and not seen[0] & set(OS_JUNK)


def test_damaged_backup_message_names_the_files(tmp_path, fixture_profile, store):
    """I4: the refusal says which files are extra, missing or changed."""
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    (b.profile_dir / "footlong.base" / "Economy.json.gz").write_bytes(b"changed")
    (b.profile_dir / "footlong.base" / "Flags.json.gz").unlink()
    (b.profile_dir / "footlong.base" / "Extra.json.gz").write_bytes(b"new")
    with pytest.raises(GuardError) as e:
        restore(b, tmp_path / "SaveData", 0, store)
    msg = str(e.value)
    assert "changed: footlong.base/Economy.json.gz" in msg
    assert "missing: footlong.base/Flags.json.gz" in msg
    assert "extra: footlong.base/Extra.json.gz" in msg


def _fail_push(q):
    def boom(args):
        raise RuntimeError("cable pulled")
    q.before_push.append(boom)


def test_failed_headset_save_after_backup_names_the_backup(fixture_profile, edited, store, workdir):
    """M1: when a save fails after its backup was made, the error carries that backup."""
    q = FakeQuest({0: fixture_profile})
    _fail_push(q)
    with pytest.raises(RuntimeError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    (b,) = store.list()
    assert service.backup_made(e.value).path == b.path


def test_failed_folder_save_after_backup_names_the_backup(profile_copy, edited, store, monkeypatch):
    def boom(self, folder):
        raise OSError("disk full")
    real = Profile.write
    calls = []

    def write(self, folder):
        calls.append(folder)
        if Path(folder) == profile_copy:
            boom(self, folder)
        return real(self, folder)
    monkeypatch.setattr(Profile, "write", write)
    with pytest.raises(OSError) as e:
        save_to_folder(profile_copy, edited, store)
    (b,) = store.list()
    assert service.backup_made(e.value).path == b.path


def test_failure_before_backup_names_no_backup(fixture_profile, edited, store, workdir):
    q = FakeQuest({0: fixture_profile}, running=True)
    with pytest.raises(GuardError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert service.backup_made(e.value) is None


def test_old_manifest_listing_os_metadata_still_restores(tmp_path, fixture_profile, store):
    """I4/Ruling 22: a backup made before the copier ignored OS metadata has those files in
    its manifest; it must not now be refused as damaged ("missing: desktop.ini")."""
    b = store.create(fixture_profile, source="folder", serial=None, game_version=None, profile=0)
    junk = b.profile_dir / "footlong.base" / "desktop.ini"
    junk.write_bytes(b"[.ShellClassInfo]")
    m = json.loads((b.path / "manifest.json").read_text(encoding="utf-8"))
    m["md5s"]["footlong.base/desktop.ini"] = hashlib.md5(junk.read_bytes()).hexdigest()
    m["md5s"]["._Economy.json.gz"] = "0" * 32  # listed, but gone from the folder
    (b.path / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    (listed,) = store.list()
    assert listed.md5s == md5s(fixture_profile)
    target = tmp_path / "SaveData"
    result = restore(listed, target, 0, store)
    assert result.ok and md5s(target / "Profile0") == md5s(fixture_profile)
    assert "desktop.ini" not in _raw_names(target / "Profile0")


# --- never-run slots and the run-history name rule ----------------------------------------

HISTORY = "footlong.base/FacilityRunHistory.json.gz"
NEVER_RAN = ("Profile0 has not done a facility run yet. For safety the editor only edits saves that "
             "have done at least one run. Play one run in this save in the game, quit the game, "
             "then try again.")


def test_save_allowed_when_run_file_absent_but_history_present(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / RUN_FILE).unlink()
    q = FakeQuest({0: slot})
    result = save_to_headset(q.headset, 0, edited, store, workdir)
    assert result.ok and len(q.pushes()) == 1
    assert len(store.list()) == 1  # the backup was made first


def test_save_refuses_never_run_slot_with_exact_message(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / RUN_FILE).unlink()
    (slot / HISTORY).unlink()
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError) as e:
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert str(e.value) == NEVER_RAN
    assert q.pushes() == [] and store.list() == []


def test_save_unreadable_run_state_keeps_old_message(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / RUN_FILE).write_bytes(b"not gzip")
    q = FakeQuest({0: slot})
    with pytest.raises(GuardError, match=r"run in progress \(or its run state cannot be read\)"):
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert q.pushes() == []


def test_restore_into_never_run_slot_needs_no_override(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / RUN_FILE).unlink()
    (slot / HISTORY).unlink()
    q = FakeQuest({0: slot})
    result = restore(b, q.headset, 0, store)
    assert result.ok and q.pushed == b.profile_dir


def test_restore_into_absent_run_file_with_history_needs_no_override(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    (slot / RUN_FILE).unlink()
    q = FakeQuest({0: slot})
    assert restore(b, q.headset, 0, store).ok


# --- every write checks the run state; incomplete pulls are refused -----------------------

def _folder_slot(tmp_path, fixture_profile):
    slot = tmp_path / "saves" / "Profile0"
    copy_tree(fixture_profile, slot)
    return slot


def test_save_to_folder_refuses_never_run_with_exact_message(tmp_path, fixture_profile, edited, store):
    slot = _folder_slot(tmp_path, fixture_profile)
    (slot / RUN_FILE).unlink()
    (slot / HISTORY).unlink()
    before = md5s(slot)
    with pytest.raises(GuardError) as e:
        service.save_to_folder(slot, edited, store)
    assert str(e.value) == NEVER_RAN
    assert md5s(slot) == before and store.list() == []


def test_save_to_folder_refuses_run_in_progress(tmp_path, fixture_profile, edited, store):
    slot = _folder_slot(tmp_path, fixture_profile)
    _set_run(slot, {"level": 1})
    with pytest.raises(GuardError, match="run in progress"):
        service.save_to_folder(slot, edited, store)
    assert store.list() == []


def test_save_to_folder_refuses_unreadable_run_state(tmp_path, fixture_profile, edited, store):
    slot = _folder_slot(tmp_path, fixture_profile)
    (slot / RUN_FILE).write_bytes(b"junk")
    with pytest.raises(GuardError, match="run state cannot be read"):
        service.save_to_folder(slot, edited, store)
    assert store.list() == []


def test_save_to_folder_allows_absent_run_file_with_history(tmp_path, fixture_profile, edited, store):
    slot = _folder_slot(tmp_path, fixture_profile)
    (slot / RUN_FILE).unlink()
    assert service.save_to_folder(slot, edited, store).ok


def test_save_to_folder_checks_the_disk_not_the_loaded_profile(tmp_path, fixture_profile, edited, store):
    """`edited` was loaded with a run file; the folder lost it and its history since."""
    slot = _folder_slot(tmp_path, fixture_profile)
    (slot / RUN_FILE).unlink()
    (slot / HISTORY).unlink()
    assert "FacilityRunInProgress" in edited.names()
    with pytest.raises(GuardError, match="has not done a facility run"):
        service.save_to_folder(slot, edited, store)


def test_save_to_headset_refuses_incomplete_pull(tmp_path, fixture_profile, edited, store, workdir):
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    q = FakeQuest({0: slot})
    q.drop_on_pull = {"footlong.base/FacilityRunInProgress.json.gz"}
    with pytest.raises(GuardError, match="incomplete"):
        save_to_headset(q.headset, 0, edited, store, workdir)
    assert q.pushes() == [] and store.list() == []


def test_restore_to_headset_refuses_incomplete_pull(tmp_path, fixture_profile, store):
    b = store.create(fixture_profile, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(fixture_profile, slot)
    q = FakeQuest({0: slot})
    q.drop_on_pull = {"footlong.base/FacilityRunInProgress.json.gz"}
    with pytest.raises(GuardError, match="incomplete"):
        restore(b, q.headset, 0, store, replace_unreadable_run_state=True)
    assert q.pushes() == [] and store.list() == [b]


def test_restore_post_write_denial_is_not_recovery_eligible(tmp_path, profile_copy, store, monkeypatch):
    backup = store.create(profile_copy, source="headset", serial=None, game_version=None, profile=0)
    slot = tmp_path / "live" / "Profile0"
    copy_tree(profile_copy, slot)
    quest = FakeQuest({0: slot})
    original_remote_md5s = quest.headset.remote_md5s
    pushed = False

    def remote_md5s(n):
        if pushed:
            raise ProfileLockedError("denied during post-write read-back")
        return original_remote_md5s(n)

    def mark_push(args):
        nonlocal pushed
        pushed = True

    quest.before_push.append(mark_push)
    monkeypatch.setattr(quest.headset, "remote_md5s", remote_md5s)
    with pytest.raises(ProfileLockedError) as caught:
        restore(backup, quest.headset, 0, store)
    assert caught.value.h3vr2save_recovery_allowed is False
