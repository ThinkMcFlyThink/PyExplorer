"""
Every setting that Settings shows, one module per heading in its list of pages:

    appearance      how PyExplorer itself looks          utilities   a page for each of them
    files           deleting, tags...                    views       how folders are shown
    keyboard_mouse  clicks, keys, gestures               window      the parts around the files
    network, advanced   pages of their own, under no heading

A module has its PAGES and, for a heading, its TITLE and ICON (ui/symbols.py). Nothing here keeps an order: the list is
alphabetical, headings and the pages under them alike, and pages that are ``last`` come below a line at the end.

    a new setting    one S(...) in the group it belongs to (and its default in core/settings.py)
    a new page       one Page(...) in its heading's module
    a new heading    a module like these, and its name in MODULES
"""
from __future__ import annotations

from dataclasses import replace
from typing import Dict, List

from . import advanced, appearance, files, keyboard_mouse, network, utilities, views, window
from .model import Page

MODULES = (advanced, appearance, files, keyboard_mouse, network, utilities, views, window)

SECTIONS: Dict[str, str] = {m.TITLE: m.ICON for m in MODULES if hasattr(m, "TITLE")}         # heading -> its icon


def _place(page: Page) -> tuple:
    return page.last, (page.section or page.title).casefold(), page.title.casefold()


PAGES: List[Page] = sorted((replace(page, section=getattr(m, "TITLE", "")) for m in MODULES for page in m.PAGES), key=_place)
