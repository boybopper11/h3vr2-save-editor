"""Raw editing for the All files tab (model/rawedit.py): what is listed, what may change, and how."""
import pytest

from h3vr2save.catalog import EXCLUDED_ITEMS
from h3vr2save.model import rawedit
from h3vr2save.model.profile import Profile
from h3vr2save.model.rawedit import RawEditError, parse, set_value

GLOVES = next(iter(EXCLUDED_ITEMS))
FLAG = ("Flags", "extref://footlong.base/FacilityFlag/DefaultCosmeticsGranted")


@pytest.fixture
def p(profile_copy):
    return Profile.load(profile_copy)


def _first(p_, name, kind):
    return next(path for path, v in rawedit.leaves(p_.data(name)) if rawedit.kind(v) == kind)


def _get(data, path):
    for k in path:
        data = data[k]
    return data


# --- what is listed -------------------------------------------------------------------------------

def test_run_score_and_stats_files_are_never_listed(p):
    shown = rawedit.shown_files(p)
    assert len(shown) == len(p.names()) - 3
    assert not any(rawedit.hidden(n) for n in shown)
    assert "PlayerHubState" in shown  # "State" is not "Stats"


@pytest.mark.parametrize("name", ["DailyRunScores", "Leaderboard", "RunStats", "ScoreBoard",
                                  "PlayerStatistics"])
def test_files_a_newer_game_might_add_are_hidden_by_name(name):
    assert rawedit.hidden(name) and not rawedit.can_edit(name)


def test_only_files_the_editor_writes_are_editable(p):
    editable = {n for n in rawedit.shown_files(p) if rawedit.can_edit(n)}
    assert editable == {"Cosmetics", "Economy", "Experience", "Flags", "Inventory",
                        "PlayerHubState", "ScanData", "Stores", "VendOS"}


def test_read_only_and_hidden_files_are_refused(p):
    with pytest.raises(RawEditError, match="read-only"):
        set_value(p, "Settings", ("Settings", "turnMode"), 1)
    hidden = next(n for n in p.names() if rawedit.hidden(n))
    with pytest.raises(RawEditError, match="never changed"):
        set_value(p, hidden, ("x",), 1)
    assert p.dirty() == set()


def test_leaves_keep_real_paths(p):
    paths = dict(rawedit.leaves(p.data("Flags")))
    assert FLAG in paths  # a key with dots and slashes stays one key
    assert ("InventoryPages", 0, "gridSize", 0) in dict(rawedit.leaves(p.data("Inventory")))


# --- types ----------------------------------------------------------------------------------------

def test_true_false_stays_true_false():
    assert parse(False, " TRUE ") is True
    with pytest.raises(RawEditError, match="true or false"):
        parse(True, "1")


def test_whole_numbers_stay_whole():
    assert parse(5, "1,250") == 1250 and parse(5, "-3") == -3
    for bad in ("1.5", "lots", "", str(2**63)):
        with pytest.raises(RawEditError):
            parse(5, bad)


def test_numbers_stay_numbers():
    assert parse(1.0, "2") == 2.0 and isinstance(parse(1.0, "2"), float)
    for bad in ("nan", "inf", "x"):
        with pytest.raises(RawEditError):
            parse(1.0, bad)


def test_text_is_kept_as_typed_and_null_stays_null():
    assert parse("a", "  spaced  ") == "  spaced  "
    with pytest.raises(RawEditError, match="null"):
        parse(None, "1")


def test_a_value_must_keep_its_kind(p):
    with pytest.raises(RawEditError, match="whole number"):
        set_value(p, "Economy", ("Money",), "lots")


def test_paths_that_are_gone_are_refused(p):
    with pytest.raises(RawEditError, match="no longer"):
        set_value(p, "Economy", ("Nope",), 1)
    with pytest.raises(RawEditError, match="single values"):
        set_value(p, "Inventory", ("InventoryPages",), 1)


def test_an_edit_saves_and_loads_back(p, profile_copy):
    set_value(p, "Flags", FLAG, 2)  # a key with "://" and "." in it
    assert p.dirty() == {"Flags"}
    p.write(profile_copy)
    assert _get(Profile.load(profile_copy).data("Flags"), FLAG) == 2


def test_unchanged_value_changes_nothing(p):
    set_value(p, "Economy", ("Money",), p.data("Economy")["Money"])
    assert p.dirty() == set()


# --- the paid preorder gloves ---------------------------------------------------------------------

@pytest.mark.parametrize("text", [GLOVES, GLOVES.lower(), "x " + GLOVES.rsplit("/", 1)[-1] + " y",
                                  GLOVES.rsplit("/", 1)[-1].upper()])
def test_the_preorder_gloves_can_never_be_typed_in(p, text):
    path = _first(p, "Cosmetics", "text")
    with pytest.raises(RawEditError, match="preorder gloves"):
        set_value(p, "Cosmetics", path, text)
    assert p.dirty() == set()


def test_a_file_that_already_holds_them_can_still_be_edited_or_cleaned(p):
    path = _first(p, "Inventory", "text")
    d = p.data("Inventory")
    parent = d
    for k in path[:-1]:
        parent = parent[k]
    parent[path[-1]] = GLOVES  # as if the save already held them
    p._parsed["Inventory"]["Data"] = d
    other = ("InventoryPages", 0, "gridSize", 0)
    set_value(p, "Inventory", other, _get(d, other) + 1)  # another value: fine
    set_value(p, "Inventory", path, "extref://footlong.base/Item/Gloves_Tactical_1")  # removing
    assert GLOVES not in str(p.data("Inventory"))
