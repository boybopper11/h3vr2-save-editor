"""Small widget helpers shared by the editor tabs.

Qt spin boxes and combo boxes change their value on a mouse-wheel tick even when they don't have
focus, and in the editor every change writes into the save. Scrolling a page past one of them
must scroll the page, not re-price a shop box or swap the player's gloves.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget


def _scroll_area(widget: QWidget) -> QAbstractScrollArea | None:
    w = widget.parentWidget()
    while w is not None:
        if isinstance(w, QAbstractScrollArea):
            return w
        w = w.parentWidget()
    return None


class _WheelGuard(QObject):
    """A wheel event for a widget that has no focus never reaches the widget. It goes to the
    nearest scroll area around it instead, so the page scrolls as usual; with none, it is left
    unaccepted for Qt to pass on to the parent."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API name
        if event.type() != QEvent.Type.Wheel or not isinstance(obj, QWidget) or obj.hasFocus():
            return False
        area = _scroll_area(obj)
        if area is None:
            event.ignore()
            return True
        # Qt only passes real (spontaneous) wheel events on to parents, so hand it over directly.
        QApplication.sendEvent(area.viewport(), event.clone())
        event.accept()
        return True


_GUARD: _WheelGuard | None = None
_GUARDED = "_h3vr2_wheel_guard"


def no_wheel_unless_focused(widget: QWidget) -> QWidget:
    """Make widget take focus only by click or Tab (not by wheel), and ignore the wheel until it
    has focus. Returns the widget."""
    global _GUARD
    if _GUARD is None:
        _GUARD = _WheelGuard()
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_GUARD)
    widget.setProperty(_GUARDED, True)
    return widget


def has_wheel_guard(widget: QWidget) -> bool:
    return bool(widget.property(_GUARDED))
