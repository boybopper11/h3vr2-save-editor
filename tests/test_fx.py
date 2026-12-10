"""Facility animations: keyframes, when they play, the burst, and the Settings switch."""
import random

import pytest
from PySide6.QtCore import QPointF, QSettings
from PySide6.QtWidgets import QWidget

from h3vr2save.ui import fx, theme
from h3vr2save.ui.settings import AppSettings, SettingsDialog
from test_ui import CAPSULE, make_window, no_unexpected_dialogs, settings, store, sync_workers  # noqa: F401


@pytest.fixture
def facility(qapp):
    theme.apply(qapp, "facility")
    fx.set_enabled(True)
    yield qapp
    theme.apply(qapp, "system")
    fx.set_enabled(True)


def test_keyframes_rest_until_the_shot_then_return():
    assert fx.recoil(0.5) == (0, 0)
    assert fx.recoil(0.72) == pytest.approx((-5, -14))
    assert fx.recoil(1.0) == pytest.approx((0, 0))
    assert fx.flash(0.5)[0] == 0 and fx.flash(0.72)[0] == pytest.approx(1)
    assert fx.shot(0.94) == pytest.approx((1, 30, 540))
    assert fx.fly(0.5)[0] == 0 and fx.fly(1.0) == pytest.approx((1, 470, -14, 720))
    assert fx.wobble(0.5) == (1, 1, 0) and fx.wobble(0.89) == pytest.approx((1.15, .85, -6))


def test_keyframes_ease_between_frames():
    mid = fx.keyframes(0.5, [(0, (0.0,)), (1, (10.0,))])[0]
    assert mid == pytest.approx(5)
    assert fx.keyframes(0.25, [(0, (0.0,)), (1, (10.0,))])[0] < 2.5  # eased, not linear


def test_art_files_are_there_and_load():
    assert fx.missing_art() == []


def test_widgets_play_only_in_facility_with_animations_on(qtbot, facility):
    scene, logo, gun = fx.GunScene(), fx.Logo(), fx.ToolbarGun()
    for w in (scene, logo, gun):
        qtbot.addWidget(w)
        w.show()
    assert all(w.is_playing() for w in (scene, logo, gun))
    fx.set_enabled(False)
    assert not any(w.is_playing() for w in (scene, logo, gun))
    assert scene.phase() is None  # the resting frame
    fx.set_enabled(True)
    theme.apply(facility, "dark")
    fx.sync_all()
    assert not any(w.is_playing() for w in (scene, logo, gun))


def test_hidden_widgets_stop_their_timers(qtbot, facility):
    scene = fx.GunScene()
    qtbot.addWidget(scene)
    scene.show()
    assert scene.is_playing()
    scene.hide()
    assert not scene.is_playing()


def test_every_frame_paints(qtbot, facility):
    for cls in (fx.GunScene, fx.Logo, fx.ToolbarGun):
        w = cls()
        qtbot.addWidget(w)
        w.resize(w.sizeHint().expandedTo(w.minimumSize()))
        w.show()
        for t in (0.0, 0.71, 0.72, 0.75, 0.9, 0.99):
            w.phase = lambda offset=0.0, t=t: (t + offset) % 1.0
            assert not w.grab().isNull()


def test_burst_paths_follow_venture_and_end():
    dog = fx._Dog(random.Random(1))
    assert 1.3 <= dog.duration <= 1.8
    start = dog.at(0)
    assert start[:2] == (0, 0) and start[3] == pytest.approx(.4)
    assert dog.at(dog.duration) is None


def test_burst_removes_itself(qtbot, facility):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(400, 300)
    host.show()
    b = fx.burst(host, QPointF(200, 50))
    assert b is not None and len(b.dogs) == fx.Burst.COUNT
    del b
    qtbot.waitUntil(lambda: not host.findChildren(fx.Burst), timeout=4000)  # deleted itself


def test_no_burst_when_animations_are_off(qtbot, facility):
    host = QWidget()
    qtbot.addWidget(host)
    fx.set_enabled(False)
    assert fx.burst(host, QPointF(0, 0)) is None
    theme.apply(facility, "system")
    fx.set_enabled(True)
    assert fx.burst(host, QPointF(0, 0)) is None  # other themes have no animations


def test_animations_setting_defaults_on_and_saves(tmp_path, qtbot):
    s = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert s.animations
    d = SettingsDialog(s)
    qtbot.addWidget(d)
    assert d.animations.isChecked()
    d.animations.setChecked(False)
    d._accept()
    assert s.animations is False


def test_window_shows_the_facility_header_and_start_scene(qtbot, store, settings, tmp_path,
                                                         profile_copy, facility):
    w = make_window(qtbot, store, settings, tmp_path)
    w.theme_changed()
    assert all(a.isVisible() for a in w._facility_actions)
    assert not w.welcome.isHidden()  # nothing open yet
    w.open_folder(profile_copy)
    qtbot.waitUntil(lambda: w.profile is not None)
    assert w.welcome.isHidden()
    theme.apply(facility, "system")
    w.theme_changed()
    assert not any(a.isVisible() for a in w._facility_actions)


def test_placing_an_item_bursts(qtbot, store, settings, tmp_path, profile_copy, facility,
                                monkeypatch):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    qtbot.waitUntil(lambda: w.profile is not None)
    calls = []
    monkeypatch.setattr(fx, "burst", lambda window, origin: calls.append(origin))
    w.storage.start_placing(w.storage.addable_items()[0])
    w.storage._place_first_free()
    assert len(calls) == 1


def test_sync_skips_widgets_that_were_deleted(qtbot, facility):
    from shiboken6 import delete
    gone, kept = fx.Logo(), fx.Logo()
    qtbot.addWidget(kept)
    delete(gone)  # the Python object stays in the live set, the Qt widget does not
    fx.sync_all()  # no error
    assert gone not in fx._live and kept in fx._live
