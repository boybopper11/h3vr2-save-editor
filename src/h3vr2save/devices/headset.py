"""One headset, driven through adb. Every call passes -s <serial>.

Pushes never go straight into Android/data (it fails on Quest with "failed to read copy
response"): files are pushed to a staging folder in /data/local/tmp, copied into place from a
shell, and the staging folder is removed.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path

from ..backups import copier
from ..model.profile import SUBDIR
from .adb import Runner

PACKAGE = "com.rustltd.h3vr2"  # the game's original package name
SAVE_ROOT = f"/sdcard/Android/data/{PACKAGE}/files/SaveData"
# Newer installs may use the same name with a prefix (reported: "mr.com.rustltd.h3vr2"). Any
# installed package that is the original name, or ends in "." + it, is the game.
_GAME_PACKAGE = re.compile(r"^(?:[A-Za-z0-9_]+\.)*" + re.escape(PACKAGE) + r"$")


def is_game_package(name: str) -> bool:
    return bool(_GAME_PACKAGE.match(name))


def save_root_for(package: str) -> str:
    return f"/sdcard/Android/data/{package}/files/SaveData"


def game_packages(listing: str) -> list[str]:
    """Every installed package in `pm list packages` output that is the game: the original
    name or a prefixed one. Sorted, prefixed (newer) names first."""
    names = {line.strip()[len("package:"):] for line in listing.splitlines()
             if line.strip().startswith("package:")}
    return sorted((n for n in names if is_game_package(n)), key=lambda n: (n == PACKAGE, n))


STAGE = "/data/local/tmp/h3vr2save_stage"

_PROFILE = re.compile(r"^Profile(\d+)$")
_VERSION = re.compile(r"versionName=(\S+)")


class DeviceError(RuntimeError):
    pass


class AdbError(DeviceError):
    pass


class ProfileLockedError(AdbError):
    """A profile folder exists but adb may not open it ("Permission denied"). On some installs
    only the game can open the save folders it wrote itself."""


def locked_text(n: int, refused: str | None = None) -> str:
    what = (f"ADB was denied access to {refused} in Profile {n}" if refused
            else f"ADB was denied access to Profile {n}")
    return (what + " (permission denied). The editor cannot safely copy the complete profile, so it "
            "did nothing. If you can move the whole save folder to this computer another way, open "
            "it in manual mode. Keep your existing backup and do not delete the original save.")


_REFUSED = re.compile(r"failed to copy '([^']+)'", re.I)
# Only a refusal on the DEVICE means the profile is locked. adb also says "Permission denied" when
# it cannot write the local destination, and that is a fault on this computer, not a locked save.
_REMOTE_DENIED = re.compile(r"remote\b[^\n]*?failed: permission denied", re.I)


def _refused_file(text: str) -> str | None:
    """The file adb named in its refusal, if it named one."""
    m = _REFUSED.search(text)
    return m.group(1).rsplit("/", 1)[-1] if m else None


_DENIED = re.compile(r"permission denied", re.I)
_LOCKED = re.compile(r"^h3vr2save-locked Profile(\d+) ")


def _pidof_missing(rc: int, out: str, err: str) -> bool:
    """The device shell has no pidof (not adb's own 'device ... not found' error)."""
    if re.search(r"pidof: (inaccessible or )?not found", out + err):
        return True
    return rc == 127 and not err.startswith(("error:", "cannot run adb"))


# Exit codes of the swap script (adb's own failures use 1, 124, 127, 255; sh uses 2 for syntax
# errors, so the script never relies on those).
SWAP_UNCHANGED = 10       # nothing changed: the existing profile (if any) is still in place
SWAP_ROLLBACK_FAILED = 11  # the live profile is only at .old and could not be moved back
SWAP_ORPHAN = 12          # a .old from an earlier run exists; refused before touching anything

_ORPHAN = re.compile(r"^\.Profile(\d+)\.h3vr2save_old$")
_STATE = re.compile(r"h3vr2save-state ([01]{3})")


def _swap_script(target: str, fresh: str, old: str, stage: str) -> str:
    """Shell script that moves the live profile aside, moves the fresh copy in, and only then
    deletes the old one. Nothing live is ever removed before the new copy is in place: if a
    rename is refused the old profile is moved back (or never left its place).

    A leftover .old is never deleted or reused: an interrupted earlier swap may have left the
    user's only real copy there (and the game may since have written a fresh default profile
    in its place), so the script refuses instead."""
    t, f, o, st = (shlex.quote(x) for x in (target, fresh, old, stage))
    return (
        f"if [ -e {o} ] || [ -L {o} ]; then exit {SWAP_ORPHAN}; fi; "
        f"if [ -d {t} ]; then mv {t} {o} || exit {SWAP_UNCHANGED}; fi; "
        f"if mv {f} {t}; then rm -rf {o} {st}; exit 0; fi; "
        f"if [ -d {o} ]; then mv {o} {t} || exit {SWAP_ROLLBACK_FAILED}; fi; "
        f"exit {SWAP_UNCHANGED}")


MODES_MARK = "h3vr2save-modes"


def _modes_script(fresh: str, parent: str) -> str:
    """Shell that makes a freshly copied profile readable by the game, and reports the result.

    The shared-storage layer creates whatever the shell user writes as 660 files and 770 folders
    owned by that user, and the game runs as its own uid: a tree copied in with `cp -r` therefore
    cannot be opened by the game, and the save disappears from its slot list (measured on a Quest 3,
    Android 14: the slot showed "no save" until the modes were widened). Match the modes the game's
    own files carry - 777 folders, 666 files - and put them in the parent folder's group where that
    is permitted.

    The chmod and find failures are left visible, and the report counts every entry the game still
    could not read, not a sample: a partial failure inside the tree has to be caught here, because
    a profile the game can only half read is the thing this is meant to prevent.
    """
    f, p = shlex.quote(fresh), shlex.quote(parent)
    return (
        f"chmod -R a+rwX {f}; "
        f"find {f} -type d -exec chmod 777 {{}} +; "
        f"find {f} -type f -exec chmod 666 {{}} +; "
        f"g=$(stat -c %g {p} 2>/dev/null); "
        f"if [ -n \"$g\" ]; then chgrp -R \"$g\" {f} >/dev/null 2>&1 || true; fi; "
        f"bad=$(find {f} -type d ! -perm -o+rx -o -type f ! -perm -o+r 2>/dev/null | wc -l); "
        f"echo \"{MODES_MARK} $(stat -c %a {f} 2>/dev/null) "
        f"$(stat -c %a {f}/{SUBDIR} 2>/dev/null) $bad\"")


def _world_readable(mode: str, need_search: bool) -> bool:
    """True when a mode's "other" bits let the game read (and, for a folder, enter) it."""
    if not mode or not mode.isdigit():
        return False
    other = int(mode[-1])
    return bool(other & 4) and (bool(other & 1) or not need_search)


def _parse_modes(out: str) -> tuple[str, str, str] | None:
    """The folder mode, the save folder's mode, and how many entries the game still cannot read."""
    for line in out.splitlines():
        if line.startswith(MODES_MARK):
            parts = line.split()
            if len(parts) == 4:
                return parts[1], parts[2], parts[3]
    return None


def _state_probe(target: str, old: str, fresh: str) -> str:
    """Prints 'h3vr2save-state XYZ': 1/0 for whether target, old and fresh exist."""
    paths = " ".join(shlex.quote(x) for x in (target, old, fresh))
    return (f"s=; for p in {paths}; do if [ -e \"$p\" ]; then s=${{s}}1; else s=${{s}}0; fi; done; "
            f"echo \"h3vr2save-state $s\"")


def _text(b: bytes) -> str:
    return b.decode("utf-8", "replace")


RENAME_ATTEMPTS = 5
RENAME_DELAY = 0.1  # seconds between attempts


def _replace_retrying(src: Path, dst: Path) -> None:
    """os.replace, retried briefly on PermissionError: on Windows a just-written folder can stay
    locked for a moment (antivirus, indexer, OneDrive). Re-raises after the last attempt."""
    for attempt in range(1, RENAME_ATTEMPTS + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == RENAME_ATTEMPTS:
                raise
            time.sleep(RENAME_DELAY)


class RemoteHeadset:
    """Common base for headsets driven remotely (Quest over adb, Steam Frame over ssh)."""

    serial: str
    save_root: str = SAVE_ROOT

    def _orphan_message(self, n: int, old: str) -> str:
        return (f"refusing to replace Profile{n}: {old} exists on the headset. An earlier swap was "
                f"interrupted and it may be the only copy of your real profile (Profile{n} may be "
                f"missing or a fresh default). Pull or move it back by hand, then remove it, "
                f"before pushing again")

    def _format_swap_failure(self, n: int, rc: int, detail: str, target: str, fresh: str,
                             old: str, stage: str, state_bits: str | None) -> str:
        if rc == SWAP_ORPHAN:
            return self._orphan_message(n, old)
        head = f"swapping in Profile{n} failed (rc={rc}{': ' + detail if detail else ''}). "
        if not state_bits and rc == SWAP_UNCHANGED:  # only the swap exits 10: nothing was changed
            return (head + f"Nothing was changed: the existing profile (if any) was left "
                    f"in place at {target}. The new copy remains in {fresh} and {stage} "
                    f"on the headset")
        if not state_bits and rc == SWAP_ROLLBACK_FAILED:
            return (head + f"Profile{n} is NOT in place: your existing profile is only at "
                    f"{old}. Do not launch the game; move {old} back to {target}")
        if not state_bits:
            return (head + f"The state on the headset is unknown: check {target} and "
                    f"{old} (your existing profile is in one of them) and {fresh} "
                    f"(the new copy) before launching the game")
        live, has_old, has_new = (c == "1" for c in state_bits)
        if not live and has_old:
            return (head + f"Profile{n} is NOT in place: your existing profile is only at "
                    f"{old}. Do not launch the game; move {old} back to {target}. The new "
                    f"copy is " + (f"in {fresh}" if has_new else "missing"))
        if live and has_new and not has_old:
            return (head + f"The existing profile was left in place at {target}. The new "
                    f"copy remains in {fresh} and {stage} on the headset")
        if not live and not has_old and has_new and rc == SWAP_UNCHANGED:
            return (head + f"Nothing was changed: Profile{n} did not exist on the headset. "
                    f"The new copy remains in {fresh} and {stage}")
        if live and not has_new:
            return (head + f"{target} exists and the new copy is no longer in {fresh}, so "
                    f"the new profile was probably moved in; verify it" +
                    (f". The previous profile is still at {old}" if has_old else ""))
        return (head + f"Unexpected state: {target} " + ("exists" if live else "missing") +
                f", {old} " + ("exists" if has_old else "missing") +
                f", {fresh} " + ("exists" if has_new else "missing") +
                ". Check them by hand before launching the game")


class Headset(RemoteHeadset):
    def __init__(self, run: Runner, serial: str):
        self._run = run
        self.serial = serial
        self._package: str | None = None

    @property
    def package(self) -> str:
        """The game's package name on this headset, looked up once so one operation never mixes
        two names (with no game installed it is the original name). When more than one name is
        installed, the first one that has save profiles wins, else the newest name."""
        if self._package is None:
            rc, out, err = self._shell("pm list packages rustltd.h3vr2")
            if rc != 0:
                raise AdbError(f"cannot list installed apps: {(err or out).strip()}")
            found = game_packages(out)
            if not found:
                found = [PACKAGE]
            if len(found) > 1:
                for name in found:
                    q = shlex.quote(save_root_for(name))
                    _, ls, _ = self._shell(f"ls {q} 2>/dev/null")
                    if any(_PROFILE.match(x.strip()) for x in ls.splitlines()):
                        found = [name]
                        break
            self._package = found[0]
        return self._package

    @property
    def save_root(self) -> str:  # type: ignore[override]
        return save_root_for(self.package)

    def _adb(self, *args: str, timeout: float = 120) -> tuple[int, str, str]:
        rc, out, err = self._run(["-s", self.serial, *args], timeout)
        return rc, _text(out), _text(err)

    def _shell(self, command: str, timeout: float = 120) -> tuple[int, str, str]:
        return self._adb("shell", command, timeout=timeout)

    def game_version(self) -> str | None:
        _, out, _ = self._shell(f"dumpsys package {self.package} | grep versionName")
        m = _VERSION.search(out)
        return m.group(1) if m else None

    def game_installed(self) -> bool:
        rc, out, _ = self._shell(f"pm path {self.package}")
        return rc == 0 and "package:" in out

    def is_game_running(self) -> bool:
        """True if the game process exists. Raises AdbError when that cannot be determined
        (offline/unauthorized device, timeout, ...) so callers refuse to write."""
        rc, out, err = self._shell(f"pidof {self.package}")
        if rc == 0 and re.search(r"\d", out) and "not found" not in out:
            return True
        if _pidof_missing(rc, out, err):
            rc, ps, err = self._shell("ps -A")
            if rc != 0:
                raise AdbError(f"cannot tell whether the game is running: {(err or ps).strip()}")
            return any(line.split()[-1:] == [self.package] for line in ps.splitlines())
        if rc in (0, 1) and not out.strip() and not err.strip():
            return False  # pidof ran and found nothing
        raise AdbError(f"cannot tell whether the game is running (rc={rc}): {(err or out).strip()}")

    def profiles(self) -> list[int]:
        """Profile numbers on the headset. A missing SaveData folder means none; any other adb
        failure raises AdbError (it must not look like 'no profiles')."""
        rc, out, err = self._shell(f"ls {shlex.quote(self.save_root)}")
        if rc != 0:
            # Only the device's own "ls: <path>: No such file or directory" (rc 1) means none;
            # adb/runner failures ("error: ...", "cannot run adb: [Errno 2] No such file...") raise.
            if rc == 1 and re.search(r"^ls: .*no such file", (err + out).strip(), re.I):
                return []
            raise AdbError(f"cannot list profiles: {(err or out).strip()}")
        found = (_PROFILE.match(line.strip()) for line in out.splitlines())
        return sorted(int(m.group(1)) for m in found if m)

    def locked_profiles(self) -> list[int]:
        """Profile numbers whose folder adb may not open ("Permission denied"). A missing
        SaveData folder means none; any other adb failure raises AdbError."""
        q = shlex.quote(self.save_root)
        rc, out, err = self._shell(
            f"cd {q} || exit 0; for d in Profile*; do [ -d \"$d\" ] || continue; "
            f"e=$(ls \"$d/\" 2>&1 >/dev/null) || echo \"h3vr2save-locked $d $e\"; done")
        if rc != 0:
            raise AdbError(f"cannot check the profile folders: {(err or out).strip()}")
        found = (_LOCKED.match(line) for line in out.splitlines() if _DENIED.search(line))
        return sorted(int(m.group(1)) for m in found if m)

    def _refuse_if_locked(self, n: int) -> None:
        """Raise ProfileLockedError when adb may not open Profile<n>."""
        rc, out, err = self._shell(f"ls {shlex.quote(f'{self.save_root}/Profile{n}')}/")
        if rc != 0 and _DENIED.search(err + out):
            raise ProfileLockedError(locked_text(n))

    def orphaned_profiles(self) -> list[int]:
        """Profile numbers that have a leftover .Profile<N>.h3vr2save_old on the headset: an
        earlier swap was interrupted and that folder may be the only copy of the real profile
        (Profile<N> itself may be missing, or be a fresh default the game wrote since). Pushing
        Profile<N> is refused while it exists. Any adb failure raises AdbError."""
        rc, out, err = self._shell(f"ls -a {shlex.quote(self.save_root)}")
        if rc != 0:
            if rc == 1 and re.search(r"^ls: .*no such file", (err + out).strip(), re.I):
                return []
            raise AdbError(f"cannot list profiles: {(err or out).strip()}")
        # A disconnected recovery may leave the only original beside a missing
        # slot. Block ordinary writes too, even if the game made a fresh default.
        entries = {line.strip() for line in out.splitlines()}
        for name in sorted(entries):
            match = re.fullmatch(r"(\.Profile\d+\.h3vr2save_recovery_)(\w+)_([a-f0-9]{32})", name)
            if match and match[2] in {"new", "original", "failed"}:
                marker = f"{match[1]}resolved_{match[3]}"
                outcome = ""
                if marker in entries:
                    status, detail, _ = self._shell(f"cat {shlex.quote(self.save_root + '/' + marker)}")
                    if status == 0:
                        outcome = detail.strip()
                if outcome not in {"restored", "rolled_back"}:
                    raise AdbError(f"Interrupted recovery in {self.save_root}: {name}. "
                                   "Keep all copies and leave the game closed until checked.")
        found = (_ORPHAN.match(line.strip()) for line in out.splitlines())
        return sorted(int(m.group(1)) for m in found if m)

    def _swap_failure(self, n: int, rc: int, detail: str, target: str, fresh: str,
                      old: str) -> AdbError:
        """Build the error for a failed swap from what is actually on the headset now."""
        if rc == SWAP_ORPHAN:
            return AdbError(self._orphan_message(n, old))
        prc, pout, _ = self._shell(_state_probe(target, old, fresh))
        m = _STATE.search(pout) if prc == 0 else None
        return AdbError(self._format_swap_failure(
            n, rc, detail, target, fresh, old, STAGE, m.group(1) if m else None))

    def pull_profile(self, n: int, dest: Path) -> Path:
        """Pull Profile<n> into dest (creating it); returns dest/Profile<n>.

        Refuses when dest/Profile<n> already exists: adb would merge into it and keep files the
        game has since deleted. The pull goes to a fresh temp folder that is moved into place.
        """
        dest = Path(dest)
        final = dest / f"Profile{n}"
        if final.exists():
            raise AdbError(f"{final} already exists; pull into a new folder")
        dest.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".pull-", dir=dest))
        try:
            rc, out, err = self._adb("pull", f"{self.save_root}/Profile{n}", str(tmp), timeout=600)
            if rc != 0:
                text = (err or out).strip()
                # A profile the game wrote may be listable yet hold files adb may not open, so the
                # denial shows up here, mid-pull, on one file. Report it as a locked profile with a
                # route that works instead of echoing adb's paths at the user.
                if _REMOTE_DENIED.search(text):
                    raise ProfileLockedError(locked_text(n, _refused_file(text)))
                raise AdbError(f"pull of Profile{n} failed: {text}")
            pulled = tmp / f"Profile{n}"
            if not pulled.is_dir() or not any(pulled.iterdir()):
                # adb "pulls" a folder it may not open as an empty one and still reports success
                self._refuse_if_locked(n)
            if not pulled.is_dir():
                raise AdbError(f"pull of Profile{n} produced no Profile{n} folder")
            _replace_retrying(pulled, final)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return final

    def push_profile(self, src: Path, n: int) -> None:
        """Replace Profile<n> on the headset with the local folder src, via staging.

        src must hold at least one file. It is pushed to staging, checked to exist there, copied
        to a sibling folder, and only then swapped in: the live profile is renamed aside, the new
        folder renamed into place, and the old one deleted last. If a rename is refused the old
        profile is put back, so the live profile is never deleted before the new one is in place.
        Refuses before sending anything while a leftover .Profile<n>.h3vr2save_old exists (see
        orphaned_profiles). If the swap fails, staging and the new folder are kept, and the error
        reports where the profile actually is (checked on the headset) or says it is unknown.
        """
        src = Path(src)
        if not src.is_dir() or not any(p.is_file() and not copier.is_os_metadata(p.name)
                                       for p in src.rglob("*")):
            raise AdbError(f"{src} is not a folder containing files; refusing to replace Profile{n}")
        if copier.has_os_metadata(src):
            # OS metadata files are never pushed (Ruling 22): push a copy without them.
            with tempfile.TemporaryDirectory(prefix="h3vr2save-push-") as t:
                clean = Path(t) / src.name
                copier.copy_tree(src, clean)
                return self.push_profile(clean, n)
        target = f"{self.save_root}/Profile{n}"
        fresh = f"{self.save_root}/.Profile{n}.h3vr2save_new"
        old = f"{self.save_root}/.Profile{n}.h3vr2save_old"
        staged = f"{STAGE}/{src.name}"
        q = shlex.quote
        if n in self.orphaned_profiles():
            raise AdbError(self._orphan_message(n, old))
        try:
            rc, out, err = self._shell(f"rm -rf {q(STAGE)} && mkdir -p {q(STAGE)}")
            if rc != 0:
                raise AdbError(f"cannot prepare staging: {(err or out).strip()}")
            rc, out, err = self._adb("push", str(src), STAGE + "/", timeout=600)
            if rc != 0:
                raise AdbError(f"push failed: {(err or out).strip()}")
            rc, out, err = self._shell(
                f"[ -d {q(staged)} ] && rm -rf {q(fresh)} && mkdir -p {q(fresh)} "
                f"&& cp -r {q(staged)}/. {q(fresh)}/")
            if rc != 0:
                raise AdbError(f"copy to the headset failed: {(err or out).strip()}")
            # The copy is the game's to read, not the shell user's: widen it before it goes live,
            # and never swap in a tree the game could not open (that loses the save from its slot).
            rc, out, err = self._shell(_modes_script(fresh, self.save_root))
            if rc != 0:
                raise AdbError(f"cannot set the permissions the game needs: {(err or out).strip()}")
            modes = _parse_modes(out)
            if modes is None:
                raise AdbError("cannot read back the permissions of the copy, so it was not "
                               "swapped in: " + (out or err).strip())
            folder, base, unreadable = modes
            if not (_world_readable(folder, True) and _world_readable(base, True)):
                raise AdbError(
                    f"the copy is not readable by the game (modes {folder}/{base}), so it "
                    f"was not swapped in and Profile{n} is unchanged. The game could not open such "
                    f"a folder and the save would vanish from its slot list.")
            if unreadable.strip() not in ("0", ""):
                raise AdbError(
                    f"{unreadable.strip()} of the copied entries are still not readable by the game "
                    f"(modes {folder}/{base}), so it was not swapped in and Profile{n} is "
                    f"unchanged: the game would see a profile it can only half read.")
        except AdbError:
            self._shell(f"rm -rf {q(STAGE)} {q(fresh)}")  # live profile untouched so far
            raise
        rc, out, err = self._shell(_swap_script(target, fresh, old, STAGE))
        if rc != 0:
            raise self._swap_failure(n, rc, (err or out).strip(), target, fresh, old)

    def remote_md5s(self, n: int) -> dict[str, str]:
        """md5 of every file in Profile<n>, keyed by path relative to it (forward slashes). OS
        metadata files (copier.is_os_metadata) are left out, as copier.md5s leaves them out."""
        rc, out, err = self._shell(
            f"cd {shlex.quote(f'{self.save_root}/Profile{n}')} && find . -type f -exec md5sum {{}} +")
        if rc != 0:
            if _DENIED.search(err + out):
                raise ProfileLockedError(locked_text(n))
            raise AdbError(f"md5 of Profile{n} failed: {(err or out).strip()}")
        result = {}
        for line in out.splitlines():
            m = re.match(r"^([0-9a-fA-F]{32})\s+\*?(.+?)\s*$", line)
            if m:
                path = m.group(2)
                if copier.is_os_metadata(path.rsplit("/", 1)[-1]):
                    continue
                result[path[2:] if path.startswith("./") else path] = m.group(1).lower()
        return result
