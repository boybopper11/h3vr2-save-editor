"""One Steam Frame (with H3VR2 ported by FramePort), driven over OpenSSH.

FramePort installs Quest games on the Steam Frame (SteamOS) as one Lepton container per game:
  ~/Applications/quest-frame/com.rustltd.h3vr2/deployment.json   anchor (always internal storage)
  <base>/lepton-data/external/Android/data/com.rustltd.h3vr2/files/SaveData/Profile<N>/

When the game is closed its Lepton container is not running, so saves are read and written on the
SteamOS host through OpenSSH (`ssh`), inside `podman unshare` when podman is present (files in
lepton-data may belong to the container's mapped user ids). Writes check both FramePort's
`.launch.lock`, running Lepton containers and `/proc`, hold `.launch.lock` across the swap, stage
next to SaveData on the same drive, and swap Profile<N> in with the same three-step rename and
orphan checks as Quest Headset.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..backups import copier
from .headset import (PACKAGE, SWAP_ORPHAN, SWAP_ROLLBACK_FAILED, SWAP_UNCHANGED, DeviceError,
                      RemoteHeadset, _replace_retrying, _STATE)

FRAME_USB_IP = "10.86.200.233"
FRAME_HOTSPOT_IP = "10.35.78.1"
DEFAULT_USER = "steamos"
DEFAULT_PORT = 22

_USER_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]{0,63}$")
_HOST_RE = re.compile(r"^(?:[A-Za-z0-9_](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9_])?|[A-Za-z0-9]|\[[0-9A-Fa-f:.]+\])$")
_TARGET_RE = re.compile(r"^(?:(?P<user>[^@\s]+)@)?(?P<host>\[[^\]]+\]|[^:\s]+)(?::(?P<port>\d+))?$")
_AUTH_REFUSED = ("permission denied (", "too many authentication failures", "no more authentication methods")


class SshError(DeviceError):
    pass


@dataclass(frozen=True)
class FrameTarget:
    host: str
    user: str = DEFAULT_USER
    port: int = DEFAULT_PORT
    name: str = ""

    def __post_init__(self) -> None:
        if not _USER_RE.fullmatch(self.user):
            raise ValueError(f"invalid SSH user {self.user!r}")
        if not _HOST_RE.fullmatch(self.host) or self.host.startswith("-"):
            raise ValueError(f"invalid Steam Frame host {self.host!r}")
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not (1 <= self.port <= 65535):
            raise ValueError(f"invalid SSH port {self.port!r}")

    @property
    def clean_host(self) -> str:
        return self.host[1:-1] if self.host.startswith("[") and self.host.endswith("]") else self.host

    @property
    def via(self) -> str:
        if self.clean_host.startswith("10.86.200."):
            return "USB"
        if self.clean_host.startswith("10.35.78."):
            return "hotspot"
        return "network"


class FrameRunner(Protocol):
    def __call__(self, target: FrameTarget, op: str, args: dict | None = None,
                 stdin: bytes = b"", timeout: float = 120) -> tuple[int, bytes, bytes]: ...


# --- remote helper (runs on SteamOS under python3, stdlib only) ---------------------------

_REMOTE_PY = r'''
import errno, hashlib, json, os, re, shutil, socket, stat, subprocess, sys, tarfile
try:
    import fcntl
except ImportError:
    fcntl = None

PKG = "com.rustltd.h3vr2"
OS_META = {".DS_Store", "Thumbs.db", "desktop.ini", ".directory"}
SWAP_UNCHANGED, SWAP_ROLLBACK_FAILED, SWAP_ORPHAN = 10, 11, 12
PROF_RE = re.compile(r"^Profile(\d+)$")
ORPH_RE = re.compile(r"^\.Profile(\d+)\.h3vr2save_old$")

class Err(Exception):
    pass

def is_meta(name):
    return name in OS_META or name.startswith("._")

def inside(p, root):
    p, root = os.path.normcase(os.path.abspath(p)), os.path.normcase(os.path.abspath(root))
    return p == root or p.startswith(root + os.sep)

def machine_info():
    mid = ""
    try:
        raw = open("/etc/machine-id", encoding="utf-8", errors="replace").read().strip().lower()
        if re.fullmatch(r"[0-9a-f]{16,64}", raw):
            mid = raw[:8]
    except OSError:
        pass
    try:
        host = socket.gethostname().split(".")[0]
    except OSError:
        host = ""
    return mid, host

def context(require=True):
    mid, host = machine_info()
    anchor = os.environ.get("H3VR2SAVE_ANCHOR") or os.path.expanduser(
        f"~/Applications/quest-frame/{PKG}/deployment.json")
    if not os.path.isfile(anchor):
        if not require:
            return {"installed": False, "machine_id": mid, "hostname": host}
        raise Err("H3VR2 is not installed on this Steam Frame.")
    try:
        dep = json.loads(open(anchor, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        raise Err(f"cannot read {anchor}: {e}")
    if not isinstance(dep, dict) or dep.get("kind") in ("pcvr", "linux"):
        if not require:
            return {"installed": False, "machine_id": mid, "hostname": host}
        raise Err("H3VR2 on this Steam Frame is not an Android/Lepton install.")
    base = os.path.expanduser(str(dep.get("base") or os.path.dirname(anchor)))
    if not os.path.isdir(os.path.join(base, "lepton-app")) and not os.path.isdir(os.path.join(base, "lepton-data")):
        raise Err(f"H3VR2's files are missing at {base} (is its storage drive mounted?)")
    ldata = os.path.join(base, "lepton-data")
    if os.path.islink(ldata):
        raise Err(f"{ldata} is a link: refusing")
    rdata = os.path.realpath(ldata)
    cur = ldata
    for seg in ("external", "Android", "data", PKG, "files", "SaveData"):
        cur = os.path.join(cur, seg)
        if os.path.lexists(cur):
            if os.path.islink(cur) or not inside(os.path.realpath(cur), rdata):
                raise Err(f"{cur} is a link: refusing")
            if not os.path.isdir(cur):
                raise Err(f"{cur} is not a folder")
    pkg_dir = os.path.join(ldata, "external", "Android", "data", PKG)
    stage = os.path.join(pkg_dir, ".h3vr2save_stage")
    if os.path.islink(stage):
        raise Err(f"{stage} is a link: refusing")
    ver = str(dep.get("version") or dep.get("source_version") or "").strip() or None
    return {"installed": True, "machine_id": mid, "hostname": host, "base": base, "lepton_data": ldata,
            "save_root": cur, "stage": stage, "version": ver, "appid": dep.get("appid")}

def is_running(ctx):
    lock_path = os.path.join(ctx["base"], ".launch.lock")
    if fcntl is not None and os.path.isfile(lock_path) and not os.path.islink(lock_path):
        fd = os.open(lock_path, os.O_RDONLY)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                if e.errno in (errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN)):
                    return True
                raise Err(f"cannot check launch lock: {e}")
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    podman = shutil.which("podman") if os.environ.get("H3VR2SAVE_NO_PODMAN") != "1" else None
    if podman:
        p = subprocess.run([podman, "ps", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=30)
        if p.returncode != 0:
            raise Err(f"cannot check Lepton containers: {(p.stderr or p.stdout).strip()}")
        if ctx.get("appid") is not None and f"lepton-steamlaunch-{ctx['appid']}" in p.stdout.split():
            return True
    if os.path.isdir("/proc"):
        me = os.getpid()
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == me:
                continue
            try:
                raw = open(f"/proc/{entry}/cmdline", "rb").read(256)
            except OSError:
                continue
            if raw.split(b"\0", 1)[0] == PKG.encode():
                return True
    return False

def enter_ns(op, raw_args, keep_fds=()):
    podman = shutil.which("podman") if os.environ.get("H3VR2SAVE_NO_PODMAN") != "1" else None
    if not podman or os.environ.get("H3VR2SAVE_NS") == "1":
        return None
    env = dict(os.environ, H3VR2SAVE_NS="1")
    return subprocess.run([podman, "unshare", sys.executable or "python3", "-c", SRC, op, raw_args],
                          env=env, pass_fds=keep_fds).returncode

def list_slots(save_root):
    if not os.path.lexists(save_root):
        return [], []
    profs, orphs = [], []
    for name in os.listdir(save_root):
        full = os.path.join(save_root, name)
        m = PROF_RE.match(name)
        if m and os.path.isdir(full) and not os.path.islink(full):
            profs.append(int(m.group(1)))
        om = ORPH_RE.match(name)
        if om:
            orphs.append(int(om.group(1)))
    return sorted(profs), sorted(orphs)

def walk_profile(prof, n):
    if os.path.islink(prof) or not os.path.isdir(prof):
        raise Err(f"Profile{n} does not exist at {prof}")
    dirs, files = [], []
    for root, dnames, fnames in os.walk(prof, topdown=True, followlinks=False):
        dnames.sort()
        fnames.sort()
        for name in list(dnames) + fnames:
            full = os.path.join(root, name)
            st = os.lstat(full)
            if is_meta(name) and not stat.S_ISDIR(st.st_mode):
                continue
            rel = os.path.relpath(full, prof).replace(os.sep, "/")
            if stat.S_ISLNK(st.st_mode):
                raise Err(f"Profile{n} contains a link: {rel}")
            if stat.S_ISDIR(st.st_mode):
                dirs.append((rel, full, st))
            elif stat.S_ISREG(st.st_mode):
                files.append((rel, full, st))
            else:
                raise Err(f"Profile{n} contains a non-regular file: {rel}")
    return dirs, files

def chown_safe(path, uid, gid):
    if hasattr(os, "chown") and uid is not None and gid is not None:
        try:
            st = os.lstat(path)
            if (st.st_uid, st.st_gid) != (uid, gid):
                os.chown(path, uid, gid)
        except OSError:
            pass

def ensure_dir(path, stop_at):
    if os.path.islink(path):
        raise Err(f"{path} is a link: refusing")
    if os.path.isdir(path):
        return
    parent = os.path.dirname(path)
    if parent and parent != path and inside(parent, stop_at):
        ensure_dir(parent, stop_at)
    ps = os.stat(parent) if os.path.exists(parent) else None
    os.mkdir(path)
    try:
        os.chmod(path, 0o775)
    except OSError:
        pass
    if ps is not None:
        chown_safe(path, ps.st_uid, ps.st_gid)

def do_push(ctx, n):
    save_root, stage_root, ldata = ctx["save_root"], ctx["stage"], ctx["lepton_data"]
    target = os.path.join(save_root, f"Profile{n}")
    fresh = os.path.join(save_root, f".Profile{n}.h3vr2save_new")
    old = os.path.join(save_root, f".Profile{n}.h3vr2save_old")
    if os.path.lexists(old):
        return SWAP_ORPHAN
    try:
        ensure_dir(ldata, os.path.dirname(ldata))
        ensure_dir(save_root, ldata)
        owner_st = os.lstat(target) if (os.path.isdir(target) and not os.path.islink(target)) else os.lstat(save_root)
        uid, gid = owner_st.st_uid, owner_st.st_gid
        shutil.rmtree(stage_root, ignore_errors=True)
        shutil.rmtree(fresh, ignore_errors=True)
        os.makedirs(stage_root, mode=0o775, exist_ok=True)
        chown_safe(stage_root, uid, gid)
        want_top = f"Profile{n}"
        staged_top = os.path.join(stage_root, want_top)
        os.makedirs(staged_top, mode=0o775, exist_ok=True)
        chown_safe(staged_top, uid, gid)
        file_count = 0
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
            for m in tar:
                parts = [x for x in m.name.replace("\\", "/").split("/") if x and x != "."]
                if not parts or parts[0] != want_top or ".." in parts or m.name.startswith("/") or "\0" in m.name:
                    raise Err(f"invalid archive path: {m.name!r}")
                if not (m.isdir() or m.isreg()):
                    raise Err(f"refusing non-regular archive entry: {m.name!r}")
                if m.isreg() and is_meta(parts[-1]):
                    continue
                dst = os.path.join(stage_root, *parts)
                if m.isdir():
                    os.makedirs(dst, mode=0o775, exist_ok=True)
                    try:
                        os.chmod(dst, 0o775)
                    except OSError:
                        pass
                    chown_safe(dst, uid, gid)
                    continue
                parent = os.path.dirname(dst)
                os.makedirs(parent, mode=0o775, exist_ok=True)
                chown_safe(parent, uid, gid)
                src_f = tar.extractfile(m)
                left = m.size
                with open(dst, "wb") as out_f:
                    while left > 0:
                        chunk = src_f.read(min(left, 1 << 20))
                        if not chunk:
                            raise Err("pushed archive was cut off")
                        out_f.write(chunk)
                        left -= len(chunk)
                    out_f.flush()
                    os.fsync(out_f.fileno())
                try:
                    os.chmod(dst, 0o664)
                except OSError:
                    pass
                chown_safe(dst, uid, gid)
                file_count += 1
        if file_count == 0 or not os.path.isdir(staged_top):
            raise Err("staged profile holds no files")
        os.makedirs(fresh, mode=0o775)
        try:
            os.chmod(fresh, 0o775)
        except OSError:
            pass
        chown_safe(fresh, uid, gid)
        for root, dnames, fnames in os.walk(staged_top, topdown=True, followlinks=False):
            rel_root = os.path.relpath(root, staged_top)
            dst_root = fresh if rel_root == "." else os.path.join(fresh, rel_root)
            for d in dnames:
                dp = os.path.join(dst_root, d)
                os.makedirs(dp, mode=0o775, exist_ok=True)
                try:
                    os.chmod(dp, 0o775)
                except OSError:
                    pass
                chown_safe(dp, uid, gid)
            for fn in fnames:
                sp, fp = os.path.join(root, fn), os.path.join(dst_root, fn)
                with open(sp, "rb") as fi, open(fp, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 20)
                    fo.flush()
                    os.fsync(fo.fileno())
                try:
                    os.chmod(fp, 0o664)
                except OSError:
                    pass
                chown_safe(fp, uid, gid)
    except BaseException as e:
        shutil.rmtree(stage_root, ignore_errors=True)
        shutil.rmtree(fresh, ignore_errors=True)
        raise Err(f"staging failed: {e}")

    if os.path.lexists(old):
        return SWAP_ORPHAN
    if os.path.lexists(target):
        if os.path.islink(target) or not os.path.isdir(target):
            sys.stderr.write(f"{target} is not a folder\n")
            return SWAP_UNCHANGED
        try:
            os.rename(target, old)
        except OSError as e:
            sys.stderr.write(f"{e}\n")
            return SWAP_UNCHANGED
    try:
        os.rename(fresh, target)
    except OSError as e:
        sys.stderr.write(f"{e}\n")
        if os.path.lexists(old):
            try:
                os.rename(old, target)
            except OSError as re_err:
                sys.stderr.write(f"{re_err}\n")
                return SWAP_ROLLBACK_FAILED
        return SWAP_UNCHANGED
    shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(stage_root, ignore_errors=True)
    return 0

SRC = sys.argv[0] if sys.argv[0] not in ("", "-c") else None

def main():
    op = sys.argv[1]
    raw_args = sys.argv[2] if len(sys.argv) > 2 else "{}"
    args = json.loads(raw_args)
    if op == "running":
        ctx = context(require=True)
        print(json.dumps({"running": is_running(ctx)}))
        return 0
    if op == "push" and os.environ.get("H3VR2SAVE_NS") != "1":
        ctx = context(require=True)
        if is_running(ctx):
            raise Err("H3VR2 is running on the headset. Quit the game completely, then try again.")
        lock_fd = None
        if fcntl is not None:
            lock_path = os.path.join(ctx["base"], ".launch.lock")
            if os.path.islink(lock_path):
                raise Err(f"{lock_path} is a link: refusing")
            lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(lock_fd)
                raise Err("H3VR2 is running on the headset. Quit the game completely, then try again.")
        try:
            rc = enter_ns(op, raw_args, keep_fds=(lock_fd,) if lock_fd is not None else ())
            return do_push(ctx, int(args["n"])) if rc is None else rc
        finally:
            if lock_fd is not None:
                os.close(lock_fd)
    if op in ("probe", "profiles", "md5s", "pull", "state_probe") and os.environ.get("H3VR2SAVE_NS") != "1":
        ctx_pre = context(require=(op != "probe"))
        if op == "probe" and not ctx_pre["installed"]:
            print(json.dumps(ctx_pre))
            return 0
        rc = enter_ns(op, raw_args)
        if rc is not None:
            return rc
    if op == "push":
        return do_push(context(require=True), int(args["n"]))
    if op == "probe":
        ctx = context(require=False)
        if ctx["installed"]:
            profs, orphs = list_slots(ctx["save_root"])
            ctx = {**ctx, "profiles": profs, "orphans": orphs}
        print(json.dumps(ctx))
        return 0
    ctx = context(require=True)
    if op == "profiles":
        profs, orphs = list_slots(ctx["save_root"])
        print(json.dumps({"profiles": profs, "orphans": orphs, "save_root": ctx["save_root"]}))
        return 0
    n = int(args["n"])
    if op == "state_probe":
        sr = ctx["save_root"]
        bits = "".join("1" if os.path.lexists(p) else "0" for p in (
            os.path.join(sr, f"Profile{n}"),
            os.path.join(sr, f".Profile{n}.h3vr2save_old"),
            os.path.join(sr, f".Profile{n}.h3vr2save_new")))
        print(f"h3vr2save-state {bits}")
        return 0
    prof = os.path.join(ctx["save_root"], f"Profile{n}")
    _, files = walk_profile(prof, n)
    if op == "md5s":
        sums = {}
        for rel, full, _ in files:
            h = hashlib.md5()
            with open(full, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        break
                    h.update(b)
            sums[rel] = h.hexdigest()
        print(json.dumps({"md5s": sums}))
        return 0
    if op == "pull":
        dirs, _ = walk_profile(prof, n)
        top = f"Profile{n}"
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            ti = tarfile.TarInfo(top)
            ti.type, ti.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(ti)
            for rel, _, _ in dirs:
                dti = tarfile.TarInfo(f"{top}/{rel}")
                dti.type, dti.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(dti)
            for rel, full, st in files:
                fti = tarfile.TarInfo(f"{top}/{rel}")
                fti.type, fti.mode, fti.size, fti.mtime = tarfile.REGTYPE, 0o644, st.st_size, int(st.st_mtime)
                with open(full, "rb") as f:
                    tar.addfile(fti, f)
        sys.stdout.buffer.flush()
        return 0
    raise Err(f"unknown op {op!r}")

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Err as e:
        sys.stderr.write(f"{e}\n")
        sys.exit(1)
'''.strip()


# Wait: inside enter_ns when run via `python3 -c`, `sys.argv[0]` is `"-c"`, so let's pass `_REMOTE_PY` via env!
_REMOTE_PY = _REMOTE_PY.replace(
    'env = dict(os.environ, H3VR2SAVE_NS="1")\n    return subprocess.run([podman, "unshare", sys.executable or "python3", "-c", SRC, op, raw_args],',
    'code = os.environ.get("H3VR2SAVE_CODE") or ""\n    env = dict(os.environ, H3VR2SAVE_NS="1")\n    return subprocess.run([podman, "unshare", sys.executable or "python3", "-c", "import base64,os,zlib;exec(zlib.decompress(base64.b64decode(os.environ[\'H3VR2SAVE_B64\'])))", op, raw_args],'
)
# The script runs from `-c`, where it has no file to re-run inside `podman unshare`; the
# replace above makes it re-run itself from H3VR2SAVE_B64 instead. Fail at import, not on the
# headset, if an edit to the script ever stops that replace from matching.
assert "H3VR2SAVE_B64" in _REMOTE_PY.split("def enter_ns", 1)[1], "enter_ns patch did not apply"


def remote_command(op: str, args: dict | None = None) -> str:
    """POSIX shell command string executed over SSH on the Steam Frame (zlib+base64 keeps the
    Windows ssh.exe command line ~4 KB, well below CreateProcess's 32,767-char limit)."""
    import base64
    import zlib

    b64 = base64.b64encode(zlib.compress(_REMOTE_PY.encode("utf-8"), 9)).decode("ascii")
    boot = "import base64,os,zlib;exec(zlib.decompress(base64.b64decode(os.environ['H3VR2SAVE_B64'])))"
    raw = json.dumps(args or {}, separators=(",", ":"))
    q = shlex.quote
    return f"H3VR2SAVE_B64={b64} python3 -c {q(boot)} {q(op)} {q(raw)}"


# --- discovery (ssh, FramePort config, USB/hotspot links) ----------------------------------

def ssh_names() -> list[str]:
    return ["ssh.exe", "ssh"] if sys.platform == "win32" else ["ssh"]


def find_ssh(setting: str | None = None) -> Path | None:
    if setting:
        p = Path(setting).expanduser()
        cands = [p / n for n in ssh_names()] if p.is_dir() else [p]
        for c in cands:
            if c.is_file():
                return c
    for name in ssh_names():
        found = shutil.which(name)
        if found:
            return Path(found)
    if sys.platform == "win32":
        sysroot = Path(os.environ.get("SystemRoot") or r"C:\Windows")
        cand = sysroot / "System32" / "OpenSSH" / "ssh.exe"
        if cand.is_file():
            return cand
    return None


def frameport_data_dir() -> Path:
    """Where FramePort stores frames.json, ssh/ and library.json on this PC."""
    if os.environ.get("FRAMEPORT_HOME"):
        return Path(os.environ["FRAMEPORT_HOME"]).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "FramePort"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FramePort"
    xdg = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return xdg / "frameport"


def parse_frame_target(text: str) -> FrameTarget:
    m = _TARGET_RE.fullmatch(text.strip())
    if not m:
        raise ValueError(f"invalid Steam Frame address {text!r} (expected [user@]host[:port])")
    user = m["user"] or DEFAULT_USER
    port = int(m["port"]) if m["port"] else DEFAULT_PORT
    return FrameTarget(host=m["host"], user=user, port=port)


def parse_frame_targets(text: str) -> list[FrameTarget]:
    items = [part.strip() for part in re.split(r"[,;\r\n]+", text.strip()) if part.strip()]
    out: list[FrameTarget] = []
    seen: set[tuple[str, str, int]] = set()
    for item in items:
        t = parse_frame_target(item)
        key = (t.host, t.user, t.port)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def frame_address_setting_ok(setting: str | None) -> bool:
    if not setting or not setting.strip():
        return True
    try:
        return bool(parse_frame_targets(setting))
    except ValueError:
        return False


def frame_key_setting_error(setting: str | None) -> str | None:
    """None when valid (or empty), else a user-facing message explaining why the key path cannot be used."""
    if not setting or not setting.strip():
        return None
    p = Path(setting.strip()).expanduser()
    if p.name.endswith(".pub"):
        priv = p.with_name(p.name[:-4])
        hint = f": choose {priv.name} (without .pub) instead" if priv.is_file() else ""
        return f"{p.name} is a public SSH key (.pub){hint}."
    if not p.is_file():
        return f"There is no SSH private key file at:\n{p}"
    return None


def _saved_frameport_targets(data_dir: Path) -> list[FrameTarget]:
    path = data_dir / "frames.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[FrameTarget] = []
    for entry in raw:
        if not isinstance(entry, dict) or not isinstance(entry.get("host"), str):
            continue
        try:
            out.append(FrameTarget(
                host=entry["host"].strip(),
                user=str(entry.get("user") or DEFAULT_USER).strip(),
                port=int(entry.get("port") or DEFAULT_PORT),
                name=str(entry.get("name") or "").strip(),
            ))
        except (ValueError, TypeError):
            continue
    return out


def local_ipv4s() -> set[str]:
    """IPv4 interface addresses of this PC, used to detect the Frame's USB (10.86.200.x) or hotspot link."""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmds = [["ipconfig"]] if sys.platform == "win32" else [["ip", "-4", "-o", "addr", "show"], ["ifconfig"]]
    texts = []
    for cmd in cmds:
        try:
            # bytes, decoded leniently: ipconfig prints in the console code page, and adapter
            # names in another language must not break discovery
            p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
                               shell=False, **kwargs)
            if p.stdout:
                texts.append(p.stdout.decode(errors="replace"))
        except (OSError, subprocess.SubprocessError):
            continue
    blob = "\n".join(texts)
    found = re.findall(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", blob) + re.findall(
        r"IPv4[^:\n]*:\s*(\d+\.\d+\.\d+\.\d+)", blob)
    return set(found)


