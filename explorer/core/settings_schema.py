"""
The Settings tab, described as data: pages -> groups -> settings. The pages are in core/settings_pages/, a module for
each heading they are under; this is how the rest of the program gets at them.

Plain Python (no Qt), so it can be tested and so adding a setting is one
line there (plus its default in core/settings.py).
"""
from __future__ import annotations

import sys
from dataclasses import replace
from typing import Iterator, List, Optional, Tuple

from .settings_pages import PAGES, SECTIONS, utilities          # noqa: F401 - SECTIONS: for the list of pages
from .settings_pages.model import KINDS, Group, Page, Setting   # noqa: F401 - KINDS: for the tests

START = "themes"                                # the page Settings opens on, and for one that is no longer there


def _platform() -> str:
    return "windows" if sys.platform.startswith("win") else "mac" if sys.platform == "darwin" else "linux"


# Settings that are deliberately NOT on any page: remembered state, not preferences.
INTERNAL = {
    "lists",                                     # each utility list's columns (ui/columns.py)
    "view.columns", "view.trash_sort", "checksums.algorithm", "window.geometry", "window.state", "window.split_sizes", "terminal.visible",
    "info_panel.visible", "info_panel.collapsed",
    "behaviour.last_open_with", "transfers.window_geometry", "shortcuts", "toolbar.items", "archives.window_geometry", "tabs.vertical_width", "utilities.geometry",
    "pods.sort", "pods.panel_width",
    "settings.unfolded",          # (headings unfolded in the Settings tab's list of pages)
    "terminal.colors",            # (Window -> Terminal -> Colours: ui/settings/terminal_colours.py)
} | {f"duplicates.{key}" for key in (     # (set in the Duplicates utility itself, and remembered)
    "match", "similar", "climb", "ignore", "ignore_under_kb", "min_folder_mb", "group_parents", "files_min_mb",
    "files_kind", "files_skip_folders", "files_skip_cloud", "files_links", "files_hidden", "keep", "keep_in",
    "rule", "naming", "treemap")} | {f"sync.{key}" for key in (         # (the same for Sync)
    "rule", "compare", "leave_out", "old", "old_folder")}


def pages(platform: Optional[str] = None) -> List[Page]:
    """The pages, without the settings that don't apply to this system."""
    platform = platform or _platform()
    out = []
    for page in PAGES:
        groups = tuple(replace(g, settings=tuple(s for s in g.settings if not s.platforms or platform in s.platforms))
                       for g in page.groups)
        out.append(replace(page, groups=tuple(g for g in groups if g.settings)))
    return out


def page(page_id: str) -> Optional[Page]:
    return next((p for p in PAGES if p.id == page_id), None)


def all_settings() -> Iterator[Tuple[Page, Group, Setting]]:
    for p in PAGES:
        for g in p.groups:
            for s in g.settings:
                yield p, g, s


def find(key: str) -> Optional[Setting]:
    return next((s for _p, _g, s in all_settings() if s.key == key), None)


def words(text: str) -> List[str]:
    return [w for w in text.lower().replace("…", " ").split() if w]


def matches(query: str, *texts: str) -> bool:
    """Every word of ``query`` appears somewhere in ``texts`` (case-insensitive)."""
    haystack = " ".join(t for t in texts if t).lower()
    return all(w in haystack for w in words(query))


def page_matches(query: str, p: Page) -> bool:
    """The query is about this page, so all of it is shown. The name of a heading finds all that is under it - but
    "utilities" finds only where each of them opens (its settings say so), which is what one looks for there."""
    heading = p.section if p.section != utilities.TITLE else ""
    return bool(words(query)) and (matches(query, p.title, p.keywords) or query.strip().casefold() == heading.casefold())


def setting_matches(query: str, p: Page, g: Group, s: Setting) -> bool:
    return matches(query, s.label, s.help, s.key.replace(".", " ").replace("_", " "), s.keywords, s.button,
                   g.title, p.title)
