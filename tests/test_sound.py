"""Sounds: the synthesis, the WAV files, the settings, and which control plays what.

Every test runs with the recording backend from conftest, so nothing here touches an audio
device."""
import io
import math
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QListWidget, QMessageBox,
                               QPushButton, QTabBar, QToolButton, QVBoxLayout, QWidget)

from h3vr2save import app
from h3vr2save.ui import sound, theme
from h3vr2save.ui.settings import AppSettings, SettingsDialog
from test_ui import Dialogs, make_window, no_unexpected_dialogs, settings, store, sync_workers  # noqa: F401

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def music():
    return sound.render_music()


# --- synthesis ------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", sound.EFFECTS)
def test_every_effect_is_audible_and_never_clips(name):
    buf = sound.render_effect(name)
    assert max(abs(x) for x in buf) * sound.OUTPUT_GAIN <= 1.0
    assert sum(x * x for x in buf) > 0
    assert abs(buf[-1]) < .001  # faded out by the end of its file


def test_effects_are_the_same_every_time():
    assert sound.wav_bytes(sound.render_effect("open"), sound.RATE) == sound.wav_bytes(
        sound.render_effect("open"), sound.RATE)


def test_music_is_four_bars_and_loops_without_a_click(music):
    assert len(music) == round(4 * 4 * 60 / 92 * sound.MUSIC_RATE)
    assert max(abs(x) for x in music) * sound.OUTPUT_GAIN <= 1.0
    assert abs(music[0] - music[-1]) < .02  # the tail was folded back onto the start


def test_filters_match_web_audio():
    rate = 44100
    low, high = sound.Biquad("lowpass", 1000, 0, rate), sound.Biquad("highpass", 1000, 0, rate)
    for _ in range(4000):
        lo, hi = low(1.0), high(1.0)
    assert lo == pytest.approx(1.0, abs=1e-3)  # a lowpass passes a steady level
    assert hi == pytest.approx(0.0, abs=1e-3)  # a highpass removes it
    band = sound.Biquad("bandpass", 2000, 2, rate)
    out = [band(math.sin(2 * math.pi * 2000 * i / rate)) for i in range(8000)]
    assert max(out[4000:]) == pytest.approx(1.0, abs=.05)  # 0 dB at the centre


def test_envelope_rises_then_falls_to_silence():
    rate = 1000
    assert sound._envelope(0, rate, .01, .1, .3) == 0
    assert sound._envelope(10, rate, .01, .1, .3) == pytest.approx(.3)
    assert sound._envelope(100, rate, .01, .1, .3) == pytest.approx(.0001)


def test_wav_files_are_written_once(tmp_path):
    paths = sound.write_effects(tmp_path)
    assert sorted(paths) == sorted(sound.EFFECTS)
    with wave.open(io.BytesIO(paths["click"].read_bytes())) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, sound.RATE)
    stamp = paths["click"].stat().st_mtime_ns
    sound.write_effects(tmp_path)
    assert paths["click"].stat().st_mtime_ns == stamp
    assert not list(tmp_path.glob("*.part"))


def test_wav_is_little_endian_pcm():
    data = sound.wav_bytes([0.25, -0.25], 8000)
    with wave.open(io.BytesIO(data)) as w:
        frames = w.readframes(2)
    assert frames == int(.25 * sound.OUTPUT_GAIN * 32767).to_bytes(2, "little", signed=True) + \
        int(-.25 * sound.OUTPUT_GAIN * 32767).to_bytes(2, "little", signed=True)


# --- switches -------------------------------------------------------------------------------------

def test_effects_off_or_silent_play_nothing(sounds):
    sound.configure(effects=False, music=False, volume=60)
    sound.play("click")
    sound.configure(effects=True, music=False, volume=0)
    sound.play("click")
    assert sounds.played == []
    sound.configure(effects=True, music=False, volume=60)
    sound.play("click")
    assert sounds.played == ["click"]


def test_hover_sounds_are_spaced_out(sounds):
    sound.play("hover")
    sound.play("hover")
    assert sounds.played == ["hover"]


def test_music_follows_the_setting_and_volume(sounds):
    sound.configure(effects=True, music=True, volume=40)
    assert sounds.music_calls[-1] == (True, .4)
    sound.configure(effects=True, music=False, volume=40)
    assert sounds.music_calls[-1] == (False, .4)


def test_audio_is_not_started_just_to_keep_music_off(monkeypatch):
    sound.set_backend(None)
    made = []
    monkeypatch.setattr(sound, "QtBackend", lambda folder: made.append(folder))
    sound.configure(effects=True, music=False, volume=60)
    assert made == []


def test_no_audio_means_silence(monkeypatch):
    sound.set_backend(None)

    def broken(folder):
        raise RuntimeError("no audio device")
    monkeypatch.setattr(sound, "QtBackend", broken)
    sound.play("click")  # no error
    assert isinstance(sound.backend(), sound.NullBackend)


