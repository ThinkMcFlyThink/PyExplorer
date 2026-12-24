"""
Settings - every user preference in one dictionary, saved to settings.json.

Keys use dots to reach into nested dictionaries, e.g.::

    settings.get("view.mode")            -> "details"
    settings.set("view.show_hidden", True)

``DEFAULTS`` below is the complete list of settings. To add a new setting
just add it here - old settings files automatically pick up the default
because saved values are merged *on top of* the defaults. To show it in the
Settings tab, add one line to its page in ``core/settings_pages/``.

Every ``set`` publishes ``Topics.SETTINGS_CHANGED`` so other parts of the
app can react without this class knowing about them.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, Optional

from . import gestures, menu_parts, thumbnail_kinds
from .events import EventBus, Topics
from .storage import JsonStore

DEFAULTS: Dict[str, Any] = {
    "appearance": {
        "theme": "dark",          # see ui/theme.py for the list ("system" = your OS look)
        "follow_system": False,   # the theme goes with the system's light or dark mode: one of these two
        "light_theme": "light",
        "dark_theme": "dark",
        "font_family": "",        # "" = the system's interface font; else a font name, e.g. "Ubuntu"
        "terminal_font": "",      # "" = the system's monospace font; else a monospace font name
        "font_size": 0,           # 0 = use the system font size
        "system_icons": True,     # file icons from your OS / icon theme (folders are always ours)
        "icon_style": "line",     # toolbar/menu icons: line (PyExplorer's own, every OS) | system (icon theme)
        "show_sidebar": True,
        "show_statusbar": True,
        "show_toolbar": True,
        "show_menubar": True,
        "status_space": True,     # in the status bar: free space on the drive...
        "status_zoom": True,      # ...and the zoom slider
        "title": "name",          # the window's title: name (of the folder) | path (all of it)
        "panel_outline": True,    # several panels: an outline round the active one
        "sidebar_icon_size": 0,   # px; 0 = as the desktop has it
        "drive_full": 90,         # %: a drive this full has its bar in red
        "drive_usage": True,      # bars showing how full each drive is (sidebar + Computer view)
        "tinted_scrollbars": False,  # scroll bar handles in the theme's soft accent (not for "system")
        "scrollbar_width": 11,    # px (not for "system")
        "lock_panes": False,      # True: the sidebar, terminal and Info panel can't be dragged elsewhere
    },
    "toolbar": {
        # The main toolbar (ui/toolbar.py). items: [] = the default layout.
        "items": [],
        "style": "auto",          # auto | icons | text_beside | text_under
        "icon_size": 18,          # 16 | 18 | 22 | 28 | 36
    },
    "view": {
        "mode": "details",        # icons | list | details | tree  (global for all tabs)
        # Zoom level per view mode - an index into each view's list of sizes.
        "zoom": {"icons": 2, "list": 1, "details": 1, "tree": 1, "columns": 1},
        "show_hidden": False,
        "hide_names": [],         # names that count as hidden too: ["*.bak", "__pycache__/"] (core/patterns.py)
        "row_space": "normal",    # air above and below a row's text: compact | normal | roomy
        "tooltips": True,         # pointing at a file says its size, date...
        "folders_first": True,
        "sort_key": "name",       # name | size | type | modified
        "sort_reverse": False,
        "natural_sort": True,     # numbers in names by their value: "file 2" before "file 10"
        "group_by": "none",       # none | name | type | size | modified | tags (core/grouping.py)
        "trash_sort": ["deleted", True],   # the trash has an order of its own: (column, descending)
        # Column widths (pixels) for details/tree views.
        "columns": {"name": 360, "badges": 56, "size": 90, "type": 140, "modified": 150, "status": 170, "location": 320,
                    "match": 380, "origin": 270, "deleted": 150, "tags": 150},
        "visible_columns": ["name", "badges", "size", "type", "modified"],   # "badges": pin, cloud, link marks
        "thumbnails": True,       # thumbnails instead of type icons (the kinds: "thumbnails" below)
        "list_cell_width": 240,
        "list_flow": "across",    # List view: across (then down, scrolls up and down) | down (then across, scrolls sideways)
        "icon_name_lines": 2,     # Icons view: lines of a name...
        "icon_space": 28,         # ...and px between two icons
        "tree_indent": 18,        # Tree view: px each level is further in
        "columns_width": 0,       # Columns view: px of a column; 0 = room for about 28 letters
        "columns_preview": True,  # Columns view: what is in the folder selected, in a column on the right
        "alternate_rows": True,   # striped rows in Details / Tree view
        "date_format": "relative",  # relative ("Today 14:03") or a strftime pattern, e.g. "%d/%m/%Y %H:%M"
        "older_dates": "%Y-%m-%d %H:%M",   # "relative": how those before yesterday are written
        "size_units": "binary",   # binary (1 KB = 1024 B) | decimal (1 kB = 1000 B) | iec (1 KiB = 1024 B)
        "size_column": "short",   # the Size column: short ("1.5 MB") | thousands ("1,536 KB") | bytes ("1,572,864")
    },
    "behaviour": {
        "single_click_open": False,
        "confirm_delete": True,
        "confirm_erase": True,    # deleting for good: ask first (emptying the trash always asks)
        "use_trash": True,
        "watch_folders": True,
        "watch_interval_ms": 1500,
        "type_to_filter": True,   # typing in a view opens the instant filter
        "new_tab_position": "next",   # next (to the current tab) | end
        "new_tab_folder": "current",  # a new tab opens: current (folder) | home | computer
        "start_folder": "",       # "home", for new tabs, Go home and at start-up; "" = your home folder
        "restore_session": True,  # reopen last time's tabs at start-up (False: start in the home folder)
        "last_open_with": "",
        "open_at_once": 20,       # files opened together at most (with 5,000 selected, not by accident)
        "drop_action": "auto",    # files dropped without a key held: auto (move on one drive, else copy) | copy | move
        "new_folder_name": "New folder",
        "new_file_name": "New file.txt",
        "copy_names": "brackets",     # a second copy: brackets "a (2).txt" | underscore "a_2.txt" | word "a - Copy.txt"
        "copy_path_as": "plain",  # plain | quoted | uri (file:///...) | slashes (C:/a/b)
    },
    "mouse": {
        "ctrl_wheel_zoom": True,
        "wheel_lines": 0,         # lines a step of the wheel scrolls; 0 = as the system has it
        "drag_distance": 0,       # px to move with the button down before it is a drag; 0 = as the system has it
    },
    "utilities": {
        # Where each utility opens: window (its own, the default) | tab. Its button moves it any time.
        # (Transfers and Compress have theirs: transfers.show_in, archives.compress_in.)
        "search": "window", "rename": "window", "history": "window", "activity": "window",
        "settings": "window", "usage": "window", "duplicates": "window", "sync": "window", "checksums": "window",
        "pods": "window",
        "geometry": {},           # each window's size and place
    },
    "pods": {
        "previews": True,         # small pictures of what is in each, on its card
        "sizes": "local",         # how big the originals are is worked out: local (not on network drives) | all | never
        "sort": "changed",        # changed | name | links | size | folder
        "panel_width": 0,         # px, of what is in the one that is picked; 0 = nearly half
    },
    "settings": {
        "unfolded": [],           # headings you unfolded in its list of pages ("Utilities")
    },
    "tabs": {
        "position": "top",        # top | left | right (tabs turned on their side) | list_left | list_right
        "vertical_width": 220,    # px, the width of a tab list down a side (drag its edge)
        "title": "name",          # name (of the folder) | parent (Photos/2024) | path
        "max_width": 240,         # px: a longer name is shortened
        "close_buttons": True,
        "wheel": True,            # the mouse wheel over the tabs goes from one to the next
        "to_front": False,        # a folder opened in a new tab (middle click...) is shown at once
        "hold_ms": 500,           # files held over a tab this long bring it to the front; 0 = never
        "last_closed": "home",    # closing the last tab: home (a new one there) | quit
        "confirm_quit": False,    # several tabs open: ask before quitting
    },
    "terminal": {
        "visible": False,
        "span": "between",        # between (the sidebar and the Info panel) | full (the window's width)
        "shell": "",              # empty = automatic ($SHELL / cmd.exe)
        "external": "",           # external terminal command; empty = automatic
        "sync_cd": True,          # cd the terminal when you navigate
        "scrollback": 5000,
        "font_size": 0,           # pt; 0 = as the interface
        "cursor": "block",        # block | line | underline
        "copy_on_select": False,
        "right_click": "menu",    # menu | paste (or copy, with something selected)
        "colors": {},             # colours of your own ({"background": "#101010", "red": ...}); the rest follow the theme
    },
    "thumbnails": {
        # Which kinds of file show a thumbnail (core/thumbnail_kinds.py: one switch each), and
        # whether the slow ones are kept on disk (Linux: ~/.cache/thumbnails, shared with other apps).
        **{kind.key: True for kind in thumbnail_kinds.KINDS},
        "keep_on_disk": True,
        "from_icons": 48,         # icons at least this big (px) show them: in the Icons view...
        "from_rows": 32,          # ...and in the others
        "network": True,          # on network drives and servers too
        "max_mb": 80,             # bigger pictures aren't read
        "memory_mb": 96,          # so much memory holds those seen last
    },
    "info_panel": {
        # The Info panel on the right (Alt+P, ui/info_panel.py). Nothing is read while it is closed.
        "visible": False,
        "previews": True,         # covers, thumbnails, video frames, PDF first pages
        "video_frames": True,     # grab a frame from 10% into each video (needs FFmpeg)
        "text_lines": 40,         # first lines of text / code files (0 = no preview)
        "picture_height": 420,    # px at most
        "collapsed": [],          # sections you folded ("Chapters", "Tags"...)
    },
    "network": {
        "open_files": "stream",   # stream: hand apps a path/stream | download: copy to temp first
        "mount_shares": True,     # mount SMB shares like Nemo does, so every app can open them
        "timeout": 0,             # s to wait for a server that says nothing; 0 = as suits it (vfs/patience.py)
    },
    "search": {
        # The Search tab's index (services/index_manager.py). Saved in ~/.cache/pyexplorer/index.
        "refresh_minutes": 30,    # an older index still answers instantly, and is rebuilt in the background
        "index_network": False,   # include network / cloud drives in "whole computer"
        "skip_folders": [],       # never index these folders (full paths)
        "max_index_entries": 8_000_000,   # memory cap (about 40 bytes per entry, 55 while searching)
        "load_at_start": True,    # read the saved index when PyExplorer starts (False: at the first search)
        "keep_minutes": 0,        # this long after the last search the index leaves memory (0: never)
        "workers": 0,             # parallel readers for NETWORK folders (0 = automatic)
        "live": True,             # search as you type
        "max_results": 250_000,   # a search stops listing after this many results
    },
    "git": {
        "enabled": True,          # look at Git repositories at all (services/git.py)
        "branch": True,           # the branch, at the end of the address bar
        "marks": True,            # marks on changed files...
        "ignored": True,          # ...and on those Git leaves out
    },
    "lists": {},                  # each utility list's columns: {list: {order, hidden, widths}} (ui/columns.py)
    "duplicates": {
        # Duplicates (ui/duplicates/): what you set in it, remembered.
        "match": "name",          # name (name and size) | content (checksums: finds renamed files)
        "similar": 80,            # %: folders at least this alike are a match...
        "climb": 90,              # %: ...folded into their parents' match when those are at least this alike
        "ignore": ["Thumbs.db", "desktop.ini", ".DS_Store", "._*", ".localized", "ehthumbs.db"],
        "ignore_under_kb": 4,     # files smaller than this don't count when comparing folders
        "min_folder_mb": 1,       # folders smaller than this are left out
        "group_parents": True,    # group matches whose parents hold several of them
        "files_min_mb": 1,        # Files: files smaller than this are left out
        "files_kind": "all",      # all | image | video | audio | document | archive | code | executable
        "files_skip_folders": True,   # skip files inside the duplicate folders listed
        "files_skip_cloud": True, # skip cloud-only files (checking them would download them)
        "files_links": False,     # count hard links to one file as duplicates
        "files_hidden": False,    # hidden and system files
        "keep": "oldest",         # Files: tick all but the oldest | newest | shortest | first
        "keep_in": [],            # Files: always keep copies in these folders
        "rule": "newest",         # Merge: if a file differs, keep newest | largest | target (the copy merged into) | all | manual
        "naming": "letter",       # Merge: extra versions named with the copy's letter "x (B).ext" | date | folder
        "treemap": True,          # Merge: show the treemap
    },
    "sync": {
        # Sync (ui/sync/): what you set in it, remembered for the next folders. Two-way is always the start.
        "rule": "ask",            # two-way, a file changed in more than one folder: ask | newest
        "compare": "date",        # date (size and date) | content (checksums)
        "leave_out": [],          # names that take no part ([] = the usual ones, services/sync/model.LEAVE_OUT)
        "old": "trash",           # where replaced and deleted files go: trash | folder | none
        "old_folder": "",
    },
    "usage": {
        # Disk usage (ui/utility/usage_tab.py).
        "share_index": True,      # read folders through the search indexes: what one has read, the other reuses
    },
    "checksums": {
        "algorithm": "sha256",    # what a new list is made with (services/checksums.OFFERED)
    },
    "tags": {
        "in_files": True,         # written into the files too, as Dolphin and Finder do it (Linux, macOS)
    },
    "transfers": {
        # PyExplorer's own copy/move (services/transfer_engine.py + the transfer window).
        "verify": True,           # checksum every file while copying, then read the copy back and compare
        "algorithm": "blake2b",   # blake2b | xxh3 | md5 | sha1 | sha256
        "verify_from_disk": True, # flush, then read back past the system's memory (local drives)
        "small_files": "auto",    # auto (in groups / several at once, as the disks like it) | one (at a time)
        "order": "auto",          # which files go first: one of core/transfer_order.ORDERS
        "order_scope": "all",     # (by size or date) all: every file of the transfer | folder: one folder at a time
        "order_group_mb": 1,      # (by size) files below this many MB count as equally big. 0: strictly by size
        "folders_first": False,   # all folders are made before the first file (else each one when its first file comes)
        "show_in": "window",      # window | tab
        "conflicts": "ask",       # a file that is there already: ask | overwrite | rename (keep both) | skip
        "popup": "long",          # it opens by itself: long (takes over popup_seconds) | always | problems
        "popup_seconds": 1,
        "flash": False,           # the taskbar button flashes when all is done and another program is in front
        "close_when_done": False, # hide the window when everything finished fine
        "keep_log": True,         # keep the list of transfers between sessions (transfers.json)
        "show_files": True,       # the per-file list under the progress
        "plot": "smooth",         # the speed graph: smooth (curves) | lines (straight)
        "window_geometry": "",
    },
    "history": {
        # The History tab (Ctrl+H): renames, moves, copies, deletes... Saved in history.json
        # within a size budget (see core/file_history.py); False = forget it all on close.
        "keep": True,
        "days": 30,               # ...this long, 0 = no limit
        "actions": 1000,          # ...and so many at most
    },
    "archives": {
        # Zip, 7z, tar... (services/archives.py, vfs/archive.py, ui/compress/).
        "double_click": "browse",  # browse (open like a folder) | app (open in its app)
        "conflicts": "ask",        # extracting over existing files: ask | replace | skip | rename
        "new_folder": "auto",      # Extract...: into a folder of its own: auto (more than one item) | always | never
        "format": "zip",           # for "Compress to ..." and the Compress panel: zip | 7z | tar.gz | tar.xz ...
        "level": 5,                # 0 store, 1 fastest ... 9 ultra
        "compress_in": "window",   # the Compress panel: window | tab
        "window_geometry": "",
    },
    # What the right-click menu shows (core/menu_parts.py), one switch each - all on.
    "context_menu": menu_parts.defaults(),
    "advanced": {
        "detailed_log": False,    # pyexplorer.log says more, for finding out what went wrong
    },
    # Optional mouse and typing shortcuts (core/gestures.py), one switch each - all off.
    "gestures": gestures.defaults(),
    "window": {
        # Qt's own saved window geometry and dock/toolbar layout (base64 text).
        "geometry": "",
        "state": "",
        "split_sizes": [],
    },
    # Keyboard shortcut overrides: {"action.id": "Ctrl+Shift+X"}. See actions.py.
    "shortcuts": {},
}


def _deep_merge(base: dict, override: dict) -> dict:
    """Return ``base`` with ``override`` merged in (recursively for dicts)."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _from_older(data: dict) -> dict:
    """Settings saved by an older version, as this one has them."""
    transfers = data.get("transfers")
    if isinstance(transfers, dict) and transfers.pop("engine", "") == "simple":
        transfers["popup"] = "problems"          # ("the simple copier" is gone: it showed itself in the status bar only)
    utilities = data.get("utilities")
    if isinstance(utilities, dict) and utilities.get("sync") == "panels":
        utilities["sync"] = "window"             # (it took the place of all the panels, which hid the tabs)
    return data


