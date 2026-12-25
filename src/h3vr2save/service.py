"""Saving edits and restoring backups, with every safety check in one place.

Order for any write: refuse if unsafe -> back up what is there now -> write -> verify md5s.
Nothing is written to a headset or folder before its backup (copy plus manifest) is complete.

Headset writes are refused while the game is running, and while the profile has a run in
progress; the run check is always made on a fresh pull taken just before the write, never on
an earlier load. Folders on disk are staging and backup copies, not live saves, so folder
targets skip both checks, except folders inside Venture's data (the Quest emulator for PC):
those are live saves, so writes there are refused while any Venture game is running, and a
restore there checks the slot's run state as a headset restore does.

Edits are only applied onto the exact file contents they were made on (or onto the edited
result itself, so a partial save can be retried and a save repeated): if a file the edit
changes is anything else on the target now (the game was played since the profile was loaded,
or it is a different profile), the save is refused rather than silently replacing it. The
app's own backups are never written into (that would make them fail their checksums), nor is a
folder that holds them; edit a copy instead.

The caller's Profile is never modified: edits are written from a copy, so a failed or partial
save can simply be retried. Reload after a successful save.
"""
from __future__ import annotations

import copy
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .backups import copier
from .backups.store import Backup, BackupStore
from .devices import venture
from .devices.headset import Headset, ProfileLockedError, RemoteHeadset
from .model.errors import ProfileNotFoundError
from .model.guards import run_state
from .model.profile import SUBDIR, SUFFIX, Profile

_PROFILE = re.compile(r"^Profile(\d+)$")


class GuardError(Exception):
    """A write was refused because it is not safe right now. The message is meant for the user."""


class RunStateUnreadableError(GuardError):
    """A restore was refused because the slot's run state could not be read. The UI may warn
    the user and, if they confirm, call restore again with replace_unreadable_run_state=True."""


@dataclass
class PushResult:
    ok: bool
    backup: Backup | None  # the backup of the target taken before writing; None if there was nothing
    mismatched: list[str]  # files (relative paths) whose md5 after the write is not what was sent


def _refuse_if_running(h: RemoteHeadset) -> None:
    if h.is_game_running():
        raise GuardError("H3VR2 is running on the headset. Quit the game completely, then try again.")


def _refuse_if_venture_running(folder: Path) -> bool:
    """For a folder inside Venture's data: refuse while any Venture game is running, or when
    that cannot be told. Returns whether the folder is a live Venture save."""
    if venture.venture_root_of(folder) is None:
        return False
    try:
        running = venture.is_venture_running()
    except venture.VentureError as e:
        raise GuardError(f"Cannot tell whether a game is running in Venture ({e}), so nothing "
                         f"was written to its saves.") from None
    if running:
        raise GuardError("A game is running in Venture. Quit it completely, then try again.")
    return True


def _refuse_if_run_in_progress(folder: Path, n: int) -> None:
    """Before applying edits: fails closed, so a run state that cannot be read also refuses."""
    try:
        p = Profile.load(folder)
    except ProfileNotFoundError:
        raise GuardError(f"Profile{n} has no save data, so there is nothing to apply edits to. "
                         f"Use restore to put a whole backup in place instead.") from None
    state = run_state(p)
    if state == "never_run":
        raise GuardError(f"Profile{n} has not done a facility run yet. For safety the editor only "
                         f"edits saves that have done at least one run. Play one run in this save "
                         f"in the game, quit the game, then try again.")
    if state != "none":
        raise GuardError(f"Profile{n} has a run in progress (or its run state cannot be read). "
                         f"Finish or abandon the run in the game, quit, then try again.")


def _refuse_if_pull_incomplete(h: RemoteHeadset, n: int, pulled: Path) -> None:
    """The run rules read the pulled copy, so a pull that silently dropped a file (say the
    run-state file) must not be trusted: its file list must match the headset's."""
    got, there = set(copier.md5s(pulled)), set(h.remote_md5s(n))
    if got != there:
        gone = sorted(there - got) + [f"{x} (extra)" for x in sorted(got - there)]
        raise GuardError(f"The copy of Profile{n} pulled from the headset is incomplete or "
                         f"differs from what is on the headset ({', '.join(gone)}), so it cannot "
                         f"be checked safely. Nothing was written. Check the USB connection and "
                         f"try again.")


