"""
What the Settings tab is made of: pages -> groups -> settings.

The Settings tab (ui/settings/) draws whatever is listed: a switch, a drop-down, a number
box... chosen by ``kind``:

    bool        a switch                     int       a number box (minimum..maximum)
    choice      a drop-down of ``options``   text      a text field (saved when you leave it)
    font        installed fonts              monofont  installed fixed-width fonts
    theme       the colour themes            lines     a list, one per line (``placeholder``: what one looks like)
    folder      a folder: typed or chosen
    columns     the Details view's columns: ticks to show them, rows to drag into order
    action      a button that runs a command (``apply``) - no value of its own

``apply`` names a method of ``commands.Commands`` that makes a value take
effect straight away (for example "apply_theme"); settings without one are
read when needed, or by whoever listens to SETTINGS_CHANGED. ``source`` lets
the interface supply a drop-down's choices (the themes, the view modes...).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Tuple

KINDS = ("bool", "int", "choice", "text", "font", "monofont", "theme", "lines", "folder", "columns", "action")


@dataclass(frozen=True)
class Setting:
    key: str                                    # dotted settings key ("" for an action)
    label: str
    help: str = ""
    kind: str = "bool"
    options: Tuple[Tuple[Any, str], ...] = ()   # choice: (value, label)
    source: str = ""                            # choice: the interface supplies the options
    minimum: int = 0
    maximum: int = 100
    step: int = 1
    suffix: str = ""
    special: str = ""                           # int: what to show at the minimum ("System default")
    placeholder: str = "Automatic"              # text, lines, folder: what an empty one says
    editable: bool = False                      # choice: you may type a value of your own
    apply: str = ""                             # Commands method: take effect now / run (action)
    restart: bool = False                       # takes effect when PyExplorer starts again
    button: str = ""                            # action: the button's text
    danger: bool = False                        # action: destructive
    platforms: Tuple[str, ...] = ()             # only on these: "linux" | "windows" | "mac"
    keywords: str = ""                          # more words the search box should find it by


@dataclass(frozen=True)
class Group:
    title: str
    settings: Tuple[Setting, ...]
    note: str = ""


@dataclass(frozen=True)
class Page:
    id: str
    title: str
    icon: str                                   # a shape from ui/symbols.py
    summary: str
    groups: Tuple[Group, ...] = ()
    custom: str = ""                            # a ready-made editor after the groups (ui/settings/tab.py lists them)
    keywords: str = ""
    section: str = ""                           # the heading it is under ("": none) - its module's TITLE, filled in
    last: bool = False                          # below all the others, after a line
    extra: dict = field(default_factory=dict)
