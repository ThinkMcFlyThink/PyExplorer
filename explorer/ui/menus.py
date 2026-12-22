"""
What every menu is made with: a line that calls something, and a file's name that fits in one.
"""
from __future__ import annotations

from PySide6.QtWidgets import QMenu

from .elided_label import fit


def add(menu: QMenu, label: str, callback, icon=None, shortcut_of: str = "", ctx=None, enabled: bool = True):
    """``shortcut_of``: the action (actions.py) whose keys do the same; they are shown if there is a ``ctx``."""
    act = menu.addAction(label) if icon is None else menu.addAction(icon, label)
    act.triggered.connect(lambda _=False: callback())
    act.setEnabled(enabled)
    if shortcut_of and ctx is not None:
        qa = ctx.actions.qaction(shortcut_of)
        if qa is not None and qa.shortcuts():
            act.setShortcut(qa.shortcuts()[0])          # display only; the real shortcut lives on the window
            act.setShortcutVisibleInContextMenu(True)
    return act


def named(menu: QMenu, name: str) -> str:
    """A file's name inside a label: not as wide as the screen, and "Tom & Jerry" keeps its &."""
    return fit(menu.fontMetrics(), name, 280).replace("&", "&&")