class Settings:
    def __init__(self, store: JsonStore, bus: Optional[EventBus] = None) -> None:
        self._store = store
        self._bus = bus
        self._data = _deep_merge(DEFAULTS, _from_older(store.load(default={}) or {}))
        self.dirty = False   # True when there are unsaved changes

    # -- reading -----------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    # -- writing -----------------------------------------------------------
    def set(self, key: str, value: Any) -> None:
        parts = key.split(".")
        node = self._data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        if node.get(parts[-1]) == value:
            return                       # nothing changed - don't spam events
        node[parts[-1]] = copy.deepcopy(value)
        self.dirty = True
        if self._bus:
            self._bus.publish(Topics.SETTINGS_CHANGED, key=key, value=value)

    def save(self) -> None:
        self._store.save(self._data)
        self.dirty = False

    def as_dict(self) -> dict:
        return copy.deepcopy(self._data)

    def default(self, key: str, fallback: Any = None) -> Any:
        """The built-in default of ``key`` (``fallback`` if it has none)."""
        node: Any = DEFAULTS
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return fallback
            node = node[part]
        return copy.deepcopy(node)

    def reset_key(self, key: str) -> None:
        self.set(key, self.default(key))

    # -- the whole file (Settings -> Advanced) -------------------------------------------
    def replace(self, data: dict, keep: tuple = ()) -> None:
        """Swap in a whole new set of values (merged onto the defaults); keys under
        ``keep`` stay as they are. Announces every key that changed."""
        old = self._data
        new = _deep_merge(DEFAULTS, data or {})
        for section in keep:
            if section in old:
                new[section] = copy.deepcopy(old[section])
        self._data = new
        self.dirty = True
        if self._bus:
            for key in sorted(_changed_keys(old, new)):
                self._bus.publish(Topics.SETTINGS_CHANGED, key=key, value=self.get(key))

    def reset(self) -> None:
        """Everything back to the defaults (keyboard shortcuts too), except the window layout."""
        self.replace({}, keep=("window",))

    def export_to(self, path: str) -> None:
        data = self.as_dict()
        data.pop("window", None)                    # screen-specific: not worth carrying over
        JsonStore(path).save(data)

    @staticmethod
    def read_file(path: str) -> dict:
        """The settings in an exported file (ValueError if it holds none). Read as it is:
        a file someone picked to import is never renamed or changed, even if it is broken."""
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ValueError(f"That file can't be read as settings ({exc})") from exc
        if not isinstance(data, dict):
            raise ValueError("That file doesn't contain PyExplorer settings.")
        return data

    def new_commands(self, data: dict) -> Dict[str, str]:
        """The COMMAND_KEYS that ``data`` (an imported file) would set to something new."""
        out = {}
        for key in COMMAND_KEYS:
            node: Any = data
            for part in key.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            if isinstance(node, str) and node.strip() and node != self.get(key):
                out[key] = node
        return out

    def import_data(self, data: dict, take_commands: bool = True) -> None:
        """Settings from an exported file replace these (the window layout stays). Without
        ``take_commands``, this computer's own COMMAND_KEYS stay too."""
        data = _from_older(copy.deepcopy(data))
        if not take_commands:
            for key in COMMAND_KEYS:
                section, name = key.split(".", 1)
                if isinstance(data.get(section), dict):
                    data[section][name] = self.get(key)
        self.replace(data, keep=("window",))


# Settings that are COMMANDS PyExplorer runs. A settings file from someone else could plant one
# (a "shell" that does something else first), so importing asks before taking them.
COMMAND_KEYS = ("terminal.shell", "terminal.external")


def _changed_keys(old: dict, new: dict, prefix: str = "") -> set:
    """Dotted keys whose value differs between two nested dicts."""
    out = set()
    for key in set(old) | set(new):
        a, b = old.get(key), new.get(key)
        dotted = prefix + key
        if isinstance(a, dict) and isinstance(b, dict) and key != "shortcuts":
            out |= _changed_keys(a, b, dotted + ".")
        elif a != b:
            out.add(dotted)
    return out
