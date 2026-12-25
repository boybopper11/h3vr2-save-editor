"""Independent Brief B recovery tests; fake adb and disposable local folders only."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from fake_adb import FakeRunner
from h3vr2save import service
from h3vr2save.backups import copier
from h3vr2save.backups.store import BackupStore
from h3vr2save.devices.headset import Headset, ProfileLockedError
from h3vr2save.recovery import (
    QuestRecoveryTransport,
    RecoveryError,
    RecoveryInterruptedError,
    RecoveryRollbackError,
    RecoveryStage,
    RecoveryVerificationError,
    recovery_restore,
)


class FakeTransport:
    def __init__(self, sums: dict[str, str]):
        self.sums = dict(sums)
        self.live_sums = dict(sums)
        self.events: list[tuple] = []
        self.last_stage: RecoveryStage | None = None
        self.running_at_checks: set[int] = set()
        self.fail_verify_at: int | None = None
        self.apply_error: BaseException | None = None
        self.live_error: BaseException | None = None
        self._game_checks = 0
        self._verifies = 0

    def check_game_closed(self) -> None:
        self._game_checks += 1
        self.events.append(("check_game_closed", self._game_checks))
        if self._game_checks in self.running_at_checks:
            raise RecoveryError("H3VR2 is running on the Quest")

    def interruptions_for(self, n: int) -> list[str]:
        self.events.append(("interruptions", n))
        return []

    def stage(self, src: Path, n: int, token: str) -> RecoveryStage:
        self.events.append(("stage", n))
        root = f"/remote/Profile{n}"
        base = f"/remote/.Profile{n}.h3vr2save_recovery_"
        self.last_stage = RecoveryStage(
            token=token,
            target=root,
            original=f"{base}original_{token}",
            fresh=f"{base}new_{token}",
            failed=f"{base}failed_{token}",
            resolved=f"{base}resolved_{token}",
            work=f"/work/{token}",
            staged=f"/work/{token}/Profile{n}",
        )
        return self.last_stage

    def publish(self, stage: RecoveryStage) -> None:
        self.events.append(("publish", stage.fresh))

    def verify(self, path: str, expected: dict[str, str]) -> None:
        self._verifies += 1
        self.events.append(("verify", path))
        assert expected == self.sums
        if self._verifies == self.fail_verify_at:
            raise RecoveryVerificationError(path, ["footlong.base/Economy.json.gz"])

    def apply(self, stage: RecoveryStage) -> None:
        self.events.append(("apply", stage.target))
        if self.apply_error is not None:
            raise self.apply_error

    def live_md5s(self, n: int) -> dict[str, str]:
        self.events.append(("live_md5s", n))
        if self.live_error is not None:
            raise self.live_error
        return dict(self.live_sums)

    def rollback(self, stage: RecoveryStage) -> None:
        self.events.append(("rollback", stage.original))
        self.check_game_closed()

    def mark_resolved(self, stage: RecoveryStage, outcome: str) -> str | None:
        self.events.append(("mark_resolved", outcome))
        return None

    def cleanup(self, stage: RecoveryStage, *, preserve: bool) -> str | None:
        self.events.append(("cleanup", preserve))
        return None


def _quest() -> Headset:
    run = FakeRunner()
    run.on("pm list packages", 0, "package:com.rustltd.h3vr2\n")
    run.on("ls /sdcard", 0, "Profile0\n")
    run.on("ls -a ", 0, "Profile0\n")
    return Headset(run, "FAKE123")


def _denial() -> ProfileLockedError:
    return ProfileLockedError("ADB was denied access to Profile 0 (permission denied)")


def _names(transport: FakeTransport) -> list[str]:
    return [event[0] for event in transport.events]


def test_post_write_denial_is_not_eligible_for_recovery(tmp_path, profile_copy):
    """A denial after a normal push must not authorize the locked-profile recovery path."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    denial = _denial()
    denial.h3vr2save_recovery_allowed = False
    with pytest.raises(RecoveryError, match="already attempted a write"):
        recovery_restore(
            backup, _quest(), 0, denial=denial, confirmed=True, transport=transport
        )
    assert transport.events == []