def _refuse_if_run_not_known_clear(folder: Path, n: int, replace_unreadable: bool) -> None:
    """Before a restore onto a headset. A slot with no files has nothing to be mid-run and
    passes, and so does a slot that never did a run (nothing to lose). A readable run in
    progress always refuses. A run state file that cannot be read (damaged, or in a shape we do
    not recognise, as a newer game version might write) refuses with RunStateUnreadableError
    unless replace_unreadable is set. A run-state file that is absent counts as no run when a
    run-history file is there (see guards.run_state)."""
    if not _has_files(folder):
        return
    try:
        state = run_state(Profile.load(folder))
    except ProfileNotFoundError:  # files, but not where this version keeps them
        state = "unknown"
    if state == "run":
        raise GuardError(f"Profile{n} has a run in progress. Finish or abandon the run in the "
                         f"game, quit, then try again.")
    # "never_run": the slot has no run to lose, like an empty one
    if state == "unknown" and not replace_unreadable:
        raise RunStateUnreadableError(
            f"The run state of Profile{n} could not be read (the slot may be damaged, or saved "
            f"by a newer version of the game), so it cannot be checked for a run in progress. "
            f"Replace it with this backup anyway? Profile{n} is backed up first.")


def _refuse_if_in_store(folder: Path, store: BackupStore) -> None:
    """Refuse a target inside the backup store (backups are never changed) and a target that
    holds the store (backing it up would copy the store into itself, and replacing it would
    delete every backup)."""
    if copier.is_inside(folder, store.root):
        raise GuardError(f"{folder} is inside the backup folder {store.root}. Backups are kept "
                         f"exactly as they were made; restore it, or copy it somewhere else "
                         f"first, then save the edits there.")
    if copier.is_inside(store.root, folder):
        raise GuardError(f"The backup folder {store.root} is inside {folder}. Writing there "
                         f"could damage the backups; choose a backup folder somewhere else.")


def _would_write(edited: Profile) -> dict[str, bytes]:
    """The bytes writing `edited` would put in each edited file."""
    with tempfile.TemporaryDirectory(prefix="h3vr2save-") as t:
        stage = Path(t) / "Profile"
        copy.deepcopy(edited).write(stage)
        return {name: (stage / SUBDIR / (name + SUFFIX)).read_bytes() for name in edited.dirty()}


def _refuse_if_changed(folder: Path, edited: Profile, where: str) -> None:
    """Refuse when a file the edits change is not, on the target now, what the edits were made
    on (nor already the edited result, as after a partial save or a save repeated without
    reloading); writing would throw away whatever is there."""
    result = _would_write(edited)
    missing, changed = [], []
    for name in sorted(edited.dirty()):
        f = folder / SUBDIR / (name + SUFFIX)
        try:
            now = f.read_bytes()
        except FileNotFoundError:
            missing.append(name)
            continue
        if now != edited.base_bytes(name) and now != result[name]:
            changed.append(name)
    if missing:
        raise GuardError(f"{where} is missing {', '.join(missing)}, which the edits change. "
                         f"Reload the profile from there, make the edits again, then save.")
    if changed:
        raise GuardError(f"{where} is not what this profile was loaded from "
                         f"({', '.join(changed)} differ): it changed after loading (the game "
                         f"was played, or another save or restore wrote it), or it is a "
                         f"different profile. Saving now would overwrite that. Reload the "
                         f"profile from there, make the edits again, then save.")


def _has_files(folder: Path) -> bool:
    """True if folder holds a file other than OS metadata (which is never copied or pushed)."""
    return any(p.is_file() and not copier.is_os_metadata(p.name) for p in Path(folder).rglob("*"))


def backup_made(e: BaseException) -> Backup | None:
    """The backup a failed save or restore made before it failed, if it got that far."""
    return getattr(e, "h3vr2save_backup", None)


