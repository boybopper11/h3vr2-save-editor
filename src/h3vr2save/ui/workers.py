"""Run blocking work (adb, file copies, saves) off the UI thread.

run(fn, on_done, on_error) starts fn in the global QThreadPool. Its result or exception comes
back through a relay QObject created on the calling (UI) thread, so the callbacks always run on
the UI thread. With set_synchronous(True) (tests) fn runs inline and the callbacks are called
directly, in the same order.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

_synchronous = False
_alive: set["_Relay"] = set()  # relays (and their runnables) kept alive until they finish


def set_synchronous(on: bool) -> None:
    """Test hook: run work inline on the calling thread instead of the thread pool."""
    global _synchronous
    _synchronous = on


class _Relay(QObject):
    done = Signal(object)
    failed = Signal(object)
    progress = Signal(object)

    def __init__(self, on_done, on_error, on_progress):
        super().__init__()
        self._on_done, self._on_error, self._on_progress = on_done, on_error, on_progress
        self.done.connect(self._deliver_done)
        self.failed.connect(self._deliver_failed)
        self.progress.connect(self._deliver_progress)

    @Slot(object)
    def _deliver_done(self, result):
        _alive.discard(self)
        self._on_done(result)

    @Slot(object)
    def _deliver_failed(self, exc):
        _alive.discard(self)
        self._on_error(exc)

    @Slot(object)
    def _deliver_progress(self, args):
        if self._on_progress is not None:
            self._on_progress(*args)


class _Task(QRunnable):
    def __init__(self, fn, relay: _Relay, with_progress: bool):
        super().__init__()
        self.setAutoDelete(True)
        self._fn, self._relay, self._with_progress = fn, relay, with_progress

    def run(self):
        try:
            if self._with_progress:
                result = self._fn(lambda *a: self._relay.progress.emit(a))
            else:
                result = self._fn()
        except BaseException as e:  # noqa: BLE001 - every failure goes to on_error
            self._relay.failed.emit(e)
        else:
            self._relay.done.emit(result)


def run(fn: Callable[..., Any], on_done: Callable[[Any], None], on_error: Callable[[BaseException], None],
        on_progress: Callable[..., None] | None = None) -> None:
    """Call fn() in a worker (fn(progress) when on_progress is given; progress(*args) may be
    called from the worker and reaches on_progress(*args) on the UI thread). Then on_done(result)
    or on_error(exception) runs on the UI thread."""
    if _synchronous:
        try:
            result = fn(on_progress) if on_progress is not None else fn()
        except Exception as e:  # noqa: BLE001
            on_error(e)
        else:
            on_done(result)
        return
    relay = _Relay(on_done, on_error, on_progress)
    _alive.add(relay)
    QThreadPool.globalInstance().start(_Task(fn, relay, on_progress is not None))
