import pytest

from h3vr2save.levels import HAS_LEVELS, MAX_LEVEL, level_for_xp, xp_for_level

# docs/research.md, Step 1 samples (the game's float32 path).
SAMPLES = [(0, 1), (249, 1), (250, 2), (1500, 4), (21382, 13), (22750, 14), (100000, 28)]


def test_constants():
    assert HAS_LEVELS is True
    assert MAX_LEVEL == 250


@pytest.mark.parametrize("xp,level", SAMPLES)
def test_samples(xp, level):
    assert level_for_xp(xp) == level


def test_thresholds():
    assert [xp_for_level(n) for n in (1, 2, 3, 4, 5, 10, 13, 14, 20)] == [
        0, 250, 750, 1500, 2500, 11250, 19500, 22750, 47500]


def test_levels_roundtrip():
    for n in range(1, MAX_LEVEL + 1):
        assert level_for_xp(xp_for_level(n)) == n
        if n > 1:
            assert level_for_xp(xp_for_level(n) - 1) == n - 1


def test_xp_below_one_is_level_one():
    assert level_for_xp(0) == 1


@pytest.mark.parametrize("bad", [-1, -21382])
def test_negative_xp_raises(bad):
    with pytest.raises(ValueError):
        level_for_xp(bad)


def test_xp_beyond_game_range_raises():
    # The game computes xp << 2 in int32; from 2**29 that wraps and the result is garbage.
    assert level_for_xp(2**29 - 1) > MAX_LEVEL
    with pytest.raises(ValueError):
        level_for_xp(2**29)


@pytest.mark.parametrize("bad", [True, 1.5, "10"])
def test_xp_must_be_int(bad):
    with pytest.raises(ValueError):
        level_for_xp(bad)


@pytest.mark.parametrize("bad", [0, -1, MAX_LEVEL + 1, True, 2.0])
def test_xp_for_level_range(bad):
    with pytest.raises(ValueError):
        xp_for_level(bad)


@pytest.mark.parametrize("xp,level", [
    (8_223_999, 257),        # threshold(257) - 1: exact math says 256, the game's float32 says 257
    (125 * 741 * 740, 740),  # threshold(741): exact math says 741, float32 says 740
])
def test_float32_path_not_double(xp, level):
    # These values tell the game's float32 arithmetic apart from plain double-precision math.
    assert level_for_xp(xp) == level
