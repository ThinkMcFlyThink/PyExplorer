"""
UsageTab - "Disk usage": what takes up the space under a folder, in the spirit of
WizTree. Right-click a folder or drive -> "Analyse disk usage", or Tools -> Disk usage.

    ┌ Disk usage ─ /home/me · 212 GB in 1,204,551 files ──── [Change folder…] [Rescan] ┐
    │ Name                 ▕ % of folder ▏   Size    Files  Folders │ Types │ Largest  │
    │ ▾ me                 ▕████████████▏ 212 GB  1.2 M     98 k    │ .mkv   92 GB 43 %  │
    │   ▸ Videos           ▕██████▏        92 GB    310    44      │ .iso   31 GB 15 %  │
    │   ▸ .cache           ▕██▏            25 GB  402 k    12 k    │ .jpg   12 GB  6 %  │
    ├──────────────────────────────────────────────────────────────────────────────────┤
    │ ▲ /home/me/Videos                                                                 │
    │ ┌──────────────┬────────┬─────┐  the treemap: every file a block as big as the   │
    │ │ film.mkv     │ ...    │     │  space it takes, folders as frames around their  │
    │ └──────────────┴────────┴─────┘  files, coloured by kind of file                  │
    └──────────────────────────────────────────────────────────────────────────────────┘

The three parts follow each other: select a folder (in the tree, a block or the
Largest list) and the treemap shows it; select a type and its files light up.
Right-click anything: the menu every list of files has (open it, delete it, send
it to another tool...), and "Rescan"; the totals follow what you do. It opens in
a window of its own or as a tab (its button).
The reading itself is services/disk_usage.py.

Shared with Search (Settings -> Utilities -> Disk usage -> "Share what is read with Search"):
folders are read through the search indexes, so a folder Search has indexed
opens here at once, and one read here can be searched at once. An index older
than "Re-read the disk after" is shown at once and read again behind it;
Rescan always reads the disk.
"""
from __future__ import annotations

import os
from operator import attrgetter
from typing import Callable, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QSplitter, QTabWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.fileinfo import EXT_CATEGORY, FileEntry, ext_of
from ...core.formatting import ago, human_size, plural
from ...core.paths import folder_of, name_of
from ...core.tasks import Cancelled
from ...services.disk_usage import Change, Node, Scan
from ..columns import Titles, manage_columns, sort_spec, sorted_by
from ..elided_label import ElidedLabel
from ..file_rows import file_row
from ..table_rows import RowTree, chosen_rows
from ..icons import CATEGORY_COLORS
from ..menus import add
from ..themes import mix
from ..treemap import Block, Look, Treemap
from ..views.cells import PERCENT_ROLE, RIGHT_MIDDLE, PercentDelegate, path_columns, right_columns
from .reading import ReadingTab


def category_colour(name: str) -> str:
    return CATEGORY_COLORS.get(EXT_CATEGORY.get(ext_of(name), "other"), CATEGORY_COLORS["other"])


def _count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} M"
    if n >= 10_000:
        return f"{n / 1000:.0f} k"
    return f"{n:,}"


# ======================================================================
# The tree: folders and files, biggest first
# ======================================================================
Place = Tuple[Node, Optional[str]]             # a folder: (its node, None); a file: (the node it is in, its name)


class _Row:
    """One row of the tree: a folder (``node``), or a file (then that is None)."""
    __slots__ = ("node", "name", "size", "alloc", "parent_row", "number", "_children", "_entry")

    def __init__(self, node: Optional[Node], name: str, size: int, alloc: int, parent_row: Optional["_Row"]) -> None:
        self.node, self.name, self.size, self.alloc, self.parent_row = node, name, size, alloc, parent_row
        self.number = 0
        self._children: Optional[List["_Row"]] = None
        self._entry: Optional[FileEntry] = None

    @property
    def is_dir(self) -> bool:
        return self.node is not None

    @property
    def place(self) -> Place:
        return (self.node, None) if self.node is not None else (self.parent_row.node, self.name)

    @property
    def path(self) -> str:
        return self.node.path if self.node is not None else self.parent_row.node.file_path(self.name)

    @property
    def entry(self) -> FileEntry:
        if self._entry is None:
            self._entry = FileEntry(self.name, self.path, "", self.is_dir, self.size)
        return self._entry

    def children(self, spec: Optional[tuple] = None) -> List["_Row"]:
        """The folder's rows: biggest first - or as a click on a header asked (``spec``)."""
        if self._children is None:
            node = self.node
            rows = [_Row(d, d.name, d.size, d.alloc, self) for d in node.dirs]
            rows += [_Row(None, *file, self) for file in zip(node.fnames, node.fsizes, node.fallocs)]
            rows.sort(key=attrgetter("size"), reverse=True)
            if spec is not None:
                rows = sorted_by(rows, _Row.cell, spec)
            for n, row in enumerate(rows):
                row.number = n
            self._children = rows
        return self._children

    def cell(self, column: int):
        """What it is sorted by, per column (Name, % of folder, Size, On disk, Files, Folders)."""
        if column == 0:
            return self.name
        if column < 4:
            return self.alloc if column == 3 else self.size
        return None if self.node is None else self.node.files if column == 4 else self.node.folders


