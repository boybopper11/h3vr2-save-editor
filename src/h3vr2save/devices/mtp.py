"""Import from a mounted MTP filesystem or an Explorer copy. Never write to the source."""
import os
import tempfile
from pathlib import Path

from ..backups import copier
from ..model.guards import run_state
from ..model.locate import PROFILE_DIR
from ..model.profile import Profile


def _fail(error):
    raise error


def import_profile(source: Path, parent: Path) -> Path:
    if not PROFILE_DIR.fullmatch(source.name) or source.is_symlink():
        raise ValueError("Select a Profile folder such as Profile0 from the USB transfer.")
    if copier.is_inside(parent, source):
        raise ValueError("Select a destination outside the source profile.")
    # Some MTP mounts allow enumeration of the root but fail below it.
    for _ in os.walk(source, onerror=_fail):
        pass
    with tempfile.TemporaryDirectory(dir=parent, prefix=".import-") as tmp:
        staged = Path(tmp) / source.name
        sums = copier.copy_tree(source, staged)
        profile = Profile.load(staged)
        required = {"Economy", "Inventory"}
        if not required.issubset(profile.names()):
            raise ValueError("Incomplete profile. Copy the entire Profile folder including run status and history.")
        if run_state(profile) in {"unknown", "never_run"}:
            raise ValueError("Incomplete or unknown run status. Keep the original and check the full folder in Manual mode.")
        for name in ("Economy", "Inventory"):
            profile.data(name)
        if sums != copier.md5s(source) or sums != copier.md5s(staged):
            raise ValueError("Source changed or checksums do not match. Close the game and copy again.")
        result = Path(tempfile.mkdtemp(dir=parent, prefix="Quest-import-")) / source.name
        staged.rename(result)
        return result
