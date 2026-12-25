"""Explicit recovery restore for a Quest profile that adb cannot read.

The normal restore path pulls and backs up the live profile before pushing.  A locked profile
cannot be pulled, so recovery uses a different, deliberately narrow flow: validate the selected
backup, stage and read back the replacement, rename the locked profile aside, and only then move
the verified replacement into place.  The renamed original is never deleted by this module.

Recovery is available only after a ``ProfileLockedError`` from a Quest ``Headset`` and only when
the caller explicitly confirms it.  A resolution marker distinguishes a completed attempt from an
interrupted one; an incomplete attempt is refused on the next run rather than overwritten.  The
Quest adapter lives here instead of in ``devices/`` so the recovery state machine and its UI can
be reviewed and tested independently of the normal transport.
"""
from __future__ import annotations

import re
import shlex
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .backups import copier
from .backups.store import Backup
from .devices.headset import (
    Headset,
    ProfileLockedError,
    _modes_script,
    _parse_modes,
    _world_readable,
)


@dataclass(frozen=True)
class RecoveryStage:
    """Remote paths belonging to one recovery attempt."""

    token: str
    target: str
    original: str
    fresh: str
    failed: str
    resolved: str
    work: str
    staged: str


@dataclass(frozen=True)
class RecoveryResult:
    """The outcome of a confirmed recovery attempt.

    ``original`` is the remote safety-copy path.  On success it still exists and must be kept;
    after a rollback the original has been moved back to the live slot and the other artifacts
    are retained for inspection.  ``warning`` reports a cleanup or resolution-marker problem
    without hiding an otherwise verified result.
    """

    ok: bool
    original: str | None
    mismatched: list[str]
    rolled_back: bool = False
    warning: str | None = None


class RecoveryError(RuntimeError):
    """A recovery attempt was refused or could not be completed safely."""

    def __init__(self, message: str, *, stage: RecoveryStage | None = None,
                 rolled_back: bool = False):
        super().__init__(message)
        self.stage = stage
        self.rolled_back = rolled_back


class RecoveryOptInRequired(RecoveryError):
    """The caller did not explicitly confirm the recovery restore."""


class RecoveryInterruptedError(RecoveryError):
    """An earlier recovery attempt left an unresolved safety artifact."""


class RecoveryRollbackError(RecoveryError):
    """The replacement may be live and the original could not be put back."""


class RecoveryVerificationError(RecoveryError):
    """A staged copy did not match the selected backup."""

    def __init__(self, path: str, mismatched: list[str]):
        self.path = path
        self.mismatched = list(mismatched)
        detail = ", ".join(self.mismatched) or "file list differs"
        super().__init__(
            f"The staged recovery copy at {path} failed verification ({detail}). "
            "The live profile was not changed."
        )


class RecoveryTransport(Protocol):
    """Operations the recovery state machine needs from a remote transport."""

    def check_game_closed(self) -> None: ...

    def interruptions_for(self, n: int) -> list[str]: ...

    def stage(self, src: Path, n: int, token: str) -> RecoveryStage: ...

    def publish(self, stage: RecoveryStage) -> None: ...

    def verify(self, path: str, expected: dict[str, str]) -> None: ...

    def apply(self, stage: RecoveryStage) -> None: ...

    def live_md5s(self, n: int) -> dict[str, str]: ...

    def rollback(self, stage: RecoveryStage) -> None: ...

    def mark_resolved(self, stage: RecoveryStage, outcome: str) -> str | None: ...

    def cleanup(self, stage: RecoveryStage, *, preserve: bool) -> str | None: ...


class _LiveMismatch(Exception):
    def __init__(self, mismatched: list[str]):
        self.mismatched = mismatched


def _differences(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    return sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))


def _backup_sums(backup: Backup) -> dict[str, str]:
    src = backup.profile_dir
    if not src.is_dir():
        raise RecoveryError(f"The backup folder {src} is missing.")
    sums = copier.md5s(src)
    if sums != backup.md5s:
        raise RecoveryError(
            f"The backup in {backup.path} has changed or is damaged since it was made "
            f"(its files do not match its checksums: "
            f"{copier.describe_differences(backup.md5s, sums)}). Not restoring it."
        )
    if not sums:
        raise RecoveryError(f"The backup in {backup.path} holds no files. Not restoring it.")
    return sums