def test_second_remote_verification_failure_never_applies(tmp_path, profile_copy):
    """The sibling copy must be verified too; a bad second copy leaves the live slot alone."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    transport.fail_verify_at = 2
    with pytest.raises(RecoveryVerificationError):
        recovery_restore(
            backup, _quest(), 0, denial=_denial(), confirmed=True, transport=transport
        )
    names = _names(transport)
    assert "publish" in names
    assert "apply" not in names
    assert "rollback" not in names
    assert ("cleanup", False) in transport.events


def test_game_running_after_publish_blocks_apply(tmp_path, profile_copy):
    """A game started during staging stops the swap even after both copies were verified."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    transport.running_at_checks = {3}
    with pytest.raises(RecoveryError, match="running"):
        recovery_restore(
            backup, _quest(), 0, denial=_denial(), confirmed=True, transport=transport
        )
    names = _names(transport)
    assert "publish" in names
    assert "apply" not in names
    assert "rollback" not in names
    assert ("cleanup", False) in transport.events


def test_game_running_after_apply_leaves_artifacts_for_manual_recovery(tmp_path, profile_copy):
    """Rollback must not move files while the game is running; every artifact stays in place."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    transport.running_at_checks = {4, 5}
    with pytest.raises(RecoveryRollbackError) as caught:
        recovery_restore(
            backup, _quest(), 0, denial=_denial(), confirmed=True, transport=transport
        )
    assert transport.last_stage is not None
    assert str(transport.last_stage.original) in str(caught.value)
    assert "apply" in _names(transport)
    assert "rollback" in _names(transport)
    assert not any(event[0] in {"mark_resolved", "cleanup"} for event in transport.events)


def test_keyboard_interrupt_during_apply_rolls_back(tmp_path, profile_copy):
    """An interruption after the swap starts takes the rollback path, not the pre-apply cleanup."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    transport.apply_error = KeyboardInterrupt()
    with pytest.raises(RecoveryError) as caught:
        recovery_restore(
            backup, _quest(), 0, denial=_denial(), confirmed=True, transport=transport
        )
    assert caught.value.rolled_back
    assert "rollback" in _names(transport)
    assert ("mark_resolved", "rolled_back") in transport.events
    assert ("cleanup", True) in transport.events


def test_live_read_interruption_rolls_back(tmp_path, profile_copy):
    """Losing the connection during live verification must not leave the replacement unverified."""
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    transport = FakeTransport(backup.md5s)
    transport.live_error = RecoveryError("connection lost during live verification")
    with pytest.raises(RecoveryError, match="connection lost") as caught:
        recovery_restore(
            backup, _quest(), 0, denial=_denial(), confirmed=True, transport=transport
        )
    assert caught.value.rolled_back
    assert "rollback" in _names(transport)
    assert ("cleanup", True) in transport.events


@pytest.mark.parametrize(
    "artifacts",
    [
        (
            ".Profile0.h3vr2save_recovery_original_done",
            ".Profile0.h3vr2save_recovery_resolved_done",
        ),
        (
            ".Profile0.h3vr2save_recovery_failed_done",
            ".Profile0.h3vr2save_recovery_resolved_done",
        ),
    ],
    ids=["restored", "rolled-back"],
)
def test_resolved_attempt_artifacts_do_not_block_a_later_recovery(artifacts):
    """Keeping the original/failed copy and its resolution marker must not cause a permanent refusal."""
    transport = QuestRecoveryTransport(_quest())
    outcome = "rolled_back" if any("failed_" in x for x in artifacts) else "restored"
    transport._shell = lambda command, timeout=120: (
        0, outcome if command.startswith("cat ") else "\n".join(artifacts), "")
    assert transport.interruptions_for(0) == []


