"""Interface sounds and the optional menu music, ported from the Venture edition by buizness (MIT).

Nothing here is a recording. Venture builds every sound live with Web Audio oscillators and
filtered noise; this module does the same sums in plain Python (same notes, envelopes and
filters), writes the results as small WAV files to the cache folder once, and plays them with Qt
Multimedia. Playback goes through a backend object so tests and headless builds never touch an
audio device; if Qt Multimedia cannot start, the editor is simply silent.

Which sound plays when is decided in one place, the application event filter at the bottom.
"""
from __future__ import annotations

import io
import math
import random
import sys
import time
import wave
from array import array
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox, QMessageBox, QPushButton,
                               QRadioButton, QTabBar)

RATE = 44100
MUSIC_RATE = 22050  # the music has nothing above ~9 kHz; half the rate halves the render time
VERSION = 1  # bump when a sound changes, so cached WAV files are made again
SFX_GAIN = .55  # Venture's effects bus
MUSIC_GAIN = .42  # Venture's music bus
# Venture runs everything through a Web Audio compressor, which adds about +5 dB of make-up gain
# on its own; a fixed gain stands in for it (peaks stay well under full scale)
OUTPUT_GAIN = 2.0
SEED = 2207
EFFECTS = ("click", "hover", "tick", "tab", "confirm", "open", "close", "select", "success",
           "error", "place")
HOVER_GAP = .045  # seconds between hover sounds at most


# --- building blocks: an oscillator and filtered noise, as Venture's tone() and noise() ---------

class Track:
    """A mono buffer that sounds are added into."""

    def __init__(self, seconds: float, rate: int = RATE, seed: int = SEED):
        self.rate = rate
        self.buf = [0.0] * int(math.ceil(seconds * rate))
        self.rng = random.Random(seed)
        self._noise = [self.rng.random() * 2 - 1 for _ in range(rate)]  # one second, like Venture


def _wave(kind: str, phase: float) -> float:
    """One sample of a waveform; phase counts cycles."""
    x = phase % 1.0
    if kind == "sine":
        return math.sin(2 * math.pi * x)
    if kind == "square":
        return 1.0 if x < .5 else -1.0
    if kind == "triangle":
        return 4 * x - 1 if x < .5 else 3 - 4 * x
    if kind == "sawtooth":
        return 2 * x - 1  # rises from -1 to 1 each cycle
    raise ValueError(kind)


def _envelope(i: int, rate: int, a: float, dur: float, vol: float) -> float:
    """Gain at sample i: linear rise to vol over a seconds, then an exponential fall that reaches
    0.0001 at dur (Web Audio's linearRamp then exponentialRamp)."""
    s = i / rate
    if s < a:
        return vol * s / a
    if s >= dur:
        return .0001 if vol > .0001 else vol
    return vol * (.0001 / vol) ** ((s - a) / (dur - a))


def tone(tr: Track, f: float, t: float, dur: float, kind: str = "sine", vol: float = .3,
         a: float = .004, slide: float | None = None, det: float = 0.0, gain: float = 1.0) -> None:
    rate, buf = tr.rate, tr.buf
    f0 = f * 2 ** (det / 1200)  # detune is in cents
    k = (slide / f) if slide else 1.0
    start = int(t * rate)
    n = int((dur + .02) * rate)  # the oscillator stops 20 ms after the fall, as in Venture
    phase = 0.0
    nd = dur * rate
    for i in range(min(n, len(buf) - start)):
        g = _envelope(i, rate, a, dur, vol)
        buf[start + i] += gain * g * _wave(kind, phase)
        freq = f0 * (k ** min(i / nd, 1.0)) if slide else f0
        phase += freq / rate


class Biquad:
    """Web Audio's BiquadFilterNode (the RBJ cookbook): Q is in dB for lowpass and highpass and a
    plain ratio for bandpass, as the Web Audio spec says."""

    def __init__(self, kind: str, f: float, q: float, rate: int):
        self.kind, self.rate = kind, rate
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0
        self.set(f, q)

    def set(self, f: float, q: float) -> None:
        w0 = 2 * math.pi * min(f, self.rate / 2 - 1) / self.rate
        c, s = math.cos(w0), math.sin(w0)
        if self.kind == "bandpass":
            alpha = s / (2 * q)
            b0, b1, b2 = alpha, 0.0, -alpha
        else:
            alpha = s / (2 * 10 ** (q / 20))
            if self.kind == "lowpass":
                b0 = b2 = (1 - c) / 2
                b1 = 1 - c
            elif self.kind == "highpass":
                b0 = b2 = (1 + c) / 2
                b1 = -(1 + c)
            else:
                raise ValueError(self.kind)
        a0 = 1 + alpha
        self.b0, self.b1, self.b2 = b0 / a0, b1 / a0, b2 / a0
        self.a1, self.a2 = -2 * c / a0, (1 - alpha) / a0

    def __call__(self, x: float) -> float:
        y = (self.b0 * x + self.b1 * self.x1 + self.b2 * self.x2
             - self.a1 * self.y1 - self.a2 * self.y2)
        self.x2, self.x1, self.y2, self.y1 = self.x1, x, self.y1, y
        return y