def _warning_text(warnings: list[str]) -> str | None:
    return "\n\n".join(w for w in warnings if w) or None


def _resolved_and_cleaned(transport: RecoveryTransport, stage: RecoveryStage,
                          outcome: str) -> str | None:
    warnings: list[str] = []
    try:
        warning = transport.mark_resolved(stage, outcome)
        if warning:
            warnings.append(warning)
    except Exception as e:  # a marker failure must not hide a verified restore or rollback
        warnings.append(f"Could not mark the recovery attempt as resolved: {e}")
    try:
        warning = transport.cleanup(stage, preserve=True)
        if warning:
            warnings.append(warning)
    except Exception as e:
        warnings.append(f"Recovery cleanup was incomplete: {e}")
    return _warning_text(warnings)


def _rollback(transport: RecoveryTransport, stage: RecoveryStage, cause: BaseException) -> None:
    try:
        transport.rollback(stage)
    except BaseException as rollback_error:
        raise RecoveryRollbackError(
            f"{cause}\n\nRollback also failed: {rollback_error}\n\n"
            f"Do not launch the game or delete any recovery folders. Profile data may be at "
            f"{stage.target}, {stage.original}, {stage.fresh}, or {stage.failed}. "
            "Check those paths and move the original back by hand before trying again.",
            stage=stage,
        ) from cause


def recovery_restore(backup: Backup, target: Headset, n: int, *, denial: ProfileLockedError,
                     confirmed: bool = False,
                     transport: RecoveryTransport | None = None) -> RecoveryResult:
    """Restore ``backup`` over a locked Quest Profile``n`` after explicit confirmation.

    ``denial`` must be the ``ProfileLockedError`` that made the normal restore fail.  The
    keyword-only ``confirmed`` flag is deliberately separate from that error: neither a locked
    profile nor a caller merely asking for recovery is enough to start the swap.  A denial marked
    ``h3vr2save_recovery_allowed = False`` came after a normal push and is not eligible.

    The selected backup is checked twice locally, then the remote staged copy and the sibling
    copy are both read back before the live profile is renamed.  The original is retained on
    success.  Any failure after the swap is attempted triggers an idempotent rollback; if that
    rollback fails, all artifacts are left in place and the error names them.
    """
    if not isinstance(target, Headset) or not isinstance(denial, ProfileLockedError):
        raise RecoveryError(
            "Recovery restore is available only for a Quest after a remote permission denial."
        )
    if getattr(denial, "h3vr2save_recovery_allowed", True) is False:
        raise RecoveryError(
            "Recovery restore is not available after a normal restore has already attempted a write."
        )
    if not confirmed:
        raise RecoveryOptInRequired(
            "Recovery restore was not explicitly confirmed; nothing was written."
        )
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise RecoveryError(f"Invalid profile number: {n!r}")

    sums = _backup_sums(backup)
    transport = transport or QuestRecoveryTransport(target)
    transport.check_game_closed()
    try:
        if n not in target.profiles():
            raise RecoveryError(
                f"Profile{n} is not present on the Quest, so there is no locked original to preserve."
            )
        if n in target.orphaned_profiles():
            raise RecoveryError(
                f"Profile{n} has a leftover normal safety copy. Resolve that copy before recovery."
            )
    except RecoveryError:
        raise
    except Exception as e:
        raise RecoveryError(
            f"Could not recheck Profile{n} on the Quest ({e}); nothing was written."
        ) from e

    interruptions = transport.interruptions_for(n)
    if interruptions:
        raise RecoveryInterruptedError(
            f"An earlier recovery attempt for Profile{n} is unresolved: "
            f"{', '.join(interruptions)}. Do not launch the game or delete these folders; "
            "they may hold the only readable copy of the original. Move the original back or "
            "archive the attempt by hand before trying recovery again."
        )

    token = uuid.uuid4().hex
    stage: RecoveryStage | None = None
    apply_attempted = False
    try:
        with tempfile.TemporaryDirectory(prefix="h3vr2save-recovery-") as temporary:
            clean = Path(temporary) / f"Profile{n}"
            copied = copier.copy_tree(backup.profile_dir, clean)
            if copied != sums:
                raise RecoveryError(
                    "The backup changed while it was being staged; nothing was written to the Quest."
                )
            stage = transport.stage(clean, n, token)
            transport.verify(stage.staged, sums)
            transport.check_game_closed()
            transport.publish(stage)
            transport.verify(stage.fresh, sums)
            transport.check_game_closed()
            apply_attempted = True
            transport.apply(stage)
            transport.check_game_closed()
            actual = transport.live_md5s(n)
            mismatched = _differences(sums, actual)
            if mismatched:
                raise _LiveMismatch(mismatched)
            warning = _resolved_and_cleaned(transport, stage, "restored")
            return RecoveryResult(True, stage.original, [], warning=warning)
    except _LiveMismatch as e:
        assert stage is not None
        _rollback(transport, stage, e)
        warning = _resolved_and_cleaned(transport, stage, "rolled_back")
        return RecoveryResult(False, stage.original, e.mismatched, rolled_back=True, warning=warning)
    except BaseException as e:
        if stage is not None and apply_attempted:
            _rollback(transport, stage, e)
            warning = _resolved_and_cleaned(transport, stage, "rolled_back")
            raise RecoveryError(
                f"{e}\n\nRecovery rollback finished; Profile{n} was put back and the recovery "
                f"artifacts were retained. The original safety-copy path was {stage.original}."
                + (f"\n\n{warning}" if warning else ""),
                stage=stage,
                rolled_back=True,
            ) from e
        if stage is not None:
            try:
                transport.cleanup(stage, preserve=False)
            except Exception:
                pass  # the original error is more important; no live profile was touched
        raise