def _note_backup(e: BaseException, backup: Backup | None) -> None:
    if backup is not None:
        try:
            e.h3vr2save_backup = backup
        except AttributeError:
            pass  # an exception type without __dict__; the backup is still listed


def _verify(backup: Backup | None, expected: dict[str, str], actual: dict[str, str]) -> PushResult:
    mismatched = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
    return PushResult(ok=not mismatched, backup=backup, mismatched=mismatched)


def save_to_headset(h: RemoteHeadset, n: int, edited: Profile, store: BackupStore, workdir: Path) -> PushResult:
    """Apply the edits in `edited` to a fresh pull of Profile<n> and push it back.

    Refuses (GuardError) if the game is running, the fresh pull is incomplete, never did a run
    or has a run in progress (or an unreadable run state). The
    fresh pull is backed up before anything is written. Only the files edited in `edited` are
    changed; every other file is pushed back exactly as just pulled. Refuses if a file the
    edits change is on the headset neither what `edited` was loaded from nor the edited
    result. With no edits nothing is pulled or written and the result has no backup."""
    if not edited.dirty():
        return PushResult(ok=True, backup=None, mismatched=[])
    _refuse_if_running(h)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="pull-", dir=workdir))
    try:
        pulled = h.pull_profile(n, tmp)
        _refuse_if_pull_incomplete(h, n, pulled)
        _refuse_if_run_in_progress(pulled, n)
        _refuse_if_changed(pulled, edited, f"Profile{n} on the headset")
        backup = store.create(pulled, source="headset", serial=h.serial,
                              game_version=h.game_version(), profile=n)
        try:
            copy.deepcopy(edited).write(pulled)
            expected = copier.md5s(pulled)
            _refuse_if_running(h)  # the pull and backup take a while; check again before writing
            h.push_profile(pulled, n)
            return _verify(backup, expected, h.remote_md5s(n))
        except BaseException as e:
            _note_backup(e, backup)
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def save_to_folder(folder: Path, edited: Profile, store: BackupStore) -> PushResult:
    """Apply the edits in `edited` to the Profile<N> folder `folder`, after backing it up.

    Refuses folders inside the backup store, folders with no save data, folders that never did
    a run or have a run in progress or an unreadable run state (checked on the folder as it is
    on disk now), and folders whose edited files changed since `edited` was loaded. With no edits nothing is written."""
    folder = Path(folder)
    m = _PROFILE.match(folder.name)
    if not m or not folder.is_dir():
        raise GuardError(f"{folder} is not a Profile<N> folder.")
    _refuse_if_in_store(folder, store)
    if not edited.dirty():
        return PushResult(ok=True, backup=None, mismatched=[])
    live = _refuse_if_venture_running(folder)
    try:
        Profile.load(folder)
    except ProfileNotFoundError:
        raise GuardError(f"{folder} has no save data, so there is nothing to apply edits to.") from None
    _refuse_if_run_in_progress(folder, int(m.group(1)))
    _refuse_if_changed(folder, edited, str(folder))
    backup = store.create(folder, source="folder", serial=None, game_version=None,
                          profile=int(m.group(1)))
    try:
        with tempfile.TemporaryDirectory(prefix="h3vr2save-") as t:
            stage = Path(t) / folder.name
            copier.copy_tree(folder, stage)
            copy.deepcopy(edited).write(stage)
            expected = copier.md5s(stage)
        if live:
            _refuse_if_venture_running(folder)  # again, just before writing
        copy.deepcopy(edited).write(folder)
        return _verify(backup, expected, copier.md5s(folder))
    except BaseException as e:
        _note_backup(e, backup)
        raise