def discover_frame_targets(setting: str | None = None, *, data_dir: Path | None = None,
                           ips: set[str] | None = None) -> list[FrameTarget]:
    """Candidate Steam Frame SSH endpoints, fastest direct links (USB, hotspot) first.

    When `setting` is non-empty, only the user's configured address(es) are returned.
    """
    if setting and setting.strip():
        return parse_frame_targets(setting)
    base = data_dir if data_dir is not None else frameport_data_dir()
    saved = _saved_frameport_targets(base)
    default_user = saved[0].user if saved else DEFAULT_USER
    default_name = saved[0].name if saved else ""
    own_ips = ips if ips is not None else local_ipv4s()

    candidates: list[FrameTarget] = []
    if any(ip.startswith("10.86.200.") and ip != FRAME_USB_IP for ip in own_ips):
        candidates.append(FrameTarget(FRAME_USB_IP, default_user, DEFAULT_PORT, default_name))
    if any(ip.startswith("10.35.78.") and ip != FRAME_HOTSPOT_IP for ip in own_ips):
        candidates.append(FrameTarget(FRAME_HOTSPOT_IP, default_user, DEFAULT_PORT, default_name))
    candidates.extend(saved)

    out: list[FrameTarget] = []
    seen: set[tuple[str, str, int]] = set()
    for t in candidates:
        key = (t.host, t.user, t.port)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def ssh_reachable(target: FrameTarget, timeout: float = 1.2) -> bool:
    """True when an SSH server answers on target.host:target.port."""
    try:
        with socket.create_connection((target.clean_host, target.port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            return sock.recv(8).startswith(b"SSH-")
    except OSError:
        return False


def reachable_targets(targets: list[FrameTarget], timeout: float = 1.2) -> list[FrameTarget]:
    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        up = list(pool.map(lambda t: ssh_reachable(t, timeout), targets))
    return [t for t, ok in zip(targets, up) if ok]


# --- OpenSSH runner & key staging ----------------------------------------------------------

def frameport_key_files(key_setting: str | None = None, *, data_dir: Path | None = None) -> list[Path]:
    """Private SSH keys from Settings and FramePort (<FramePort>/ssh and library.json extra_keys)."""
    base = data_dir if data_dir is not None else frameport_data_dir()
    out: list[Path] = []
    if key_setting and key_setting.strip():
        p = Path(key_setting.strip()).expanduser()
        if p.is_file() and not p.name.endswith(".pub"):
            out.append(p)
    ssh_folder = base / "ssh"
    for name in ("id_ed25519", "id_rsa"):
        cand = ssh_folder / name
        if cand.is_file() and cand not in out:
            out.append(cand)
    lib_path = base / "library.json"
    try:
        lib = json.loads(lib_path.read_text(encoding="utf-8"))
        extra = (lib.get("settings") or {}).get("ssh.extra_keys") or []
    except (OSError, ValueError, AttributeError):
        extra = []
    if isinstance(extra, str):
        extra = [extra]
    if isinstance(extra, list):
        for item in extra:
            if isinstance(item, str) and item.strip():
                cand = Path(item.strip()).expanduser()
                if cand.is_file() and not cand.name.endswith(".pub") and cand not in out:
                    out.append(cand)
    return out


def default_user_key_files() -> list[Path]:
    """Standard ~/.ssh private keys (staged as private copies on Windows when ACLs are too open)."""
    folders = [Path.home() / ".ssh"] + ([Path.home() / "ssh"] if sys.platform == "win32" else [])
    out: list[Path] = []
    for folder in folders:
        for name in ("id_ed25519", "id_rsa", "id_ecdsa"):
            cand = folder / name
            if cand.is_file() and cand not in out:
                out.append(cand)
    return out


_cached_sid: list[str | None] = []


def _windows_sid() -> str | None:
    if _cached_sid:
        return _cached_sid[0]
    kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    try:
        out = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], timeout=10, **kwargs)
    except (OSError, subprocess.SubprocessError):
        _cached_sid.append(None)
        return None
    m = re.search(rb"S-1-[0-9]+(?:-[0-9]+)+", out)
    sid = m.group(0).decode("ascii") if m else None
    _cached_sid.append(sid)
    return sid


