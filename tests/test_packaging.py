"""Packaging support: the --smoke-test flag and finding catalog/ in a frozen build."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

from h3vr2save import app
from h3vr2save.catalog import pick_catalog
from h3vr2save.ui import main_window as mw

REPO = Path(__file__).resolve().parents[1]


def test_catalog_dir_in_checkout_holds_a_catalog():
    assert pick_catalog(mw.catalog_dir(), None).exists()


def test_catalog_dir_uses_pyinstaller_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert mw.catalog_dir() == tmp_path / "catalog"


def test_spec_bundles_the_catalog():
    spec = (REPO / "h3vr2save.spec").read_text(encoding="utf-8")
    assert "catalog" in spec and "H3VR2SaveEditor" in spec


@pytest.mark.parametrize("path", sorted((REPO / "catalog").glob("*.json")), ids=lambda p: p.name)
def test_every_shipped_catalog_loads_for_its_version(path):
    """Each catalog/<gameVersion>.json loads and is picked for its own game version."""
    from h3vr2save.catalog import Catalog
    assert Catalog.load(path).game_version == path.stem
    assert pick_catalog(REPO / "catalog", path.stem) == path


def test_spec_bundles_every_catalog_file():
    spec = (REPO / "h3vr2save.spec").read_text(encoding="utf-8")
    assert '(ROOT / "catalog").glob("*.json")' in spec
    assert {"20261119E.json", "20261124C.json"} <= {p.name for p in (REPO / "catalog").glob("*.json")}


def test_spec_and_package_data_bundle_the_theme_files():
    spec = (REPO / "h3vr2save.spec").read_text(encoding="utf-8")
    assert '("fonts", "*.ttf"), ("icons", "*.png"), ("art", "*.svg")' in spec
    assert '"fonts/*.ttf", "icons/*.png", "art/*.svg"' in (REPO / "pyproject.toml").read_text(
        encoding="utf-8")


def test_smoke_test_fails_when_theme_files_are_missing(qapp, monkeypatch, tmp_path):
    from h3vr2save.ui import theme
    monkeypatch.setattr(theme, "ICON_DIR", tmp_path)
    assert app.main(["--smoke-test"]) == 1


def test_smoke_test_returns_zero_and_prints_ok(qapp, capsys):
    assert app.main(["--smoke-test"]) == 0
    assert capsys.readouterr().out.strip() == "ok"


def test_smoke_test_runs_as_a_module(tmp_path):
    env = {**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"}
    r = subprocess.run([sys.executable, "-m", "h3vr2save.app", "--smoke-test"], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "ok"


def test_smoke_test_writes_output_file(qapp, tmp_path, capsys):
    out = tmp_path / "smoke.txt"
    assert app.main([f"--smoke-test={out}"]) == 0
    assert out.read_text(encoding="utf-8").strip() == "ok"
    assert capsys.readouterr().out == ""
    out2 = tmp_path / "smoke2.txt"
    assert app.main(["--smoke-test", str(out2)]) == 0
    assert out2.read_text(encoding="utf-8").strip() == "ok"


def test_smoke_test_survives_no_stdout(qapp, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)  # a windowed build can start with no stdout
    assert app.main(["--smoke-test"]) == 0


def test_smoke_test_does_not_touch_real_settings(qapp, monkeypatch):
    from PySide6.QtCore import QSettings
    seen = []
    real = QSettings.__init__

    def spy(self, *a, **k):
        seen.append(a)
        real(self, *a, **k)
    monkeypatch.setattr(QSettings, "__init__", spy)
    assert app.main(["--smoke-test"]) == 0
    assert seen and all(len(a) == 2 and str(a[0]).endswith("settings.ini") for a in seen)


def test_license_texts_ship_in_release_workflow():
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt"):
        text = (REPO / "LICENSES" / name).read_text(encoding="utf-8")
        assert "Version 3, 29 June 2007" in text
    wf = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert wf.count("LICENSES") >= 3 and "lipo -archs" in wf


# --- release workflow (final review M4, M5) ------------------------------------------------

def _workflow(name):
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((REPO / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def _steps(wf, job="build"):
    return wf["jobs"][job]["steps"]


def _step(wf, name):
    return next(s for s in _steps(wf) if s.get("name") == name)


def test_workflows_are_valid_yaml():
    for name in ("ci.yml", "release.yml"):
        assert isinstance(_workflow(name)["jobs"], dict)


def test_release_smoke_tests_use_native_platform_plugins():
    """M4: offscreen only for pytest; the frozen app's smoke test loads the real platform plugin
    (Windows/macOS natively, Linux under xvfb-run)."""
    wf = _workflow("release.yml")
    assert "QT_QPA_PLATFORM" not in wf["jobs"]["build"].get("env", {})
    assert _step(wf, "Test")["env"]["QT_QPA_PLATFORM"] == "offscreen"
    smokes = [s for s in _steps(wf) if "smoke" in s.get("name", "").lower()]
    assert len(smokes) == 4  # Windows, Linux, macOS, and the installed .deb
    for s in smokes:
        assert "QT_QPA_PLATFORM" not in s.get("env", {}) and "offscreen" not in s["run"]
    assert "xvfb-run" in _step(wf, "Smoke test (Linux)")["run"]
    apt = _step(wf, "Qt runtime libraries (Linux)")["run"].split()
    for pkg in ("xvfb", "libxcb-cursor0", "libxkbcommon-x11-0", "libxcb-icccm4", "libxcb-image0",
                "libxcb-keysyms1", "libxcb-randr0", "libxcb-render-util0", "libxcb-shape0",
                "libxcb-xinerama0"):
        assert pkg in apt, pkg
    ci = _workflow("ci.yml")
    assert ci["jobs"]["test"]["env"]["QT_QPA_PLATFORM"] == "offscreen"


def test_release_pins_pyside6():
    """M5: releases install the exact PySide6 in release-constraints.txt."""
    pins = (REPO / "release-constraints.txt").read_text(encoding="utf-8").split()
    pyside = [p for p in pins if p.lower().startswith("pyside6==")]
    assert len(pyside) == 1 and re.fullmatch(r"(?i)pyside6==\d+\.\d+\.\d+", pyside[0])
    version = pyside[0].split("==")[1]
    for dep in ("shiboken6", "PySide6_Essentials", "PySide6_Addons"):
        assert f"{dep}=={version}" in pins, dep
    install = _step(_workflow("release.yml"), "Install")["run"]
    assert "-c release-constraints.txt" in install


def test_release_builds_and_installs_a_deb():
    """The .deb is built from the tested Linux folder, installed and smoke-tested in CI, and
    uploaded with the other assets."""
    wf = _workflow("release.yml")
    assert _step(wf, "Package .deb (Linux)")["if"] == "runner.os == 'Linux'"
    run = _step(wf, "Package .deb (Linux)")["run"]
    assert "dpkg-deb --root-owner-group --build" in run and "Package: h3vr2-save-editor" in run
    install = _step(wf, "Install the .deb and smoke test the installed copy (Linux)")["run"]
    assert "apt-get install -y" in install and "--smoke-test" in install
    upload = next(s for s in _steps(wf) if s.get("uses") == "actions/upload-artifact@v4")
    assert "H3VR2SaveEditor-*.deb" in upload["with"]["path"]
