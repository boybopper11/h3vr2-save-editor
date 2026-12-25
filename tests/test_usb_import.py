import gzip
import pytest

from h3vr2save.devices.adb import list_devices
from h3vr2save.devices.mtp import import_profile
from h3vr2save.ui.troubleshooting import explain


@pytest.mark.parametrize("state,code", [("unauthorized", "ADB-01"), ("offline", "ADB-02"),
                                       ("no permissions", "ADB-03")])
def test_scan_preserves_issues(state, code):
    issues = []
    devices = list_devices(lambda args: (0, f"one {state}\ntwo device model:Quest".encode(), b""), issues)
    assert [d.serial for d in devices] == ["two"]
    assert explain("", issues[0]).startswith("[" + code + "]")


def test_local_denial_and_remote_denial():
    assert "FILE-01" in explain("Cannot read folder", "Profile0 to C:/Temp/Profile0: Permission denied")
    assert "SAVE-02" in explain("", "ADB was denied access to Profile 1")


def test_usb_import(tmp_path):
    source = tmp_path / "Profile2"
    base = source / "footlong.base"
    base.mkdir(parents=True)
    (base / "Economy.json.gz").write_bytes(gzip.compress(b'{"Data":{}}'))
    with pytest.raises(ValueError, match="Incomplete"):
        import_profile(source, tmp_path)
    assert list(tmp_path.iterdir()) == [source]
    (base / "Inventory.json.gz").write_bytes(gzip.compress(b'{"Data":{}}'))
    with pytest.raises(ValueError, match="Incomplete"):
        import_profile(source, tmp_path)
    (base / "FacilityRunHistory.json.gz").write_bytes(gzip.compress(b'{"Data":{}}'))
    (source / "extra").write_bytes(b"keep me")
    result = import_profile(source, tmp_path)
    assert result != source and (result / "extra").read_bytes() == b"keep me"
    assert (source / "extra").read_bytes() == b"keep me"
    with pytest.raises(ValueError):
        import_profile(source, source)


def test_interrupted_recovery_blocks_ordinary_writes():
    from fake_adb import FakeRunner
    from h3vr2save.devices.headset import Headset, AdbError
    token = "a" * 32
    prefix = ".Profile1.h3vr2save_recovery_"
    for resolved in (None, "", "restored", "rolled_back"):
        listing = prefix + "original_" + token
        if resolved is not None:
            listing += "\n" + prefix + "resolved_" + token
        runner = FakeRunner().on("pm list packages", 0, "package:com.rustltd.h3vr2").on("ls -a ", 0, listing)
        runner.on("cat ", 0, resolved or "")
        headset = Headset(runner, "FAKE123")
        if resolved:
            assert headset.orphaned_profiles() == []
        else:
            with pytest.raises(AdbError, match="Interrupted recovery"):
                headset.orphaned_profiles()