def noise(tr: Track, t: float, dur: float, f: float = 4000, kind: str = "highpass",
          vol: float = .2, q: float = .8, gain: float = 1.0) -> None:
    rate, buf, table = tr.rate, tr.buf, tr._noise
    flt = Biquad(kind, f, q, rate)
    start = int(t * rate)
    offset = int(tr.rng.random() * .5 * rate)  # Venture starts somewhere in the first half second
    n = int((dur + .02) * rate)
    for i in range(min(n, len(buf) - start)):
        s = i / rate
        g = vol * (.0001 / vol) ** min(s / dur, 1.0)
        buf[start + i] += gain * g * flt(table[(offset + i) % len(table)])


# --- the interface effects (times in seconds, values as in Venture) -----------------------------

def _effects(tr: Track, name: str) -> None:
    g = SFX_GAIN
    T, N = (lambda *a, **k: tone(tr, *a, gain=g, **k)), (lambda *a, **k: noise(tr, *a, gain=g, **k))
    if name == "click":
        T(1900, 0, .035, "square", vol=.06)
        N(0, .02, f=6000, vol=.05)
    elif name == "hover":
        T(2600, 0, .018, vol=.025)
    elif name == "tick":
        T(1300, 0, .03, "triangle", vol=.12)
    elif name == "tab":
        T(620, 0, .07, "triangle", vol=.14)
        T(930, .045, .09, "triangle", vol=.12)
        N(0, .08, f=2500, kind="bandpass", vol=.06, q=2)
    elif name == "confirm":
        T(523, 0, .12, vol=.18)
        T(784, .06, .18, vol=.16)
        T(1568, .06, .12, vol=.04)
    elif name == "open":
        T(280, 0, .16, "triangle", vol=.14, slide=880)
        N(0, .16, f=1800, kind="bandpass", vol=.08, q=1.5)
        T(1320, .12, .14, vol=.05)
    elif name == "close":
        T(760, 0, .13, "triangle", vol=.12, slide=300)
        N(0, .1, f=1400, kind="bandpass", vol=.05, q=1.5)
    elif name == "select":
        T(880, 0, .05, "triangle", vol=.12)
        T(1175, .035, .07, "triangle", vol=.1)
    elif name == "success":
        for i, f in enumerate((523, 659, 784, 1047)):
            T(f, i * .07, .22, "triangle", vol=.15)
        T(2093, .3, .35, vol=.06)
        N(.28, .25, f=7000, vol=.04)
    elif name == "error":
        T(150, 0, .12, "square", vol=.08)
        T(120, .13, .18, "square", vol=.08)
    elif name == "place":
        T(140, 0, .18, vol=.3, slide=55)
        N(0, .08, f=900, kind="lowpass", vol=.18)
        T(1800, .02, .05, "square", vol=.03)
    else:
        raise KeyError(name)


EFFECT_SECONDS = {"click": .06, "hover": .04, "tick": .06, "tab": .16, "confirm": .26,
                  "open": .3, "close": .17, "select": .13, "success": .7, "error": .33,
                  "place": .22}


def render_effect(name: str) -> list[float]:
    tr = Track(EFFECT_SECONDS[name], RATE, SEED + EFFECTS.index(name))
    _effects(tr, name)
    return tr.buf


# --- the menu music: Venture's original funk loop, 92 bpm, four bars -----------------------------

BPM = 92
S16 = 60 / BPM / 4  # one sixteenth note, in seconds
STEPS = 64  # four bars of sixteenths
CHORDS = ((50, 57, 60, 65, 69), (43, 55, 59, 62, 65), (48, 55, 59, 64, 67),
          (45, 55, 61, 64, 67))  # Dm9, G9, Cmaj7, A7
BASS = ((38, 0), (38, 3), (45, 6), (38, 8), (41, 10), (43, 12), (45, 14))
TAIL = 1.0  # seconds of ringing after the last step, folded back onto the start


def midi(n: float) -> float:
    return 440 * 2 ** ((n - 69) / 12)


def loop_seconds() -> float:
    return STEPS * S16


