"""Recovery restore state-machine tests; no real headset or save is touched."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from fake_adb import FakeRunner
from h3vr2save.backups import copier
from h3vr2save.backups.store import BackupStore
from h3vr2save.devices.headset import AdbError, Headset, ProfileLockedError
from h3vr2save.recovery import (
    RecoveryError,
    RecoveryInterruptedError,
    RecoveryOptInRequired,
    RecoveryResult,
    RecoveryRollbackError,
    RecoveryStage,
    RecoveryVerificationError,
    QuestRecoveryTransport,
    recovery_restore,
)


class FakeTransport:
    def __init__(self, sums: dict[str, str]):
        self.sums = dict(sums)
        self.live_sums = dict(sums)
        self.events: list[tuple] = []
        self.interruptions: list[str] = []
        self.running = False
        self.apply_error: Exception | None = None
        self.rollback_error: Exception | None = None
        self.verify_error: Exception | None = None
        self.resolve_warning: str | None = None
        self.cleanup_warning: str | None = None
        self.last_stage: RecoveryStage | None = None

    def check_game_closed(self) -> None:
        self.events.append(("check_game_closed",))
        if self.running:
            raise RecoveryError("H3VR2 is running on the headset")

    def interruptions_for(self, n: int) -> list[str]:
        self.events.append(("interruptions", n))
        return list(self.interruptions)

    def stage(self, src: Path, n: int, token: str) -> RecoveryStage:
        self.events.append(("stage", n, copier.md5s(src)))
        root = f"/remote/Profile{n}"
        self.last_stage = RecoveryStage(
            token=token,
            target=root,
            original=f"/remote/.Profile{n}.original-{token}",
            fresh=f"/remote/.Profile{n}.new-{token}",
            failed=f"/remote/.Profile{n}.failed-{token}",
            resolved=f"/remote/.Profile{n}.resolved-{token}",
            work=f"/work/{token}",
            staged=f"/work/{token}/Profile{n}",
        )
        return self.last_stage

    def publish(self, stage: RecoveryStage) -> None:
        self.events.append(("publish", stage.fresh))

    def verify(self, path: str, expected: dict[str, str]) -> None:
        self.events.append(("verify", path))
        if self.verify_error is not None:
            raise self.verify_error
        if expected != self.sums:
            raise AssertionError("backend changed the expected checksums")

    def apply(self, stage: RecoveryStage) -> None:
        self.events.append(("apply", stage.target))
        if self.apply_error is not None:
            raise self.apply_error

    def live_md5s(self, n: int) -> dict[str, str]:
        self.events.append(("live_md5s", n))
        return dict(self.live_sums)

    def rollback(self, stage: RecoveryStage) -> None:
        self.events.append(("rollback", stage.original))
        if self.rollback_error is not None:
            raise self.rollback_error

    def mark_resolved(self, stage: RecoveryStage, outcome: str) -> str | None:
        self.events.append(("mark_resolved", outcome))
        return self.resolve_warning

    def cleanup(self, stage: RecoveryStage, *, preserve: bool) -> str | None:
        self.events.append(("cleanup", preserve))
        return self.cleanup_warning


def _quest() -> Headset:
    run = FakeRunner()
    run.on("pm list packages", 0, "package:com.rustltd.h3vr2\n")
    run.on("ls /sdcard", 0, "Profile0\n")
    run.on("ls -a ", 0, "Profile0\n")
    return Headset(run, "FAKE123")


def _denial() -> ProfileLockedError:
    return ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")


def _backup(store: BackupStore, profile: Path):
    return store.create(profile, source="headset", serial="FAKE123", game_version=None, profile=0)


def _run(backup, transport: FakeTransport, *, confirmed: bool = True, denial=None):
    return recovery_restore(
        backup,
        _quest(),
        0,
        denial=denial or _denial(),
        confirmed=confirmed,
        transport=transport,
    )


def test_recovery_requires_explicit_opt_in(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    with pytest.raises(RecoveryOptInRequired):
        _run(backup, transport, confirmed=False)
    assert transport.events == []


def test_recovery_requires_a_quest_remote_denial(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    with pytest.raises(RecoveryError, match="Quest"):
        _run(backup, transport, denial=AdbError("local permission denied"))
    assert transport.events == []


def test_recovery_verifies_both_stages_before_applying_and_preserves_original(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    result = _run(backup, transport)
    assert isinstance(result, RecoveryResult)
    assert result.ok and not result.rolled_back
    assert result.original == transport.last_stage.original
    names = [event[0] for event in transport.events]
    assert names.index("stage") < names.index("publish") < names.index("apply")
    verifies = [event[1] for event in transport.events if event[0] == "verify"]
    assert verifies == [transport.last_stage.staged, transport.last_stage.fresh]
    assert verifies[0] != verifies[1]
    assert names.index("verify") < names.index("publish")
    assert names.index("apply") < names.index("live_md5s")
    assert ("mark_resolved", "restored") in transport.events
    assert ("cleanup", True) in transport.events
    assert ("rollback", transport.last_stage.original) not in transport.events
    assert copier.md5s(backup.profile_dir) == backup.md5s


def test_recovery_refuses_an_interrupted_previous_attempt(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.interruptions = ["/remote/.Profile0.original-old"]
    with pytest.raises(RecoveryInterruptedError, match="original-old"):
        _run(backup, transport)
    assert not any(event[0] in {"stage", "apply", "rollback"} for event in transport.events)


def test_recovery_rolls_back_when_the_live_copy_does_not_match(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.live_sums["footlong.base/Economy.json.gz"] = "0" * 32
    result = _run(backup, transport)
    assert not result.ok and result.rolled_back
    assert result.mismatched == ["footlong.base/Economy.json.gz"]
    assert ("rollback", transport.last_stage.original) in transport.events
    assert ("mark_resolved", "rolled_back") in transport.events
    assert ("mark_resolved", "restored") not in transport.events


def test_recovery_rolls_back_when_apply_is_interrupted(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.apply_error = RecoveryError("connection lost during swap")
    with pytest.raises(RecoveryError, match="connection lost") as caught:
        _run(backup, transport)
    assert caught.value.rolled_back
    assert ("rollback", transport.last_stage.original) in transport.events
    assert ("cleanup", True) in transport.events


def test_recovery_keeps_all_artifacts_when_rollback_fails(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.apply_error = RecoveryError("connection lost during swap")
    transport.rollback_error = RecoveryError("rollback rename failed")
    with pytest.raises(RecoveryRollbackError, match="rollback rename failed"):
        _run(backup, transport)
    assert not any(event[0] == "cleanup" for event in transport.events)


def test_recovery_refuses_to_start_while_the_game_is_running(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.running = True
    with pytest.raises(RecoveryError, match="running"):
        _run(backup, transport)
    assert not any(event[0] in {"stage", "publish", "apply"} for event in transport.events)


def test_recovery_validates_the_backup_before_touching_the_transport(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    (backup.profile_dir / "footlong.base" / "Economy.json.gz").write_bytes(b"damaged")
    transport = FakeTransport(backup.md5s)
    with pytest.raises(RecoveryError, match="changed or is damaged"):
        _run(backup, transport)
    assert transport.events == []


def test_recovery_reports_a_staged_verification_failure_without_applying(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = _backup(store, profile_copy)
    transport = FakeTransport(backup.md5s)
    transport.verify_error = RecoveryVerificationError("staged", ["footlong.base/Economy.json.gz"])
    with pytest.raises(RecoveryVerificationError):
        _run(backup, transport)
    assert not any(event[0] in {"publish", "apply", "rollback"} for event in transport.events)
    assert ("cleanup", False) in transport.events


class LocalRecoveryTransport(QuestRecoveryTransport):
    """Run the adapter's real shell against disposable local folders."""

    def __init__(self, shim: str = ""):
        self.shim = shim

    def _shell(self, command: str, timeout: float = 120) -> tuple[int, str, str]:
        completed = subprocess.run(["sh", "-c", self.shim + command], capture_output=True, text=True)
        return completed.returncode, completed.stdout, completed.stderr

    def check_game_closed(self) -> None:
        return None


