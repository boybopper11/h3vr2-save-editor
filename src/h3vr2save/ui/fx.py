"""Facility theme animations: the wobbling logo, the toolbar gun, the start-screen gun scene and
the hot-dog burst after a save or a storage placement.

Ported from the Venture edition by buizness (MIT): its SVG art (ui/art/) and its CSS keyframe
timings, which Qt has no equivalent for, so each widget runs its own timer while it is shown and
paints the art with a transform worked out from the same keyframes. Everything is still (the
resting frame) unless the Facility theme is on and animations are enabled in Settings.
"""
from __future__ import annotations

import math
import random
import weakref
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget
from shiboken6 import isValid

from . import theme

ART_DIR = Path(__file__).with_name("art")
ART_FILES = ("hotdog", "gun", "boom", "logo")
FRAME_MS = 33  # about 30 frames a second

_enabled = True
_renderers: dict[str, QSvgRenderer] = {}
_live: "weakref.WeakSet[_Animated]" = weakref.WeakSet()


def set_enabled(on: bool) -> None:
    """Turn every animation on or off (the Settings switch)."""
    global _enabled
    _enabled = bool(on)
    sync_all()


def running() -> bool:
    """Animations play only in the Facility theme, and only when switched on."""
    return _enabled and theme.current() == "facility"


def sync_all() -> None:
    """Start or stop every animated widget after the theme or the switch changed."""
    for w in list(_live):
        if isValid(w):
            w.sync()
        else:  # the widget is gone but its Python object is still around
            _live.discard(w)


def renderer(name: str) -> QSvgRenderer:
    if name not in _renderers:
        _renderers[name] = QSvgRenderer(str(ART_DIR / f"{name}.svg"))
    return _renderers[name]


def draw_art(p: QPainter, name: str, box: QRectF) -> None:
    """Draw art centred in box, keeping its shape (like an <svg> element's default)."""
    r = renderer(name)
    vb = r.viewBoxF()
    k = min(box.width() / vb.width(), box.height() / vb.height())
    w, h = vb.width() * k, vb.height() * k
    r.render(p, QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h))


# --- keyframes (positions 0..1 of one cycle, as in the CSS) -----------------------------------

def _ease(x: float) -> float:
    return x * x * (3 - 2 * x)  # close to CSS "ease" within one keyframe step


def keyframes(t: float, frames: list[tuple[float, tuple[float, ...]]]) -> tuple[float, ...]:
    """The values at t, eased between the two keyframes around it."""
    t = min(max(t, 0.0), 1.0)
    for (a, va), (b, vb) in zip(frames, frames[1:]):
        if a <= t <= b:
            x = 0.0 if b == a else _ease((t - a) / (b - a))
            return tuple(u + (v - u) * x for u, v in zip(va, vb))
    return frames[-1][1]


def recoil(t: float) -> tuple[float, float]:
    """(x offset, degrees) of a gun firing at 72% of its cycle."""
    return keyframes(t, [(0, (0, 0)), (.70, (0, 0)), (.72, (-5, -14)), (.80, (-1, -3)),
                         (1, (0, 0))])


def flash(t: float) -> tuple[float, float]:
    """(opacity, scale) of the muzzle flash."""
    return keyframes(t, [(0, (0, .4)), (.70, (0, .4)), (.72, (1, 1.2)), (.77, (0, .4)),
                         (1, (0, .4))])


def shot(t: float) -> tuple[float, float, float]:
    """(opacity, x offset, degrees) of the small hot dog the toolbar gun fires."""
    (op,) = keyframes(t, [(0, (0,)), (.70, (0,)), (.72, (1,)), (.94, (1,)), (1, (0,))])
    dx, rot = keyframes(t, [(0, (0, 0)), (.70, (0, 0)), (.94, (30, 540)), (1, (34, 560))])
    return op, dx, rot


def fly(t: float) -> tuple[float, float, float, float]:
    """(opacity, x, y, degrees) of a hot dog the start-screen gun fires."""
    (op,) = keyframes(t, [(0, (0,)), (.70, (0,)), (.72, (1,)), (1, (1,))])
    dx, dy, rot = keyframes(t, [(0, (0, 0, 0)), (.70, (0, 0, 0)), (1, (470, -14, 720))])
    return op, dx, dy, rot


