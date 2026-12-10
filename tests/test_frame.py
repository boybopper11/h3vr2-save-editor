"""Tests for Steam Frame discovery, OpenSSH runner, and the remote Lepton save driver."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from fake_adb import FakeRunner
from h3vr2save import service
from h3vr2save.backups.copier import copy_tree, md5s
from h3vr2save.backups.store import BackupStore
from h3vr2save.devices import frame as frame_mod
from h3vr2save.devices.frame import (FRAME_HOTSPOT_IP, FRAME_USB_IP, FrameTarget, SshError,
                                     SteamFrame, discover_frame_targets, frame_address_setting_ok,
                                     frame_key_setting_error, frameport_key_files,
                                     parse_frame_target, parse_frame_targets, remote_command,
                                     subprocess_ssh_runner)
from h3vr2save.devices.headset import PACKAGE, SWAP_ORPHAN, SWAP_ROLLBACK_FAILED, SWAP_UNCHANGED, Headset
from h3vr2save.model.fields import Economy, get_economy, set_economy
from h3vr2save.model.profile import Profile
from h3vr2save.ui.sources import listing_frames

TARGET = FrameTarget("10.86.200.233", "steamos", 22, "Frame")


class LocalFrameEnv:
    """Simulated Steam Frame filesystem running the real `_REMOTE_PY` helper in a subprocess."""

    def __init__(self, root: Path, *, installed: bool = True, version: str = "20261203O",
                 appid: int = 3812345678, base: Path | None = None):
        self.root = root
        self.anchor_dir = root / "home" / "Applications" / "quest-frame" / PACKAGE
        self.anchor = self.anchor_dir / "deployment.json"
        self.base = base if base is not None else self.anchor_dir
        self.save_root = (self.base / "lepton-data" / "external" / "Android" / "data"
                          / PACKAGE / "files" / "SaveData")
        self.calls: list[tuple[FrameTarget, str, dict | None]] = []
        self.extra_env: dict[str, str] = {"H3VR2SAVE_NO_PODMAN": "1"}
        if installed:
            self.anchor_dir.mkdir(parents=True, exist_ok=True)
            (self.base / "lepton-app").mkdir(parents=True, exist_ok=True)
            (self.base / "lepton-data").mkdir(parents=True, exist_ok=True)
            dep = {"package": PACKAGE, "appid": appid, "version": version, "base": str(self.base)}
            self.anchor.write_text(json.dumps(dep), encoding="utf-8")

    def add_slot(self, n: int, src: Path) -> Path:
        dst = self.save_root / f"Profile{n}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        copy_tree(src, dst)
        return dst

    def runner(self):
        def run(target: FrameTarget, op: str, args: dict | None = None,
                stdin: bytes = b"", timeout: float = 120) -> tuple[int, bytes, bytes]:
            self.calls.append((target, op, args))
            import base64
            import zlib
            env = {
                **os.environ,
                "H3VR2SAVE_ANCHOR": str(self.anchor),
                "H3VR2SAVE_B64": base64.b64encode(zlib.compress(frame_mod._REMOTE_PY.encode())).decode("ascii"),
                **self.extra_env,
            }
            p = subprocess.run(
                [sys.executable, "-c", frame_mod._REMOTE_PY, op, json.dumps(args or {})],
                input=stdin, capture_output=True, timeout=timeout, env=env,
            )
            return p.returncode, p.stdout, p.stderr

        return run


# --- target parsing & FramePort discovery ---------------------------------------------------

def test_parse_frame_target_variants():
    assert parse_frame_target("192.168.1.42") == FrameTarget("192.168.1.42", "steamos", 22)
    assert parse_frame_target("deck@frame.local:2222") == FrameTarget("frame.local", "deck", 2222)
    assert parse_frame_target("[fe80::1]:22") == FrameTarget("[fe80::1]", "steamos", 22)
    assert parse_frame_targets("10.86.200.233, steamos@192.168.1.50; 10.86.200.233") == [
        FrameTarget("10.86.200.233", "steamos", 22),
        FrameTarget("192.168.1.50", "steamos", 22),
    ]


@pytest.mark.parametrize("bad", [
    "-oProxyCommand=calc",
    "-evil@192.168.1.2",
    "steamos@-evil",
    "192.168.1.2:0",
    "192.168.1.2:70000",
    "bad host spaces",
    "user@host:notaport",
])
def test_parse_frame_target_rejects_unsafe_or_malformed(bad):
    assert not frame_address_setting_ok(bad)
    with pytest.raises(ValueError):
        parse_frame_targets(bad)


def test_discover_frame_targets_orders_usb_then_hotspot_then_saved(tmp_path):
    fp = tmp_path / "FramePort"
    fp.mkdir()
    (fp / "frames.json").write_text(json.dumps([
        {"host": "192.168.1.77", "user": "steamos", "port": 22, "name": "MyFrame"},
    ]), encoding="utf-8")
    got = discover_frame_targets(None, data_dir=fp, ips={"10.86.200.234", "10.35.78.9", "192.168.1.10"})
    assert [t.host for t in got] == [FRAME_USB_IP, FRAME_HOTSPOT_IP, "192.168.1.77"]
    assert [t.via for t in got] == ["USB", "hotspot", "network"]
    assert all(t.name == "MyFrame" for t in got)
    # Explicit setting overrides auto-discovery completely.
    override = discover_frame_targets("custom@10.0.0.5:2200", data_dir=fp, ips={"10.86.200.234"})
    assert override == [FrameTarget("10.0.0.5", "custom", 2200)]


def test_frameport_key_discovery_and_validation(tmp_path):
    fp = tmp_path / "FramePort"
    (fp / "ssh").mkdir(parents=True)
    ed = fp / "ssh" / "id_ed25519"
    ed.write_text("PRIVATE1", encoding="utf-8")
    (fp / "ssh" / "id_ed25519.pub").write_text("PUBLIC1", encoding="utf-8")
    extra = tmp_path / "my_key"
    extra.write_text("PRIVATE2", encoding="utf-8")
    (tmp_path / "my_key.pub").write_text("PUBLIC2", encoding="utf-8")
    (fp / "library.json").write_text(json.dumps({
        "settings": {"ssh.extra_keys": [str(extra), str(tmp_path / "missing")]}
    }), encoding="utf-8")
    user_key = tmp_path / "explicit_key"
    user_key.write_text("PRIVATE0", encoding="utf-8")

    assert frameport_key_files(str(user_key), data_dir=fp) == [user_key, ed, extra]
    assert frame_key_setting_error("") is None
    assert frame_key_setting_error(str(user_key)) is None
    pub_err = frame_key_setting_error(str(tmp_path / "my_key.pub"))
    assert pub_err is not None and "without .pub" in pub_err
    miss_err = frame_key_setting_error(str(tmp_path / "nope"))
    assert miss_err is not None and "no SSH private key" in miss_err


def test_seed_known_hosts_keeps_existing_and_adds_frameport(tmp_path):
    ours = tmp_path / "ours" / "known_hosts"
    fp_kh = tmp_path / "fp" / "known_hosts"
    fp_kh.parent.mkdir(parents=True)
    fp_kh.write_text("192.168.1.42 ssh-ed25519 AAAAFPKEY\n10.86.200.233 ssh-ed25519 AAAAUSBKEY\n",
                     encoding="utf-8")
    ours.parent.mkdir(parents=True)
    ours.write_text("192.168.1.42 ssh-ed25519 AAAAOURKEY\n", encoding="utf-8")
    frame_mod._seed_known_hosts(ours, fp_kh)
    lines = ours.read_text(encoding="utf-8").splitlines()
    assert "192.168.1.42 ssh-ed25519 AAAAOURKEY" in lines
    assert "192.168.1.42 ssh-ed25519 AAAAFPKEY" not in lines
    assert "10.86.200.233 ssh-ed25519 AAAAUSBKEY" in lines


def test_remote_command_fits_well_under_windows_cmdline_limit(tmp_path):
    cmd = remote_command("probe")
    assert len(cmd) < 10000  # Windows CreateProcess limit is 32,767 chars
    # Also verify the zlib+base64 bootstrap itself decodes and runs cleanly.
    b64 = cmd.split("H3VR2SAVE_B64=", 1)[1].split(" ", 1)[0]
    boot = "import base64,os,zlib;exec(zlib.decompress(base64.b64decode(os.environ['H3VR2SAVE_B64'])))"
    env = {**os.environ, "H3VR2SAVE_B64": b64, "H3VR2SAVE_ANCHOR": str(tmp_path / "none.json")}
    p = subprocess.run([sys.executable, "-c", boot, "probe", "{}"], capture_output=True, text=True, env=env)
    assert p.returncode == 0
    assert json.loads(p.stdout)["installed"] is False


def test_ssh_runner_retries_relaxed_after_strict_auth_refusal(tmp_path, monkeypatch):
    fp = tmp_path / "FramePort"
    (fp / "ssh").mkdir(parents=True)
    (fp / "ssh" / "id_ed25519").write_text("KEY", encoding="utf-8")
    monkeypatch.setattr(frame_mod, "default_user_key_files", lambda: [])
    seen_cmds: list[list[str]] = []

    def fake_run(cmd, **kw):
        if Path(cmd[0]).name.lower().startswith("ssh"):
            seen_cmds.append(cmd)
            if "IdentitiesOnly=yes" in cmd:
                return subprocess.CompletedProcess(cmd, 255, b"", b"Permission denied (publickey).\n")
            return subprocess.CompletedProcess(cmd, 0, b'{"installed":true}\n', b"")
        return subprocess.CompletedProcess(cmd, 0, b'"user","S-1-5-21-1-2-3"\n', b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    run = subprocess_ssh_runner(Path("ssh"), known_hosts=tmp_path / "kh", data_dir=fp)
    rc, out, _ = run(TARGET, "probe")
    assert rc == 0 and b"installed" in out
    assert len(seen_cmds) == 2
    assert "IdentitiesOnly=yes" in seen_cmds[0]
    assert "IdentitiesOnly=yes" not in seen_cmds[1]
    for cmd in seen_cmds:
        assert "--" in cmd
        host_idx = cmd.index("--") + 1
        assert cmd[host_idx] == TARGET.clean_host


# --- real _REMOTE_PY execution via SteamFrame -----------------------------------------------

def test_steam_frame_not_installed(tmp_path):
    env = LocalFrameEnv(tmp_path / "frame", installed=False)
    sf = SteamFrame(env.runner(), TARGET)
    assert sf.game_installed() is False


def test_steam_frame_sd_card_and_unmounted_drive(tmp_path, fixture_profile):
    sd_base = tmp_path / "sdcard" / "FramePort" / PACKAGE
    env = LocalFrameEnv(tmp_path / "frame", version="20261203K", base=sd_base)
    env.add_slot(0, fixture_profile)
    sf = SteamFrame(env.runner(), TARGET)
    assert sf.game_installed() is True
    assert sf.game_version() == "20261203K"
    assert sf.profiles() == [0]
    assert str(sd_base) in sf.save_root

    # Unmount / remove the SD card folder: must raise SshError, never look like "no profiles".
    shutil.rmtree(sd_base)
    with pytest.raises(SshError, match="missing"):
        sf.profiles()


def test_steam_frame_pull_push_and_md5s_end_to_end(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame")
    env.add_slot(0, fixture_profile)
    env.add_slot(2, fixture_profile)
    # OS metadata on the Frame is ignored by remote_md5s and pull.
    (env.save_root / "Profile0" / ".DS_Store").write_bytes(b"junk")
    (env.save_root / "Profile0" / "footlong.base" / "._Economy.json.gz").write_bytes(b"junk")

    sf = SteamFrame(env.runner(), TARGET)
    assert sf.profiles() == [0, 2]
    assert sf.orphaned_profiles() == []
    assert sf.remote_md5s(0) == md5s(fixture_profile)

    pulled = sf.pull_profile(0, tmp_path / "pulled")
    assert pulled == tmp_path / "pulled" / "Profile0"
    assert md5s(pulled) == md5s(fixture_profile)
    assert not (pulled / ".DS_Store").exists()

    # Refuses pulling over an existing destination folder.
    with pytest.raises(SshError, match="already exists"):
        sf.pull_profile(0, tmp_path / "pulled")

    # Edit locally, add local OS junk, and push back to Profile 0; Profile 2 stays untouched.
    p = Profile.load(pulled)
    set_economy(p, Economy(42424, 10, 20, 30))
    p.write(pulled)
    (pulled / "Thumbs.db").write_bytes(b"winjunk")
    sf.push_profile(pulled, 0)

    assert sf.remote_md5s(0) == md5s(pulled)
    assert not (env.save_root / "Profile0" / "Thumbs.db").exists()
    assert not (env.save_root / ".Profile0.h3vr2save_old").exists()
    assert not Path(sf.stage_root).exists()
    assert md5s(env.save_root / "Profile2") == md5s(fixture_profile)


def test_steam_frame_push_into_fresh_install_without_savedata_yet(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame")
    sf = SteamFrame(env.runner(), TARGET)
    assert sf.profiles() == []
    sf.push_profile(fixture_profile, 0)
    assert sf.profiles() == [0]
    assert sf.remote_md5s(0) == md5s(fixture_profile)


def test_steam_frame_orphan_blocks_push(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame")
    env.add_slot(0, fixture_profile)
    orphan = env.save_root / ".Profile0.h3vr2save_old"
    orphan.mkdir(parents=True)
    (orphan / " precious.txt").write_text("keep")

    sf = SteamFrame(env.runner(), TARGET)
    assert sf.orphaned_profiles() == [0]
    with pytest.raises(SshError, match=r"\.Profile0\.h3vr2save_old"):
        sf.push_profile(fixture_profile, 0)
    assert (orphan / " precious.txt").read_text() == "keep"


def test_steam_frame_truncated_push_leaves_live_profile_untouched(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame")
    slot = env.add_slot(0, fixture_profile)
    before = md5s(slot)
    base_run = env.runner()

    def cut_stdin(target, op, args=None, stdin=b"", timeout=120):
        if op == "push":
            stdin = stdin[: len(stdin) // 3]
        return base_run(target, op, args, stdin=stdin, timeout=timeout)

    sf = SteamFrame(cut_stdin, TARGET)
    with pytest.raises(SshError, match="staging failed"):
        sf.push_profile(fixture_profile, 0)
    assert md5s(slot) == before
    assert not (env.save_root / ".Profile0.h3vr2save_new").exists()
    assert not (env.save_root / ".Profile0.h3vr2save_old").exists()


def test_steam_frame_running_detection_via_podman_and_fail_closed(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame", appid=998877)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    # Create a fake podman script/bat so podman ps is exercised cross-platform.
    if sys.platform == "win32":
        pod = fake_bin / "podman.bat"
        pod.write_text('@echo off\r\nif "%1"=="ps" (echo lepton-steamlaunch-998877 & exit /b 0)\r\nexit /b 1\r\n')
    else:
        pod = fake_bin / "podman"
        pod.write_text('#!/bin/sh\nif [ "$1" = "ps" ]; then echo lepton-steamlaunch-998877; exit 0; fi\nexit 1\n')
        pod.chmod(0o755)
    env.extra_env = {"PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", "")}
    sf = SteamFrame(env.runner(), TARGET)
    assert sf.is_game_running() is True

    # Broken podman fails closed (raises SshError rather than returning False).
    if sys.platform == "win32":
        pod.write_text("@echo off\r\necho podman broken 1>&2\r\nexit /b 1\r\n")
    else:
        pod.write_text("#!/bin/sh\necho podman broken >&2\nexit 1\n")
    with pytest.raises(SshError, match="cannot check Lepton containers"):
        sf.is_game_running()


def test_extract_pulled_tar_rejects_traversal_and_links(tmp_path):
    for bad_name, link in (("../evil.txt", False), ("Profile0/../../evil.txt", False), ("Profile0/link", True)):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            ti = tarfile.TarInfo(bad_name)
            if link:
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tar.addfile(ti)
            else:
                ti.size = 1
                tar.addfile(ti, io.BytesIO(b"x"))
        with pytest.raises(SshError):
            frame_mod._extract_pulled_tar(buf.getvalue(), 0, tmp_path / "stage")
    assert not (tmp_path / "evil.txt").exists()


@pytest.mark.parametrize("rc,state,must", [
    (SWAP_ORPHAN, None, [".Profile0.h3vr2save_old", "refusing"]),
    (SWAP_ROLLBACK_FAILED, "011", ["NOT in place", "Do not launch"]),
    (SWAP_UNCHANGED, "101", ["left in place"]),
    (255, None, ["unknown"]),
])
def test_steam_frame_swap_failure_messages(tmp_path, fixture_profile, rc, state, must):
    def fake_run(target, op, args=None, stdin=b"", timeout=120):
        if op == "profiles":
            return 0, json.dumps({"profiles": [0], "orphans": [], "save_root": "/frame/SaveData"}).encode(), b""
        if op == "push":
            return rc, b"", b"rename failed"
        if op == "state_probe":
            return (0, f"h3vr2save-state {state}\n".encode(), b"") if state else (255, b"", b"offline")
        raise AssertionError(op)

    sf = SteamFrame(fake_run, TARGET, save_root="/frame/SaveData")
    with pytest.raises(SshError) as e:
        sf.push_profile(fixture_profile, 0)
    for text in must:
        assert text in str(e.value), str(e.value)


# --- service.save_to_headset, service.restore & deduplication -------------------------------

def test_service_save_and_cross_device_restore_with_steam_frame(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame", version="20261203O")
    env.add_slot(0, fixture_profile)
    sf = SteamFrame(env.runner(), TARGET, serial="frame-deadbeef")
    store = BackupStore(tmp_path / "Backups")
    workdir = tmp_path / "work"

    loaded = Profile.load(sf.pull_profile(0, tmp_path / "initial"))
    set_economy(loaded, Economy(77777, 1, 2, 3))
    res = service.save_to_headset(sf, 0, loaded, store, workdir)
    assert res.ok and res.mismatched == []
    assert res.backup is not None
    assert res.backup.serial == "frame-deadbeef"
    assert res.backup.game_version == "20261203O"
    assert get_economy(Profile.load(env.save_root / "Profile0")) == Economy(77777, 1, 2, 3)

    # Restore a Quest backup onto the Steam Frame (slot 0 backed up first, then replaced).
    quest_backup = store.create(fixture_profile, source="headset", serial="QUEST123",
                                game_version="20261203O", profile=0)
    r2 = service.restore(quest_backup, sf, 0, store)
    assert r2.ok and r2.mismatched == []
    assert md5s(env.save_root / "Profile0") == md5s(fixture_profile)
    assert len(store.list()) == 3  # pre-save Frame backup + Quest backup + pre-restore Frame backup


def test_listing_frames_deduplicates_same_headset_across_usb_and_wifi(tmp_path, fixture_profile):
    env = LocalFrameEnv(tmp_path / "frame")
    env.add_slot(0, fixture_profile)
    base_run = env.runner()

    def with_mid(target, op, args=None, stdin=b"", timeout=120):
        rc, out, err = base_run(target, op, args, stdin=stdin, timeout=timeout)
        if op == "probe" and rc == 0:
            d = json.loads(out.decode())
            d["machine_id"] = "a1b2c3d4"
            out = json.dumps(d).encode()
        return rc, out, err

    usb = FrameTarget(FRAME_USB_IP, "steamos", 22, "Frame")
    wifi = FrameTarget("192.168.1.42", "steamos", 22, "Frame")
    infos = listing_frames(with_mid, [usb, wifi], check_reachable=lambda ts: list(ts))
    assert len(infos) == 1
    assert infos[0].headset.serial == "frame-a1b2c3d4"
    assert infos[0].headset.target == usb  # kept the faster USB link
    assert infos[0].profiles == [0]
