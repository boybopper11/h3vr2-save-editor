"""Find the Profile folders a path on this computer points at (manual mode, Open folder…).

A save is a whole Profile folder (Profile<N>/footlong.base/*.json.gz), never one file: the safety
rules read the run-state and run-history files next to whatever is edited. So a picked save file
opens the Profile folder it belongs to.
"""
from __future__ import annotations

import re
from pathlib import Path

from .profile import SUBDIR, SUFFIX

PROFILE_DIR = re.compile(r"^Profile\d+$")


class NotASaveError(ValueError):
    """The path is not an H3VR2 save. The message is meant for the user."""


def clean_path(text: str) -> Path:
    """A path typed or pasted by the user: surrounding spaces and quotes (Explorer's "Copy as
    path" adds them) are dropped and ~ is expanded."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        raise NotASaveError("Enter the path of a save file or folder.")
    return Path(text).expanduser()


def _has_data(folder: Path) -> bool:
    base = folder / SUBDIR
    return base.is_dir() and any(base.glob("*" + SUFFIX))


def _profiles_in(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_dir() and PROFILE_DIR.match(p.name))


def profile_folders(path: Path) -> list[Path]:
    """The Profile folders `path` points at, first one to open first. Accepts a save file
    (<Profile>/footlong.base/<Name>.json.gz), a footlong.base folder, a Profile folder (a
    Profile<N> folder, or a copy under any name that holds footlong.base data), a SaveData folder
    holding Profile<N> folders, or a folder holding SaveData. Raises NotASaveError otherwise."""
    path = Path(path)
    if not path.exists():
        raise NotASaveError(f"{path} does not exist.")
    if path.is_file():
        if not path.name.endswith(SUFFIX):
            raise NotASaveError(f"{path.name} is not an H3VR2 save file. Save files end in "
                                f"{SUFFIX} and sit in a {SUBDIR} folder.")
        if path.parent.name != SUBDIR:
            raise NotASaveError(
                f"{path.name} is not inside a {SUBDIR} folder. The editor needs the whole save "
                f"(the Profile folder holding {SUBDIR}), not one file on its own, so it can check "
                f"for a run in progress. Copy the whole Profile folder and open that.")
        return [path.parent.parent]
    if path.name == SUBDIR:
        return [path.parent]
    if PROFILE_DIR.match(path.name) or _has_data(path):
        return [path]
    found = _profiles_in(path)
    if not found and (path / "SaveData").is_dir():
        found = _profiles_in(path / "SaveData")
    if not found:
        raise NotASaveError(f"{path} is not an H3VR2 save folder and holds none. Choose a save "
                            f"file, a Profile folder, or the SaveData folder that holds them.")
    return found