@contextlib.contextmanager
def _staged_keys(keys: list[Path]):
    """Stage private copies of SSH keys with strict permissions (Windows OpenSSH refuses keys with
    inherited ACLs, such as keys inside %LOCALAPPDATA%/FramePort/ssh)."""
    if not keys:
        yield []
        return
    with tempfile.TemporaryDirectory(prefix="h3vr2save-ssh-") as tmp:
        root = Path(tmp)
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
        sid = _windows_sid() if sys.platform == "win32" else None
        if sid:
            subprocess.run(["icacls", str(root), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, **kwargs)
        elif sys.platform != "win32":
            root.chmod(0o700)
        staged: list[Path] = []
        for i, src in enumerate(keys):
            dst = root / f"key{i}"
            try:
                shutil.copyfile(src, dst)
            except OSError:
                continue
            if sid:
                subprocess.run(["icacls", str(dst), "/inheritance:r", "/remove:g", "*S-1-3-4",
                                "/grant:r", f"*{sid}:F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, **kwargs)
            elif sys.platform != "win32":
                dst.chmod(0o600)
            staged.append(dst)
        yield staged


def _seed_known_hosts(known_hosts: Path, fp_known_hosts: Path) -> None:
    """Copy pinned host keys from FramePort's known_hosts that we haven't recorded yet."""
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    if not sys.platform == "win32":
        with contextlib.suppress(OSError):
            known_hosts.parent.chmod(0o700)
    known_hosts.touch(exist_ok=True)
    if not fp_known_hosts.is_file():
        return
    try:
        ours = known_hosts.read_text(encoding="utf-8", errors="replace").splitlines()
        theirs = fp_known_hosts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    existing_hosts = {line.split()[0] for line in ours if line.strip() and not line.lstrip().startswith("#")}
    added = []
    for line in theirs:
        parts = line.split()
        if len(parts) >= 3 and not parts[0].startswith("#") and parts[0] not in existing_hosts:
            existing_hosts.add(parts[0])
            added.append(line)
    if added:
        prefix = "\n" if ours and not ours[-1].endswith("\n") else ""
        with open(known_hosts, "a", encoding="utf-8") as f:
            if ours:
                f.write("\n")
            f.write("\n".join(added) + "\n")


def subprocess_ssh_runner(ssh: Path, *, key_setting: str | None = None,
                          known_hosts: Path | None = None,
                          data_dir: Path | None = None) -> FrameRunner:
    """A FrameRunner that invokes OpenSSH `ssh` to run `_REMOTE_PY` on a Steam Frame."""
    fp_dir = data_dir if data_dir is not None else frameport_data_dir()

    def run(target: FrameTarget, op: str, args: dict | None = None,
            stdin: bytes = b"", timeout: float = 120) -> tuple[int, bytes, bytes]:
        kh = known_hosts
        tmp_kh_dir = None
        if kh is None:
            tmp_kh_dir = tempfile.TemporaryDirectory(prefix="h3vr2save-kh-")
            kh = Path(tmp_kh_dir.name) / "known_hosts"
        try:
            _seed_known_hosts(kh, fp_dir / "ssh" / "known_hosts")
            strict_keys = frameport_key_files(key_setting, data_dir=fp_dir)
            modes = [False, True] if strict_keys else [True]
            last: tuple[int, bytes, bytes] = (255, b"", b"SSH authentication failed")
            for relaxed in modes:
                keys = strict_keys + (default_user_key_files() if relaxed else [])
                dedup_keys = list(dict.fromkeys(keys))
                with _staged_keys(dedup_keys) as staged:
                    cmd = [
                        str(ssh),
                        "-F", os.devnull,
                        "-T",
                        "-o", "BatchMode=yes",
                        *([] if relaxed or not staged else ["-o", "IdentitiesOnly=yes"]),
                        *[item for k in staged for item in ("-i", str(k))],
                        "-o", "StrictHostKeyChecking=accept-new",
                        "-o", f"UserKnownHostsFile={kh.as_posix()}",
                        "-o", f"GlobalKnownHostsFile={os.devnull}",
                        "-o", "ConnectTimeout=10",
                        "-o", "ServerAliveInterval=10",
                        "-o", "ServerAliveCountMax=3",
                        "-p", str(target.port),
                        "-l", target.user,
                        "--", target.clean_host,
                        remote_command(op, args),
                    ]
                    kwargs: dict = {}
                    if sys.platform == "win32":
                        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    try:
                        p = subprocess.run(cmd, input=stdin, capture_output=True, timeout=timeout,
                                           shell=False, **kwargs)
                    except subprocess.TimeoutExpired:
                        return 124, b"", f"ssh timed out after {timeout:g}s".encode()
                    except OSError as e:
                        return 127, b"", f"cannot run ssh: {e}".encode()
                    last = (p.returncode, p.stdout or b"", p.stderr or b"")
                    err_low = last[2].decode("utf-8", "replace").lower()
                    if last[0] != 255 or not any(tok in err_low for tok in _AUTH_REFUSED):
                        return last
            return last
        finally:
            if tmp_kh_dir is not None:
                tmp_kh_dir.cleanup()

    return run


# --- SteamFrame device ---------------------------------------------------------------------

DEFAULT_FRAME_SAVE_ROOT = (
    f"/home/steamos/Applications/quest-frame/{PACKAGE}/lepton-data"
    f"/external/Android/data/{PACKAGE}/files/SaveData"
)


def _text(b: bytes) -> str:
    return b.decode("utf-8", "replace")


def _clean_ssh_err(err: str, target: FrameTarget) -> str:
    lines = [ln.strip() for ln in err.splitlines()
             if ln.strip() and not ln.lower().startswith("warning: permanently added ")]
    detail = " ".join(lines)
    if any(tok in detail.lower() for tok in _AUTH_REFUSED):
        return (f"SSH login to {target.user}@{target.host}:{target.port} was refused. "
                f"Run FramePort's Steam Frame setup on this PC (or choose your SSH key in Settings).")
    if "remote host identification has changed" in detail.lower():
        return (f"The SSH host key of {target.host} has changed since this PC last connected — "
                f"refusing to connect in case another device has this address.")
    return detail


def _extract_pulled_tar(raw: bytes, n: int, tmp: Path) -> Path:
    """Safely unpack a pulled `Profile<n>` tar stream into `tmp` and return `tmp / Profile<n>`."""
    want_top = f"Profile{n}"
    root = tmp.resolve()
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
            for m in tar:
                parts = [x for x in m.name.replace("\\", "/").split("/") if x and x != "."]
                if not parts or parts[0] != want_top or ".." in parts or m.name.startswith("/") or "\0" in m.name:
                    raise SshError(f"pull of Profile{n} returned an unsafe path: {m.name!r}")
                if not (m.isdir() or m.isreg()):
                    raise SshError(f"pull of Profile{n} returned a non-regular entry: {m.name!r}")
                if m.isreg() and copier.is_os_metadata(parts[-1]):
                    continue
                dst = (root / Path(*parts)).resolve()
                if dst != root and root not in dst.parents:
                    raise SshError(f"pull of Profile{n} escaped staging: {m.name!r}")
                if m.isdir():
                    dst.mkdir(parents=True, exist_ok=True)
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    src_f = tar.extractfile(m)
                    if src_f is None:
                        raise SshError(f"pull of Profile{n} had an unreadable file: {m.name!r}")
                    with open(dst, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f, 1 << 20)
    except (tarfile.TarError, EOFError, OSError) as e:
        if isinstance(e, SshError):
            raise
        raise SshError(f"pull of Profile{n} produced an unreadable archive: {e}") from e
    return tmp / want_top


def _pack_profile_tar(src: Path, n: int) -> bytes:
    """Pack local folder `src` into a clean PAX tar under `Profile<n>/`, excluding OS metadata."""
    dirs, files = copier._walk(src)
    top = f"Profile{n}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        ti = tarfile.TarInfo(top)
        ti.type, ti.mode = tarfile.DIRTYPE, 0o775
        tar.addfile(ti)
        for rel in dirs:
            dti = tarfile.TarInfo(f"{top}/{rel.as_posix()}")
            dti.type, dti.mode = tarfile.DIRTYPE, 0o775
            tar.addfile(dti)
        for rel in files:
            full = src / rel
            st = full.stat()
            fti = tarfile.TarInfo(f"{top}/{rel.as_posix()}")
            fti.type, fti.mode, fti.size, fti.mtime = tarfile.REGTYPE, 0o664, st.st_size, int(st.st_mtime)
            with open(full, "rb") as f:
                tar.addfile(fti, f)
    return buf.getvalue()


class SteamFrame(RemoteHeadset):
    def __init__(self, run: FrameRunner, target: FrameTarget, *, serial: str | None = None,
                 save_root: str = DEFAULT_FRAME_SAVE_ROOT):
        self._run = run
        self.target = target
        self.serial = serial or target.clean_host
        self.save_root = save_root

    @property
    def stage_root(self) -> str:
        # <base>/lepton-data/external/Android/data/<pkg>/.h3vr2save_stage
        parent = self.save_root.rsplit("/files/SaveData", 1)[0]
        return f"{parent}/.h3vr2save_stage"

    def _call_json(self, op: str, args: dict | None = None, timeout: float = 120) -> dict:
        rc, out, err = self._run(self.target, op, args, timeout=timeout)
        err_text = _clean_ssh_err(_text(err), self.target)
        out_text = _text(out).strip()
        if rc != 0:
            raise SshError(err_text or out_text or f"Steam Frame command {op} failed (rc={rc})")
        line = next((ln for ln in reversed(out_text.splitlines()) if ln.strip().startswith("{")), "")
        try:
            return json.loads(line)
        except ValueError as e:
            raise SshError(f"unexpected reply from Steam Frame ({op}): {(err_text or out_text)[:300]}") from e

    def probe(self) -> dict:
        """Fetch installation, version, save_root, profiles and orphans in one SSH round-trip."""
        info = self._call_json("probe", timeout=30)
        if info.get("save_root"):
            self.save_root = str(info["save_root"])
        mid = str(info.get("machine_id") or "").strip()
        if mid and self.serial == self.target.clean_host:
            self.serial = f"frame-{mid}"
        return info

    def game_installed(self) -> bool:
        return bool(self.probe().get("installed"))

    def game_version(self) -> str | None:
        v = self.probe().get("version")
        return str(v) if v else None

    def is_game_running(self) -> bool:
        """True if H3VR2 is running on the Steam Frame; raises SshError if it cannot be checked."""
        return bool(self._call_json("running", timeout=30).get("running"))

    def profiles(self) -> list[int]:
        data = self._call_json("profiles", timeout=30)
        if data.get("save_root"):
            self.save_root = str(data["save_root"])
        return [int(x) for x in data.get("profiles") or []]

    def orphaned_profiles(self) -> list[int]:
        data = self._call_json("profiles", timeout=30)
        if data.get("save_root"):
            self.save_root = str(data["save_root"])
        return [int(x) for x in data.get("orphans") or []]

    def pull_profile(self, n: int, dest: Path) -> Path:
        dest = Path(dest)
        final = dest / f"Profile{n}"
        if final.exists():
            raise SshError(f"{final} already exists; pull into a new folder")
        dest.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".pull-", dir=dest))
        try:
            rc, out, err = self._run(self.target, "pull", {"n": n}, timeout=600)
            if rc != 0:
                detail = _clean_ssh_err(_text(err), self.target) or _text(out).strip()
                raise SshError(f"pull of Profile{n} failed: {detail}")
            pulled = _extract_pulled_tar(out, n, tmp)
            if not pulled.is_dir():
                raise SshError(f"pull of Profile{n} produced no Profile{n} folder")
            _replace_retrying(pulled, final)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return final

    def push_profile(self, src: Path, n: int) -> None:
        src = Path(src)
        if not src.is_dir() or not any(p.is_file() and not copier.is_os_metadata(p.name)
                                       for p in src.rglob("*")):
            raise SshError(f"{src} is not a folder containing files; refusing to replace Profile{n}")
        if n in self.orphaned_profiles():
            raise SshError(self._orphan_message(n, f"{self.save_root}/.Profile{n}.h3vr2save_old"))
        try:
            payload = _pack_profile_tar(src, n)
        except OSError as e:
            raise SshError(f"cannot prepare Profile{n} for upload: {e}") from e
        target = f"{self.save_root}/Profile{n}"
        fresh = f"{self.save_root}/.Profile{n}.h3vr2save_new"
        old = f"{self.save_root}/.Profile{n}.h3vr2save_old"
        rc, out, err = self._run(self.target, "push", {"n": n}, stdin=payload, timeout=600)
        if rc == 0:
            return
        detail = _clean_ssh_err(_text(err), self.target) or _text(out).strip()
        if rc == 1 and ("staging failed:" in detail or "is running" in detail
                        or "not installed" in detail or "is a link" in detail
                        or "files are missing" in detail):
            raise SshError(f"push failed: {detail}")
        prc, pout, _ = self._run(self.target, "state_probe", {"n": n}, timeout=30)
        m = _STATE.search(_text(pout)) if prc == 0 else None
        raise SshError(self._format_swap_failure(
            n, rc, detail, target, fresh, old, self.stage_root, m.group(1) if m else None))

    def remote_md5s(self, n: int) -> dict[str, str]:
        data = self._call_json("md5s", {"n": n}, timeout=120)
        raw = data.get("md5s")
        if not isinstance(raw, dict):
            raise SshError(f"md5 of Profile{n} failed: invalid response")
        return {str(k): str(v).lower() for k, v in raw.items()
                if not copier.is_os_metadata(str(k).rsplit("/", 1)[-1])}
