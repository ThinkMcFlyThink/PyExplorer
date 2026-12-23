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
from typing import List, Optional

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView

from ...core.fileinfo import FileEntry
from ...core.grid import Grid
from .. import symbols
from ..drag import DropSession, has_files
from ..models.file_model import FileModel
from .base import ViewBehaviour
from .delegate import FileDelegate
from .list_items import ListItems


def _chevron(view, painter, r: QRect, index) -> None:
    """A "›" at the end of every folder's row: it opens into the next column."""
    entry = index.model().entry(index)
    if entry is None or not entry.is_dir:
        return
    side = max(8, min(12, r.height() - 8))
    box = QRectF(r.right() - side - 6, r.top() + (r.height() - side) / 2, side, side)
    colour = QColor(view.ctx.theme.palette.get("fg_dim", "#888888"))
    symbols.draw(painter, box, "chevron-right", colour)


class _OneColumn(ListItems):
    """An item in each line, as wide as the view."""

    def make_grid(self) -> Grid:
        width = self.viewport().width()
        row = max(16, width), self.row_height()
        return Grid(self.model().rowCount(), width, row, row)

    def grid(self) -> Grid:
        """(While a view is shown for the first time, Qt doesn't tell it that its scroll bar, or the columns beside it, take
        up room.)"""
        if self._grid is not None and self._grid.room != self.viewport().width():
            self._grid = None
        return super().grid()


class _ColumnDelegate(FileDelegate):
    """Every column's rows: as everywhere, plus the "›" on folders (the theme leaves room for it: QListView#ColumnsMain
    and #MillerColumn have padding on the right of their items)."""

    def paint_extras(self, view, painter, rect: QRect, index) -> None:
        super().paint_extras(view, painter, rect, index)
        _chevron(view, painter, rect, index)


class _SideColumn(_OneColumn, QListView):
    """One folder beside the current one: read-only, a click navigates (see the module docstring)."""
    mode = "beside"
    full_row_hover = indents_whole_item = False              # (what the drawing asks of every view)
    group_indent = 0
    _hover_item = -1
    cell_option = ViewBehaviour.cell_option

    def __init__(self, owner: "ColumnsView", role: str) -> None:
        super().__init__(owner)
        self.owner, self.ctx, self.host = owner, owner.ctx, owner.host
        self.role = role                      # "parent" (left of the current folder) | "preview" (right)
        self.folder: Optional[str] = None
        self.highlight: Optional[str] = None  # the item on the way to the current folder
        self.setObjectName("MillerColumn")
        self.setProperty("role", role)              # (the theme draws the line on the inner side)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setMouseTracking(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)           # (the folder aimed at is outlined: paintEvent)
        self._drop: Optional[DropSession] = None
        self._drop_on: Optional[str] = None
        self.setItemDelegate(_ColumnDelegate(self))
        self.model_ = FileModel(owner.ctx, self)
        self.model_.set_columns(["name"])
        self.model_.shows_git = True
        self.setModel(self.model_)

    def show_folder(self, folder: Optional[str], entries: List[FileEntry], highlight: Optional[str]) -> None:
        self.folder, self.highlight = folder, highlight
        self._hover_item = -1                       # (another row is there now: until the mouse moves, none is lit up)
        self.model_.set_entries(entries)
        self.setIconSize(QSize(self.owner.icon_px, self.owner.icon_px))
        self.doItemsLayout()                        # (how far it scrolls)
        index = self.model_.index_for_path(highlight) if highlight else QModelIndex()
        if index.isValid():
            self.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        else:
            self.clearSelection()

    def row_height(self) -> int:
        return self.owner.row_height()

    def row_selected(self, row: int) -> bool:
        return row == self.currentIndex().row()

    def looks_active(self) -> bool:
        return False                                # (the way here is marked in grey: what is selected is in the middle)

    def _eject_at(self, _pos) -> Optional[str]:
        return None                                 # (no drives here)

    # -- a click goes there ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        index = self.indexAt(event.position().toPoint())
        entry = self.model_.entry(index)
        if entry is None or self.folder is None:
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            if entry.is_dir:
                self.owner.host.panel.open_beside(entry.path)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.go_to(self.folder, entry.path)

    def mouseDoubleClickEvent(self, event) -> None:
        entry = self.model_.entry(self.indexAt(event.position().toPoint()))
        if entry is not None and event.button() == Qt.MouseButton.LeftButton:
            self.owner.host.on_view_activate([entry], False)

    def mouseMoveEvent(self, event) -> None:          # (no rubber band, no drag from here)
        self._light_up(self.indexAt(event.position().toPoint()).row())

    def leaveEvent(self, event) -> None:
        self._light_up(-1)

    def _light_up(self, row: int) -> None:
        """The row under the mouse."""
        if row != self._hover_item:
            for changed in (self._hover_item, row):
                self.viewport().update(self.visualRect(self.model_.index(changed, 0)))
            self._hover_item = row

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

    def paint_overlays(self) -> None:
        if self._drop_on is None:
            return
        index = self.model_.index_for_path(self._drop_on)
        rect = self.visualRect(index) if index.isValid() else self.viewport().rect()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor(self.owner.ctx.theme.palette.get("accent", "#3d8ee8")), 2))
        p.drawRect(rect.adjusted(1, 1, -1, -1))
        p.end()


