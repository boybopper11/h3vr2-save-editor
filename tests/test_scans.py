"""WienRpedia scans (ScanData.json)."""
from pathlib import Path

import pytest

from h3vr2save.catalog import Catalog
from h3vr2save.model import scans as sc
from h3vr2save.model.profile import Profile

CATALOG = Path(__file__).parent / "fixtures" / "catalog_small.json"
S = "extref://footlong.base/Scannable/"


@pytest.fixture
def cat():
    return Catalog.load(CATALOG)


def test_get_scanned(fixture_profile):
    got = sc.get_scanned(Profile.load(fixture_profile))
    assert len(got) == 16 and got[0] == S + "Scannable_Facility_Extruder"


def test_set_scanned_keeps_order_drops_duplicates(fixture_profile):
    p = Profile.load(fixture_profile)
    sc.set_scanned(p, [S + "B", S + "A", S + "B"])
    assert sc.get_scanned(p) == [S + "B", S + "A"]
    assert p.data("ScanData") == {"ScannedScannables": [S + "B", S + "A"]}


@pytest.mark.parametrize("bad", ["abc", None, [""], [1]])
def test_set_scanned_rejects_bad_ids(fixture_profile, bad):
    p = Profile.load(fixture_profile)
    with pytest.raises(ValueError):
        sc.set_scanned(p, bad)
    assert p.dirty() == set()


def test_scan_all_adds_catalog_and_keeps_unknown(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    sc.set_scanned(p, [S + "Unknown_Thing", S + "Scannable_Facility_Extruder"])
    sc.scan_all(p, cat)
    got = sc.get_scanned(p)
    assert got[:2] == [S + "Unknown_Thing", S + "Scannable_Facility_Extruder"]
    assert set(got) == {S + "Unknown_Thing"} | {s.id for s in cat.scannables}
    assert len(got) == len(set(got))


def test_scan_all_on_fixture_is_stable(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    sc.scan_all(p, cat)
    first = sc.get_scanned(p)
    sc.scan_all(p, cat)
    assert sc.get_scanned(p) == first


def test_scan_all_keeps_odd_entries(fixture_profile, cat):
    p = Profile.load(fixture_profile)
    d = p.data("ScanData")
    d["ScannedScannables"] = [7, S + "X"]
    p.set_data("ScanData", d)
    sc.scan_all(p, cat)
    assert p.data("ScanData")["ScannedScannables"] == [7, S + "X"] + [s.id for s in cat.scannables]


def test_missing_scan_file(profile_copy, cat):
    (profile_copy / "footlong.base" / "ScanData.json.gz").unlink()
    p = Profile.load(profile_copy)
    assert sc.get_scanned(p) == []
    with pytest.raises(ValueError, match="no scan data"):
        sc.set_scanned(p, [S + "A"])
    with pytest.raises(ValueError, match="no scan data"):
        sc.scan_all(p, cat)


def test_get_set_round_trip_keeps_odd_entries(profile_copy):
    p = Profile.load(profile_copy)
    d = p.data("ScanData")
    d["ScannedScannables"] = [S + "A", 7, None, S + "B"]
    p.set_data("ScanData", d)
    p.write(profile_copy)
    p = Profile.load(profile_copy)
    sc.set_scanned(p, sc.get_scanned(p))
    assert p.data("ScanData")["ScannedScannables"] == [S + "A", 7, None, S + "B"]
    assert p.dirty() == set()
    sc.set_scanned(p, [S + "B", S + "C"])                 # A unchecked, C added; odd entries stay
    assert p.data("ScanData")["ScannedScannables"] == [S + "B", 7, None, S + "C"]
