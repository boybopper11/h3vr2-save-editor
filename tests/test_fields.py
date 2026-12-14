import codecs
import gzip
import json
import re
from pathlib import Path

import pytest

from h3vr2save.model import guards
from h3vr2save.model.fields import (
    INT_MAX,
    Economy,
    get_economy,
    get_flags,
    get_level,
    get_unlocks,
    not_in_catalog,
    get_xp,
    set_economy,
    set_flag,
    set_unlocks,
    set_xp,
)
from h3vr2save.levels import XP_LIMIT
from h3vr2save.catalog import Catalog
from h3vr2save.model.profile import Profile

METER = "extref://footlong.base/FacilityFlag/BaseUpgrade/MeatCapacity"
SRC = Path(__file__).parent.parent / "src" / "h3vr2save"
SHIPPED = Path(__file__).parent.parent / "catalog"
UNKNOWN_ID = "extref://footlong.base/Item/Definitely_Not_A_Real_Item"
PREORDER_GLOVE = "extref://footlong.base/Item/Gloves_SausageLeather_Preorder"


@pytest.fixture
def p(fixture_profile):
    return Profile.load(fixture_profile)


def test_economy_roundtrip(p):
    set_economy(p, Economy(1, 2, 3, 4))
    assert p.data("Economy") == {"Money": 1, "Meat": 2, "Metal": 3, "Mustard": 4}
    assert get_economy(p) == Economy(1, 2, 3, 4)
    assert p.dirty() == {"Economy"}


def test_economy_keeps_unknown_fields(p):
    d = p.data("Economy")
    d["Gems"] = 9
    p.set_data("Economy", d)
    set_economy(p, Economy(1, 2, 3, 4))
    assert p.data("Economy")["Gems"] == 9


@pytest.mark.parametrize("bad", [-1, INT_MAX + 1])
@pytest.mark.parametrize("field", ["money", "meat", "metal", "mustard"])
def test_economy_rejects_out_of_range(p, bad, field):
    e = Economy(0, 0, 0, 0)
    setattr(e, field, bad)
    with pytest.raises(ValueError):
        set_economy(p, e)
    assert p.dirty() == set()


def test_noop_edits_stay_clean(p):
    set_economy(p, get_economy(p))
    set_xp(p, get_xp(p))
    set_unlocks(p, get_unlocks(p))
    set_flag(p, METER, get_flags(p)[METER])
    assert p.dirty() == set()


def test_rejects_bad_ids_and_keys(p):
    for bad in ([""], [1], [None]):
        with pytest.raises(ValueError):
            set_unlocks(p, bad)
    for key in ("", None, 3):
        with pytest.raises(ValueError):
            set_flag(p, key, 1)
    assert p.dirty() == set()


def test_economy_accepts_bounds(p):
    set_economy(p, Economy(0, INT_MAX, 0, INT_MAX))
    assert get_economy(p).meat == INT_MAX


def test_numbers_must_be_ints(p):
    with pytest.raises(ValueError):
        set_xp(p, True)
    with pytest.raises(ValueError):
        set_xp(p, 1.5)
    with pytest.raises(ValueError):
        set_flag(p, METER, "3")


def test_xp(p):
    assert get_xp(p) == 21382
    set_xp(p, 99999)
    assert "Experience" in p.dirty()
    assert get_xp(p) == 99999
    for bad in (-1, INT_MAX + 1):
        with pytest.raises(ValueError):
            set_xp(p, bad)


def test_xp_capped_below_game_overflow(p):
    # The game computes xp << 2 in int32; from XP_LIMIT (2**29) the level is garbage.
    set_xp(p, XP_LIMIT - 1)
    assert get_xp(p) == XP_LIMIT - 1
    for bad in (XP_LIMIT, 1_000_000_000, INT_MAX):
        with pytest.raises(ValueError):
            set_xp(p, bad)
    assert get_xp(p) == XP_LIMIT - 1


def test_get_level(p):
    assert get_level(p) == 13  # fixture XP 21382


@pytest.mark.parametrize("raw", [XP_LIMIT, INT_MAX, -5])
def test_get_level_out_of_range_save_does_not_raise(p, raw):
    # A save written by something else can hold XP the game can't turn into a level.
    d = p.data("Experience")
    d["Experience"] = raw
    p.set_data("Experience", d)
    assert get_xp(p) == raw
    assert get_level(p) is None


def test_unlocks(p):
    existing = get_unlocks(p)
    assert len(existing) == 5
    assert existing[0] == "extref://footlong.base/Grenade_TechCryo"
    set_unlocks(p, existing + ["extref://footlong.base/G17Gen3", existing[0]])
    got = get_unlocks(p)
    assert len(got) == 6
    assert got == existing + ["extref://footlong.base/G17Gen3"]
    assert "VendOS" in p.dirty()