class UsageModel(Titles, QAbstractItemModel):
    COLUMNS = ["Name", "% of folder", "Size", "On disk", "Files", "Folders"]
    RIGHT = range(2, 6)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.scan: Optional[Scan] = None
        self._top: List[_Row] = []
        self._sort: Optional[tuple] = None        # a click on a header (ui/columns.py); None: biggest first

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        self._sort = sort_spec(column, order)
        self.set_scan(self.scan)                  # (rows are sorted as they are made)

    def set_scan(self, scan: Optional[Scan]) -> None:
        self.beginResetModel()
        self.scan = scan
        self._top = [_Row(scan.root, scan.root.name, scan.root.size, scan.root.alloc, None)] if scan is not None else []
        self.endResetModel()

    def row_of(self, index: QModelIndex) -> Optional[_Row]:
        return index.internalPointer() if index.isValid() else None

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        rows = self._top if not parent.isValid() else parent.internalPointer().children(self._sort)
        if 0 <= row < len(rows) and 0 <= column < len(self.COLUMNS):
            return self.createIndex(row, column, rows[row])
        return QModelIndex()

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: A003
        if not index.isValid():
            return QModelIndex()
        up = index.internalPointer().parent_row
        return QModelIndex() if up is None else self.createIndex(up.number, 0, up)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if not parent.isValid():
            return len(self._top)
        if parent.column() > 0:
            return 0
        row = parent.internalPointer()
        return len(row.children(self._sort)) if row.is_dir else 0

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        if not parent.isValid():
            return bool(self._top)
        row = parent.internalPointer()
        return row.is_dir and parent.column() == 0 and row.node.files + row.node.folders > 0

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row: _Row = index.internalPointer()
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return row.name
            if col == 2:
                return human_size(row.size)
            if col == 3:
                return human_size(row.alloc) if row.alloc else ""
            if col == 4:
                return _count(row.node.files) if row.is_dir else ""
            if col == 5:
                return _count(row.node.folders) if row.is_dir else ""
            return None
        if role == PERCENT_ROLE and col == 1:
            up = row.parent_row
            total = up.size if up is not None else row.size
            return (row.size / total) if total else 0.0
        if role == Qt.ItemDataRole.DecorationRole and col == 0:
            icons = self.ctx.icons
            return icons.folder_for(row.path) if row.is_dir else icons.file(row.entry)
        if role == Qt.ItemDataRole.TextAlignmentRole and col >= 2:
            return RIGHT_MIDDLE
        if role == Qt.ItemDataRole.ToolTipRole and col == 0:
            text = f"{row.path}\n{human_size(row.size)}"
            if row.is_dir and row.node.error:
                text += f"\nCouldn't be read: {row.node.error}"
            return text
        if role == Qt.ItemDataRole.ForegroundRole and row.is_dir and row.node.error:
            return QColor(self.ctx.theme.palette.get("error", "#d33"))
        return None

    def index_for(self, node: Node, file: Optional[str] = None) -> QModelIndex:
        """The row of a folder, or of a file in it. (The folder's own, if the file isn't there.)"""
        if not self._top:
            return QModelIndex()
        chain = node.chain()
        if chain[0] is not self._top[0].node:
            return QModelIndex()
        row = self._top[0]
        index = self.createIndex(0, 0, row)
        for step in chain[1:]:
            row = next((r for r in row.children(self._sort) if r.node is step), None)
            if row is None:
                return QModelIndex()
            index = self.createIndex(row.number, 0, row)
        if file is not None:
            row = next((r for r in row.children(self._sort) if r.node is None and r.name == file), None)
            if row is not None:
                index = self.createIndex(row.number, 0, row)
        return index


