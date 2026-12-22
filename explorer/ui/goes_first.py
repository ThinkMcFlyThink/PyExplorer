"""
GoesFirst - a window that lays itself out and draws itself before the threads that compute get on.

    class MainWindow(GoesFirst, QMainWindow): ...

Laying out a window and drawing it is some hundred calls from Qt into Python, and for each of them the window has to
wait for the others' turn to end (core/pace.py). Opening a tool while something was compared took 80 ms, with this 30.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent

from ..core.pace import window_first

_LONG = frozenset((QEvent.Type.UpdateRequest, QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Show))


class GoesFirst:
    def event(self, event) -> bool:
        if event.type() in _LONG:
            with window_first():
                return super().event(event)
        return super().event(event)
