import io
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from fake_adb import FakeRunner
from h3vr2save.devices import adb, headset
from h3vr2save.devices.adb import Device, find_adb, list_devices, subprocess_runner
from h3vr2save.devices.headset import PACKAGE, STAGE, AdbError, Headset

SERIAL = "1WMHHTEST00001"
SAVES = f"/sdcard/Android/data/{PACKAGE}/files/SaveData"
DEVICES_OUT = (
    "List of devices attached\n"
    f"{SERIAL}         device product:eureka model:Quest_3 device:eureka transport_id:1\n"
    "ABC123           unauthorized transport_id:2\n"
    "DEF456           offline transport_id:3\n"
    "\n"
)


def test_list_devices_parses_model():
    run = FakeRunner().on("devices -l", out=DEVICES_OUT)
    assert list_devices(run) == [Device(SERIAL, "Quest_3")]
    assert run.calls == [["devices", "-l"]]


def test_list_devices_without_model_falls_back_to_serial():
    run = FakeRunner().on("devices", out="List of devices attached\nXYZ  device usb:1-1\n")
    assert list_devices(run) == [Device("XYZ", "XYZ")]


def test_list_devices_failure_is_empty():
    assert list_devices(FakeRunner().on("devices", rc=1, err="boom")) == []


def test_every_call_has_serial(tmp_path):
    run = (_PullRunner()
           .on("dumpsys", out="    versionName=20261119E\n")
           .on("pm path", out=f"package:/data/app/{PACKAGE}/base.apk\n")
           .on("pidof", out="8756\n")
           .on("ls ", out="Profile0\nProfile2\n")
           .on("md5sum", out="abc  ./footlong.base/Economy.json.gz\n"))
    h = Headset(run, SERIAL)
    h.game_version(), h.game_installed(), h.is_game_running(), h.profiles(), h.remote_md5s(0)
    h.pull_profile(0, tmp_path / "pulled")
    h.push_profile(_profile_src(tmp_path), 0)
    assert len(run.calls) >= 8
    assert all(c[:2] == ["-s", SERIAL] for c in run.calls), run.calls


def _dev(run):
    """The calls a test is about: everything except the one lookup of the game's package name."""
    return [c for c in run.calls if "pm list packages" not in " ".join(c)]


class _PullRunner(FakeRunner):
    """FakeRunner whose `adb pull` creates the pulled folder, like the real thing."""

    def __call__(self, args, timeout=120):
        if "pull" in args:
            (Path(args[-1]) / Path(args[-2]).name / "footlong.base").mkdir(parents=True, exist_ok=True)
        return super().__call__(args, timeout)


def _profile_src(tmp_path, name="Profile0"):
    src = tmp_path / name
    (src / "footlong.base").mkdir(parents=True)
    (src / "footlong.base" / "Economy.json.gz").write_bytes(b"x")
    return src


def test_runner_passes_args_as_list(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, b"out", b"err")

    monkeypatch.setattr(subprocess, "run", fake_run)
    adb_path = Path("C:/Android/platform-tools/adb.exe")
    rc, out, err = subprocess_runner(adb_path)(["-s", SERIAL, "shell", "ls /a b"], timeout=5)
    assert (rc, out, err) == (0, b"out", b"err")
    assert isinstance(seen["cmd"], list)
    assert seen["cmd"] == [str(adb_path), "-s", SERIAL, "shell", "ls /a b"]
    assert seen["kw"]["shell"] is False
    assert seen["kw"]["timeout"] == 5


def test_runner_timeout_and_missing_binary(monkeypatch):
    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", boom)
    rc, _, err = subprocess_runner(Path("adb"))(["devices"], timeout=1)
    assert rc != 0 and b"timed out" in err

    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(subprocess, "run", missing)
    rc, _, err = subprocess_runner(Path("adb"))(["devices"])
    assert rc != 0 and err


def test_is_game_running():
    assert Headset(FakeRunner().on("pidof", out="8756\n"), SERIAL).is_game_running() is True
    run = FakeRunner().on("pidof", rc=1, out="")
    assert Headset(run, SERIAL).is_game_running() is False
    assert not any("ps -A" in j for j in run.joined())  # a clean "not running" needs no fallback
    ps = f"USER PID NAME\nu0_a1 123 456 ... {PACKAGE}\n"
    run = FakeRunner().on("pidof", rc=127, err="/system/bin/sh: pidof: not found").on("ps -A", out=ps)
    assert Headset(run, SERIAL).is_game_running() is True  # pidof missing -> ps -A text
    run = FakeRunner().on("pidof", rc=127, err="/system/bin/sh: pidof: not found").on("ps -A", out="USER PID NAME\n")
    assert Headset(run, SERIAL).is_game_running() is False


def test_is_game_running_ps_fallback():
    ps_yes = f"USER PID NAME\nu0_a1 123 456 ... {PACKAGE}\nu0_a2 5 6 ... com.other\n"
    run = FakeRunner().on("pidof", rc=127, out="/system/bin/sh: pidof: not found").on("ps -A", out=ps_yes)
    assert Headset(run, SERIAL).is_game_running() is True
    ps_no = "USER PID NAME\nu0_a2 5 6 ... com.other\nu0_a3 7 8 ... " + PACKAGE + ".helper\n"
    run = FakeRunner().on("pidof", out="pidof: not found").on("ps -A", out=ps_no)
    assert Headset(run, SERIAL).is_game_running() is False