class ColumnsView(_OneColumn, ViewBehaviour, QListView):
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
        self.setMovement(QListView.Movement.Static)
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
        chosen = int(self.ctx.settings.get("view.columns_width", 0))
        return max(100, chosen) if chosen else max(200, QFontMetrics(self.font()).averageCharWidth() * 28 + self.icon_px)

    def apply_zoom(self) -> None:
        super().apply_zoom()
        for column in self._parents + [self._preview]:
            column.setIconSize(QSize(self.icon_px, self.icon_px))
            column.doItemsLayout()
        self.doItemsLayout()
        self._layout_columns()

    def configure_model(self, model) -> None:
        self.connect_model(model.modelReset, self._on_model_reset)

    # ==================================================================
    # The columns around the current folder
    # ==================================================================
    def _side_columns_wanted(self) -> bool:
        return not self.host.is_utility                      # (what a search found is in many folders)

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
        preview = col if width >= col + self.MIN_MAIN + col // 2 and self.ctx.settings.get("view.columns_preview", True) else 0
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

        def arrived(listing, folder=folder) -> None:
            # In the order of the current folder, hidden files as set. Not filtered: that is for here.
            entries = self._listings[folder] = self.host.prepare_children(folder, listing, filtered=False).visible
            while len(self._listings) > self.CACHE:
                self._listings.popitem(last=False)
            if column.folder == folder:               # (still showing it)
                column.show_folder(folder, entries, column.highlight)

        self.host.load_children(folder, arrived)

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

    def on_navigate(self) -> None:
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

    def moveCursor(self, action, modifiers) -> QModelIndex:    # noqa: N802
        """(Left and right are for the folder above and the one selected: keyPressEvent.)"""
        beside = action in (QAbstractItemView.CursorAction.MoveLeft, QAbstractItemView.CursorAction.MoveRight)
        return self.currentIndex() if beside else super().moveCursor(action, modifiers)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Left and not event.modifiers():
            self.host.go_up()                        # (re-selects the folder we came from)
            event.accept()
            return
        if key == Qt.Key.Key_Right and not event.modifiers():
            selected = self.selected_entries()
            if len(selected) == 1 and (selected[0].is_dir or self.ctx.archive_ops.opens_as_folder(selected[0])):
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
            column.itemDelegate().reset_caches()
            column.viewport().update()

    def forget_listings(self) -> None:
        self._listings.clear()
        for column in self._parents + [self._preview]:
            if column.folder is not None and column.isVisible():
                self._fill(column, column.folder, column.highlight)

    def on_folder_changed(self, folder: str) -> None:
        """Files changed in ``folder``: forget its listing so a side column shows it fresh."""
        if self._listings.pop(folder, None) is not None:
            for column in self._parents + [self._preview]:
                if column.folder == folder and column.isVisible():
                    self._fill(column, folder, column.highlight)
