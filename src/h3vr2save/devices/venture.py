"""Venture, the Quest emulator for PC: where it keeps H3VR2 saves, and whether a game is running.

Venture runs the Android build of H3VR2 on Windows and Linux and keeps the Android save layout
unchanged, so its saves are ordinary Profile<N> folders on this computer:

    <data>/data/users/<account>/com.rustltd.h3vr2[@<version>]/external-data/files/SaveData

<data> is VENTURE_DATA_DIR (or the older QUESTPORT_DATA_DIR) when set; otherwise
%LOCALAPPDATA%/Venture on Windows and $XDG_DATA_HOME/venture or ~/.local/share/venture on Linux
(older installs used "QuestPort"/"questport"). A game pinned to one version keeps its saves in
"com.rustltd.h3vr2@<version>". Links are never followed: Venture itself refuses linked save paths.

Every Venture game runs in a process named venture-runtime, which does not say which game it is,
so "running" means any Venture game is running.
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping

from .headset import is_game_package

RUNTIME_NAMES = frozenset({"venture-runtime.exe", "venture-runtime"})


class VentureError(RuntimeError):
    pass


@dataclass(frozen=True)
class VentureSave:
    """One SaveData folder of H3VR2 in Venture."""
    account: str
    pin: str | None  # the game version this copy is pinned to, if any
    save_root: Path  # the SaveData folder (holds Profile<N>)

    @property
    def short_label(self) -> str:
        """For a row under a "Venture" heading."""
        who = "Local account" if self.account == "local" else f"Account {self.account}"
        return who + (f", version {self.pin}" if self.pin else "")

    @property
    def label(self) -> str:
        return f"Venture, {self.short_label[0].lower()}{self.short_label[1:]}"


def data_roots(env: Mapping[str, str] | None = None, platform: str | None = None) -> list[Path]:
    """The folders Venture may keep its data in, most likely first (they need not exist)."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    for var in ("VENTURE_DATA_DIR", "QUESTPORT_DATA_DIR"):
        if env.get(var):
            return [Path(env[var])]
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return [base / "Venture", base / "QuestPort"]
    xdg = env.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg and PurePosixPath(xdg).is_absolute() else Path.home() / ".local" / "share"
    return [base / "venture", base / "questport"]


def _dirs(folder: Path) -> list[Path]:
    """Real (not linked) sub-folders, sorted by name."""
    return sorted((p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()),
                  key=lambda p: p.name)


def find_saves(roots: list[Path] | None = None) -> list[VentureSave]:
    """Every H3VR2 SaveData folder in Venture. A missing Venture folder means none; a folder
    that exists but cannot be read raises VentureError."""
    out: list[VentureSave] = []
    for root in data_roots() if roots is None else roots:
        users = Path(root) / "data" / "users"
        try:
            if not users.is_dir() or users.is_symlink() or users.parent.is_symlink():
                continue
            for account in _dirs(users):
                for pkg in _dirs(account):
                    name, _, pin = pkg.name.partition("@")
                    if not is_game_package(name):
                        continue
                    save_root = pkg / "external-data" / "files" / "SaveData"
                    if save_root.is_dir() and not save_root.is_symlink():
                        out.append(VentureSave(account.name, pin or None, save_root))
        except OSError as e:
            raise VentureError(f"Cannot read Venture's save folders in {users}: {e}") from e
    return out


def venture_root_of(path: Path, roots: list[Path] | None = None) -> Path | None:
    """The Venture data folder that `path` lies inside, or None."""
    try:
        p = Path(path).resolve()
    except OSError:
        return None
    for root in data_roots() if roots is None else roots:
        try:
            r = Path(root).resolve()
        except OSError:
            continue
        if p == r or r in p.parents:
            return Path(root)
    return None


def _run(cmd: list[str], **kwargs) -> tuple[int, str, str]:
    """Run a listing command with no console window and no input; output decoded leniently (a
    process name in another language must not break the check)."""
    r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=30, **kwargs)
    return (r.returncode, (r.stdout or b"").decode(errors="replace"),
            (r.stderr or b"").decode(errors="replace"))


def _windows_process_names() -> list[str]:
    rc, out, err = _run(["tasklist", "/FO", "CSV", "/NH"],
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if rc != 0:
        raise VentureError(f"tasklist failed: {(err or out).strip()}")
    names = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('"'):
            names.append(line[1:].split('"', 1)[0])
    if not names:
        raise VentureError("tasklist listed no processes")
    return names


def _proc_process_names() -> list[str]:
    names = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                names.append((d / "comm").read_text(errors="replace").strip())
            except OSError:
                continue  # the process ended while listing
    if not names:
        raise VentureError("no processes could be read from /proc")
    return names


def _ps_process_names() -> list[str]:
    rc, out, err = _run(["ps", "-A", "-o", "comm="])
    if rc != 0:
        raise VentureError(f"ps failed: {(err or out).strip()}")
    names = [Path(line.strip()).name for line in out.splitlines() if line.strip()]
    if not names:
        raise VentureError("ps listed no processes")
    return names


def process_names() -> list[str]:
    """Names of the running processes. Raises VentureError when they cannot be listed."""
    try:
        if sys.platform.startswith("win"):
            return _windows_process_names()
        if Path("/proc/self").is_dir():
            return _proc_process_names()
        return _ps_process_names()
    except (OSError, subprocess.SubprocessError) as e:
        raise VentureError(f"cannot list running programs: {e}") from e


def is_venture_running(names: Callable[[], list[str]] = process_names) -> bool:
    """True if any Venture game is running. Raises VentureError when that cannot be told, so
    callers refuse to write."""
    return any(n.lower() in RUNTIME_NAMES for n in names())