def wobble(t: float) -> tuple[float, float, float]:
    """(x scale, y scale, degrees) of the logo's squash every few seconds."""
    return keyframes(t, [(0, (1, 1, 0)), (.86, (1, 1, 0)), (.89, (1.15, .85, -6)),
                         (.92, (.9, 1.12, 5)), (.95, (1.05, .95, -2)), (1, (1, 1, 0))])


def _about(p: QPainter, origin: QPointF, dx=0.0, dy=0.0, rot=0.0, sx=1.0, sy=1.0) -> None:
    """Move, turn and scale about origin (CSS transform-origin)."""
    p.translate(origin)
    p.translate(dx, dy)
    p.rotate(rot)
    p.scale(sx, sy)
    p.translate(-origin)


# --- widgets ----------------------------------------------------------------------------------

class _Animated(QWidget):
    """Repaints on a timer while shown and running(); t is the position in a cycle of PERIOD s."""
    PERIOD = 1.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self.update)
        self._clock = QElapsedTimer()
        self._clock.start()
        _live.add(self)

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def sync(self) -> None:
        if running() and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def showEvent(self, event):  # noqa: N802 (Qt name)
        super().showEvent(event)
        self.sync()

    def hideEvent(self, event):  # noqa: N802 (Qt name)
        super().hideEvent(event)
        self._timer.stop()

    def phase(self, offset: float = 0.0) -> float | None:
        """Position in the cycle (0..1), or None when still."""
        if not self._timer.isActive():
            return None
        return (self._clock.elapsed() / 1000.0 / self.PERIOD + offset) % 1.0

    def paintEvent(self, event):  # noqa: N802 (Qt name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.draw(p)
        p.end()

    def draw(self, p: QPainter) -> None:
        raise NotImplementedError


class Logo(_Animated):
    """The hot-dog logo; squashes and wobbles once every 6 seconds."""
    PERIOD = 6.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 30)

    def draw(self, p: QPainter) -> None:
        t = self.phase()
        if t is not None:
            sx, sy, rot = wobble(t)
            _about(p, QPointF(22, 18), rot=rot, sx=sx, sy=sy)  # origin 50% 60%
        draw_art(p, "logo", QRectF(0, 0, 44, 30))


class ToolbarGun(_Animated):
    """The small gun beside the title; fires a hot dog every 3.2 seconds."""
    PERIOD = 3.2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(86, 34)

    def draw(self, p: QPainter) -> None:
        t = self.phase()
        gun = QRectF(0, 4, 44, 28)
        p.save()
        if t is not None:
            dx, rot = recoil(t)
            _about(p, QPointF(gun.x() + gun.width() * .3, gun.y() + gun.height() * .7), dx, 0, rot)
        draw_art(p, "gun", gun)
        p.restore()
        if t is None:
            return
        op, k = flash(t)
        if op > 0.01:
            box = QRectF(40, 4, 16, 16)
            p.save()
            p.setOpacity(op)
            _about(p, box.center(), sx=k, sy=k)
            draw_art(p, "boom", box)
            p.restore()
        op, dx, rot = shot(t)
        if op > 0.01:
            box = QRectF(44, 5, 26, 12)
            p.save()
            p.setOpacity(op)
            _about(p, box.center(), dx, 0, rot)
            draw_art(p, "hotdog", box)
            p.restore()