def test_interruption_scan_still_refuses_unresolved_and_unknown_artifacts():
    """Fixing resolved-attempt handling must not hide a genuinely interrupted attempt."""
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
    transport._shell = lambda command, timeout=120: (
        0, "restored" if command.startswith("cat ") else output, "")
    found = transport.interruptions_for(0)
    assert f"{root}/.Profile0.h3vr2save_recovery_original_old" in found
    assert f"{root}/.Profile0.h3vr2save_recovery_new_old" in found
    assert f"{root}/.Profile0.h3vr2save_recovery_unknown" in found
    assert not any(name.endswith("original_done") for name in found)
    assert not any(name.endswith("resolved_done") for name in found)
    assert not any("Profile1" in name for name in found)


class LocalRecoveryTransport(QuestRecoveryTransport):
    """Execute the real adapter shell against disposable local folders, never a device."""

    def __init__(self, shim: str = ""):
        self.shim = shim

    def _shell(self, command: str, timeout: float = 120) -> tuple[int, str, str]:
        completed = subprocess.run(
            ["sh", "-c", self.shim + command], capture_output=True, text=True, timeout=30
        )
        return completed.returncode, completed.stdout, completed.stderr

    def check_game_closed(self) -> None:
        return None


def _local_stage(tmp_path: Path) -> RecoveryStage:
    root = tmp_path / "SaveData"
    work = tmp_path / "work"
    token = "abc123"
    base = f"{root.as_posix()}/.Profile0.h3vr2save_recovery_"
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


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_real_apply_and_cleanup_preserve_the_locked_original(tmp_path):
    stage = _local_stage(tmp_path)
    target, original, fresh, work = map(
        Path, (stage.target, stage.original, stage.fresh, stage.work)
    )
    target.mkdir(parents=True)
    fresh.mkdir(parents=True)
    work.mkdir(parents=True)
    (target / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")
    (work / "temporary.txt").write_text("temporary")
    transport = LocalRecoveryTransport()

    transport.apply(stage)
    assert (target / "new.txt").read_text() == "new"
    assert (original / "live.txt").read_text() == "live"
    assert not fresh.exists()
    assert transport.mark_resolved(stage, "restored") is None
    assert transport.cleanup(stage, preserve=True) is None

    assert not work.exists()
    assert (original / "live.txt").read_text() == "live"
    assert (target / "new.txt").read_text() == "new"
    assert Path(stage.resolved).read_text().strip() == "restored"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_real_rollback_restores_original_and_retains_replacement(tmp_path):
    stage = _local_stage(tmp_path)
    target, original, fresh, failed = map(
        Path, (stage.target, stage.original, stage.fresh, stage.failed)
    )
    target.mkdir(parents=True)
    original.mkdir(parents=True)
    fresh.mkdir(parents=True)
    (target / "replacement.txt").write_text("replacement")
    (original / "live.txt").write_text("live")
    (fresh / "new.txt").write_text("new")

    LocalRecoveryTransport().rollback(stage)

    assert (target / "live.txt").read_text() == "live"
    assert (failed / "replacement.txt").read_text() == "replacement"
    assert not original.exists()
    assert (fresh / "new.txt").read_text() == "new"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_real_preapply_cleanup_refuses_to_delete_an_original(tmp_path):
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


def _local_scanner(root: Path) -> LocalRecoveryTransport:
    transport = LocalRecoveryTransport()
    transport.headset = SimpleNamespace(save_root=root.as_posix())
    return transport


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
@pytest.mark.parametrize(
    "outcome,artifact_kind",
    [("restored", "original"), ("rolled_back", "failed")],
)
def test_valid_resolution_marker_allows_a_later_attempt(tmp_path, outcome, artifact_kind):
    root = tmp_path / "SaveData"
    root.mkdir()
    artifact = root / f".Profile0.h3vr2save_recovery_{artifact_kind}_abc"
    artifact.mkdir()
    (root / ".Profile0.h3vr2save_recovery_resolved_abc").write_text(f"{outcome}\n")

    assert _local_scanner(root).interruptions_for(0) == []


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
@pytest.mark.parametrize("marker", ["", "rest", "unknown\n"], ids=["empty", "partial", "invalid"])
def test_empty_or_invalid_resolution_marker_still_blocks_a_later_attempt(tmp_path, marker):
    """An interrupted marker write is not proof that the attempt reached a safe outcome."""
    root = tmp_path / "SaveData"
    root.mkdir()
    original = root / ".Profile0.h3vr2save_recovery_original_abc"
    original.mkdir()
    (root / ".Profile0.h3vr2save_recovery_resolved_abc").write_text(marker)

    found = _local_scanner(root).interruptions_for(0)

    assert any(name.endswith("original_abc") for name in found)


class PostWriteDenialQuest(Headset):
    """A Quest whose normal restore pushes, then is denied during live read-back."""

    def __init__(self, profile: Path):
        super().__init__(FakeRunner(), "FAKE123")
        self.profile = profile
        self.pushes = 0
        self.reads = 0

    def is_game_running(self) -> bool:
        return False

    def profiles(self) -> list[int]:
        return [0]

    def pull_profile(self, n: int, dest: Path) -> Path:
        pulled = Path(dest) / f"Profile{n}"
        shutil.copytree(self.profile, pulled)
        return pulled

    def remote_md5s(self, n: int) -> dict[str, str]:
        self.reads += 1
        if self.reads == 2:
            raise ProfileLockedError("ADB was denied during live read-back")
        return copier.md5s(self.profile)

    def push_profile(self, src: Path, n: int) -> None:
        self.pushes += 1

    def game_version(self) -> None:
        return None


def test_normal_restore_marks_a_post_write_denial_ineligible(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = store.create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    quest = PostWriteDenialQuest(profile_copy)

    with pytest.raises(ProfileLockedError) as caught:
        service.restore(backup, quest, 0, store)

    assert quest.pushes == 1
    assert caught.value.h3vr2save_recovery_allowed is False


class PreWriteDenialQuest(PostWriteDenialQuest):
    def pull_profile(self, n: int, dest: Path) -> Path:
        raise ProfileLockedError("ADB was denied before any push")


def test_normal_restore_leaves_a_pre_write_denial_eligible(tmp_path, profile_copy):
    store = BackupStore(tmp_path / "backups")
    backup = store.create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )
    quest = PreWriteDenialQuest(profile_copy)

    with pytest.raises(ProfileLockedError) as caught:
        service.restore(backup, quest, 0, store)

    assert quest.pushes == 0
    assert getattr(caught.value, "h3vr2save_recovery_allowed", True) is True


def test_missing_live_slot_still_reports_unresolved_recovery_artifacts(tmp_path, profile_copy):
    """An interrupted swap can leave the original only in its hidden recovery folder."""
    artifact = ".Profile0.h3vr2save_recovery_original_abc"
    run = FakeRunner()
    run.on("pm list packages", 0, "package:com.rustltd.h3vr2\n")
    run.on("ls /sdcard", 0, "")
    run.on("ls -a ", 0, artifact + "\n")
    quest = Headset(run, "FAKE123")
    backup = BackupStore(tmp_path / "backups").create(
        profile_copy, source="headset", serial="FAKE123", game_version=None, profile=0
    )

    class InterruptedTransport(FakeTransport):
        def interruptions_for(self, n: int) -> list[str]:
            self.events.append(("interruptions", n))
            return [f"/remote/{artifact}"]

    transport = InterruptedTransport(backup.md5s)
    with pytest.raises(RecoveryInterruptedError, match="original_abc"):
        recovery_restore(
            backup, quest, 0, denial=_denial(), confirmed=True, transport=transport
        )
    assert not any(event[0] in {"stage", "publish", "apply"} for event in transport.events)