# --- Quest adb adapter -------------------------------------------------------------------

_RECOVERY_KINDS = frozenset({"original", "new", "failed", "resolved"})
_MD5_LINE = re.compile(r"^([0-9a-fA-F]{32})\s+\*?(.+?)\s*$")


class QuestRecoveryTransport:
    """adb implementation of the recovery primitives, using the existing Quest connection.

    Only the unique work folder and a not-yet-applied fresh copy are removed during cleanup.
    Original, failed, resolved, and live paths are never recursive-delete targets here.
    """

    def __init__(self, headset: Headset):
        self.headset = headset

    @staticmethod
    def _q(path: str) -> str:
        return shlex.quote(path)

    def _shell(self, command: str, timeout: float = 120) -> tuple[int, str, str]:
        return self.headset._shell(command, timeout=timeout)

    def _paths(self, n: int, token: str) -> RecoveryStage:
        root = self.headset.save_root
        base = f"{root}/.Profile{n}.h3vr2save_recovery_"
        work = f"/data/local/tmp/h3vr2save-recovery-{token}"
        return RecoveryStage(
            token=token,
            target=f"{root}/Profile{n}",
            original=f"{base}original_{token}",
            fresh=f"{base}new_{token}",
            failed=f"{base}failed_{token}",
            resolved=f"{base}resolved_{token}",
            work=work,
            staged=f"{work}/Profile{n}",
        )

    def check_game_closed(self) -> None:
        try:
            running = self.headset.is_game_running()
        except Exception as e:
            raise RecoveryError(
                f"Cannot tell whether H3VR2 is running on the Quest ({e}); nothing was written."
            ) from e
        if running:
            raise RecoveryError(
                "H3VR2 is running on the Quest. Quit the game completely, then try recovery again."
            )

    def _marker_outcome(self, path: str) -> str | None:
        rc, out, _ = self._shell(f"cat {self._q(path)}")
        if rc != 0:
            return None
        outcome = out.strip()
        return outcome if outcome in {"restored", "rolled_back"} else None

    def interruptions_for(self, n: int) -> list[str]:
        root = self.headset.save_root
        rc, out, err = self._shell(f"ls -a {self._q(root)}")
        if rc != 0:
            raise RecoveryError(f"Cannot check for interrupted recovery attempts: {(err or out).strip()}")
        prefix = f".Profile{n}.h3vr2save_recovery_"
        groups: dict[str, list[str]] = {}
        unknown: list[str] = []
        for line in out.splitlines():
            name = line.strip()
            if not name.startswith(prefix):
                continue
            kind, separator, token = name[len(prefix):].rpartition("_")
            if not separator or kind not in _RECOVERY_KINDS or not token:
                unknown.append(f"{root}/{name}")
            else:
                groups.setdefault(token, []).append(name)
        incomplete = list(unknown)
        for token, names in groups.items():
            marker = f"{prefix}resolved_{token}"
            if marker in names and self._marker_outcome(f"{root}/{marker}") is not None:
                continue
            incomplete.extend(f"{root}/{name}" for name in names)
        return sorted(incomplete)

    def stage(self, src: Path, n: int, token: str) -> RecoveryStage:
        stage = self._paths(n, token)
        work = self._q(stage.work)
        rc, out, err = self._shell(
            f"if [ -e {work} ] || [ -L {work} ]; then exit 30; fi; mkdir -p {work}"
        )
        if rc != 0:
            raise RecoveryError(
                f"Cannot prepare recovery staging (rc={rc}): {(err or out).strip()}", stage=stage
            )
        try:
            rc, out, err = self.headset._adb("push", str(src), stage.work + "/", timeout=600)
            if rc != 0:
                raise RecoveryError(
                    f"Could not push the recovery copy (rc={rc}): {(err or out).strip()}", stage=stage
                )
            return stage
        except BaseException:
            self.cleanup(stage, preserve=False)
            raise

    def publish(self, stage: RecoveryStage) -> None:
        fresh, original = self._q(stage.fresh), self._q(stage.original)
        resolved, failed = self._q(stage.resolved), self._q(stage.failed)
        staged = self._q(stage.staged)
        rc, out, err = self._shell(
            f"if [ -e {fresh} ] || [ -L {fresh} ] || [ -e {original} ] || [ -L {original} ] "
            f"|| [ -e {resolved} ] || [ -L {resolved} ] || [ -e {failed} ] || [ -L {failed} ]; "
            f"then exit 31; fi; mkdir {fresh} && cp -r {staged}/. {fresh}/"
        )
        if rc != 0:
            raise RecoveryError(
                f"Could not copy the staged recovery profile beside the live slot (rc={rc}): "
                f"{(err or out).strip()}", stage=stage
            )
        rc, out, err = self._shell(_modes_script(stage.fresh, self.headset.save_root))
        if rc != 0:
            raise RecoveryError(
                f"Could not set permissions on the recovery copy (rc={rc}): {(err or out).strip()}",
                stage=stage,
            )
        modes = _parse_modes(out)
        if modes is None:
            raise RecoveryError(
                "Could not read back the recovery copy's permissions; it was not applied. "
                + (out or err).strip(), stage=stage
            )
        folder, base, unreadable = modes
        if not (_world_readable(folder, True) and _world_readable(base, True)):
            raise RecoveryError(
                f"The recovery copy is not readable by the game (modes {folder}/{base}); "
                "it was not applied.", stage=stage
            )
        if unreadable.strip() not in ("0", ""):
            raise RecoveryError(
                f"{unreadable.strip()} recovery entries are still unreadable by the game; "
                "the copy was not applied.", stage=stage
            )

    def _md5_at(self, path: str) -> dict[str, str]:
        rc, out, err = self._shell(
            f"cd {self._q(path)} && find . -type f -exec md5sum {{}} +"
        )
        if rc != 0:
            raise RecoveryError(
                f"Could not read back the staged recovery copy at {path} (rc={rc}): "
                f"{(err or out).strip()}"
            )
        result: dict[str, str] = {}
        for line in out.splitlines():
            match = _MD5_LINE.match(line)
            if not match:
                continue
            name = match.group(2)
            if copier.is_os_metadata(name.rsplit("/", 1)[-1]):
                continue
            key = name[2:] if name.startswith("./") else name
            result[key] = match.group(1).lower()
        return result

    def verify(self, path: str, expected: dict[str, str]) -> None:
        actual = self._md5_at(path)
        mismatched = _differences(expected, actual)
        if mismatched:
            raise RecoveryVerificationError(path, mismatched)

    def apply(self, stage: RecoveryStage) -> None:
        target, original = self._q(stage.target), self._q(stage.original)
        fresh, resolved, failed = (self._q(stage.fresh), self._q(stage.resolved),
                                   self._q(stage.failed))
        command = (
            f"if [ -e {original} ] || [ -L {original} ] || [ -e {resolved} ] || [ -L {resolved} ] "
            f"|| [ -e {failed} ] || [ -L {failed} ]; then exit 40; fi; "
            f"if [ ! -d {target} ] || [ -L {target} ]; then exit 41; fi; "
            f"if [ ! -d {fresh} ] || [ -L {fresh} ]; then exit 42; fi; "
            f"mv {target} {original} || exit 43; "
            f"if mv {fresh} {target}; then exit 0; fi; "
            f"mv {original} {target} || exit 44; exit 45"
        )
        rc, out, err = self._shell(command)
        if rc != 0:
            raise RecoveryError(
                f"Recovery swap failed (rc={rc}): {(err or out).strip()}. "
                f"Check {stage.target}, {stage.original}, and {stage.fresh} before launching the game.",
                stage=stage,
            )

    def live_md5s(self, n: int) -> dict[str, str]:
        return self.headset.remote_md5s(n)

    def rollback(self, stage: RecoveryStage) -> None:
        self.check_game_closed()
        target, original = self._q(stage.target), self._q(stage.original)
        failed = self._q(stage.failed)
        command = (
            f"if [ -L {target} ] || [ -L {original} ] || [ -L {failed} ]; then exit 50; fi; "
            f"if [ -e {original} ]; then "
            f"if [ ! -d {original} ]; then exit 51; fi; "
            f"if [ -e {target} ]; then "
            f"if [ -e {failed} ]; then exit 52; fi; "
            f"mv {target} {failed} || exit 53; fi; "
            f"mv {original} {target} || exit 54; "
            f"if [ ! -d {target} ] || [ -e {original} ]; then exit 55; fi; exit 0; fi; "
            f"if [ -e {target} ]; then exit 0; fi; exit 56"
        )
        rc, out, err = self._shell(command)
        if rc != 0:
            raise RecoveryRollbackError(
                f"Rollback failed (rc={rc}): {(err or out).strip()}. "
                f"Do not launch the game; check {stage.target}, {stage.original}, "
                f"{stage.fresh}, and {stage.failed}.",
                stage=stage,
            )

    def mark_resolved(self, stage: RecoveryStage, outcome: str) -> str | None:
        if outcome not in {"restored", "rolled_back"}:
            raise ValueError(f"unknown recovery outcome: {outcome!r}")
        try:
            self.check_game_closed()
        except Exception as e:
            return f"Recovery finished, but its resolution marker could not be checked: {e}"
        resolved = self._q(stage.resolved)
        rc, out, err = self._shell(
            f"if [ -e {resolved} ] || [ -L {resolved} ]; then exit 60; fi; "
            f"printf '%s\\n' {self._q(outcome)} > {resolved}"
        )
        if rc != 0:
            return (
                f"Recovery finished, but the resolution marker at {stage.resolved} could not be "
                f"written (rc={rc}): {(err or out).strip()}. A later recovery attempt may refuse "
                "until this attempt is checked by hand."
            )
        return None

    def cleanup(self, stage: RecoveryStage, *, preserve: bool) -> str | None:
        try:
            self.check_game_closed()
        except Exception as e:
            return f"Recovery cleanup was skipped because the game was not confirmed closed: {e}"
        work = self._q(stage.work)
        if preserve:
            command = f"rm -rf {work}"
        else:
            original, resolved, failed = (self._q(stage.original), self._q(stage.resolved),
                                          self._q(stage.failed))
            fresh = self._q(stage.fresh)
            command = (
                f"if [ -e {original} ] || [ -L {original} ] || [ -e {resolved} ] || [ -L {resolved} ] "
                f"|| [ -e {failed} ] || [ -L {failed} ]; then exit 70; fi; "
                f"rm -rf {work} {fresh}"
            )
        rc, out, err = self._shell(command)
        if rc != 0:
            return (
                f"Recovery cleanup was incomplete (rc={rc}): {(err or out).strip()}. "
                f"The temporary paths are {stage.work} and {stage.fresh}; no original was deleted."
            )
        return None


# A readable alias for callers that phrase the operation as "restore recovery".
restore_recovery = recovery_restore
