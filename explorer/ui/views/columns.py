"""
ColumnsView - folders become columns, side by side (like macOS Finder's column view).

    ┌ / ──────────┬ home ────────┬ me (the current folder) ─┬ Documents ───────┐
    │  bin        │▌ me        ▸ │  Desktop                ▸ │  letter.odt      │
    │▌ home     ▸ │  other     ▸ │▌ Documents              ▸ │  taxes         ▸ │
    │  usr      ▸ │              │  notes.txt                │                  │
    └─────────────┴──────────────┴───────────────────────────┴──────────────────┘
      the folders above the current one     the real view       what is inside
      (the way here is highlighted)                              the selected folder

* The current folder is a normal file view: selecting, dragging, renaming, the
  right-click menu and the keyboard work as everywhere else.
* Click anything in another column and you are there: an item in a column on
  the left opens that column's folder with the item selected; an item in the
  column on the right goes into the selected folder. Double-click a folder to
  open it straight away.
* Keyboard: Right (or Enter) opens the selected folder, Left goes back up.
* As many columns on the left as fit; the address bar always shows the whole way.

The side columns are small lists drawn in the view's margins (setViewportMargins),
so the tab still has one view widget, like with every other view mode.
"""
from __future__ import annotations

from collections import OrderedDict
from operator import attrgetter
from typing import List, Optional

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QRect, QSize, Qt, QTimer
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyledItemDelegate

from ...core.fileinfo import FileEntry
from ...core.folder_model import filter_entries
from ...core.sorting import key_func
from .. import symbols
from ..drag import DropSession, has_files
from ..models.file_model import FileModel
from .base import FileDelegate, ViewBehaviour


def _chevron(view, painter, option, index) -> None:
    """A "›" at the end of every folder's row: it opens into the next column."""
    entry = index.model().entry(index) if hasattr(index.model(), "entry") else None
    if entry is None or not entry.is_dir:
        return
    side = max(8, min(12, option.rect.height() - 8))
    r = option.rect
    box = QRectF(r.right() - side - 6, r.top() + (r.height() - side) / 2, side, side)
    colour = QColor(view.ctx.theme.palette.get("fg_dim", "#888888"))
    symbols.draw(painter, box, "chevron-right", colour)


class _ColumnDelegate(FileDelegate):
    """The current folder's rows: as everywhere, plus the "›" on folders (the theme leaves room
    for it: QListView#ColumnsMain::item has padding on the right)."""

    def paint_extras(self, view, painter, option, index) -> None:
        super().paint_extras(view, painter, option, index)
        _chevron(view, painter, option, index)


class _RowDelegate(QStyledItemDelegate):
    """The other columns' rows: as tall as the current folder's, with the "›" on folders."""

    def __init__(self, column: "_SideColumn") -> None:
        super().__init__(column)
        self._column = column

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), self._column.owner.row_height())

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        _chevron(self._column.owner, painter, option, index)


class _SideColumn(QListView):
    """One folder beside the current one: read-only, a click navigates (see the module docstring)."""

    def __init__(self, owner: "ColumnsView", role: str) -> None:
        super().__init__(owner)
        self.owner = owner
        self.role = role                      # "parent" (left of the current folder) | "preview" (right)
        self.folder: Optional[str] = None
        self.highlight: Optional[str] = None  # the item on the way to the current folder
        self.setObjectName("MillerColumn")
        self.setProperty("role", role)              # (the theme draws the line on the inner side)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setUniformItemSizes(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)           # (the folder aimed at is outlined: paintEvent)
        self._drop: Optional[DropSession] = None
        self._drop_on: Optional[str] = None
        self.setItemDelegate(_RowDelegate(self))
        self.model_ = FileModel(owner.ctx, self)
        self.model_.set_columns(["name"])
        self.setModel(self.model_)

    def show_folder(self, folder: Optional[str], entries: List[FileEntry], highlight: Optional[str]) -> None:
        self.folder, self.highlight = folder, highlight
        self.model_.set_entries(entries)
        self.setIconSize(QSize(self.owner.icon_px, self.owner.icon_px))
        index = self.model_.index_for_path(highlight) if highlight else QModelIndex()
        if index.isValid():
            self.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        else:
            self.clearSelection()

    # -- a click goes there ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        index = self.indexAt(event.position().toPoint())
        entry = self.model_.entry(index)
        if entry is None or self.folder is None:
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            if entry.is_dir:
                self.owner.host.panel.open_tab(entry.path, activate=False)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.go_to(self.folder, entry.path)

    def mouseDoubleClickEvent(self, event) -> None:
        entry = self.model_.entry(self.indexAt(event.position().toPoint()))
        if entry is not None and event.button() == Qt.MouseButton.LeftButton:
            self.owner.host.on_view_activate([entry], False)

    def mouseMoveEvent(self, event) -> None:          # (no rubber band, no drag from here)
        pass

    def contextMenuEvent(self, event) -> None:
        pass

    # -- drop files on a folder in another column --------------------------------------------
    def _drop_folder(self, event) -> Optional[str]:
        entry = self.model_.entry(self.indexAt(event.position().toPoint()))
        return entry.path if entry is not None and entry.is_dir else self.folder

    def _mark_drop(self, folder: Optional[str]) -> None:
        """Light up the folder the files would go into: its row, or the column itself."""
        if folder != self._drop_on:
            self._drop_on = folder
            self.viewport().update()

    def dragEnterEvent(self, event) -> None:
        if has_files(event.mimeData()):
            self._drop = DropSession(self.owner.ctx, event.mimeData())
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._drop is None:
            event.ignore()
            return
        folder = self._drop_folder(event)
        self._mark_drop(folder if self._drop.aim(event, folder).op else None)

    def dragLeaveEvent(self, event) -> None:
        self._drop = None
        self._mark_drop(None)

    def dropEvent(self, event) -> None:
        session, self._drop = self._drop or DropSession(self.owner.ctx, event.mimeData()), None
        self._mark_drop(None)
        session.drop(event, self._drop_folder(event))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._drop_on is None:
            return
        index = self.model_.index_for_path(self._drop_on)
        rect = self.visualRect(index) if index.isValid() else self.viewport().rect()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor(self.owner.ctx.theme.palette.get("accent", "#3d8ee8")), 2))
        p.drawRect(rect.adjusted(1, 1, -1, -1))
        p.end()