def _bass(tr: Track, t: float, n: int, dur: float, gain: float) -> None:
    """Sawtooth through a lowpass that sweeps 900 -> 220 Hz (Q 6 dB) over the note."""
    rate, buf = tr.rate, tr.buf
    f = midi(n)
    flt = Biquad("lowpass", 900, 6, rate)
    start = int(t * rate)
    nd = dur * rate
    for i in range(min(int((dur + .02) * rate), len(buf) - start)):
        if i % 32 == 0:
            flt.set(900 * (220 / 900) ** min(i / nd, 1.0), 6)
        g = _envelope(i, rate, .01, dur, .16)
        buf[start + i] += gain * g * flt(_wave("sawtooth", f * i / rate))


def render_music() -> list[float]:
    """The four-bar loop, with the tail added back onto the start so it loops without a click."""
    tr = Track(loop_seconds() + TAIL, MUSIC_RATE, SEED)
    g = MUSIC_GAIN
    T, N = (lambda *a, **k: tone(tr, *a, gain=g, **k)), (lambda *a, **k: noise(tr, *a, gain=g, **k))
    for step in range(STEPS):
        bar, s = step // 16, step % 16
        t = step * S16 + (S16 * .18 if s % 2 else 0)  # swing on the off sixteenths
        if s in (0, 10) or (s == 7 and bar % 2):
            T(150, t, .28, vol=.5, slide=42)  # kick
        if s in (4, 12):
            N(t, .16, f=1800, kind="bandpass", vol=.22, q=.7)  # snare
            T(210, t, .08, "triangle", vol=.08)
        if s % 2 == 0 or s == 15:
            N(t, .18 if s == 14 else .035, f=8000, vol=.06 if s == 14 else .045)  # hat
        ch = CHORDS[bar]
        if s in (2, 6, 11):
            dur = S16 * 5 if s == 11 else S16 * 2.2
            for n in ch[1:]:
                T(midi(n), t, dur, vol=.045, a=.008)
                T(midi(n), t, dur * .6, "triangle", vol=.018, det=7, a=.004)
        for n, at in BASS:
            if at == s:
                _bass(tr, t, n - 50 + ch[0], S16 * 1.6, g)
        if bar == 3 and s == 14:
            T(midi(ch[4] + 12), t, S16 * 3, "triangle", vol=.035)
    n = int(round(loop_seconds() * tr.rate))
    out, tail = tr.buf[:n], tr.buf[n:]
    for i, x in enumerate(tail[:n]):
        out[i] += x
    return out


# --- WAV files ------------------------------------------------------------------------------------

def wav_bytes(samples: list[float], rate: int) -> bytes:
    """16-bit mono WAV with the output gain, clipped to full scale."""
    pcm = array("h", (int(max(-1.0, min(1.0, x * OUTPUT_GAIN)) * 32767) for x in samples))
    if sys.byteorder == "big":
        pcm.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def cache_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    return Path(base or Path.home() / ".cache" / "h3vr2save") / f"sounds-v{VERSION}"


