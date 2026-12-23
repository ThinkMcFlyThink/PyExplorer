"""
What the mouse does everywhere, as set in Settings -> Keyboard and mouse, and Files -> Opening and dragging:

    apply(app, settings)      lines a step of the wheel scrolls, and how far a press moves before it is a drag

0 stands for the system's own, which Qt knows until it is told otherwise: it is asked once, before that. (And not told
at all as long as nothing is chosen: then a change in the system is followed.)
"""
from __future__ import annotations

from typing import Optional, Tuple

_system: Optional[Tuple[int, int]] = None


def apply(app, settings) -> None:
    global _system
    lines, distance = int(settings.get("mouse.wheel_lines", 0)), int(settings.get("mouse.drag_distance", 0))
    if _system is None:
        if not lines and not distance:
            return
        _system = app.wheelScrollLines(), app.startDragDistance()
    app.setWheelScrollLines(lines or _system[0])
    app.setStartDragDistance(distance or _system[1])