class ColumnsView(ViewBehaviour, QListView):
    ZOOM_SIZES = [16, 20, 24, 32, 40]
    mode = "columns"
    MIN_MAIN = 260            # the current folder's column is never narrower than this (px)
    CACHE = 24                # folder listings remembered for the side columns

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        QListView.__init__(self, parent)
        self.setup_behaviour(ctx, host, zoom)
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.TopToBottom)
        self.setWrapping(False)
        self.setUniformItemSizes(True)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_ColumnDelegate(self))
        self.setObjectName("ColumnsMain")
        self._parents: List[_SideColumn] = []
        self._preview = _SideColumn(self, "preview")
        self._listings: "OrderedDict[str, List[FileEntry]]" = OrderedDict()
        self._chain: List[tuple] = []               # [(folder, highlighted child)] from the top down
        self._chain_for: Optional[str] = None
        self._previewing: Optional[str] = None
        self._select_first = False
        self._preview_timer = QTimer(self, singleShot=True, interval=120, timeout=self._update_preview)
        self.apply_zoom()

    # ==================================================================
    # Sizes
    # ==================================================================
    def column_width(self) -> int:
        return max(200, QFontMetrics(self.font()).averageCharWidth() * 28 + self.icon_px)

    def row_height(self) -> int:
        return max(self.icon_px + 6, QFontMetrics(self.font()).height() + 8)

    def paintEvent(self, event) -> None:
        if self.draws_items():
            self.paint_items(event)               # every visible row in one go (views/base.py)
        else:
            super().paintEvent(event)

    def fixed_item_size(self) -> QSize:           # (FileDelegate: every row the same)
        return QSize(max(16, self.viewport().width()), self.row_height())

    def apply_zoom(self) -> None:
        super().apply_zoom()
        for column in self._parents + [self._preview]:
            column.setIconSize(QSize(self.icon_px, self.icon_px))
            column.doItemsLayout()
        self.doItemsLayout()
        self._layout_columns()

    def configure_model(self, model) -> None:
        model.set_tree_enabled(False)
        model.thumbnail_size = 0
        model.shows_columns = False             # badges go on the icons
        self.connect_model(model.modelReset, self._on_model_reset)

    # ==================================================================
    # The columns around the current folder
    # ==================================================================
    def _side_columns_wanted(self) -> bool:
        host = self.host
        return not getattr(host, "search_mode", False) and bool(getattr(host, "path", ""))

    def _layout_columns(self) -> None:
        """How many parent columns fit, and where every column goes."""
        if not self._side_columns_wanted():
            for column in self._parents + [self._preview]:
                column.hide()
            self.setViewportMargins(0, 0, 0, 0)
            return
        self._ensure_chain()
        width = self.width()
        col = self.column_width()
        preview = col if width >= col + self.MIN_MAIN + col // 2 else 0
        room = max(0, width - preview - self.MIN_MAIN)
        count = min(len(self._chain), room // col)
        while len(self._parents) < count:
            self._parents.append(_SideColumn(self, "parent"))
        shown = self._chain[len(self._chain) - count:] if count else []
        cr = self.contentsRect()
        for i, column in enumerate(self._parents):
            if i < count:
                folder, child = shown[i]
                column.setGeometry(QRect(cr.left() + i * col, cr.top(), col, cr.height()))
                if column.folder != folder or column.highlight != child:
                    self._fill(column, folder, child)
                column.show()
            else:
                column.hide()
        self._preview.setGeometry(QRect(cr.right() + 1 - preview, cr.top(), preview, cr.height()))
        self._preview.setVisible(bool(preview))
        self.setViewportMargins(count * col, 0, preview, 0)

    def _ensure_chain(self) -> None:
        """[(folder, child on the way here)] for every folder above the current one."""
        path = self.host.path
        if self._chain_for == path:
            return
        self._chain_for = path
        chain = []
        try:
            fs = self.ctx.vfs.resolve(path)
            child, folder = path, fs.parent(path)
            while folder and len(chain) < 64:
                chain.insert(0, (folder, child))
                child, folder = folder, self.ctx.vfs.resolve(folder).parent(folder)
        except OSError:
            chain = []
        self._chain = chain

    def _fill(self, column: _SideColumn, folder: str, highlight: Optional[str]) -> None:
        """Show ``folder`` in ``column`` (from memory if listed lately; else listed in the background)."""
        cached = self._listings.get(folder)
        if cached is not None:
            self._listings.move_to_end(folder)
            column.show_folder(folder, cached, highlight)
            return
        column.show_folder(folder, [], highlight)

        def arrived(entries, folder=folder) -> None:
            prepared = self._prepare(entries)
            self._listings[folder] = prepared
            while len(self._listings) > self.CACHE:
                self._listings.popitem(last=False)
            if column.folder == folder:               # (still showing it)
                column.show_folder(folder, prepared, column.highlight)

        self.host.load_children(folder, arrived)

    def _prepare(self, entries: List[FileEntry]) -> List[FileEntry]:
        """Sorted like the current folder, hidden files as set; no instant filter (that is for here)."""
        m = self.host.listing
        keyf = key_func(m.sort_key)
        for e in entries:
            e.sk = keyf(e)
        sk = attrgetter("sk")
        dirs = sorted((e for e in entries if e.is_dir), key=sk, reverse=m.reverse)
        files = sorted((e for e in entries if not e.is_dir), key=sk, reverse=m.reverse)
        pins = self.ctx.pins
        pinned = pins.names_in(entries[0].parent) if entries and pins is not None else frozenset()
        return filter_entries(dirs, files, None, m.show_hidden, m.folders_first, m.reverse, pinned)

    # -- the column on the right: inside the selected folder ----------------------------------------
    def _previewable(self) -> Optional[str]:
        selected = self.selected_entries()
        if len(selected) != 1:
            return None
        e = selected[0]
        if not e.is_dir or (e.extra and e.extra.get("kind")) or e.path.startswith("device://"):
            return None                               # (drives not mounted, saved servers: no surprise connects)
        return e.path

    def _update_preview(self) -> None:
        if not self._preview.isVisible():
            return
        folder = self._previewable()
        if folder == self._previewing:
            return
        self._previewing = folder
        if folder is None:
            self._preview.show_folder(None, [], None)
        else:
            self._fill(self._preview, folder, None)

    def selectionChanged(self, selected, deselected) -> None:   # noqa: N802
        super().selectionChanged(selected, deselected)
        self._preview_timer.start()

    # ==================================================================
    # Moving around
    # ==================================================================
    def go_to(self, folder: str, select: str) -> None:
        """A click in another column: open ``folder`` with ``select`` selected."""
        if folder == self.host.path:
            self.select_paths([select])
            return
        self.host.navigate(folder, select=[select])
        self.setFocus()

    def reset_tree(self) -> None:
        """The tab is going somewhere else (BrowserTab.navigate): the columns follow."""
        self._previewing = None
        QTimer.singleShot(0, self._layout_columns)

    def _on_model_reset(self) -> None:
        self._layout_columns()
        if self._select_first and self.model() is not None and self.model().rowCount() > 0 \
                and not self.selectionModel().hasSelection():
            self._select_first = False
            self.setCurrentIndex(self.model().index(0, 0))
        self._previewing = None
        self._preview_timer.start()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Left and not event.modifiers():
            self.host.go_up()                        # (re-selects the folder we came from)
            event.accept()
            return
        if key == Qt.Key.Key_Right and not event.modifiers():
            selected = self.selected_entries()
            if len(selected) == 1 and (selected[0].is_dir or getattr(self.ctx, "archive_ops", None)
                                       and self.ctx.archive_ops.opens_as_folder(selected[0])):
                self._select_first = True
                self.host.on_view_activate(selected, False)
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_columns()

    def refresh_look(self) -> None:
        super().refresh_look()
        for column in self._parents + [self._preview]:
            column.viewport().update()

    def on_folder_changed(self, folder: str) -> None:
        """Files changed in ``folder``: forget its listing so a side column shows it fresh."""
        if self._listings.pop(folder, None) is not None:
            for column in self._parents + [self._preview]:
                if column.folder == folder and column.isVisible():
                    self._fill(column, folder, column.highlight)