# ======================================================================
# The treemap
# ======================================================================
class UsageTreemap(Treemap):
    """Every file as big as the space it takes, in its type's colour (those of the file icons).
    Its items are ``Place``s."""
    picked = Signal(object, object)          # a click: the two parts of a Place
    opened = Signal(object)                  # a double-click on a folder
    menu_requested = Signal(object, object, object)   # ...and the global position
    TITLE_FROM, LABEL_FROM, MARGIN = (60, 48), (70, 18), 5
    NOTHING = "The treemap appears here after the scan"

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.root: Optional[Node] = None
        self.highlight_ext: Optional[str] = None
        self.setMinimumHeight(120)

    def set_root(self, node: Optional[Node]) -> None:
        if node is not self.root:
            self.root = node
            self.refresh()

    def set_highlight(self, ext: Optional[str]) -> None:
        if ext != self.highlight_ext:
            self.highlight_ext = ext
            self.refresh()

    def top(self):
        return (self.root, None) if self.root is not None else None

    def inside(self, folder, share: float) -> Tuple[float, List[Tuple[float, object, bool, str]]]:
        node = folder[0]
        least = max(1, node.size * share)
        blocks = [(d.size, (d, None), True, d.name) for d in node.dirs if d.size >= least]
        if max(node.fsizes, default=0) >= least:
            blocks += [(size, (node, name), False, name) for name, size in zip(node.fnames, node.fsizes) if size >= least]
        return node.size, blocks

    def look(self) -> Look:
        pal = self.ctx.theme.palette
        return Look(pal.get("bg", "#202020"), pal.get("surface", "#2a2a2a"),
                    pal.get("line_soft") or pal.get("border", "#555555"), pal.get("fg_dim", "#999999"),
                    pal.get("accent", "#3d8ee8"), pal.get("fg", "#dddddd"))

    def colours(self) -> Callable[[Block], str]:
        pal, chosen = self.ctx.theme.palette, self.highlight_ext
        small = mix(pal.get("fg_dim", "#888888"), pal.get("surface", "#2a2a2a"), 0.55)
        background = mix(pal.get("surface2", "#333333"), pal.get("bg", "#202020"), 0.3)
        known: Dict[str, str] = {}

        def colour(block: Block) -> str:
            if block.item is None:
                return small
            ext = ext_of(block.name)
            found = known.get(ext)
            if found is None:                        # (not the chosen type: in the background)
                found = known[ext] = category_colour(block.name) if chosen in (None, ext) else background
            return found
        return colour

    def hovered(self, block: Optional[Block]) -> None:
        if block is None or block.item is None:
            self.setToolTip("" if block is None else "Many small items")
            return
        node, name = block.item
        path, size = (node.path, node.size) if name is None else (node.file_path(name), node.size_of(name))
        self.setToolTip(f"{path}\n{human_size(size)}")

    def clicked(self, block: Block, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(*block.item)
        elif event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(*block.item, event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not None and block.folder:
            self.opened.emit(block.item[0])


# ======================================================================
# The utility
# ======================================================================
class UsageTab(ReadingTab):
    KIND = "usage"
    TITLE = "Disk usage"
    SHAPE = "treemap"
    AGAIN_TIP = "Read the disk again (a scan shared with Search may be older)"

    def build(self, body: QVBoxLayout) -> None:
        self.root_path = ""
        self.scan: Optional[Scan] = None
        self._opened: Set[str] = set()                # folders open in the tree
        self._changed: Dict[Node, bool] = {}          # to be read again, and whether with everything in it
        self._reading_again = False
        super().build(body)
        self._unsubs.append(self.ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: self.treemap.refresh()))

    def build_page(self) -> QWidget:
        ctx = self.ctx
        page = QSplitter(Qt.Orientation.Vertical, self)
        page.setChildrenCollapsible(False)
        page.setHandleWidth(1)
        top = QSplitter(Qt.Orientation.Horizontal, page)
        top.setChildrenCollapsible(False)
        top.setHandleWidth(1)
        self.model = UsageModel(ctx, self)
        self.tree = RowTree(top)
        self.tree.setModel(self.model)
        self.model.modelReset.connect(self._open_again)
        self.tree.expanded.connect(lambda index: self._opened.add(self.model.row_of(index).path))
        self.tree.collapsed.connect(lambda index: self._opened.discard(self.model.row_of(index).path))
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setItemDelegateForColumn(1, PercentDelegate(self.tree, ctx))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.selectionModel().currentChanged.connect(self._on_current)
        self.tree.doubleClicked.connect(self._on_double_click)
        self.tree.header().setMinimumSectionSize(48)
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py); the bar
        # takes the room left.
        self.tree_columns = manage_columns(self.tree, ctx, "usage.folders",
                                           widths={0: 240, 2: 84, 3: 84, 4: 64, 5: 64}, stretch=1)
        side = QTabWidget(top)
        self.types = QTreeWidget(side)
        self.types.setRootIsDecorated(False)
        self.types.setHeaderLabels(["Type", "Size", "%", "Files"])
        right_columns(self.types.headerItem(), (1, 2, 3))
        manage_columns(self.types, ctx, "usage.types", widths={0: 150, 1: 80, 2: 52})
        self.types.currentItemChanged.connect(self._on_type)
        side.addTab(self.types, "Types")
        self.largest = QTreeWidget(side)
        self.largest.setRootIsDecorated(False)
        self.largest.setHeaderLabels(["File", "Size", "Folder"])
        right_columns(self.largest.headerItem(), (1,))
        manage_columns(self.largest, ctx, "usage.largest", widths={0: 200})
        path_columns(self.largest, (2,))
        self.largest.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.largest.itemClicked.connect(self._on_largest)
        self.largest.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.largest.customContextMenuRequested.connect(self._largest_menu)
        side.addTab(self.largest, "Largest files")
        top.addWidget(self.tree)
        top.addWidget(side)
        top.setSizes([700, 360])
        mapbox = QWidget(page)
        mrow = QVBoxLayout(mapbox)
        mrow.setContentsMargins(0, 0, 0, 0)
        mrow.setSpacing(0)
        crumbs = QHBoxLayout()
        crumbs.setContentsMargins(6, 2, 6, 2)
        self.up_btn = QToolButton(mapbox, autoRaise=True, toolTip="The folder above")
        self.up_btn.setIcon(ctx.icons.symbol("up", "go-up"))
        self.up_btn.clicked.connect(self._map_up)
        self.map_label = ElidedLabel("", mapbox, objectName="Dim")
        crumbs.addWidget(self.up_btn)
        crumbs.addWidget(self.map_label, 1)
        mrow.addLayout(crumbs)
        self.treemap = UsageTreemap(ctx, mapbox)
        self.treemap.picked.connect(self._on_block)
        self.treemap.opened.connect(lambda node: self._select(node, None))
        self.treemap.menu_requested.connect(lambda node, name, pos: self._menu([(node, name)], pos))
        mrow.addWidget(self.treemap, 1)
        page.addWidget(top)
        page.addWidget(mapbox)
        page.setSizes([380, 300])
        return page

    # -- session ---------------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "path": self.root_path}

    def restore(self, state: dict) -> None:
        self.root_path = state.get("path") or self.folder_here()
        self._show_idle()
        self.start_soon(state)

    @property
    def path(self) -> str:
        return self.root_path or os.path.expanduser("~")

    @property
    def title(self) -> str:
        name = name_of(self.root_path)
        return f"{self.TITLE} – {name}" if name else self.TITLE

    def focus_view(self) -> None:
        self.tree.setFocus()

    # -- scanning ------------------------------------------------------------------------
    def has_result(self) -> bool:
        return self.scan is not None

    def _show_idle(self) -> None:
        self.header.set_subtitle(self.root_path)
        self.show_idle(f"See what takes up the space in\n{self.root_path}")

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Analyse disk usage of", self.root_path)
        if folder:
            self.start(folder)

    def rescan(self) -> None:
        self.start(fresh=True)

    def start(self, path: str = "", fresh: bool = False) -> None:
        """Show what takes the space in ``path``. Shared with Search (the default), an
        index that holds the folder is used at once - one older than "Re-read the disk
        after" is shown and then read again behind it. ``fresh``: read the disk now."""
        self.cancel()
        self.root_path = root = path or self.root_path
        updating = self.scan is not None and self.scan.root_path == root     # it stays on show meanwhile
        token = self.begin("Reading the disk again…" if updating else "Starting…")
        if not updating:
            self.header.set_subtitle(root)
        self.updated()
        report = self.reporter(token)
        self.ctx.runner.submit(lambda: self.read_tree(root, token, report, fresh, updating), pool="misc",
                               on_done=lambda result: self._done(token, result),
                               on_error=lambda exc: self._failed(token, exc))

    def cancelled(self) -> None:
        if self.scan is None:
            self._show_idle()
            self.header.set_subtitle(f"{self.root_path} · scan cancelled")
        else:
            self.root_path = self.scan.root_path
            self.header.set_subtitle(f"{self.root_path} · {self.status_note} · not read again (cancelled)")
        self.updated()

    def _done(self, token, result) -> None:
        if not self.ended(token):
            return
        scan, stale = result
        again = self.scan is not None and self.scan.root_path == scan.root_path
        self.scan = scan
        self._changed = {}
        self._fill(again)
        if stale:                                          # shown at once; now read the disk behind it
            self.start(fresh=True)

    def _failed(self, token, exc) -> None:
        if not self.ended(token):
            return
        if self.scan is None:
            self._show_idle()
        self.header.set_subtitle(f"{self.root_path} · scan cancelled" if isinstance(exc, Cancelled) else
                                 f"{self.root_path} · couldn't be read: {exc}")

    def _totals(self) -> str:
        s = self.scan
        files, folders = s.root.files, s.root.folders
        text = (f"{human_size(s.root.size)} in {plural(files, 'file')} "
                f"and {plural(folders, 'folder')}")
        if s.root.alloc and abs(s.root.alloc - s.root.size) > s.root.size * 0.02:
            text += f" ({human_size(s.root.alloc)} on disk)"
        if s.source == "index":
            text += f" · read {ago(s.as_of)}, shared with Search"
        else:
            text += f" · read in {s.seconds:.1f} s"
        if s.errors:
            text += f" · {plural(s.errors, 'folder')} couldn't be read"
        return text

    def _fill(self, again: bool) -> None:
        """Put the scan into the tree, the Types and Largest lists, and the treemap. ``again``: the same folder, read
        again or after a change. The folders that are open stay open then, and the lists where they are."""
        s = self.scan
        current, chosen = self._current_path() if again else None, self.treemap.highlight_ext if again else None
        bars = [(view.verticalScrollBar(), view.verticalScrollBar().value()) for view in (self.tree, self.types, self.largest)]
        if not again:
            self._opened = set()
        self.show_page()
        self.model.set_scan(s)
        self.tree_columns.set_available(3, s.has_alloc)          # (On disk: only where it is known)
        self.types.clear()
        total = s.root.size or 1
        for ext, size, count in s.types()[:500]:
            label = f".{ext}" if ext else "(no extension)"
            item = QTreeWidgetItem(self.types, [label, human_size(size), f"{size / total * 100:.1f}", f"{count:,}"])
            item.setData(0, Qt.ItemDataRole.UserRole, ext)
            colour = QColor(CATEGORY_COLORS.get(EXT_CATEGORY.get(ext, "other"), CATEGORY_COLORS["other"]))
            swatch = QPixmap(12, 12)
            swatch.fill(colour)
            item.setIcon(0, swatch)
            right_columns(item, (1, 2, 3))
            if ext == chosen:
                self.types.setCurrentItem(item)
        self.largest.clear()
        for size, _number, node, name in s.largest[:500]:
            item = QTreeWidgetItem(self.largest, [name, human_size(size), node.path])
            item.setData(0, Qt.ItemDataRole.UserRole, (node, name))
            right_columns(item, (1,))
            item.setIcon(0, self.ctx.icons.file(FileEntry(name, node.file_path(name), "", False)))
        self.treemap.set_root(s.root)
        self.treemap.refresh()
        self._label_map(s.root)
        self.tree.setCurrentIndex(self._index_at(current))
        if again:
            for bar, value in bars:
                bar.setValue(value)
        self.status_note = self._totals()
        self.header.set_subtitle(f"{self.root_path} · {self.status_note}")
        self.updated()

    def _open_again(self) -> None:
        """The tree was filled or sorted, and Qt has closed all its folders."""
        self.tree.expand(self.model.index(0, 0))
        for path in sorted(self._opened, key=len):
            node = self.scan.root.find(path) if self.scan is not None else None
            if node is None:
                self._opened.discard(path)
            else:
                self.tree.expand(self.model.index_for(node))

    def _current_path(self) -> Optional[str]:
        row = self.model.row_of(self.tree.currentIndex())
        return row.path if row is not None else None

    def _index_at(self, path: Optional[str]) -> QModelIndex:
        """The row of ``path``, or of the folder it was in; the first one."""
        node = self.scan.root.find(path) if path else self.scan.root
        if node is not None:
            return self.model.index_for(node)
        node = self.scan.root.find(folder_of(path))
        return self.model.index_for(node, name_of(path)) if node is not None else self.model.index(0, 0)

    # -- following the selection -----------------------------------------------------------
    def _label_map(self, node: Node) -> None:
        self.map_label.setText(f"{node.path} · {human_size(node.size)}")
        self.up_btn.setEnabled(node.parent is not None)

    def _on_current(self, current: QModelIndex, _previous=None) -> None:
        row = self.model.row_of(current)
        if row is None:
            return
        place = row.place
        self.treemap.set_root(place[0])
        self.treemap.set_selected(place)
        self._label_map(place[0])

    def _select(self, node: Node, name: Optional[str]) -> None:
        target = self.model.index_for(node, name)
        if target.isValid():
            parent = target.parent()
            while parent.isValid():
                self.tree.expand(parent)
                parent = parent.parent()
            self.tree.setCurrentIndex(target)
            self.tree.scrollTo(target)

    def _on_block(self, node: Node, name: Optional[str]) -> None:
        """A click in the treemap: on a file, the treemap stays where it is; on a folder's frame, it goes there."""
        if name is not None:
            self.tree.selectionModel().blockSignals(True)
        self._select(node, name)
        self.tree.selectionModel().blockSignals(False)
        self.treemap.set_selected((node, name))

    def _on_double_click(self, index: QModelIndex) -> None:
        row = self.model.row_of(index)
        if row is not None and not row.is_dir:
            self.ctx.commands.open_file(row.path)

    def _map_up(self) -> None:
        root = self.treemap.root
        if root is not None and root.parent is not None:
            self._select(root.parent, None)

    def _on_type(self, item: Optional[QTreeWidgetItem], _previous=None) -> None:
        self.treemap.set_highlight(item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None)

    def _on_largest(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        self._select(*item.data(0, Qt.ItemDataRole.UserRole))

    # -- right-click ------------------------------------------------------------------------
    def _tree_menu(self, pos) -> None:
        self._menu([self.model.row_of(i).place for i in chosen_rows(self.tree, pos)], self.tree.viewport().mapToGlobal(pos))

    def _largest_menu(self, pos) -> None:
        self._menu([i.data(Qt.ItemDataRole.UserRole) for i in chosen_rows(self.largest, pos)],
                   self.largest.viewport().mapToGlobal(pos))

    def _menu(self, items: List[Place], global_pos) -> None:
        own = None
        if len(items) == 1 and items[0][1] is None:
            own = lambda menu: add(menu, "Rescan this folder", lambda: self._read_again({items[0][0]: True}),    # noqa: E731
                                   self.ctx.icons.symbol("refresh"))
        self.show_menu(global_pos, [file_row(node.path, True, node.size) if name is None else
                                    file_row(node.file_path(name), False, node.size_of(name)) for node, name in items], own)

    # -- keeping it right after changes ------------------------------------------------------
    def changed_in(self, folders) -> None:
        """Files changed (a delete from here, a copy elsewhere...): read those folders again."""
        self._read_again(dict.fromkeys({self.scan.root.find(folder) for folder in folders} - {None}, False))

    def _read_again(self, nodes: Dict[Node, bool]) -> None:
        """``nodes``: folder -> with everything in it too? (One lot after the other: what is read last counts last.)"""
        self._changed.update(nodes)
        if self._reading_again or not self._changed:
            return
        scan, batch, self._changed = self.scan, self._changed, {}
        self._reading_again = True

        def done(changes: List[Change]) -> None:
            self._reading_again = False
            if scan is self.scan:
                for change in changes:
                    scan.put_in(change)
                self._fill(again=True)
            self._read_again({})

        def failed(exc: BaseException) -> None:
            self._reading_again = False
            self.header.set_subtitle(f"{self.root_path} · {exc}")

        self.ctx.runner.submit(lambda: [scan.read_again(node, self.while_open, below) for node, below in batch.items()],
                               pool="misc", token=self.while_open, on_done=done, on_error=failed)