def test_flags(p):
    assert get_flags(p)[METER] == 3
    set_flag(p, METER, 0)
    assert get_flags(p)[METER] == 0  # 0 is stored; the key is never deleted
    set_flag(p, METER, 7)
    assert get_flags(p)[METER] == 7
    with pytest.raises(ValueError):
        set_flag(p, METER, -1)
    with pytest.raises(ValueError):
        set_flag(p, METER, INT_MAX + 1)


def test_run_in_progress_false_on_fixture(p):
    assert guards.run_in_progress(p) is False


def test_run_in_progress_true(profile_copy):
    f = profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz"
    obj = json.loads(gzip.decompress(f.read_bytes()))
    obj["Data"]["run"] = {}
    f.write_bytes(gzip.compress(json.dumps(obj).encode()))
    assert guards.run_in_progress(Profile.load(profile_copy)) is True


def _set_run_data(profile_copy, data):
    f = profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz"
    obj = json.loads(gzip.decompress(f.read_bytes()))
    obj["Data"] = data
    f.write_bytes(gzip.compress(json.dumps(obj).encode()))
    return Profile.load(profile_copy)


@pytest.mark.parametrize("data", [{}, {"Run": None}, {"current": {}}, [], "x", None])
def test_run_in_progress_fails_closed_on_unknown_shape(profile_copy, data):
    assert guards.run_in_progress(_set_run_data(profile_copy, data)) is True


def test_run_in_progress_false_only_for_explicit_null(profile_copy):
    assert guards.run_in_progress(_set_run_data(profile_copy, {"run": None})) is False


def test_no_score_code():
    banned = re.compile(r"""PlayStats|["']score["']""")
    files = list(SRC.rglob("*.py"))
    assert any(f.name == "guards.py" for f in files), "SRC matched nothing"
    for path in files:
        rel = path.relative_to(SRC).as_posix()
        text = path.read_text(encoding="utf-8")
        if rel != "backups/copier.py":
            m = banned.search(text)
            assert not m, f"{rel}: {m.group(0)!r}"
        if rel != "model/guards.py":
            assert "FacilityRunInProgress" not in text, rel
            assert "FacilityRunHistory" not in text, rel