def _local_stage(tmp_path: Path) -> RecoveryStage:
    root = tmp_path / "SaveData"
    work = tmp_path / "work"
    token = "abc123"
    base = (root / ".Profile0.h3vr2save_recovery_").as_posix()
    return RecoveryStage(
        token=token,
        target=(root / "Profile0").as_posix(),
        original=f"{base}original_{token}",
        fresh=f"{base}new_{token}",
        failed=f"{base}failed_{token}",
        resolved=f"{base}resolved_{token}",
        work=work.as_posix(),
        staged=(work / "Profile0").as_posix(),
    )


def _refuse_mv(path: Path) -> str:
    return ('mv() { if [ "$1" = "%s" ]; then echo "mv: busy" >&2; return 1; fi; '
            'command mv "$@"; }; ' % path.as_posix())


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_quest_apply_preserves_original_and_cleanup_keeps_it(tmp_path):
    stage = _local_stage(tmp_path)
    target, original, fresh = map(Path, (stage.target, stage.original, stage.fresh))
    target.mkdir(parents=True)
    fresh.mkdir(parents=True)
    Path(stage.work).mkdir(parents=True)
    (target / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")
    (Path(stage.work) / "temporary.txt").write_text("temporary")
    transport = LocalRecoveryTransport()
    transport.apply(stage)
    assert (target / "new.txt").read_text() == "new"
    assert (original / "live.txt").read_text() == "live"
    assert not fresh.exists()
    assert transport.mark_resolved(stage, "restored") is None
    assert Path(stage.resolved).read_text().strip() == "restored"
    assert transport.cleanup(stage, preserve=True) is None
    assert not Path(stage.work).exists()
    assert (original / "live.txt").read_text() == "live"
    assert (target / "new.txt").read_text() == "new"
    assert Path(stage.resolved).exists()


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_quest_apply_failure_rolls_back_and_keeps_the_fresh_copy(tmp_path):
    stage = _local_stage(tmp_path)
    target, original, fresh = map(Path, (stage.target, stage.original, stage.fresh))
    target.mkdir(parents=True)
    fresh.mkdir(parents=True)
    (target / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")
    transport = LocalRecoveryTransport(_refuse_mv(fresh))
    with pytest.raises(RecoveryError, match="Recovery swap failed"):
        transport.apply(stage)
    assert (target / "live.txt").read_text() == "live"
    assert not original.exists()
    assert (fresh / "new.txt").read_text() == "new"
    LocalRecoveryTransport().rollback(stage)  # idempotent after the script's own rollback
    assert (target / "live.txt").read_text() == "live"
    assert (fresh / "new.txt").read_text() == "new"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_quest_rollback_preserves_a_replacement_and_restores_the_original(tmp_path):
    stage = _local_stage(tmp_path)
    target, original, fresh, failed = map(
        Path, (stage.target, stage.original, stage.fresh, stage.failed)
    )
    target.mkdir(parents=True)
    original.mkdir(parents=True)
    fresh.mkdir(parents=True)
    (target / "default.txt").write_text("default")
    (original / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")
    transport = LocalRecoveryTransport()
    transport.rollback(stage)
    assert (target / "live.txt").read_text() == "live"
    assert (failed / "default.txt").read_text() == "default"
    assert not original.exists()
    assert (fresh / "new.txt").read_text() == "new"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_quest_cleanup_refuses_to_remove_an_original(tmp_path):
    stage = _local_stage(tmp_path)
    original, fresh, work = map(Path, (stage.original, stage.fresh, stage.work))
    original.mkdir(parents=True)
    fresh.mkdir(parents=True)
    work.mkdir(parents=True)
    (original / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")
    (work / "temporary.txt").write_text("temporary")
    warning = LocalRecoveryTransport().cleanup(stage, preserve=False)
    assert warning and "cleanup was incomplete" in warning
    assert (original / "live.txt").read_text() == "live"
    assert (fresh / "new.txt").read_text() == "new"
    assert (work / "temporary.txt").read_text() == "temporary"


def test_quest_interruption_scan_ignores_only_resolved_attempts():
    transport = QuestRecoveryTransport(_quest())
    root = transport.headset.save_root
    output = "\n".join((
        ".Profile0.h3vr2save_recovery_original_old",
        ".Profile0.h3vr2save_recovery_new_old",
        ".Profile0.h3vr2save_recovery_original_done",
        ".Profile0.h3vr2save_recovery_resolved_done",
        ".Profile0.h3vr2save_recovery_unknown",
        ".Profile1.h3vr2save_recovery_original_other",
    ))
    def shell(command, timeout=120):
        if command.startswith("cat "):
            return 0, "restored\n", ""
        return 0, output, ""

    transport._shell = shell
    found = transport.interruptions_for(0)
    assert f"{root}/.Profile0.h3vr2save_recovery_original_old" in found
    assert f"{root}/.Profile0.h3vr2save_recovery_new_old" in found
    assert f"{root}/.Profile0.h3vr2save_recovery_unknown" in found
    assert not any(name.endswith("original_done") for name in found)
    assert not any("Profile1" in name for name in found)


def test_quest_cleanup_is_skipped_when_the_game_state_is_not_closed(tmp_path):
    class RunningCleanupTransport(LocalRecoveryTransport):
        def __init__(self):
            super().__init__()
            self.shell_called = False

        def check_game_closed(self):
            raise RecoveryError("H3VR2 is running on the Quest")

        def _shell(self, command, timeout=120):
            self.shell_called = True
            return 0, "", ""

    transport = RunningCleanupTransport()
    warning = transport.cleanup(_local_stage(tmp_path), preserve=False)
    assert warning and "skipped" in warning
    assert not transport.shell_called