def test_sound_settings_default_and_save(tmp_path, qtbot):
    s = AppSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert (s.sound_effects, s.music, s.volume) == (True, False, 60)
    d = SettingsDialog(s)
    qtbot.addWidget(d)
    d.sound_effects.setChecked(False)
    d.music.setChecked(True)
    d.volume.setValue(25)
    d._accept()
    assert (s.sound_effects, s.music, s.volume) == (False, True, 25)


# --- which control plays what ---------------------------------------------------------------------

@pytest.fixture
def host(qtbot, qapp):
    sound.install(qapp)
    w = QWidget()
    w.setLayout(QVBoxLayout())
    qtbot.addWidget(w)
    w.show()
    return w


def _click(qtbot, widget):
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)


def test_buttons_click_and_primary_confirms(qtbot, host, sounds):
    plain, primary, box = QPushButton("Refresh"), QToolButton(), QCheckBox("x")
    primary.setObjectName("primary")
    for b in (plain, primary, box):
        host.layout().addWidget(b)
    _click(qtbot, plain)
    _click(qtbot, primary)
    _click(qtbot, box)
    assert sounds.played == ["click", "confirm", "tick"]


def test_disabled_buttons_are_silent(qtbot, host, sounds):
    b = QPushButton("Restore")
    b.setEnabled(False)
    host.layout().addWidget(b)
    _click(qtbot, b)
    assert sounds.played == []


def test_dialog_buttons_confirm_or_close(qtbot, qapp, sounds):
    sound.install(qapp)
    d = QDialog()
    qtbot.addWidget(d)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
                          d)
    ok, cancel = bb.button(QDialogButtonBox.StandardButton.Ok), bb.button(
        QDialogButtonBox.StandardButton.Cancel)
    ok.setDefault(True)
    assert sound.sound_for_button(ok) == "confirm"
    assert sound.sound_for_button(cancel) == "close"


def test_switching_tabs_plays_the_tab_sound(qtbot, host, sounds):
    bar = QTabBar()
    bar.addTab("Economy")
    bar.addTab("Storage")
    host.layout().addWidget(bar)
    qtbot.waitExposed(host)
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())  # already on it
    assert sounds.played == ["tab"]


def test_picking_a_row_selects(qtbot, host, sounds):
    lst = QListWidget()
    lst.addItems(["Glock", "Mossberg"])
    host.layout().addWidget(lst)
    qtbot.waitExposed(host)
    qtbot.mouseClick(lst.viewport(), Qt.MouseButton.LeftButton,
                     pos=lst.visualItemRect(lst.item(1)).center())
    assert sounds.played == ["select"]


def test_hovering_a_button(qtbot, host, sounds):
    b = QPushButton("Settings")
    host.layout().addWidget(b)
    QApplication.sendEvent(b, QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
    assert sounds.played == ["hover"]


def test_dialogs_open_and_errors_sound_wrong(qtbot, qapp, sounds):
    sound.install(qapp)
    d = QDialog()
    qtbot.addWidget(d)
    d.show()
    err = QMessageBox(QMessageBox.Icon.Critical, "Cannot open folder", "No")
    note = QMessageBox(QMessageBox.Icon.Information, "Saved", "Saved.")
    for m in (err, note):
        qtbot.addWidget(m)
        m.show()
    assert sounds.played == ["open", "error"]  # a plain notice is quiet


def test_install_is_once(qapp):
    sound.install(qapp)
    f = qapp._h3vr2_sounds
    sound.install(qapp)
    assert qapp._h3vr2_sounds is f


# --- the window -----------------------------------------------------------------------------------

def test_saving_plays_the_jingle_in_any_theme(qtbot, store, settings, tmp_path, profile_copy,
                                               monkeypatch, sounds):
    theme.apply(QApplication.instance(), "system")
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    w.economy.money.setValue(9999)
    Dialogs(monkeypatch, "information")
    sounds.played.clear()
    w.save_action.trigger()
    assert "success" in sounds.played


def test_placing_thuds_then_jingles(qtbot, store, settings, tmp_path, profile_copy, sounds):
    w = make_window(qtbot, store, settings, tmp_path)
    w.open_folder(profile_copy)
    qtbot.waitUntil(lambda: w.profile is not None)
    sounds.played.clear()
    w.storage.start_placing(w.storage.addable_items()[0])
    w.storage._place_first_free()
    assert sounds.played == ["place"]
    qtbot.waitUntil(lambda: sounds.played == ["place", "success"], timeout=2000)


def test_window_applies_the_sound_settings(qtbot, store, settings, tmp_path, sounds):
    settings.sound_effects = False
    make_window(qtbot, store, settings, tmp_path)
    sound.play("click")
    assert sounds.played == []


# --- packaging ------------------------------------------------------------------------------------

def test_spec_keeps_qt_multimedia():
    spec = (REPO / "h3vr2save.spec").read_text(encoding="utf-8")
    assert '"PySide6.QtMultimedia"' not in spec


def test_sound_check_passes_here():
    assert sound.check() == ""


def test_smoke_test_fails_without_sound(qapp, monkeypatch):
    monkeypatch.setattr(sound, "check", lambda: "Qt Multimedia is missing")
    assert app.main(["--smoke-test"]) == 1
