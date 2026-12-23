"""
FileModel - shows a list of FileEntry objects to Qt's views.

ONE model serves all four views:
  * Details / Icons / List show only the top-level rows.
  * Tree view turns on ``tree_enabled``: folders then report children, which
    are loaded in the background the first time a folder is expanded.

The model never reads the disk and never sorts. The tab gives it the finished
rows (``set_rows``: core/folder_model.py) and a ``loader`` for sub-folders. It
also never renames or moves files itself: it calls handlers the tab provides.

How rows are addressed (the technical bit)
------------------------------------------
Qt identifies a row by (row, column, internalId). We use internalId as a
"group id": 0 = the top-level list; every expanded folder's children form
another group with its own id. ``_groups[gid]`` remembers each group's
entries and where its parent sits. Groups are rebuilt lazily after every
reset, so a 100,000-row folder costs no per-row Python objects at all.

Headings ("Today", "Last week": core/grouping.py) are rows of the top level like the items
under them, but stand for no file: ``headings`` says which rows they are.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QAbstractItemModel, QMimeData, QModelIndex, Qt
from PySide6.QtGui import QColor

from ...core import cloud
from ...core.fileinfo import FileEntry, same_files
from ...core.folder_model import Listing, Rows
from ...core.formatting import human_size, human_time, size_cell
from ...core.grouping import is_heading
from ...core.paths import outermost
from ...services.git import IGNORED
from ..system_clipboard import INTERNAL_MIME, paths_to_mime

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1          # data(index, ENTRY_ROLE) -> FileEntry
PATH_ROLE = Qt.ItemDataRole.UserRole + 2

COLUMN_TITLES = {"name": "Name", "badges": "Badges", "size": "Size", "type": "Type", "modified": "Modified",
                 "status": "Status", "location": "Location", "match": "Matching line",
                 "origin": "Original folder", "deleted": "Deleted", "tags": "Tags"}

R = Qt.ItemDataRole
_NOWHERE = QModelIndex()


class _Group:
    __slots__ = ("entries", "parent_gid", "parent_row", "path")

    def __init__(self, path: str, entries: List[FileEntry], parent_gid: int, parent_row: int) -> None:
        self.path = path
        self.entries = entries
        self.parent_gid = parent_gid
        self.parent_row = parent_row


class FileModel(QAbstractItemModel):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.columns: List[str] = ["name", "size", "type", "modified"]
        self.tree_enabled = False
        self.shows_columns = False        # set by the view: Details / Tree show columns (see badge_overlays)
        self.shows_git = False            # set by a folder tab: marks on what Git says has changed
        self.thumbnail_size = 0           # >0: thumbnails at this size, for files that have one (ui/thumbnails/)
        self.loader: Optional[Callable[[str, Callable[[Listing], None]], None]] = None      # reads a sub-folder
        self.prepare: Callable[[str, Listing], Listing] = lambda folder, listing: listing      # ...as it is wanted now
        self.rename_handler: Optional[Callable[[FileEntry, str], None]] = None
        self.rows = Rows([])                         # the top level
        self._top: List[FileEntry] = self.rows.entries
        self.headings: Sequence[int] = ()            # the rows of the top level that are headings
        self.heading_rows: frozenset = frozenset()
        self._cloud_roots: Dict[str, object] = {}    # folder -> CloudRoot (or None), cached lookups
        self._on_network: Dict[str, bool] = {}       # folder -> is it on a network drive or a server?
        self._children: Dict[str, Listing] = {}      # the sub-folders that have been read, by path
        self._loading: set = set()
        self._reset_lookups()

    # ==================================================================
    # Feeding data
    # ==================================================================
    def _reset_lookups(self) -> None:
        self._groups: Dict[int, _Group] = {}
        self._group_of_path: Dict[str, int] = {}
        self._places: Dict[str, Tuple[int, int]] = {}             # path -> (gid, row) in the groups
        self._flag_cache: List[Optional[list]] = [None, None]    # [other columns, Name column]
        self._next_gid = 1

    def set_rows(self, rows: Rows) -> None:
        self.beginResetModel()
        self.rows, self._top = rows, rows.entries
        self.headings, self.heading_rows = rows.headings, frozenset(rows.headings)
        self._cloud_roots.clear()
        self._on_network.clear()
        self._reset_lookups()
        self.endResetModel()

    def set_entries(self, entries: List[FileEntry]) -> None:
        self.set_rows(Rows(entries))

    def _top_flags(self, column0: bool):
        """The top-level rows' flags, each worked out when Qt first asks for it and kept until
        the next reset (Qt asks a LOT, but mostly for the rows on screen: filling in all 50,000
        rows of a big folder after every batch that streamed in cost seconds while it loaded).
        Every change of tree_enabled resets the model, which clears this cache."""
        flags = self._flag_cache[column0]
        if flags is None:
            flags = self._flag_cache[column0] = [None] * len(self._top)
        return flags

    def clear_children(self) -> None:
        """Forget loaded sub-folders (the tab navigated somewhere else)."""
        self._children.clear()
        self._loading.clear()

    def set_columns(self, columns: List[str]) -> None:
        if columns != self.columns:
            self.beginResetModel()
            self.columns = list(columns)
            self._reset_lookups()
            self.endResetModel()

    def set_tree_enabled(self, enabled: bool) -> None:
        if enabled != self.tree_enabled:
            self.beginResetModel()
            self.tree_enabled = enabled
            self._reset_lookups()
            self.endResetModel()

    @property
    def badge_overlays(self) -> bool:
        """Draw the badges (pin, cloud, link) on the icons? Not when they have a column of their own."""
        return not (self.shows_columns and "badges" in self.columns)

    def top_entries(self) -> List[FileEntry]:
        """The items of the top level, without any headings."""
        return [e for i, e in enumerate(self._top) if i not in self.heading_rows] if self.headings else self._top

    def loaded_folders(self) -> List[str]:
        return list(self._children)

    # ==================================================================
    # Looking things up
    # ==================================================================
    def entry(self, index: QModelIndex) -> Optional[FileEntry]:
        if not index.isValid():
            return None
        gid = index.internalId()
        entries = self._top if gid == 0 else (self._groups[gid].entries if gid in self._groups else None)
        if entries is None or index.row() >= len(entries):
            return None
        return entries[index.row()]

    def group_entries(self, gid: int) -> Optional[List[FileEntry]]:
        """The rows of one group (0 = top level), as shown."""
        if gid == 0:
            return self._top
        group = self._groups.get(gid)
        return group.entries if group is not None else None

    def _place_of(self, path: str) -> Optional[Tuple[int, int]]:
        """(group, row) of ``path``, None if it isn't here."""
        row = self.rows.find(path)
        if row is not None:
            return 0, row
        if self.tree_enabled and path not in self._places:
            # Maybe it is inside a loaded sub-folder whose group isn't built yet.
            parent_path = self._parent_path(path)
            if parent_path and parent_path != path and parent_path in self._children:
                parent = self.index_for_path(parent_path)
                if parent.isValid():
                    self._group_for(parent)
        return self._places.get(path)

    def index_for_path(self, path: str, column: int = 0) -> QModelIndex:
        found = self._place_of(path)
        return QModelIndex() if found is None else self.createIndex(found[1], column, found[0])

    def places_of(self, paths) -> List[Tuple[int, int]]:
        """(group, row) of each of these that is here, in order: thousands of them at once, without an index for each."""
        if self.tree_enabled and self._children or len(paths) < 20:
            return sorted(place for place in map(self._place_of, paths) if place is not None)
        return [(0, row) for row in self.rows.find_all(paths)]

    def index_at(self, gid: int, row: int, column: int = 0) -> QModelIndex:
        return self.createIndex(row, column, gid)

    def depth(self, gid: int) -> int:
        """How many folders deep a group is: 0 for the top level."""
        deep = 0
        while gid:
            gid, deep = self._groups[gid].parent_gid, deep + 1
        return deep

    def _parent_path(self, path: str) -> Optional[str]:
        try:
            return self.ctx.vfs.resolve(path).parent(path)
        except OSError:
            return None

    def refresh_path(self, path: str) -> None:
        """Ask views to repaint one row (e.g. its thumbnail arrived)."""
        index = self.index_for_path(path)
        if index.isValid():
            self.dataChanged.emit(index, index, [R.DecorationRole])

    # ==================================================================
    # Tree structure (QAbstractItemModel interface)
    # ==================================================================
    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if not parent.isValid():                     # top level: Qt asks for every cell, keep it short
            if 0 <= row < len(self._top) and 0 <= column < len(self.columns):
                return self.createIndex(row, column, 0)
            return QModelIndex()
        if column < 0 or column >= len(self.columns) or row < 0:
            return QModelIndex()
        gid = self._group_for(parent)
        if gid is None or row >= len(self._groups[gid].entries):
            return QModelIndex()
        return self.createIndex(row, column, gid)

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: A003
        # (Qt asks this for each block of a selection, several times: the top level's answer comes at once.)
        group = self._groups.get(index.internalId()) if self._groups else None
        return self.createIndex(group.parent_row, 0, group.parent_gid) if group is not None else _NOWHERE

    def _group_for(self, parent: QModelIndex) -> Optional[int]:
        """Group id holding the children of ``parent`` (created on first use)."""
        entry = self.entry(parent)
        if entry is None or not entry.is_dir or entry.path not in self._children:
            return None
        gid = self._group_of_path.get(entry.path)
        if gid is None:
            gid = self._next_gid
            self._next_gid += 1
            listing = self._children[entry.path] = self.prepare(entry.path, self._children[entry.path])
            entries = listing.visible
            self._groups[gid] = _Group(entry.path, entries, parent.internalId(), parent.row())
            self._group_of_path[entry.path] = gid
            for row, e in enumerate(entries):
                self._places[e.path] = gid, row
        return gid

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if not parent.isValid():
            return len(self._top)
        if not self.tree_enabled or parent.column() > 0:
            return 0
        gid = self._group_for(parent)
        return len(self._groups[gid].entries) if gid is not None else 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self.columns)

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        if not parent.isValid():
            return True
        if not self.tree_enabled or parent.column() > 0:
            return False
        entry = self.entry(parent)
        if entry is None or not entry.is_dir or (entry.extra and entry.extra.get("kind") == "computer"):
            return False
        if entry.path in self._children:
            return self.rowCount(parent) > 0
        return True                          # not loaded yet: show the expand arrow

    def canFetchMore(self, parent: QModelIndex) -> bool:
        if not parent.isValid() or not self.tree_enabled:
            return False
        entry = self.entry(parent)
        return bool(entry and entry.is_dir and entry.path not in self._children and entry.path not in self._loading)

    def fetchMore(self, parent: QModelIndex) -> None:
        entry = self.entry(parent)
        if entry is None or self.loader is None:
            return
        path = entry.path
        self._loading.add(path)
        self.loader(path, lambda listing, p=path: self.set_children(p, listing))

    def set_children(self, path: str, listing: Listing) -> None:
        """A sub-folder's contents arrived (or changed)."""
        self._loading.discard(path)
        if path in self._children:
            if same_files(self._children[path].entries, listing.entries):
                return
            # Already shown: simplest correct update is a reset (views keep their state, see views/base.py).
            self._children[path] = listing
            self.set_rows(self.rows)
            return
        parent = self.index_for_path(path)
        if not parent.isValid():
            self._children[path] = listing
            return
        listing = self.prepare(path, listing)
        if listing.visible:
            self.beginInsertRows(parent, 0, len(listing.visible) - 1)
        self._children[path] = listing
        self._group_for(parent)
        if listing.visible:
            self.endInsertRows()
        else:
            self.dataChanged.emit(parent, parent)     # arrow disappears for an empty folder

    def reload_children(self, path: Optional[str] = None) -> None:
        """Reload one (or every) loaded sub-folder in the background."""
        if self.loader is None:
            return
        for p in ([path] if path else list(self._children)):
            if p in self._children:
                self.loader(p, lambda listing, p=p: self.set_children(p, listing))

    # ==================================================================
    # Cloud state (OneDrive etc.) - see core/cloud.py
    # ==================================================================
    def cloud_info(self, entry: FileEntry):
        """(state, CloudRoot) for an entry; state is cloud.NONE outside cloud folders."""
        if entry.extra and entry.extra.get("kind"):
            return cloud.NONE, None
        folder = entry.parent or ""
        if folder in self._cloud_roots:
            root = self._cloud_roots[folder]
        else:
            root = self._cloud_roots[folder] = self.ctx.cloud.find(entry.path)
        if root is None and not entry.cloud:
            return cloud.NONE, None
        reports_local = root.reports_local if root is not None else False
        return cloud.effective_state(entry.cloud, root is not None, reports_local), root

    def git_mark(self, entry: FileEntry) -> str:
        """What Git says about it (services/git.py), or ""."""
        git, get = self.ctx.git if self.shows_git else None, self.ctx.settings.get
        if git is None or not get("git.marks", True):
            return ""
        mark = git.mark(entry.name, entry.parent or "")
        return "" if mark == IGNORED and not get("git.ignored", True) else mark

    # ==================================================================
    # Cell contents
    # ==================================================================
    def _dim_color(self) -> QColor:
        """The dimmed text colour as a QColor, rebuilt only when the theme changes it."""
        name = self.ctx.theme.palette.get("fg_dim", "#888888")
        cached = self.__dict__.get("_dim")
        if cached is None or cached[0] != name:
            cached = self._dim = (name, QColor(name))
        return cached[1]

    # -- what a cell shows (data() and the views' fast drawing share these) --------------------
    def cell(self, index: QModelIndex):
        """(entry, text, icon or None, dimmed) for a cell, in one call - what the views draw.
        (data() is asked ~7 times per cell per repaint; FileDelegate asks this once.)"""
        entry = self.entry(index)
        if entry is None:
            return None
        col = self.columns[index.column()]
        return (entry, self._display(entry, col) or "", self._decoration(entry) if col == "name" else None,
                self._ink(entry, col))

    def _display(self, entry: FileEntry, col: str):
        if entry.extra is not None and entry.extra.get("kind") == "group":
            return f"{entry.name}  ({entry.extra['count']:,})" if col == "name" else ""
        if col == "name":
            return entry.name
        if col == "size":
            if entry.parent == "computer://":            # Computer view: free space of each drive
                usage = self.ctx.drive_usage.get(entry.path) if self.ctx.drive_usage else None
                return f"{human_size(usage.free)} free" if usage is not None else ""
            return "" if entry.is_dir else size_cell(entry.size)
        if col == "type":
            if entry.is_dir and self.ctx.pods is not None and self.ctx.pods.is_pod(entry.path):
                return "Pod (links)"
            return entry.type_label
        if col == "modified":
            return human_time(entry.mtime)
        if col == "location":
            return entry.parent
        if col == "tags":
            return ", ".join(self.ctx.tags.of(entry.path)) if self.ctx.tags is not None else ""
        if col == "origin":                            # (in the trash: where it was, and when it went)
            return (entry.extra or {}).get("origin") or "not known"
        if col == "deleted":
            return human_time((entry.extra or {}).get("deleted") or 0)
        if col == "match":                             # Search tab: the line that contains the text
            return (entry.extra or {}).get("snippet", "")
        if col == "status":
            if entry.extra and entry.extra.get("status_text"):
                return entry.extra["status_text"]           # (a merge preview: what happens to it)
            state, root = self.cloud_info(entry)
            if state == cloud.NONE:
                return ""
            return f"{root.provider if root else 'Cloud'} · {cloud.SHORT_LABELS[state]}"
        return None

    def _real_path(self, path: str) -> Optional[str]:
        try:
            return self.ctx.vfs.resolve(path).real_path(path)
        except OSError:
            return None

    def _ink(self, entry: FileEntry, col: str):
        """How a cell's text is drawn: a QColor of its own (a name in a merge preview, coloured by what
        happens to it), else True (dimmed) or False (the normal colour)."""
        extra = entry.extra
        if extra is not None and col == "name":
            ink = extra.get("ink")
            if ink:
                cache = self.__dict__.setdefault("_inks", {})
                colour = cache.get(ink)
                if colour is None:
                    colour = cache[ink] = QColor(ink)
                return colour
        return self._dimmed(entry, col)

    def _dimmed(self, entry: FileEntry, col: str) -> bool:
        """Every column but Name is dim; so are hidden and cut items, and drives not mounted."""
        return col != "name" or entry.hidden or self.ctx.clipboard.is_cut(entry.path) or \
            bool(entry.extra and entry.extra.get("mounted") is False)

    def _may_read(self, entry: FileEntry) -> bool:
        """Is it read for a thumbnail? (Not on a network drive, if Settings says so.)"""
        if self.ctx.settings.get("thumbnails.network", True):
            return True
        folder = entry.parent or ""
        there = self._on_network.get(folder)
        if there is None:
            there = self._on_network[folder] = self.ctx.commands.is_network_location(entry.path)
        return not there

    def _decoration(self, entry: FileEntry):
        state, root = self.cloud_info(entry)
        overlays = self.badge_overlays
        icon, key = None, None
        # Thumbnails read the file, which would DOWNLOAD a cloud-only file: skip those.
        real = entry.path if "://" not in entry.path else self._real_path(entry.path)
        if self.thumbnail_size and not entry.is_dir and real and state != cloud.ONLINE and \
                self.ctx.thumbnails.handles(entry.ext) and self._may_read(entry):
            icon = self.ctx.thumbnails.get(real, entry.mtime, self.thumbnail_size, entry.size,
                                           lambda p=entry.path: self.refresh_path(p),
                                           lambda p=entry.path: self.index_for_path(p).isValid(),   # (still shown here?)
                                           (id(self), entry.path))
            key = ("thumb", entry.path, entry.mtime, self.thumbnail_size)
        if icon is None:
            icon = self.ctx.icons.for_entry(entry)
            key = None
        # (A drive that isn't mounted keeps its normal icon: its name is dimmed, and
        # mounted drives have an eject button instead - see ui/eject_button.py.)
        if not overlays:
            return icon                                     # (the Badges column shows them)
        if state != cloud.NONE:
            icon = self.ctx.icons.with_cloud_badge(icon, key or self.ctx.icons.icon_key(entry), root, state)
        pins = self.ctx.pins
        if pins is not None and pins.contains(entry):
            icon = self.ctx.icons.with_pin_badge(icon)      # pinned to the top: a pin in its corner
        if entry.is_link:
            icon = self.ctx.icons.with_link_badge(icon)     # a link (e.g. in a Pod): an arrow in its corner
        mark = self.git_mark(entry)
        if mark:
            icon = self.ctx.icons.with_git_mark(icon, mark, beside=state != cloud.NONE)
        tags = self.ctx.tags
        names = tags.of(entry.path) if tags is not None else ()
        if names:
            icon = self.ctx.icons.with_tag_dots(icon, tuple(tags.colour(n) for n in names[:3]))
        return icon

    def data(self, index: QModelIndex, role: int = R.DisplayRole):
        # Qt calls this ~7 times per visible cell on every repaint, mostly for roles
        # we never answer (font, background, check state...): leave those at once.
        if role not in _ANSWERED_ROLES:
            return None
        entry = self.entry(index)
        if entry is None:
            return None
        col = self.columns[index.column()]
        if role == _DISPLAY:
            return self._display(entry, col)
        if role == _DECORATION:
            return self._decoration(entry) if col == "name" and not is_heading(entry) else None
        if role == _FOREGROUND:
            ink = self._ink(entry, col)
            return ink if isinstance(ink, QColor) else (self._dim_color() if ink else None)
        if role == _ALIGNMENT:
            return _ALIGN_RIGHT if col == "size" else None
        if role == _EDIT and col == "name":
            return entry.name
        if role == ENTRY_ROLE:
            return entry
        if role == PATH_ROLE:
            return entry.path
        if role == _TOOLTIP and is_heading(entry):
            return f"{entry.name}: {entry.extra['count']:,}\nClick to select them, double-click to {'un' if entry.extra['folded'] else ''}fold"
        if role == _TOOLTIP and col == "badges":
            from ..badges import badges_for, tooltip
            return tooltip(badges_for(self.ctx, self, entry)) or None
        if role == _TOOLTIP and col == "name":
            lines = [entry.name]
            if not entry.is_dir:
                lines.append(human_size(entry.size))
            if entry.mtime:
                lines.append("Modified " + human_time(entry.mtime))
            state, root = self.cloud_info(entry)
            if state != cloud.NONE:
                lines.append(f"{root.provider if root else 'Cloud'} — {cloud.LABELS[state].lower()}")
            if self.ctx.pins is not None and self.ctx.pins.contains(entry):
                lines.append("Pinned to the top (right-click → Unpin)")
            mark = self.git_mark(entry)
            if mark:
                from ..git_marks import tip
                lines.append("Git: " + tip(self.ctx, entry, mark))
            names = self.ctx.tags.of(entry.path) if self.ctx.tags is not None else ()
            if names:
                lines.append("Tags: " + ", ".join(names))
            if entry.parent == "computer://" and self.ctx.drive_usage:
                usage = self.ctx.drive_usage.get(entry.path)
                if usage is not None:
                    lines.append(usage.tooltip)
            if entry.extra and entry.extra.get("tip"):
                lines.append(entry.extra["tip"])           # (a merge preview: where it comes from)
            return "\n".join(lines)
        return None

    def headerData(self, section: int, orientation, role: int = R.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self.columns):
            if role == R.DisplayRole:
                return COLUMN_TITLES.get(self.columns[section], self.columns[section])
            if role == R.TextAlignmentRole:              # each title lines up with its column's text
                return int((Qt.AlignmentFlag.AlignRight if self.columns[section] == "size" else
                            Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        # Called for every row whenever Qt lays out a view, so it must be FAST:
        # top-level rows use a precomputed list; combinations come from _FLAGS.
        if index.internalId() == 0:
            if not index.isValid():
                return _ROOT_FLAGS
            column0 = index.column() == 0
            flags = self._flag_cache[column0] or self._top_flags(column0)
            row = index.row()
            if row >= len(flags):
                return _ROOT_FLAGS
            flag = flags[row]
            if flag is None:
                flag = flags[row] = self._compute_flags(self._top[row], column0)
            return flag
        entry = self.entry(index)
        return _FLAGS["root"] if entry is None else self._compute_flags(entry, index.column() == 0)

    def _compute_flags(self, entry: FileEntry, name_col: bool):
        kind = entry.extra.get("kind") if entry.extra else None
        if kind == "group":
            return _FLAGS["heading"]
        if kind:     # drives, shares, "Computer": can't be renamed or dragged, but can be dropped on
            return _FLAGS["special_leaf" if (kind == "computer" or not self.tree_enabled) else "special"]
        if entry.is_dir:
            if self.tree_enabled:
                return _FLAGS["dir_name" if name_col else "dir"]
            return _FLAGS["flat_dir_name" if name_col else "flat_dir"]
        return _FLAGS["file_name" if name_col else "file"]

    def setData(self, index: QModelIndex, value, role: int = R.EditRole) -> bool:
        """Inline rename finished. The actual rename happens in the background."""
        entry = self.entry(index)
        if role != R.EditRole or entry is None or self.rename_handler is None:
            return False
        new = str(value).strip()
        if new and new != entry.name:
            self.rename_handler(entry, new)
        return False                     # the refreshed listing will show the new name

    # -- drag & drop -----------------------------------------------------------
    def mimeTypes(self) -> List[str]:
        return [INTERNAL_MIME, "text/uri-list"]

    def mimeData(self, indexes) -> QMimeData:
        seen, paths = set(), []
        for index in indexes:
            entry = self.entry(index)
            if entry is not None and entry.path not in seen:
                seen.add(entry.path)
                paths.append(entry.path)
        return paths_to_mime(outermost(paths))      # (a folder and files in it: the folder brings them)

    def supportedDragActions(self):
        return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction

    def canDropMimeData(self, data, action, row, column, parent) -> bool:
        return data.hasFormat(INTERNAL_MIME) or data.hasUrls()


def _make_flags() -> dict:
    F = Qt.ItemFlag
    base = F.ItemIsEnabled | F.ItemIsSelectable
    never = F.ItemNeverHasChildren          # lets Qt skip asking hasChildren() for each row
    drag = F.ItemIsDragEnabled
    drop = F.ItemIsDropEnabled
    edit = F.ItemIsEditable
    return {
        "root": drop,
        "heading": F.ItemIsEnabled | never | drop,
        "special": base | drop,
        "special_leaf": base | drop | never,
        "dir": base | drag | drop,
        "dir_name": base | drag | drop | edit,
        "flat_dir": base | drag | drop | never,
        "flat_dir_name": base | drag | drop | edit | never,
        "file": base | drag | never,
        "file_name": base | drag | edit | never,
    }


_FLAGS = _make_flags()
_ROOT_FLAGS = _FLAGS["root"]

# Roles as plain ints: Qt passes ``role`` as an int, and int == int is the cheapest test.
_DISPLAY, _DECORATION, _EDIT = int(R.DisplayRole), int(R.DecorationRole), int(R.EditRole)
_FOREGROUND, _ALIGNMENT, _TOOLTIP = int(R.ForegroundRole), int(R.TextAlignmentRole), int(R.ToolTipRole)
_ANSWERED_ROLES = frozenset({_DISPLAY, _DECORATION, _EDIT, _FOREGROUND, _ALIGNMENT, _TOOLTIP,
                             int(ENTRY_ROLE), int(PATH_ROLE)})
_ALIGN_RIGHT = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