@pytest.mark.parametrize("rc,out,err", [
    (1, "", "error: device offline"),
    (1, "", "error: device unauthorized."),
    (124, "", "timed out after 120s"),
    (255, "", "error: closed"),
    (1, "", "error: device 'ABC' not found"),
    (127, "", "cannot run adb: [Errno 2] No such file or directory"),
])
def test_is_game_running_raises_when_it_cannot_check(rc, out, err):
    run = FakeRunner().on("pidof", rc=rc, out=out, err=err)
    with pytest.raises(AdbError):
        Headset(run, SERIAL).is_game_running()
    assert not any("ps -A" in j for j in run.joined())  # adb's own errors are not "pidof missing"


def test_is_game_running_ps_failure_raises():
    run = FakeRunner().on("pidof", rc=127, err="pidof: not found").on("ps -A", rc=1, err="error: closed")
    with pytest.raises(AdbError):
        Headset(run, SERIAL).is_game_running()


def test_game_version_and_installed():
    run = FakeRunner().on("dumpsys", out="    versionName=20261119E\n")
    assert Headset(run, SERIAL).game_version() == "20261119E"
    assert Headset(FakeRunner().on("dumpsys", out=""), SERIAL).game_version() is None
    run = FakeRunner().on("pm path", out="package:/data/app/x/base.apk\n")
    assert Headset(run, SERIAL).game_installed() is True
    assert Headset(FakeRunner().on("pm path", rc=1), SERIAL).game_installed() is False


def test_profiles():
    run = FakeRunner().on("ls ", out="Profile0\nProfile2\n")
    assert Headset(run, SERIAL).profiles() == [0, 2]
    assert SAVES in _dev(run)[0][-1]
    run = FakeRunner().on("ls ", out="Profile10\r\nProfile2\r\nreadme.txt\r\nProfileX\r\n")
    assert Headset(run, SERIAL).profiles() == [2, 10]
    run = FakeRunner().on("ls ", rc=1, err="ls: /sdcard/x: No such file or directory")
    assert Headset(run, SERIAL).profiles() == []  # no SaveData folder yet


@pytest.mark.parametrize("rc,err", [(1, "error: device offline"), (124, "adb timed out after 120s"),
                                    (1, "error: device unauthorized."),
                                    (127, "cannot run adb: [Errno 2] No such file or directory"),
                                    (1, "error: no such file or directory")])
def test_profiles_adb_failure_raises(rc, err):
    with pytest.raises(AdbError):
        Headset(FakeRunner().on("ls ", rc=rc, err=err), SERIAL).profiles()


def test_remote_md5s():
    out = ("d41d8cd98f00b204e9800998ecf8427e  ./footlong.base/Economy.json.gz\n"
           "0cc175b9c0f1b6a831c399e269772661  ./footlong.base/sub dir/Inventory.json.gz\n")
    run = FakeRunner().on("md5sum", out=out)
    assert Headset(run, SERIAL).remote_md5s(1) == {
        "footlong.base/Economy.json.gz": "d41d8cd98f00b204e9800998ecf8427e",
        "footlong.base/sub dir/Inventory.json.gz": "0cc175b9c0f1b6a831c399e269772661"}
    assert f"{SAVES}/Profile1" in " ".join(_dev(run)[0])


