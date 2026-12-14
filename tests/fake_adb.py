"""A scripted stand-in for the adb Runner. Tests never touch a real headset."""
from __future__ import annotations


class FakeRunner:
    """Records every call. A reply is looked up by the first rule whose needle occurs in the
    space-joined args; unmatched calls return (0, b"", b"").

    Hooks (see hook()) run before the rules: each gets the args list and may act on it (for
    example create the folder a pull would have produced) and return a reply, or None to let
    the next hook or the rules answer."""

    def __init__(self, rules: list[tuple[str, tuple[int, bytes | str, bytes | str]]] | None = None):
        self.calls: list[list[str]] = []
        self.rules = list(rules or [])
        self.hooks: list = []

    def on(self, needle: str, rc: int = 0, out: bytes | str = b"", err: bytes | str = b"") -> "FakeRunner":
        self.rules.append((needle, (rc, out, err)))
        return self

    def hook(self, fn) -> "FakeRunner":
        self.hooks.append(fn)
        return self

    def __call__(self, args: list[str], timeout: float = 120) -> tuple[int, bytes, bytes]:
        self.calls.append(list(args))
        for fn in self.hooks:
            reply = fn(list(args))
            if reply is not None:
                rc, out, err = reply
                return rc, _b(out), _b(err)
        line = " ".join(args)
        for needle, (rc, out, err) in self.rules:
            if needle in line:
                return rc, _b(out), _b(err)
        if "h3vr2save-modes" in line:
            # A working device answers the permission probe: 777 folders, 666 files, nothing left
            # unreadable. A test that wants the broken case registers its own .on() rule, which is
            # matched above.
            return 0, b"h3vr2save-modes 777 777 0\n", b""
        return 0, b"", b""

    def joined(self) -> list[str]:
        return [" ".join(c) for c in self.calls]


def _b(x: bytes | str) -> bytes:
    return x.encode() if isinstance(x, str) else x
