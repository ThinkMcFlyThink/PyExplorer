"""Settings -> Keyboard and mouse: what clicks, keys and typing do."""
from __future__ import annotations

from typing import Tuple

from .. import gestures
from .model import Group, Group as G, Page, Setting as S

TITLE, ICON = "Keyboard and mouse", "pointer"


def _gesture_groups() -> Tuple[Group, ...]:
    """The Gestures page: one switch per gesture in core/gestures.py, under its heading."""
    groups: dict = {}
    for g in gestures.catalogue():
        groups.setdefault(g.group, []).append(S(g.key, g.label, g.help, keywords=g.keywords,
                                                platforms=g.platforms))
    return tuple(G(title, tuple(items)) for title, items in groups.items())


PAGES = (
    Page("clicking", "Clicking and typing", "mouse", "In a list of files.", groups=(
        G("Clicking", (
            S("behaviour.single_click_open", "Open items with a single click", "Like a web page. Off: double-click."),
        )),
        G("Typing", (
            S("behaviour.type_to_filter", "Typing filters the folder", "Start typing in a file list to show only "
              "what matches. Off: typing jumps to the first match.", keywords="instant filter"),
        )),
        G("Mouse wheel", (
            S("mouse.ctrl_wheel_zoom", "Ctrl + wheel changes the icon size", "Off: only the zoom sliders and Ctrl++ / Ctrl+− do.",
              keywords="zoom scroll"),
            S("mouse.wheel_lines", "One step scrolls", "", kind="int", minimum=0, maximum=30, suffix=" lines",
              special="System default", apply="apply_mouse", keywords="scroll speed faster slower"),
        )),
    )),
    Page("gestures", "Gestures", "gesture", "Extra mouse and typing shortcuts. Each one is off until you "
         "switch it on.", groups=_gesture_groups(), keywords="mouse click shortcut"),
    Page("keyboard", "Keyboard", "keyboard", "Every command and its shortcut. Double-click a shortcut to change "
         "it.", custom="keyboard", keywords="shortcuts keys hotkeys bindings"),
)
