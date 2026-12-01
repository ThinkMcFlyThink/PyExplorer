"""
gestures - optional mouse and typing shortcuts, one small function each.

Every gesture is OFF until you switch it on (Settings -> Gestures). The
interface only reports *where* something happened - a "trigger" - and this
module decides whether a switched-on gesture wants it:

    if gestures.run(ctx, gestures.EMPTY_DOUBLE_CLICK, host=tab):
        return                      # a gesture handled it: skip the normal behaviour

Adding a gesture = one decorated function here. Its switch in Settings and its
default (off) come from this list, so nothing else changes:

    @gesture("up_on_double_click", EMPTY_DOUBLE_CLICK, "Mouse",
             "Double-click empty space to go up", "...help...")
    def _(ctx, host, **info) -> bool:
        ...
        return True                 # handled (False: let the normal behaviour run)

Plain Python, no Qt: the functions talk to the interface through a few
methods it already has (a folder tab's ``go_up``, ``ctx.commands``...).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple

from .platform_info import IS_WINDOWS

log = logging.getLogger(__name__)

# -- triggers: where the interface reports something -------------------------------
EMPTY_DOUBLE_CLICK = "view.empty_double_click"   # left double-click on empty space in a file view (host=)
ADDRESS_ENTER = "address.enter"                  # Enter in the address bar (text=, folder=)
TAB_DOUBLE_CLICK = "tabbar.tab_double_click"     # left double-click on a tab (panel=, index=)

SETTING_PREFIX = "gestures."


@dataclass(frozen=True)
class Gesture:
    id: str
    trigger: str
    group: str                  # its heading on the Settings page
    label: str
    help: str
    handler: Callable[..., bool]
    keywords: str = ""
    platforms: Tuple[str, ...] = ()     # only on these: "linux" | "windows" | "mac" (as settings_schema)

    @property
    def key(self) -> str:
        return SETTING_PREFIX + self.id


_GESTURES: Dict[str, Gesture] = {}


def gesture(gesture_id: str, trigger: str, group: str, label: str, help: str = "", keywords: str = "",
            platforms: Tuple[str, ...] = ()):
    """Register a gesture. The function gets ``ctx`` and the trigger's details as keywords,
    and returns True when it handled the event."""
    def register(fn: Callable[..., bool]) -> Callable[..., bool]:
        _GESTURES[gesture_id] = Gesture(gesture_id, trigger, group, label, help, fn, keywords, platforms)
        return fn
    return register


def catalogue() -> List[Gesture]:
    """Every gesture, in the order they are defined (the Settings page's order)."""
    return list(_GESTURES.values())


def defaults() -> Dict[str, bool]:
    """{gesture id: False} - every gesture starts switched off."""
    return {g.id: False for g in _GESTURES.values()}


def enabled(settings, gesture_id: str) -> bool:
    return bool(settings.get(SETTING_PREFIX + gesture_id, False))


def run(ctx, trigger: str, **info) -> bool:
    """Offer ``trigger`` to the switched-on gestures. True = one of them handled it."""
    for g in _GESTURES.values():
        if g.trigger != trigger or not enabled(ctx.settings, g.id):
            continue
        try:
            if g.handler(ctx, **info):
                return True
        except Exception:                       # a gesture must never break a click
            log.exception("gesture %s failed", g.id)
    return False


# =====================================================================================
# The gestures
# =====================================================================================

@gesture("up_on_double_click", EMPTY_DOUBLE_CLICK, "Mouse",
         "Double-click empty space to go up a folder",
         "Double-click anywhere in a folder that isn't a file or folder: you go to the folder above, "
         "as in Directory Opus and XYplorer.", keywords="parent back blank background")
def _up_on_double_click(ctx, host=None, **_) -> bool:
    go_up = getattr(host, "go_up", None)         # folder tabs only (not the Search tab's results)
    if go_up is None or not getattr(host, "path", ""):
        return False
    if not ctx.vfs.resolve(host.path).parent(host.path):
        return False                             # already at the top: nothing to do
    go_up()
    return True


# Words that open a terminal when typed on their own in the address bar.
TERMINAL_WORDS = ("cmd", "terminal")
WINDOWS_SHELLS = ("powershell", "pwsh", "wt")    # Windows Explorer opens these too


@gesture("terminal_from_address", ADDRESS_ENTER, "Address bar",
         "Type “cmd” in the address bar to open a terminal there",
         "Click the address bar (or Ctrl+L), type cmd or terminal and press Enter: a terminal window opens "
         "in the current folder, as in Windows Explorer. On Windows, cmd opens the Command Prompt and "
         "powershell, pwsh or wt open those.", keywords="command prompt shell console powershell")
def _terminal_from_address(ctx, text: str = "", folder: str = "", **_) -> bool:
    word = text.strip().lower()
    if IS_WINDOWS and (word == "cmd" or word in WINDOWS_SHELLS):
        ctx.commands.open_external_terminal(folder or None, program=word)
        return True
    if word in TERMINAL_WORDS:
        ctx.commands.open_external_terminal(folder or None)
        return True
    return False


@gesture("close_tab_double_click", TAB_DOUBLE_CLICK, "Tabs",
         "Double-click a tab to close it",
         "As in Total Commander. Middle-click closes a tab too, whether this is on or not.",
         keywords="close tab")
def _close_tab_double_click(ctx, panel=None, index: int = -1, **_) -> bool:
    if panel is None or index < 0:
        return False
    panel.close_tab(index)
    return True
