"""Safety checks that read files the editor never writes."""
from __future__ import annotations

from .profile import Profile

_FILE = "FacilityRunInProgress"
_HISTORY = "FacilityRunHistory"  # only its presence is ever checked, never its contents


def run_state(p: Profile) -> str:
    """The profile's run state: "none", "run", "never_run" or "unknown".

    The game writes the run-state file only when a run is saved mid-way, so:
    - file present: "none" only for a Data object whose "run" is null, "run" for one whose
      "run" is not null, "unknown" for anything else (will not decompress or decode, a
      non-object Data, no lowercase "run" key: a newer game version may store it differently);
    - file absent and a run-history file present: a run was completed, "none";
    - both absent: the save has never done a run, "never_run".
    Callers must not treat "unknown" as "none" without asking the user.
    """
    names = p.names()
    if _FILE not in names:
        return "none" if _HISTORY in names else "never_run"
    try:
        d = p.data(_FILE)
    except Exception:  # damaged or in a format we do not read
        return "unknown"
    if not isinstance(d, dict) or "run" not in d:
        return "unknown"
    return "none" if d["run"] is None else "run"


def run_in_progress(p: Profile) -> bool:
    """True when saving over the profile may be unsafe. Fails closed: every state except an
    explicit "none" (including a save that never ran) counts."""
    return run_state(p) != "none"
