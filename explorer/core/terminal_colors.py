"""
The terminal's colours (the terminal at the bottom of the window, F4). No Qt.

By default every colour is the colour theme's own, so the terminal changes with
the theme. Any of them can be set to a colour of your own (Settings -> Window -> Terminal
-> Colours); those are kept in ``terminal.colors`` ({name: "#rrggbb"}) and the
others keep following the theme.

    colours(palette, overrides)   -> {name: "#rrggbb"} for every name in NAMES
    theme_colours(palette)        -> the same, the theme's alone

Names: background, text, cursor, selection, and the 16 colours programs use
(black, red, green, yellow, blue, magenta, cyan, white, and bright versions).
"""
from __future__ import annotations

import re
from typing import Dict, Optional

BASIC = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
ANSI = BASIC + tuple("bright" + name for name in BASIC)
NAMES = ("background", "text", "cursor", "selection") + ANSI

LABELS = {"background": "Background", "text": "Text", "cursor": "Cursor", "selection": "Selection"}
LABELS.update({name: name.capitalize() for name in BASIC})
LABELS.update({"bright" + name: "Bright " + name for name in BASIC})

# For themes that bring no terminal colours of their own (the "system" look).
ANSI_DARK = {
    "black": "#2e3436", "red": "#ef5350", "green": "#8bc34a", "yellow": "#e5c07b", "blue": "#61afef",
    "magenta": "#c678dd", "cyan": "#56b6c2", "white": "#d3d7cf",
    "brightblack": "#6b7280", "brightred": "#ff6e6e", "brightgreen": "#a5e075", "brightyellow": "#ffd479",
    "brightblue": "#82c4ff", "brightmagenta": "#e09cf0", "brightcyan": "#7fdbe6", "brightwhite": "#ffffff",
}
ANSI_LIGHT = dict(ANSI_DARK, black="#1f2329", white="#9aa0a6", yellow="#b8860b", green="#3c8d2f",
                  cyan="#138a96", blue="#1f6fd1", red="#c62828", magenta="#8e44ad")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def is_colour(value) -> bool:
    return isinstance(value, str) and bool(_HEX.match(value))


def lightness(colour: str) -> int:
    """0 (black) .. 255 (white), as Qt's QColor.lightness() measures it."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return (max(r, g, b) + min(r, g, b)) // 2


def theme_colours(palette: Dict[str, str]) -> Dict[str, str]:
    """The colour theme's terminal colours (ui/themes.py makes them from the theme's own)."""
    bg = palette.get("terminal_bg") if is_colour(palette.get("terminal_bg")) else "#14161a"
    fg = palette.get("terminal_fg") if is_colour(palette.get("terminal_fg")) else "#d3d9e3"
    out = {"background": bg, "text": fg, "cursor": fg,
           "selection": palette.get("select") if is_colour(palette.get("select")) else "#2b4a7a"}
    fallback = ANSI_LIGHT if lightness(bg) > 128 else ANSI_DARK
    for name in ANSI:
        own = palette.get(f"ansi_{name}")
        out[name] = own if is_colour(own) else fallback[name]
    return out


def colours(palette: Dict[str, str], overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The terminal's colours: the theme's, with your own (``overrides``) on top."""
    out = theme_colours(palette)
    for name, value in (overrides or {}).items():
        if name in out and is_colour(value):
            out[name] = value.lower()
    return out
