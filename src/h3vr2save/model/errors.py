class NotWritableError(Exception):
    """Raised when the editor is asked to modify a file outside the write allowlist."""


class ProfileNotFoundError(Exception):
    """Raised when a profile folder has no footlong.base/*.json.gz files."""
