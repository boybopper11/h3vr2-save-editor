"""The game's XP-to-level formula (docs/research.md, Step 1).

The level isn't stored; the game derives it from XP with single-precision float arithmetic.
Each step below is computed in double precision and then rounded to float32. For one + - * / or
sqrt of float32 operands that gives exactly the float32 result, because a double holds more than
twice the float32 mantissa plus two bits.
"""
from __future__ import annotations

import math
import struct

HAS_LEVELS = True
MAX_LEVEL = 250
# The game computes xp << 2 in int32. From 2**29 that wraps negative and the level is garbage.
XP_LIMIT = 2**29


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _check_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an integer")
    return value


def level_for_xp(xp: int) -> int:
    """GetLevelAndRemainder: floor(float32((sqrt(float32(xp*4) / 125 + 1) + 1) * 0.5))."""
    _check_int(xp, "XP")
    if xp < 0:
        raise ValueError("XP can't be negative")
    if xp >= XP_LIMIT:
        raise ValueError(f"XP must be below {XP_LIMIT}; the game's level formula overflows there")
    if xp < 1:
        return 1
    v = _f32(float(xp * 4))
    v = _f32(v / 125.0)
    v = _f32(v + 1.0)
    v = _f32(math.sqrt(v))
    v = _f32(v + 1.0)
    v = _f32(v * 0.5)
    return math.floor(v)


def xp_for_level(level: int) -> int:
    """GetTotalExperienceForLevel: the minimum XP for a level, 125 * L * (L - 1)."""
    _check_int(level, "level")
    if not 1 <= level <= MAX_LEVEL:
        raise ValueError(f"level must be between 1 and {MAX_LEVEL}")
    return 125 * level * (level - 1)