class GunScene(_Animated):
    """The start-screen scene: a big gun shooting hot dogs over hazard tape, every 2.4 seconds."""
    PERIOD = 2.4
    WIDTH, HEIGHT = 620, 150
    DOG_OFFSETS = (0.0, .8 / 2.4, 1.6 / 2.4)  # the CSS animation delays, as parts of a cycle

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setMaximumWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt name)
        return QSize(self.WIDTH, self.HEIGHT)

    def draw(self, p: QPainter) -> None:
        p.setClipRect(self.rect())
        # the floor: hazard tape, 8 px high, 8 px off the bottom
        floor = QRectF(0, self.height() - 16, self.width(), 8)
        p.save()
        p.setOpacity(.6)
        p.setClipRect(floor)
        p.fillRect(floor, QColor(theme.INK))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.MUSTARD))
        h = floor.height()
        x = -h
        while x < floor.width() + 24:
            p.drawPolygon([QPointF(x, floor.bottom()), QPointF(x + 12, floor.bottom()),
                           QPointF(x + 12 + h, floor.top()), QPointF(x + h, floor.top())])
            x += 24
        p.restore()
        t = self.phase()
        gun = QRectF(24, 46, 130, 82)
        p.save()
        if t is not None:
            dx, rot = recoil(t)
            _about(p, QPointF(gun.x() + gun.width() * .3, gun.y() + gun.height() * .7), dx, 0, rot)
        draw_art(p, "gun", gun)
        p.restore()
        if t is None:
            return
        op, k = flash(t)
        if op > 0.01:
            box = QRectF(146, 44, 40, 40)
            p.save()
            p.setOpacity(op)
            _about(p, box.center(), sx=k, sy=k)
            draw_art(p, "boom", box)
            p.restore()
        for offset in self.DOG_OFFSETS:
            op, dx, dy, rot = fly((t + offset) % 1.0)
            if op > 0.01:
                box = QRectF(150, 52, 70, 30)
                p.save()
                p.setOpacity(op)
                _about(p, box.center(), dx, dy, rot)
                draw_art(p, "hotdog", box)
                p.restore()


class _Dog:
    """One hot dog of a burst, with Venture's random path."""

    def __init__(self, rng: random.Random):
        a = rng.random() * math.pi * 2
        d = 120 + rng.random() * 260
        self.dx = math.cos(a) * d
        self.dy = math.sin(a) * d * .6 + 40 + rng.random() * 120
        self.rot = (-1 if rng.random() < .5 else 1) * (360 + rng.random() * 540)
        self.duration = 1.3 + rng.random() * .5

    def at(self, seconds: float) -> tuple[float, float, float, float, float] | None:
        """(x, y, degrees, scale, opacity) after `seconds`, or None once it has gone."""
        if seconds >= self.duration:
            return None
        e = 1 - (1 - seconds / self.duration) ** 2.4  # about cubic-bezier(.2,.7,.4,1)
        return keyframes(e, [(0, (0, 0, 0, .4, 1)),
                             (.45, (self.dx * .6, self.dy * .2 - 90, self.rot * .5, 1, 1)),
                             (1, (self.dx, self.dy + 160, self.rot, .9, 0))])


class Burst(QWidget):
    """Eighteen hot dogs flung out of a point, over the whole window; removes itself when done."""
    COUNT = 18

    def __init__(self, window: QWidget, origin: QPointF, rng: random.Random | None = None):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(window.rect())
        self.origin = QPointF(origin)
        rng = rng or random.Random()
        self.dogs = [_Dog(rng) for _ in range(self.COUNT)]
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.raise_()
        self.show()

    def seconds(self) -> float:
        return self._clock.elapsed() / 1000.0

    def _tick(self) -> None:
        if all(d.at(self.seconds()) is None for d in self.dogs):
            self._timer.stop()
            self.hide()
            self.deleteLater()
            return
        self.update()

    def paintEvent(self, event):  # noqa: N802 (Qt name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.seconds()
        for d in self.dogs:
            f = d.at(s)
            if f is None:
                continue
            x, y, rot, k, op = f
            p.save()
            p.setOpacity(max(op, 0.0))
            p.translate(self.origin + QPointF(x, y))
            p.rotate(rot)
            p.scale(k, k)
            draw_art(p, "hotdog", QRectF(-27, -12, 54, 24))
            p.restore()
        p.end()


def burst(window: QWidget, origin: QPointF) -> Burst | None:
    """Fling hot dogs from origin (window coordinates) if animations are running."""
    if not running():
        return None
    return Burst(window, origin)


def missing_art() -> list[str]:
    """Art files that are missing or will not load (empty when all is well)."""
    out = []
    for n in ART_FILES:
        path = ART_DIR / f"{n}.svg"
        if not path.is_file() or not QSvgRenderer(str(path)).isValid():
            out.append(path.name)
    return out