def write_effects(folder: Path) -> dict[str, Path]:
    """Every effect as a WAV file in folder (made once; kept for later runs)."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name in EFFECTS:
        path = folder / f"{name}.wav"
        if not path.is_file():
            _write(path, wav_bytes(render_effect(name), RATE))
        out[name] = path
    return out


def write_music(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "music.wav"
    if not path.is_file():
        _write(path, wav_bytes(render_music(), MUSIC_RATE))
    return path


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(path)  # a half-written file is never mistaken for a finished one


def check() -> str:
    """Empty if sounds can be made and Qt Multimedia loads (the packaged-build smoke test);
    otherwise what is wrong. Plays nothing."""
    try:
        from PySide6.QtMultimedia import QSoundEffect  # noqa: F401
    except ImportError as e:
        return f"Qt Multimedia is missing ({e})"
    if len(wav_bytes(render_effect("click"), RATE)) < 1000:
        return "the click sound came out empty"
    return ""


# --- playback -------------------------------------------------------------------------------------

class NullBackend:
    """Plays nothing (no audio, or Qt Multimedia missing)."""

    def play(self, name: str, volume: float) -> None:
        pass

    def music(self, on: bool, volume: float) -> None:
        pass


class QtBackend:
    """Qt Multimedia QSoundEffect per effect, made from the cached WAV files."""

    def __init__(self, folder: Path):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QSoundEffect
        self._QSoundEffect, self._QUrl, self.folder = QSoundEffect, QUrl, folder
        self.effects = {}
        for name, path in write_effects(folder).items():
            e = QSoundEffect()
            e.setSource(QUrl.fromLocalFile(str(path)))  # loads now, so the first play is heard
            self.effects[name] = e
        self._music = None
        self._music_wanted = False
        self._music_volume = 0.0
        self._rendering = False

    def play(self, name: str, volume: float) -> None:
        e = self.effects.get(name)
        if e is not None:
            e.setVolume(volume)
            e.play()

    def music(self, on: bool, volume: float) -> None:
        self._music_wanted, self._music_volume = on, volume
        if self._music is not None:
            self._music.setVolume(volume)
            if on and not self._music.isPlaying():
                self._music.play()
            elif not on:
                self._music.stop()
            return
        if on and not self._rendering:
            path = self.folder / "music.wav"
            if path.is_file():
                self._start_music(path)
                return
            # the first time, the loop takes a few seconds to work out: do it in the background
            from . import workers
            self._rendering = True
            workers.run(lambda: write_music(self.folder), self._start_music,
                        lambda e: setattr(self, "_rendering", False))

    def _start_music(self, path: Path) -> None:
        self._rendering = False
        m = self._QSoundEffect()
        m.setSource(self._QUrl.fromLocalFile(str(path)))
        m.setLoopCount(self._QSoundEffect.Loop.Infinite.value)
        self._music = m
        self.music(self._music_wanted, self._music_volume)


_backend = None
_effects_on = True
_music_on = False
_volume = .6
_last_hover = 0.0


def set_backend(backend) -> None:
    """Use this backend from now on (tests put in one that only records)."""
    global _backend
    _backend = backend


def backend():
    global _backend
    if _backend is None:
        try:
            _backend = QtBackend(cache_dir())
        except Exception:  # no Qt Multimedia, no audio device, unwritable cache: stay silent
            _backend = NullBackend()
    return _backend


def configure(effects: bool, music: bool, volume: int) -> None:
    """Apply the Settings: effects on or off, music on or off, volume 0-100."""
    global _effects_on, _music_on, _volume
    _effects_on, _music_on, _volume = bool(effects), bool(music), max(0, min(100, volume)) / 100
    if _music_on or _backend is not None:  # do not start audio just to keep music off
        backend().music(_music_on, _volume)


def play(name: str) -> None:
    global _last_hover
    if not _effects_on or _volume <= 0:
        return
    if name == "hover":
        now = time.monotonic()
        if now - _last_hover < HOVER_GAP:
            return
        _last_hover = now
    backend().play(name, _volume)


def play_later(name: str, ms: int) -> None:
    QTimer.singleShot(ms, lambda: play(name))


# --- which sound goes with which control (Venture's rules, for Qt widgets) ----------------------

def sound_for_button(b: QAbstractButton) -> str:
    if isinstance(b, (QCheckBox, QRadioButton)):
        return "tick"
    if b.objectName() == "primary":
        return "confirm"
    if isinstance(b.parent(), QTabBar):
        return "click"  # the tab bar's scroll arrows
    if isinstance(b.window(), QDialog) and (
            isinstance(b.parent(), QDialogButtonBox) or isinstance(b.window(), QMessageBox)):
        if isinstance(b, QPushButton) and b.isDefault():
            return "confirm"
        return "close"
    return "click"


class _Sounds(QObject):
    """Application-wide event filter that plays the interface sounds."""

    def eventFilter(self, obj, event):  # noqa: N802 (Qt name)
        et = event.type()
        if et == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and obj.isWidgetType():
                self._released(obj, event)
        elif et == QEvent.Type.MouseButtonPress:
            if isinstance(obj, QTabBar) and event.button() == Qt.MouseButton.LeftButton:
                i = obj.tabAt(event.position().toPoint())
                if i >= 0 and i != obj.currentIndex() and obj.isTabEnabled(i):
                    play("tab")
        elif et == QEvent.Type.Enter:
            if isinstance(obj, QAbstractButton) and obj.isEnabled() and not isinstance(
                    obj, (QCheckBox, QRadioButton)):
                play("hover")
        elif et == QEvent.Type.Show:
            if isinstance(obj, QDialog) and obj.isWindow():
                name = dialog_sound(obj)
                if name:
                    play(name)
        return False

    @staticmethod
    def _released(obj, event) -> None:
        if not obj.isEnabled() or not obj.rect().contains(event.position().toPoint()):
            return
        if isinstance(obj, QAbstractButton):
            play(sound_for_button(obj))
        elif isinstance(obj, QComboBox):
            play("click")
        elif isinstance(obj.parent(), QAbstractItemView) and obj is obj.parent().viewport():
            play("select")  # a cell, list row or card


def dialog_sound(d: QDialog) -> str | None:
    """error for a warning or error box; none for a plain notice (the action behind it, such as
    a save, has its own sound already); open for every other dialog."""
    if isinstance(d, QMessageBox):
        if d.icon() in (QMessageBox.Icon.Critical, QMessageBox.Icon.Warning):
            return "error"
        if d.icon() == QMessageBox.Icon.Information:
            return None
    return "open"


def install(app: QApplication) -> None:
    """Start playing interface sounds for every widget in app (once)."""
    if app.property("h3vr2_sounds"):
        return
    f = _Sounds(app)
    app.installEventFilter(f)
    app.setProperty("h3vr2_sounds", True)
    app._h3vr2_sounds = f  # keep a Python reference