def restore(backup: Backup, target: RemoteHeadset | Path, n: int, store: BackupStore, *,
            replace_unreadable_run_state: bool = False) -> PushResult:
    """Put the backup's files in place as Profile<n> on a headset, or as <target>/Profile<n>
    when target is a folder (the folder that holds the Profile<N> folders).

    The backup is checked against its md5s first (a legacy backup has no manifest, so its md5s
    are taken when it is listed and this check cannot catch damage to it). Whatever is in the
    target slot now is backed up before it is replaced; the slot then holds exactly the
    backup's files (byte copies, no file is opened).

    On a headset the slot's run state is checked on a fresh pull, and fails closed:
    - a slot that does not exist or holds no files: restored (nothing can be mid-run);
    - a readable run in progress: refused (GuardError), whatever the flag says;
    - a readable "no run", a run-state file that is absent next to a run-history file (a
      completed run), or a slot that never did a run: restored;
    - a pull whose file list differs from the headset's: refused (GuardError);
    - anything else, including a damaged run state file or one in a shape
      this version does not recognise: refused with RunStateUnreadableError, unless the
      keyword-only replace_unreadable_run_state is True. Only set it after the user has been
      told the run state could not be read and has chosen to replace the slot anyway.
    Folder targets are not live saves; they skip the run check and ignore the flag. Folders
    inside Venture's data are live saves: refused while a Venture game is running, and checked
    for a run like a headset slot (the flag applies).

    PushResult.backup is None when the slot did not exist or held no files (an empty backup
    could not be restored anyway). A folder target inside the backup store is refused:
    backups are never changed."""
    src = backup.profile_dir
    if not src.is_dir():
        raise GuardError(f"The backup folder {src} is missing.")
    sums = copier.md5s(src)
    if sums != backup.md5s:
        raise GuardError(f"The backup in {backup.path} has changed or is damaged since it was "
                         f"made (its files do not match its checksums: "
                         f"{copier.describe_differences(backup.md5s, sums)}). Not restoring it.")
    if not sums:
        raise GuardError(f"The backup in {backup.path} holds no files. Not restoring it.")

    if isinstance(target, RemoteHeadset):
        h = target
        _refuse_if_running(h)
        prior = None
        with tempfile.TemporaryDirectory(prefix="h3vr2save-") as t:
            if n in h.profiles():
                pulled = h.pull_profile(n, Path(t))
                if not _has_files(pulled):
                    # Only a slot that is really empty may skip the run check and the backup:
                    # a pull that brought nothing back must not hide the files in it.
                    there = h.remote_md5s(n)
                    if there:
                        raise GuardError(
                            f"Profile{n} on the headset holds files ("
                            f"{', '.join(sorted(there))}), but none came over when it was "
                            f"pulled, so it cannot be backed up first. Not restoring. Check the "
                            f"USB connection and try again.")
                if _has_files(pulled):
                    _refuse_if_pull_incomplete(h, n, pulled)
                _refuse_if_run_not_known_clear(pulled, n, replace_unreadable_run_state)
                if _has_files(pulled):
                    prior = store.create(pulled, source="headset", serial=h.serial,
                                         game_version=h.game_version(), profile=n)
        try:
            _refuse_if_running(h)
            h.push_profile(src, n)
            return _verify(prior, sums, h.remote_md5s(n))
        except BaseException as e:
            if isinstance(e, ProfileLockedError):
                # The push may already have happened.  Recovery is only for a pre-write denial.
                try:
                    e.h3vr2save_recovery_allowed = False
                except AttributeError:
                    pass
            _note_backup(e, prior)
            raise

    dst = Path(target) / f"Profile{n}"
    _refuse_if_in_store(dst, store)
    if dst.exists() and not dst.is_dir():
        raise GuardError(f"{dst} is a file, not a profile folder. Move or rename it, then try "
                         f"again; restore only replaces Profile<N> folders.")
    live = _refuse_if_venture_running(Path(target))
    if live and dst.is_dir():
        _refuse_if_run_not_known_clear(dst, n, replace_unreadable_run_state)
    prior = None
    if dst.exists() and _has_files(dst):
        prior = store.create(dst, source="folder", serial=None, game_version=None, profile=n)
    try:
        if live:
            _refuse_if_venture_running(Path(target))  # again, just before writing
        copier.replace_tree(src, dst)
        return _verify(prior, sums, copier.md5s(dst))
    except BaseException as e:
        _note_backup(e, prior)
        raise