def _write_raw_run_file(profile_copy, blob):
    (profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz").write_bytes(blob)
    return Profile.load(profile_copy)


def test_run_in_progress_true_on_truncated_gzip(profile_copy):
    f = profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz"
    blob = f.read_bytes()
    assert guards.run_in_progress(_write_raw_run_file(profile_copy, blob[: len(blob) // 2])) is True


def test_run_in_progress_true_on_corrupt_deflate(profile_copy):
    blob = gzip.compress(b'{"Data":{"run":null}}')
    bad = blob[:12] + bytes(b ^ 0xFF for b in blob[12:-8]) + blob[-8:]
    assert guards.run_in_progress(_write_raw_run_file(profile_copy, bad)) is True


@pytest.mark.parametrize("env", [[], 5, "x", None])
def test_run_in_progress_true_on_non_object_envelope(profile_copy, env):
    blob = gzip.compress(json.dumps(env).encode())
    assert guards.run_in_progress(_write_raw_run_file(profile_copy, blob)) is True


def test_run_state_is_unknown_unless_the_run_can_be_read(profile_copy):
    """Used by restore: only a readable lowercase "run" counts as known; anything else
    (damaged gzip, plain JSON, an unrecognised shape) is "unknown"."""
    f = profile_copy / "footlong.base" / "FacilityRunInProgress.json.gz"
    assert guards.run_state(_set_run_data(profile_copy, {"run": None})) == "none"
    assert guards.run_state(_set_run_data(profile_copy, {"run": {}})) == "run"
    for data in [{}, {"Run": None}, {"Run": {"x": 1}}, [], "x", None]:
        assert guards.run_state(_set_run_data(profile_copy, data)) == "unknown", data
    plain = gzip.decompress(f.read_bytes())
    assert guards.run_state(_write_raw_run_file(profile_copy, plain)) == "unknown"
    bom = gzip.compress(codecs.BOM_UTF8 + plain)
    assert guards.run_state(_write_raw_run_file(profile_copy, bom)) == "unknown"
    blob = f.read_bytes()
    assert guards.run_state(_write_raw_run_file(profile_copy, blob[:10])) == "unknown"


def test_no_fail_open_run_helper_is_left():
    assert not hasattr(guards, "run_known_in_progress")


def test_set_unlocks_rejects_bare_string(p):
    with pytest.raises(ValueError):
        set_unlocks(p, "extref://footlong.base/G17Gen3")
    assert p.dirty() == set()


@pytest.fixture(scope="module")
def catalog():
    return Catalog.load(SHIPPED / "20261203O.json")


def test_set_unlocks_accepts_an_id_no_catalog_knows(p):
    """A mod's own item, or one a newer game build added, must go in: the catalog cannot tell it
    from a typo, so unknown ids are never refused."""
    assert set_unlocks(p, get_unlocks(p) + [UNKNOWN_ID]) == []
    assert UNKNOWN_ID in get_unlocks(p)


def test_not_in_catalog_reports_what_the_build_has_no_data_for(p, catalog):
    ids = get_unlocks(p) + [UNKNOWN_ID]
    assert not_in_catalog(ids, catalog) == [UNKNOWN_ID]


def test_set_unlocks_never_grants_a_preorder_glove(p):
    refused = set_unlocks(p, get_unlocks(p) + [PREORDER_GLOVE])
    assert refused == [PREORDER_GLOVE]
    assert PREORDER_GLOVE not in get_unlocks(p)


def test_set_unlocks_keeps_a_preorder_glove_the_save_already_had(p):
    """Refusing means not adding it; an entry the game wrote itself is never removed."""
    set_unlocks(p, get_unlocks(p) + [PREORDER_GLOVE])
    d = p.data("VendOS")
    d["UploadedItems"] = list(d["UploadedItems"]) + [PREORDER_GLOVE]
    p.set_data("VendOS", d)
    assert set_unlocks(p, get_unlocks(p)) == []
    assert PREORDER_GLOVE in get_unlocks(p)


def test_edit_then_revert_stays_clean(p):
    orig = get_economy(p)
    set_economy(p, Economy(1, 2, 3, 4))
    assert p.dirty() == {"Economy"}
    set_economy(p, orig)
    assert p.dirty() == set()


def test_set_economy_value_touches_one_field(p):
    from h3vr2save.model.fields import set_economy_value
    d = p.data("Economy")
    d["Money"] = -5
    p.set_data("Economy", d)
    set_economy_value(p, "meat", 9)
    after = p.data("Economy")
    assert after["Money"] == -5 and after["Meat"] == 9
    with pytest.raises(ValueError):
        set_economy_value(p, "meat", -1)
    with pytest.raises(ValueError):
        set_economy_value(p, "bogus", 1)


def test_run_state_values(profile_copy):
    base = profile_copy / "footlong.base"
    assert guards.run_state(Profile.load(profile_copy)) == "none"
    (base / "FacilityRunInProgress.json.gz").unlink()
    q = Profile.load(profile_copy)  # absent run file, history present: a completed run
    assert guards.run_state(q) == "none" and guards.run_in_progress(q) is False
    (base / "FacilityRunHistory.json.gz").unlink()
    q = Profile.load(profile_copy)  # neither: never ran
    assert guards.run_state(q) == "never_run" and guards.run_in_progress(q) is True


def test_run_state_present_run_and_unreadable(profile_copy):
    assert guards.run_state(_set_run_data(profile_copy, {"run": {}})) == "run"
    assert guards.run_state(_set_run_data(profile_copy, {})) == "unknown"
    base = profile_copy / "footlong.base"
    (base / "FacilityRunInProgress.json.gz").write_bytes(b"junk")
    assert guards.run_state(Profile.load(profile_copy)) == "unknown"
    (base / "FacilityRunHistory.json.gz").unlink()  # a present run file wins over a missing history
    assert guards.run_state(Profile.load(profile_copy)) == "unknown"


def test_guards_only_checks_history_name_membership():
    """guards.py may use the run-history name only on the left of an `in` test (against
    p.names()): the file is never opened, read or parsed."""
    import ast
    tree = ast.parse((SRC / "model" / "guards.py").read_text(encoding="utf-8"))
    hist_vars, defs = set(), set()
    for n in tree.body:
        if (isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                and isinstance(n.value.value, str) and "FacilityRunHistory" in n.value.value):
            hist_vars.update(t.id for t in n.targets)
            defs.add(id(n.value))
    ok = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)):
            if "_HISTORY" in ast.unparse(n.left) or "FacilityRunHistory" in ast.unparse(n.left):
                assert "names" in ast.unparse(n.comparators[0])
                ok.add(id(n.left))
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id in hist_vars and isinstance(n.ctx, ast.Load):
            assert id(n) in ok, f"history name used outside a membership check (line {n.lineno})"
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "FacilityRunHistory" in n.value:
            assert id(n) in ok or id(n) in defs, f"line {n.lineno}"