def test_pull_profile(tmp_path):
    run = _PullRunner()
    dest = tmp_path / "CLAUDE CODE PROJECTS"
    got = Headset(run, SERIAL).pull_profile(2, dest)
    assert got == dest / "Profile2" and (got / "footlong.base").is_dir()
    assert len(_dev(run)) == 1 and _dev(run)[0][:4] == ["-s", SERIAL, "pull", f"{SAVES}/Profile2"]
    assert _dev(run)[0][4] != str(dest)  # pulls into a fresh temp folder, then moves it
    assert sorted(p.name for p in dest.iterdir()) == ["Profile2"]  # temp folder is gone
    with pytest.raises(AdbError):
        Headset(FakeRunner().on("pull", rc=1, err="remote object does not exist"), SERIAL
                ).pull_profile(3, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["CLAUDE CODE PROJECTS"]


def _flaky_replace(monkeypatch, failures):
    """Make os.replace in headset raise PermissionError `failures` times, then work."""
    calls, sleeps = [], []
    real = headset.os.replace

    def replace(src, dst):
        calls.append((src, dst))
        if len(calls) <= failures:
            raise PermissionError(13, "Access is denied", str(src))
        return real(src, dst)

    monkeypatch.setattr(headset.os, "replace", replace)
    monkeypatch.setattr(headset.time, "sleep", sleeps.append)
    return calls, sleeps


def test_pull_profile_retries_locked_rename(tmp_path, monkeypatch):
    calls, sleeps = _flaky_replace(monkeypatch, failures=2)
    got = Headset(_PullRunner(), SERIAL).pull_profile(2, tmp_path)
    assert got == tmp_path / "Profile2" and (got / "footlong.base").is_dir()
    assert len(calls) == 3 and sleeps == [0.1, 0.1]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Profile2"]


def test_pull_profile_gives_up_on_locked_rename(tmp_path, monkeypatch):
    calls, sleeps = _flaky_replace(monkeypatch, failures=99)
    with pytest.raises(PermissionError):
        Headset(_PullRunner(), SERIAL).pull_profile(2, tmp_path)
    assert len(calls) == 5 and sleeps == [0.1] * 4
    assert list(tmp_path.iterdir()) == []  # temp folder removed, nothing moved into place


def test_pull_profile_refuses_existing_destination(tmp_path):
    existing = tmp_path / "Profile2"
    existing.mkdir()
    (existing / "FacilityRunInProgress").write_bytes(b"stale")
    run = _PullRunner()
    with pytest.raises(AdbError):
        Headset(run, SERIAL).pull_profile(2, tmp_path)
    assert run.calls == []  # never merges into old files
    assert (existing / "FacilityRunInProgress").read_bytes() == b"stale"


def test_push_uses_staging(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner()
    Headset(run, SERIAL).push_profile(src, 0)
    j = run.joined()
    assert STAGE == "/data/local/tmp/h3vr2save_stage"
    push_i = next(i for i, c in enumerate(run.calls) if "push" in c)
    assert run.calls[push_i][-2:] == [str(src), STAGE + "/"]
    cp_i = next(i for i, c in enumerate(j) if "shell" in c and "cp -r" in c)
    assert cp_i > push_i
    assert f"cp -r {STAGE}/Profile0/. " in j[cp_i]  # copies from the staged folder
    assert any(f"rm -rf {SAVES}/.Profile0.h3vr2save_old {STAGE}" in c for c in j[cp_i + 1:])  # cleaned after swap
    # Nothing is pushed straight into Android/data.
    assert not any("push" in c and "Android/data" in c for c in j)


def test_push_replaces_via_sibling_folder_and_never_deletes_early(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner()
    Headset(run, SERIAL).push_profile(src, 0)
    j = run.joined()
    target, fresh = f"{SAVES}/Profile0", f"{SAVES}/.Profile0.h3vr2save_new"
    old = f"{SAVES}/.Profile0.h3vr2save_old"
    cp_i = next(i for i, c in enumerate(j) if "cp -r" in c)
    assert f"cp -r {STAGE}/Profile0/. {fresh}/" in j[cp_i]
    assert j[cp_i].startswith(f"-s {SERIAL} shell [ -d {STAGE}/Profile0 ]")  # staged copy verified first
    assert f"rm -rf {target}" not in j[cp_i]  # copy step never touches the live profile
    swap = next(c for c in j[cp_i + 1:] if f"mv {fresh} {target}" in c)
    assert swap.index(f"mv {target} {old}") < swap.index(f"mv {fresh} {target}") < swap.rindex("rm -rf")
    assert not any(f"rm -rf {target}" in c for c in j)  # the live profile is renamed aside, never deleted


def test_push_missing_staged_folder_keeps_live_profile(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner().on("[ -d", rc=1)  # staged folder absent on the device
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(src, 0)
    assert not any(f"rm -rf {SAVES}/Profile0" in c or "mv " in c for c in run.joined())


def test_push_makes_the_copy_readable_by_the_game_before_swapping(tmp_path):
    """A tree copied in with cp -r is 660/770 owned by the shell user; the game runs as its own uid
    and then cannot open the profile, so the save vanishes from its slot. Measured on a Quest 3."""
    src = _profile_src(tmp_path)
    run = FakeRunner()
    Headset(run, SERIAL).push_profile(src, 0)
    j = run.joined()
    fresh = f"{SAVES}/.Profile0.h3vr2save_new"
    modes_i = next(i for i, c in enumerate(j) if "chmod -R a+rwX" in c)
    assert fresh in j[modes_i]
    assert "chgrp" in j[modes_i]  # best effort: the parent folder's group, when allowed
    swap_i = next(i for i, c in enumerate(j) if f"mv {fresh} {SAVES}/Profile0" in c)
    assert modes_i < swap_i  # widened before it goes live, never after


def test_push_refuses_to_swap_in_a_copy_the_game_could_not_read(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner().on("chmod -R a+rwX", out="h3vr2save-modes 770 770 0\n")
    with pytest.raises(AdbError) as e:
        Headset(run, SERIAL).push_profile(src, 0)
    assert "not readable by the game" in str(e.value)
    j = run.joined()
    assert not any(f"mv {SAVES}/.Profile0.h3vr2save_new {SAVES}/Profile0" in c for c in j)
    assert any(f"rm -rf {STAGE}" in c for c in j)  # the refused copy is cleaned up


def test_push_refuses_a_copy_that_is_only_half_readable(tmp_path):
    """The folder modes can look right while entries deeper in the tree were not widened; a profile
    the game can only half read is as bad as one it cannot open."""
    src = _profile_src(tmp_path)
    run = FakeRunner().on("chmod -R a+rwX", out="h3vr2save-modes 777 777 3\n")
    with pytest.raises(AdbError) as e:
        Headset(run, SERIAL).push_profile(src, 0)
    assert "still not readable" in str(e.value)
    assert not any(f"mv {SAVES}/.Profile0.h3vr2save_new {SAVES}/Profile0" in c for c in run.joined())


def test_push_cp_failure_keeps_live_profile_and_cleans_up(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner().on("cp -r", rc=1, err="No space")
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(src, 0)
    assert not any(f"rm -rf {SAVES}/Profile0" in c or "mv " in c for c in run.joined())
    last = run.joined()[-1]
    assert STAGE in last and ".Profile0.h3vr2save_new" in last and "rm -rf" in last


def test_push_swap_failure_keeps_staging(tmp_path):
    src = _profile_src(tmp_path)
    run = (FakeRunner().on("h3vr2save-state", out="h3vr2save-state 101\n")
           .on("mv ", rc=headset.SWAP_UNCHANGED, err="Device or resource busy"))
    with pytest.raises(AdbError, match="left in place") as e:
        Headset(run, SERIAL).push_profile(src, 0)
    assert "remain" in str(e.value)
    joined = run.joined()
    swap_i = max(i for i, c in enumerate(joined) if "mv " in c)
    # Only the read-only state probe ran after the failed swap: staging is not deleted.
    assert all("rm -rf" not in c and "h3vr2save-state" in c for c in joined[swap_i + 1:])


OLD0 = f"{SAVES}/.Profile0.h3vr2save_old"


@pytest.mark.parametrize("rc,err,probe,must,must_not", [
    # rollback failed: the profile is only at .old
    (headset.SWAP_ROLLBACK_FAILED, "mv: busy", (0, "h3vr2save-state 011\n"),
     [OLD0, "NOT in place", "Do not launch"], ["left in place"]),
    # adb dropped mid-swap and the probe cannot reach the device either
    (1, "error: device offline", (1, "error: device offline"),
     ["unknown", OLD0, f"{SAVES}/Profile0"], ["left in place"]),
    # timeout after `mv target old` ran: probe finds the profile only at .old
    (124, "adb timed out after 120s", (0, "h3vr2save-state 011\n"),
     [OLD0, "NOT in place"], ["left in place"]),
    # the probe answers with nothing recognisable: unknown, not "left in place"
    (124, "adb timed out", (0, ""), ["unknown", OLD0], ["left in place"]),
    # probe fails: fall back on the script's own exit codes, which are known
    (headset.SWAP_ROLLBACK_FAILED, "mv: busy", (1, "error: closed"),
     [OLD0, "NOT in place", "Do not launch"], ["left in place", "unknown"]),
    (headset.SWAP_UNCHANGED, "mv: busy", (1, "error: closed"),
     ["left in place", "Nothing was changed"], ["unknown"]),
    # first push to a profile number that did not exist, rename refused
    (headset.SWAP_UNCHANGED, "mv: busy", (0, "h3vr2save-state 001\n"),
     ["did not exist", "Nothing was changed"], ["Unexpected", "unknown"]),
    # interrupted after the new copy went in: say so, and name the leftover .old
    (1, "error: closed", (0, "h3vr2save-state 110\n"),
     ["probably moved in", OLD0], ["left in place"]),
])
def test_push_swap_failure_reports_real_state(tmp_path, rc, err, probe, must, must_not):
    src = _profile_src(tmp_path)
    run = (FakeRunner().on("h3vr2save-state", rc=probe[0], out=probe[1] if probe[0] == 0 else "",
                           err="" if probe[0] == 0 else probe[1])
           .on("mv ", rc=rc, err=err))
    with pytest.raises(AdbError) as e:
        Headset(run, SERIAL).push_profile(src, 0)
    msg = str(e.value)
    for text in must:
        assert text in msg, msg
    for text in must_not:
        assert text not in msg, msg


def test_push_refuses_when_orphaned_old_profile_exists(tmp_path):
    """An interrupted swap left the real profile at .old; nothing may be pushed or deleted."""
    src = _profile_src(tmp_path)
    run = FakeRunner().on("ls -a", out=".\n..\nProfile0\n.Profile0.h3vr2save_old\n")
    with pytest.raises(AdbError, match=r"\.Profile0\.h3vr2save_old"):
        Headset(run, SERIAL).push_profile(src, 0)
    assert not any("push" in c or "mv " in c or "rm " in c for c in run.joined())
    assert len(_dev(run)) == 1


def test_push_refuses_when_swap_script_finds_orphan(tmp_path):
    """The .old appears between the pre-check and the swap: the script's own guard refuses."""
    src = _profile_src(tmp_path)
    run = FakeRunner().on("mv ", rc=headset.SWAP_ORPHAN)
    with pytest.raises(AdbError, match=r"\.Profile0\.h3vr2save_old exists"):
        Headset(run, SERIAL).push_profile(src, 0)


def test_orphaned_profiles(tmp_path):
    run = FakeRunner().on("ls -a", out=".\r\n..\r\nProfile0\r\n.Profile3.h3vr2save_old\r\n"
                                        ".Profile0.h3vr2save_new\r\n.Profile1.h3vr2save_old\r\n")
    assert Headset(run, SERIAL).orphaned_profiles() == [1, 3]
    run = FakeRunner().on("ls -a", rc=1, err="ls: /sdcard/x: No such file or directory")
    assert Headset(run, SERIAL).orphaned_profiles() == []
    for rc, err in [(1, "error: device offline"), (124, "adb timed out"), (127, "cannot run adb")]:
        with pytest.raises(AdbError):
            Headset(FakeRunner().on("ls -a", rc=rc, err=err), SERIAL).orphaned_profiles()
    # A failing pre-check stops the push before anything is sent.
    run = FakeRunner().on("ls -a", rc=1, err="error: device offline")
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(_profile_src(tmp_path), 0)
    assert len(_dev(run)) == 1


def _swap_tree(tmp_path):
    root = tmp_path / "SaveData"
    (root / "Profile0").mkdir(parents=True)
    (root / "Profile0" / "live.txt").write_text("live")
    (root / ".Profile0.h3vr2save_new").mkdir()
    (root / ".Profile0.h3vr2save_new" / "new.txt").write_text("new")
    stage = tmp_path / "stage"
    stage.mkdir()
    script = headset._swap_script((root / "Profile0").as_posix(),
                                  (root / ".Profile0.h3vr2save_new").as_posix(),
                                  (root / ".Profile0.h3vr2save_old").as_posix(), stage.as_posix())
    return root, stage, script


def _sh(script):
    return subprocess.run(["sh", "-c", script], capture_output=True).returncode


def _refuse(*paths):
    """A shell `mv` that refuses to move any of paths, like a busy folder on the headset."""
    cond = " || ".join('[ "$1" = "%s" ]' % p.as_posix() for p in paths)
    return 'mv() { if %s; then echo "mv: busy" >&2; return 1; fi; command mv "$@"; }; ' % cond


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
@pytest.mark.parametrize("refused", [None, "target", "fresh"])
def test_swap_script_never_loses_the_live_profile(tmp_path, refused):
    """Run the real swap script in sh, with mv refusing the renames a headset might refuse."""
    root, stage, script = _swap_tree(tmp_path)
    shim = ""
    if refused:
        shim = _refuse(root / ("Profile0" if refused == "target" else ".Profile0.h3vr2save_new"))
    rc = _sh(shim + script)
    live = root / "Profile0"
    if refused is None:
        assert rc == 0
        assert (live / "new.txt").exists() and not (live / "live.txt").exists()
        assert not (root / ".Profile0.h3vr2save_old").exists() and not stage.exists()
    else:
        assert rc == headset.SWAP_UNCHANGED
        assert (live / "live.txt").read_text() == "live"  # untouched / rolled back
        assert not (root / ".Profile0.h3vr2save_old").exists()
        assert (root / ".Profile0.h3vr2save_new" / "new.txt").exists() and stage.exists()


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_swap_script_failed_rollback_reports_it(tmp_path):
    """The fresh rename and the rollback are both refused: the profile is only at .old and the
    script says so with its own exit code."""
    root, stage, script = _swap_tree(tmp_path)
    old = root / ".Profile0.h3vr2save_old"
    rc = _sh(_refuse(root / ".Profile0.h3vr2save_new", old) + script)
    assert rc == headset.SWAP_ROLLBACK_FAILED
    assert (old / "live.txt").read_text() == "live" and not (root / "Profile0").exists()
    assert (root / ".Profile0.h3vr2save_new" / "new.txt").exists() and stage.exists()


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
@pytest.mark.parametrize("game_wrote_default", [True, False])
def test_swap_script_refuses_orphaned_old_profile(tmp_path, game_wrote_default):
    """An earlier swap died after `mv target old`, so the real profile is only at .old. The game
    was then launched and wrote a fresh default Profile0 (or was not). The script must refuse
    without deleting or moving anything."""
    root, stage, script = _swap_tree(tmp_path)
    old = root / ".Profile0.h3vr2save_old"
    (root / "Profile0").rename(old)
    if game_wrote_default:
        (root / "Profile0").mkdir()
        (root / "Profile0" / "default.txt").write_text("default")
    assert _sh(script) == headset.SWAP_ORPHAN
    assert (old / "live.txt").read_text() == "live"
    if game_wrote_default:
        assert sorted(p.name for p in (root / "Profile0").iterdir()) == ["default.txt"]
    else:
        assert not (root / "Profile0").exists()
    assert (root / ".Profile0.h3vr2save_new" / "new.txt").exists() and stage.exists()


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
@pytest.mark.parametrize("state", ["011", "101", "110", "000"])
def test_state_probe_in_real_sh(tmp_path, state):
    root, _, _ = _swap_tree(tmp_path)
    target, old, fresh = (root / n for n in ("Profile0", ".Profile0 h3vr2save_old",
                                             ".Profile0.h3vr2save_new"))
    for path, want in zip((target, old, fresh), state):
        if want == "1":
            path.mkdir(exist_ok=True)
        elif path.exists():
            shutil.rmtree(path)
    out = subprocess.run(["sh", "-c", headset._state_probe(target.as_posix(), old.as_posix(),
                                                           fresh.as_posix())],
                         capture_output=True, text=True).stdout
    assert out.strip() == f"h3vr2save-state {state}"


@pytest.mark.parametrize("kind", ["missing", "file", "empty", "only_empty_dirs"])
def test_push_refuses_unusable_source_without_touching_headset(tmp_path, kind):
    src = tmp_path / "Profile0"
    if kind == "file":
        src.write_bytes(b"x")
    elif kind == "empty":
        src.mkdir()
    elif kind == "only_empty_dirs":
        (src / "footlong.base").mkdir(parents=True)
    run = FakeRunner()
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(src, 0)
    assert run.calls == []


def test_push_failure_cleans_staging_and_raises(tmp_path):
    src = _profile_src(tmp_path)
    run = FakeRunner().on("push", rc=1, err="failed to read copy response")
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(src, 0)
    assert any("rm -rf" in j and STAGE in j for j in run.joined()[1:])
    assert not any("cp -r" in j for j in run.joined())


def test_adb_setting_ok(monkeypatch, tmp_path):
    good = tmp_path / "mine" / adb.adb_names()[0]
    _patch_fs(monkeypatch, {str(good)}, None)
    assert adb.adb_setting_ok(None) and adb.adb_setting_ok("")
    assert adb.adb_setting_ok(str(good))
    assert not adb.adb_setting_ok(str(tmp_path / "gone" / "adb"))  # a typo must be reportable


def test_adb_setting_ok_folder(tmp_path):
    folder = tmp_path / "pt"
    folder.mkdir()
    assert not adb.adb_setting_ok(str(folder))  # a folder holding no adb
    (folder / "platform-tools").mkdir()
    (folder / "platform-tools" / adb.adb_names()[0]).write_bytes(b"x")
    assert adb.adb_setting_ok(str(folder))  # SDK root containing platform-tools/adb


# --- find_adb -----------------------------------------------------------------------------

def _patch_fs(monkeypatch, existing, which):
    norm = {str(Path(p)) for p in existing}
    monkeypatch.setattr(Path, "exists", lambda self: str(self) in norm)
    monkeypatch.setattr(Path, "is_file", lambda self: str(self) in norm)
    monkeypatch.setattr(Path, "is_dir", lambda self: False)
    monkeypatch.setattr(adb.shutil, "which", lambda name, *a, **k: which)


def test_find_adb_order(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    names = adb.adb_names()
    cands = adb.candidate_paths()
    sdk = [c for c in cands if "SideQuest" not in str(c)]
    sidequest = [c for c in cands if "SideQuest" in str(c)]
    assert sdk and sidequest
    assert cands == sdk + sidequest  # SideQuest's copy comes last
    setting = tmp_path / "mine" / names[0]
    on_path = str(tmp_path / "bin" / names[0])

    everything = {str(setting), *map(str, sdk), *map(str, sidequest)}
    _patch_fs(monkeypatch, everything, on_path)
    assert find_adb(str(setting)) == setting                      # setting beats PATH
    assert find_adb(None) == Path(on_path)                        # PATH beats SDK dirs
    _patch_fs(monkeypatch, everything, None)
    assert find_adb(None) == sdk[0]                               # SDK dirs, in order
    assert find_adb(str(tmp_path / "gone" / names[0])) == sdk[0]  # bad setting is skipped
    _patch_fs(monkeypatch, {str(c) for c in sidequest}, None)
    assert find_adb(None) == sidequest[0]                         # SideQuest last
    _patch_fs(monkeypatch, set(), None)
    assert find_adb(None) is None


def test_find_adb_setting_may_be_a_folder(monkeypatch, tmp_path):
    inside = tmp_path / "pt" / adb.adb_names()[0]
    _patch_fs(monkeypatch, {str(inside)}, None)
    monkeypatch.setattr(Path, "is_dir", lambda self: str(self) == str(tmp_path / "pt"))
    assert find_adb(str(tmp_path / "pt")) == inside


# --- download -----------------------------------------------------------------------------

class _Resp(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(data)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download_platform_tools(monkeypatch, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"platform-tools/{adb.adb_names()[0]}", b"binary")
        z.writestr("platform-tools/other.txt", b"x")
    payload = buf.getvalue()
    urls = []

    def fake_urlopen(url, *a, **k):
        urls.append(url)
        return _Resp(payload, {"Content-Length": str(len(payload))})

    monkeypatch.setattr(adb.urllib.request, "urlopen", fake_urlopen)
    ticks = []
    dest = tmp_path / "CLAUDE CODE PROJECTS" / "tools"
    exe = adb.download_platform_tools(dest, lambda done, total: ticks.append((done, total)))
    assert exe == dest / "platform-tools" / adb.adb_names()[0]
    assert exe.read_bytes() == b"binary"
    assert urls[0].startswith("https://dl.google.com/android/repository/platform-tools-latest-")
    assert urls[0].endswith(("windows.zip", "darwin.zip", "linux.zip"))
    assert ticks and ticks[-1][0] == len(payload)
    assert not list(dest.glob("*.zip"))


def test_download_rejects_path_traversal(monkeypatch, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.txt", b"x")
        z.writestr(f"platform-tools/{adb.adb_names()[0]}", b"b")
    monkeypatch.setattr(adb.urllib.request, "urlopen", lambda *a, **k: _Resp(buf.getvalue()))
    with pytest.raises(ValueError):
        adb.download_platform_tools(tmp_path / "d", lambda a, b: None)
    assert not (tmp_path / "evil.txt").exists()


def test_download_replaces_existing_install_cleanly(monkeypatch, tmp_path):
    exe_name = adb.adb_names()[0]

    def zipped(files):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return buf.getvalue()

    dest = tmp_path / "tools"
    old = dest / "platform-tools"
    old.mkdir(parents=True)
    (old / "stale.txt").write_bytes(b"old")
    (old / exe_name).write_bytes(b"old-adb")

    # A bad archive (no adb) must leave the working install alone.
    bad = zipped({"platform-tools/other.txt": b"x"})
    monkeypatch.setattr(adb.urllib.request, "urlopen", lambda *a, **k: _Resp(bad))
    with pytest.raises(FileNotFoundError):
        adb.download_platform_tools(dest, lambda a, b: None)
    assert (old / "stale.txt").exists() and (old / exe_name).read_bytes() == b"old-adb"
    assert sorted(p.name for p in dest.iterdir()) == ["platform-tools"]

    # A good one replaces it wholesale (no stale files from the old install).
    good = zipped({f"platform-tools/{exe_name}": b"new-adb"})
    monkeypatch.setattr(adb.urllib.request, "urlopen", lambda *a, **k: _Resp(good))
    exe = adb.download_platform_tools(dest, lambda a, b: None)
    assert exe.read_bytes() == b"new-adb" and not (old / "stale.txt").exists()
    assert sorted(p.name for p in dest.iterdir()) == ["platform-tools"]


def test_download_refuses_when_old_install_is_locked(monkeypatch, tmp_path):
    exe_name = adb.adb_names()[0]
    dest = tmp_path / "tools"
    old = dest / "platform-tools"
    old.mkdir(parents=True)
    (old / exe_name).write_bytes(b"old-adb")
    (old / "keep.txt").write_bytes(b"k")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"platform-tools/{exe_name}", b"new-adb")
    monkeypatch.setattr(adb.urllib.request, "urlopen", lambda *a, **k: _Resp(buf.getvalue()))
    real = adb.os.replace

    def locked(src, dst):
        if Path(src) == old:
            raise PermissionError("in use")
        return real(src, dst)

    monkeypatch.setattr(adb.os, "replace", locked)
    with pytest.raises(RuntimeError, match="kill-server"):
        adb.download_platform_tools(dest, lambda a, b: None)
    assert (old / "keep.txt").exists() and (old / exe_name).read_bytes() == b"old-adb"  # nothing lost
    assert sorted(p.name for p in dest.iterdir()) == ["platform-tools"]


def test_remote_md5s_ignores_os_metadata():
    """Ruling 22: OS metadata files on the headset are not part of the comparison."""
    out = ("d41d8cd98f00b204e9800998ecf8427e  ./footlong.base/Economy.json.gz\n"
           "0cc175b9c0f1b6a831c399e269772661  ./._Economy.json.gz\n"
           "0cc175b9c0f1b6a831c399e269772661  ./footlong.base/.DS_Store\n"
           "0cc175b9c0f1b6a831c399e269772661  ./Thumbs.db\n"
           "0cc175b9c0f1b6a831c399e269772661  ./footlong.base/desktop.ini\n"
           "0cc175b9c0f1b6a831c399e269772661  ./.directory\n")
    run = FakeRunner().on("md5sum", out=out)
    assert Headset(run, SERIAL).remote_md5s(1) == {
        "footlong.base/Economy.json.gz": "d41d8cd98f00b204e9800998ecf8427e"}


def test_push_leaves_os_metadata_behind(tmp_path):
    src = _profile_src(tmp_path)
    for name in (".DS_Store", "._x", "Thumbs.db", "desktop.ini", ".directory"):
        (src / name).write_bytes(b"junk")
    seen = []

    def hook(args):
        if len(args) > 2 and args[2] == "push":
            seen.append({p.name for p in Path(args[3]).rglob("*")})
        return None
    run = FakeRunner()
    run.hook(hook)
    Headset(run, SERIAL).push_profile(src, 0)
    assert seen and not seen[0] & {".DS_Store", "._x", "Thumbs.db", "desktop.ini", ".directory"}
    assert seen[0]  # the real files were pushed


def test_push_refuses_source_holding_only_os_metadata(tmp_path):
    src = tmp_path / "Profile0"
    src.mkdir()
    (src / ".DS_Store").write_bytes(b"junk")
    run = FakeRunner()
    with pytest.raises(AdbError):
        Headset(run, SERIAL).push_profile(src, 0)
    assert run.calls == []


# --- profile folders adb may not open (the game wrote them; "Permission denied") ------------

_DENIED_LS = ("h3vr2save-locked Profile0 ls: Profile0/: Permission denied\n"
              "h3vr2save-locked Profile2 ls: Profile2/: Permission denied\n")


def test_locked_profiles():
    assert Headset(FakeRunner().on("h3vr2save-locked", out=_DENIED_LS), SERIAL).locked_profiles() == [0, 2]
    assert Headset(FakeRunner(), SERIAL).locked_profiles() == []  # every folder opened
    # a folder that failed for another reason is not reported as locked
    other = "h3vr2save-locked Profile1 ls: Profile1/: I/O error\n"
    assert Headset(FakeRunner().on("h3vr2save-locked", out=other), SERIAL).locked_profiles() == []
    with pytest.raises(AdbError):
        Headset(FakeRunner().on("h3vr2save-locked", rc=255, err="error: device offline"),
                SERIAL).locked_profiles()


def test_pull_of_locked_profile_says_why(tmp_path):
    """adb reports success and leaves an empty folder when it may not open the profile."""
    run = FakeRunner().on(f"ls {SAVES}/Profile2/", rc=1,
                          err=f"ls: {SAVES}/Profile2/: Permission denied")

    def empty_pull(args):
        if len(args) > 2 and args[2] == "pull":
            (Path(args[4]) / "Profile2").mkdir()
            return 0, f"{SAVES}/Profile2/: 0 files pulled, 0 skipped.\n", ""
        return None
    run.hook(empty_pull)
    with pytest.raises(headset.ProfileLockedError, match="permission denied.*manual mode"):
        Headset(run, SERIAL).pull_profile(2, tmp_path / "out")
    assert not (tmp_path / "out" / "Profile2").exists()


def test_remote_md5s_of_locked_profile():
    run = FakeRunner().on("md5sum", rc=2, err=f"/system/bin/sh: cd: {SAVES}/Profile2: Permission denied")
    with pytest.raises(headset.ProfileLockedError):
        Headset(run, SERIAL).remote_md5s(2)


def test_pull_denied_on_one_file_reads_as_a_locked_profile(tmp_path):
    """A profile the game wrote can be listed while a file inside it stays shut to adb, so the
    denial appears mid-pull on one file. The user must get the route that works, not adb's paths."""
    msg = (f"adb: error: failed to copy '{SAVES}/Profile0/footlong.base/FacilityPrefs.json.gz' to "
           f"'C:\\\\Users\\\\x\\\\AppData\\\\Local\\\\Temp\\\\h3vr2save-1\\\\.pull-2\\\\Profile0\\\\"
           f"footlong.base\\\\FacilityPrefs.json.gz': remote open failed: Permission denied")
    run = FakeRunner().on("pull", rc=1, err=msg)
    with pytest.raises(headset.ProfileLockedError) as e:
        Headset(run, SERIAL).pull_profile(0, tmp_path / "out")
    text = str(e.value)
    assert "ADB was denied access to FacilityPrefs.json.gz in Profile 0" in text
    assert "manual mode" in text                    # the route that works
    assert "AppData" not in text and "pull-" not in text  # never echoes local temp paths
    assert not (tmp_path / "out" / "Profile0").exists()


def test_pull_denied_on_the_local_destination_is_not_a_locked_profile(tmp_path):
    """adb also says "Permission denied" when it cannot write on THIS computer (a read-only temp
    folder, antivirus). That is not a locked save and must not send the user to manual mode."""
    msg = (f"adb: error: failed to copy '{SAVES}/Profile0/footlong.base/Economy.json.gz' to "
           f"'C:\\\\Users\\\\x\\\\AppData\\\\Local\\\\Temp\\\\x\\\\Economy.json.gz': "
           f"cannot create file: Permission denied")
    run = FakeRunner().on("pull", rc=1, err=msg)
    with pytest.raises(AdbError) as e:
        Headset(run, SERIAL).pull_profile(0, tmp_path / "out")
    assert not isinstance(e.value, headset.ProfileLockedError)
    assert "manual mode" not in str(e.value)


NEW = f"mr.{PACKAGE}"
NEW_SAVES = f"/sdcard/Android/data/{NEW}/files/SaveData"


def test_game_packages_matches_original_and_prefixed_names_only():
    listing = (f"package:{PACKAGE}\npackage:{NEW}\r\npackage:{PACKAGE}x\n"
               f"package:x{PACKAGE}\npackage:com.h3vr2mods.manager\n")
    assert headset.game_packages(listing) == [NEW, PACKAGE]
    assert headset.game_packages("package:com.other\n") == []


def test_prefixed_package_is_used_for_every_path(tmp_path):
    run = (_PullRunner()
           .on("pm list packages", out=f"package:{NEW}\n")
           .on("pm path", out=f"package:/data/app/{NEW}/base.apk\n")
           .on("dumpsys", out="    versionName=20261210B\n")
           .on("pidof", out="")
           .on("ls ", out="Profile0\n"))
    h = Headset(run, SERIAL)
    assert h.package == NEW and h.save_root == NEW_SAVES
    assert h.game_version() == "20261210B" and h.game_installed() and h.profiles() == [0]
    h.is_game_running(), h.pull_profile(0, tmp_path / "pulled"), h.push_profile(_profile_src(tmp_path), 0)
    joined = run.joined()
    assert sum("pm list packages" in c for c in joined) == 1  # looked up once
    assert not any(f"data/{PACKAGE}/" in c or c.endswith(f" {PACKAGE}") for c in joined), joined
    assert any(NEW_SAVES in c for c in joined) and any(f"pidof {NEW}" in c for c in joined)


def test_both_names_installed_prefers_the_one_with_saves():
    run = (FakeRunner()
           .on("pm list packages", out=f"package:{PACKAGE}\npackage:{NEW}\n")
           .on(f"ls '{NEW_SAVES}'", out="")
           .on(f"ls {NEW_SAVES}", out="")
           .on(f"ls {SAVES}", out="Profile0\n"))
    assert Headset(run, SERIAL).package == PACKAGE
    run = FakeRunner().on("pm list packages", out=f"package:{PACKAGE}\npackage:{NEW}\n")
    assert Headset(run, SERIAL).package == NEW  # neither has saves: the newer name


def test_no_game_installed_keeps_the_original_name():
    h = Headset(FakeRunner(), SERIAL)
    assert h.package == PACKAGE and h.save_root == SAVES


def test_package_lookup_failure_raises():
    run = FakeRunner().on("pm list packages", rc=1, err="error: device offline")
    with pytest.raises(AdbError):
        Headset(run, SERIAL).profiles()
