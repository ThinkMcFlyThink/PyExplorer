"""
menu_parts - what can be left out of the right-click menu (Settings -> Files -> Right-click menu).

A part is one entry of ui/context_menu.py, or a few that belong together. Each has a switch of its own, on until you
switch it off; the switch and its default come from this list:

    if shown(ctx, "tags"):              (in ui/context_menu.py)
        _tags_menu(menu, ctx, paths)

What a menu can't do without (Open, Copy, Rename, Move to trash, Properties...) is no part: it is always there. Every
command keeps its shortcut and its place in the menu bar, whatever is left out here.

Plain Python, no Qt.
"""
from __future__ import annotations

from typing import Dict, NamedTuple, Tuple

SETTING_PREFIX = "context_menu."


class Part(NamedTuple):
    id: str
    label: str
    help: str = ""
    keywords: str = ""

    @property
    def key(self) -> str:
        return SETTING_PREFIX + self.id


# heading on the Settings page -> its parts, in the order of the menu
PARTS: Dict[str, Tuple[Part, ...]] = {
    "Files and folders": (
        Part("terminal", "Open terminal here", "On folders, and on empty space.", "console shell"),
        Part("duplicate", "Duplicate"),
        Part("copy_path", "Copy path"),
        Part("send_to", "Send to", "Your folders, drives and the utilities, for what is selected."),
        Part("pin", "Pin to top"),
        Part("tags", "Tags", keywords="labels"),
        Part("delete_for_good", "Delete permanently", "Not in the trash, where it is all there is.", "erase"),
        Part("folder_colour", "Folder colour", keywords="color"),
        Part("sidebar", "Add to sidebar", "On folders, and on empty space.", "places categories bookmark"),
        Part("file_manager", "Show in system file manager", keywords="explorer finder nautilus dolphin reveal"),
    ),
    "Utilities": (
        Part("compress", "Compress", "Extracting stays: an archive always offers it.", "zip archive"),
        Part("checksums", "Checksums", keywords="hash verify"),
        Part("search", "Search in this folder"),
        Part("usage", "Analyse disk usage"),
        Part("duplicates", "Find duplicates"),
        Part("sync", "Synchronise", keywords="synchronize sync"),
    ),
}


def defaults() -> Dict[str, bool]:
    return {part.id: True for parts in PARTS.values() for part in parts}


def shown(ctx, part_id: str) -> bool:
    return bool(ctx.settings.get(SETTING_PREFIX + part_id, True))
