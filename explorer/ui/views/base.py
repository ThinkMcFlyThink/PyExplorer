"""
ViewBehaviour - everything the file views have in common.

Mixed into QTreeView / QListView subclasses (see details.py, grids.py, columns.py). How an item is drawn is in delegate.py
(and all items of a list in one go: list_items.py), the shaded box that selects in drag_box.py, dragging files in
dragging.py. A view talks to its owner (the tab) only through this small "host" interface, so views can be reused or
swapped freely:

    host.on_view_activate(entries, new_tab)     host.on_view_context_menu(global_pos, entries)
    host.on_view_selection_changed()            host.on_view_zoom(delta)
    host.on_view_type(text)                     host.on_view_focus()
    host.on_view_sort(column_id)                host.current_folder  (str | None)
    host.go_back() / host.go_forward()          host.on_view_heading(title)      (fold or unfold a group)

A folder can be shown in groups (core/grouping.py). Their headings are rows of the model, but stand for no file:
``entry_at`` says None for them, so everything that asks "which item is this" treats them as empty space.
A heading starts at the left edge, and the items under it move right just far enough that each starts under
the first letter of its title (``group_indent``: their icon and name; in Tree, their arrows too).
"""
from __future__ import annotations

from bisect import bisect_right
from itertools import groupby
from operator import itemgetter
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionRange, QModelIndex, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFrame, QStyleOptionViewItem

from ...core import gestures
from ...core.fileinfo import FileEntry
from ...core.grouping import is_heading
from ..eject_button import EjectButtons
from ..table_rows import runs
from ..usage_bar import ROW_EXTRA
from .delegate import FileDelegate
from .drag_box import SEL, DragBox
from .dragging import Dragging

_NO_BLOCKS: Tuple[list, list] = ([], [])


def _menu_on_release() -> bool:
    """Does the right-click menu open when the button comes up (Windows), not when it goes down?"""
    hints = QApplication.styleHints()
    return hasattr(hints, "contextMenuTrigger") and hints.contextMenuTrigger() == Qt.ContextMenuTrigger.Release


class ViewBehaviour(DragBox, Dragging, EjectButtons):
    """Mixin. The class using it must also inherit a QAbstractItemView."""

    ZOOM_SIZES: List[int] = [16, 20, 24, 32, 48]
    mode = "base"
    full_row_hover = False          # Details view: the whole row lights up under the mouse
    # Groups: a heading's arrow at the left edge, its title at HEADING_TITLE; the items under it move right just
    # far enough for their first mark - the icon; in Tree, a folder's arrow - to start under the title's first
    # letter. ITEM_LEFT is where that mark starts without groups (None: the items stay where they are).
    HEADING_TITLE = 16
    ITEM_LEFT: Optional[int] = 4
    indents_whole_item = False      # ...their background too (List: an item is a box), not just icon and name
    THUMBNAILS_FROM = "thumbnails.from_rows"       # (a setting) icons this big or bigger show thumbnails, smaller ones types
    ROW_SPACE = {"compact": (3, 0.15), "normal": (6, 0.4), "roomy": (12, 0.9)}       # at least so many px; so much of a line
    opens_folders = False           # Tree: a folder's items are rows under it
    shows_columns = False           # Details, Tree: an item is a row. (A Badges column, if shown, takes the badges off the icons)
    group_indent = 0                # how far they moved: HEADING_TITLE - ITEM_LEFT in groups (set_headings), else 0

    _message = ""                   # what is said in place of the items
    _hover_row = -1                 # the row that is lit up (full_row_hover)
    _hover_item = -1                # the item under the mouse (-1: none)
    _hover_group = 0                # ...and which of the model's groups it is in (Tree: an open folder's)
    _menu_for: Optional[str] = None # the item the right button went down on ("": empty space)
    _saved: Optional[dict] = None   # while the rows are exchanged: what was selected...
    _selected: Optional[Dict[int, tuple]] = None        # see selected_blocks

    def setup_behaviour(self, ctx, host, zoom: int) -> None:
        self.ctx = ctx
        self.host = host
        self.zoom = max(0, min(len(self.ZOOM_SIZES) - 1, zoom))
        self._model_conns: List[tuple] = []
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # No frame - set here, not in the style sheet: any style-sheet border on a view makes
        # every scroll step repaint the whole view (see the views section of ui/theme.py).
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)   # rename via F2 / menu
        self.setDropIndicatorShown(False)             # (where files would land is drawn here: _paint_drop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setItemDelegate(FileDelegate(self))
        self.entered.connect(self._on_entered)
        self.viewportEntered.connect(self._off_items)
        self.setMouseTracking(True)                   # hover highlight
        self.doubleClicked.connect(self._on_double_clicked)
        self.clicked.connect(self._on_clicked)

    # ======================================================================
    # Model
    # ======================================================================
    def attach_model(self, model) -> None:
        """Call instead of setModel: also hooks up state-keeping across refreshes."""
        # First what makes its rows others: with the view on it already, Tree laid them all out twice.
        model.shows_columns = self.shows_columns
        model.set_tree_enabled(self.opens_folders)
        self.setModel(model)
        # Here, not in setup_behaviour: QListView.setMovement(Static), which the Icons, List and Columns
        # views call after that, switches dragging and dropping off again without a word.
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.viewport().setAcceptDrops(True)
        self.connect_model(model.modelAboutToBeReset, self._save_state)
        self.connect_model(model.modelReset, self._restore_state)
        self.selectionModel().selectionChanged.connect(self._selection_changed)
        self.configure_model(model)
        self.apply_zoom()                    # (also: do its icons show thumbnails?)
        self.set_headings()                  # (it may have some already)

    def _selection_changed(self, *_) -> None:
        self._selected = None
        if not self._band_selects():
            self.host.on_view_selection_changed()

    def connect_model(self, signal, slot) -> None:
        """Connect to a model signal and remember it, so detach_model can undo it."""
        signal.connect(slot)
        self._model_conns.append((signal, slot))

    def detach_model(self) -> None:
        """The view is about to be replaced: stop listening to the (shared) model."""
        for signal, slot in self._model_conns:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._model_conns = []

    def configure_model(self, model) -> None:
        """Hook: the view has its model now. Listen to it, set the columns up."""

    def entry_at(self, index: QModelIndex) -> Optional[FileEntry]:
        """The item at ``index``. None for a group's heading."""
        if not index.isValid() or self.heading_at(index) is not None:
            return None
        return self.model().entry(index.siblingAtColumn(0))

    # ======================================================================
    # Groups
    # ======================================================================
    def heading_at(self, index: QModelIndex) -> Optional[FileEntry]:
        model = self.model()
        if model is None or index.row() not in model.heading_rows or index.internalId() != 0:
            return None
        return model.entry(index.siblingAtColumn(0))

    def set_headings(self) -> None:
        """The rows are others now: with headings or without, the items go further right or not."""
        grouped = bool(self.model().headings) and self.ITEM_LEFT is not None
        self.group_indent = max(0, self.HEADING_TITLE - self.ITEM_LEFT) if grouped else 0
        self.prepare_headings()

    def prepare_headings(self) -> None:
        """Hook: the rows are others now. Make room for the headings as this view draws them."""

    def heading_rect(self, rect: QRect) -> QRect:
        """Where a heading is drawn, from the rect Qt gives its row (Tree: wider, see there)."""
        return rect

    def group_rows(self, heading_row: int) -> Tuple[int, int]:
        """(first, last) row of the items under a heading; last < first when it is folded."""
        model = self.model()
        later = [r for r in model.headings if r > heading_row]
        return heading_row + 1, (later[0] if later else model.rowCount()) - 1

    def _press_heading(self, index: QModelIndex, event) -> None:
        """A click on a heading: its arrow folds the group, the rest of it selects what is in it."""
        heading = self.heading_at(index)
        if event.button() != Qt.MouseButton.LeftButton:
            self._menu_for = ""                      # (right button: the menu of the folder)
            self.clearSelection()
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if event.position().x() < self.heading_rect(self.visualRect(index)).left() + self.heading_arrow_room():
            self.host.on_view_heading(heading.name)
            return
        first, last = self.group_rows(index.row())
        if last >= first:
            model, flags = self.model(), SEL.Select if event.modifiers() & Qt.KeyboardModifier.ControlModifier else SEL.ClearAndSelect
            self.selectionModel().select(QItemSelection(model.index(first, 0), model.index(last, 0)), flags | SEL.Rows)
            self.selectionModel().setCurrentIndex(model.index(first, 0), SEL.NoUpdate)

    def heading_arrow_room(self) -> int:
        """Where a heading's title starts: left of it, its arrow (a click there folds the group)."""
        return self.HEADING_TITLE

    def moveCursor(self, action, modifiers):              # noqa: N802
        """The arrow keys step over headings."""
        index = super().moveCursor(action, modifiers)
        if self.heading_at(index) is None:
            return index
        CA = QAbstractItemView.CursorAction
        model, row = self.model(), index.row()
        step = -1 if action in (CA.MoveUp, CA.MoveLeft, CA.MovePrevious, CA.MovePageUp, CA.MoveEnd) else 1
        other = self._beyond_heading(row, step)
        if other is None:                                 # (the first heading of all, going up: stay)
            current = self.currentIndex()
            other = current.row() if current.isValid() and self.heading_at(current) is None else self._beyond_heading(row, -step)
        return model.index(other, 0) if other is not None else index

    def _beyond_heading(self, row: int, step: int) -> Optional[int]:
        """The next row that is an item, from the heading in ``row`` up or down."""
        model = self.model()
        row += step
        while 0 <= row < model.rowCount():
            if row not in model.heading_rows:
                return row
            row += step
        return None

    # ======================================================================
    # Selection helpers (used by the tab and commands)
    # ======================================================================
    def selected_entries(self) -> List[FileEntry]:
        """Selected items, in (group, row) order. Read from the selection's row RANGES:
        a select-all in a 100,000-item folder is one range, not 400,000 cell indexes.
        Runs on every selection change (status bar, info panel), so it must stay cheap."""
        model = self.model()
        if model is None:
            return []
        blocks = self.selected_blocks()
        out: List[FileEntry] = []
        for gid in sorted(blocks):
            entries = model.group_entries(gid) or []
            for top, bottom in zip(*blocks[gid]):
                out += entries[top:bottom + 1]
        return [e for e in out if not is_heading(e)] if model.headings else out

    def selected_blocks(self) -> Dict[int, Tuple[List[int], List[int]]]:
        """What is selected, for drawing: {group: (first rows, last rows)} of each block, in order. Read once each time
        the selection changes. Asking Qt for a cell (isSelected) goes through every block, with some calls into the
        Python model for each: with 200 files selected here and there, drawing the view took 50 ms."""
        if self._selected is None:
            found: Dict[int, list] = {}
            for rng in self.selectionModel().selection():
                if rng.left() == 0:
                    found.setdefault(rng.topLeft().internalId(), []).append((rng.top(), rng.bottom()))
            self._selected = {}
            for gid, blocks in found.items():
                blocks.sort()
                tops, bottoms = [], []
                for top, bottom in blocks:
                    if bottoms and top <= bottoms[-1] + 1:
                        bottoms[-1] = max(bottoms[-1], bottom)
                    else:
                        tops.append(top)
                        bottoms.append(bottom)
                self._selected[gid] = (tops, bottoms)
        return self._selected

    def row_selected(self, row: int, group: int = 0) -> bool:
        tops, bottoms = self.selected_blocks().get(group, _NO_BLOCKS)
        i = bisect_right(tops, row) - 1
        return i >= 0 and row <= bottoms[i]

    def current_path(self) -> Optional[str]:
        e = self.entry_at(self.currentIndex())
        return e.path if e else None

    def cursor_place(self) -> Optional[int]:
        """The row (of the folder on show) the keyboard is at."""
        index = self.currentIndex()
        return index.row() if index.isValid() and not index.parent().isValid() else None

    def put_cursor(self, row: int) -> None:
        """Move the keyboard's place to ``row``, or the last one - without selecting it. After files
        were moved away or deleted, the arrow keys go on from there, not from the top."""
        model, count = self.model(), self.model().rowCount()
        if count:
            row = min(row, count - 1)
            if row in model.heading_rows:
                row = self._beyond_heading(row, 1) or self._beyond_heading(row, -1) or row
            self.selectionModel().setCurrentIndex(model.index(row, 0), SEL.NoUpdate)

    def select_paths(self, paths, cursor: Optional[str] = None, scroll: bool = True) -> None:
        model = self.model()
        places = model.places_of(list(paths))
        selection = QItemSelection()
        last_col = max(0, model.columnCount() - 1)
        for gid, rows in groupby(places, key=itemgetter(0)):
            for first, last in runs(row for _gid, row in rows):
                selection.append(QItemSelectionRange(model.index_at(gid, first), model.index_at(gid, last, last_col)))
        self.selectionModel().select(selection, SEL.ClearAndSelect)            # (without SEL.Rows: see select_rows)
        cur = model.index_for_path(cursor) if cursor else (model.index_at(*places[0]) if places else QModelIndex())
        if cur.isValid():
            self.setAutoScroll(scroll)                 # (Qt scrolls to it by itself: at once, or when the view is shown)
            self.selectionModel().setCurrentIndex(cur, SEL.NoUpdate)
            self.setAutoScroll(True)
            if scroll:
                self.scrollTo(cur)

    def select_all(self) -> None:
        self.selectAll()

    def invert_selection(self) -> None:
        model = self.model()
        selected = {e.path for e in self.selected_entries()}
        self.select_paths([e.path for e in model.top_entries() if e.path not in selected], scroll=False)

    def top_path(self) -> Optional[str]:
        index = self.indexAt(QPoint(8, 8))
        e = self.heading_at(index) or self.entry_at(index)
        return e.path if e else None

    def scroll_to_path(self, path: str) -> None:
        idx = self.model().index_for_path(path)
        if idx.isValid():
            self.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtTop)

    def begin_rename(self, path: str) -> None:
        idx = self.model().index_for_path(path)
        if idx.isValid():
            self.selectionModel().setCurrentIndex(idx, SEL.ClearAndSelect | SEL.Rows)
            self.scrollTo(idx)
            self.edit(idx)

    def start_at_top(self) -> None:
        """Other files follow, which have nothing to do with these: they start at the top, with nothing selected.
        (Without emptying the model first: the scroll bar would go and come back, and the list be drawn twice.)"""
        self.selectionModel().reset()             # (tells nobody: the tab says what is selected once they are there)
        self._selected = None
        self.verticalScrollBar().setValue(0)
        if not self.shows_columns:
            self.horizontalScrollBar().setValue(0)
        self.viewport().update()

    # -- keeping state across model resets ----------------------------------
    def _save_state(self) -> None:
        self._saved = {
            "selected": [e.path for e in self.selected_entries()],
            "current": self.current_path(),
            "v": self.verticalScrollBar().value(),
            "h": self.horizontalScrollBar().value(),
        }
        self.save_extra_state(self._saved)

    def _restore_state(self) -> None:
        saved, self._saved = self._saved, None
        self._selected = None                # (Qt forgets the selection with the rows, and tells nobody)
        if self.opens_folders:
            self._hover_item = -1            # (another row is there now: until the mouse moves, none is lit up)
        self.set_headings()
        if not saved:
            return
        self.restore_extra_state(saved)
        if saved["selected"] or saved["current"]:
            self.select_paths(saved["selected"], cursor=saved["current"], scroll=False)
        self.doItemsLayout()                 # make scroll ranges correct before restoring them
        self.verticalScrollBar().setValue(saved["v"])
        self.horizontalScrollBar().setValue(saved["h"])

    def save_extra_state(self, state: dict) -> None:
        """Hook: the tree view remembers which folders are expanded."""

    def restore_extra_state(self, state: dict) -> None:
        pass

    def get_state(self) -> dict:
        """Saved in the session (per tab)."""
        return {}

    def set_state(self, state: dict) -> None:
        pass

    # ======================================================================
    # Zoom
    # ======================================================================
    @property
    def icon_px(self) -> int:
        return self.ZOOM_SIZES[self.zoom]

    def changeEvent(self, event) -> None:                       # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and self.model() is not None:     # (built, and showing something)
            self.apply_zoom()                                    # (row heights and cells follow the font)

    def set_zoom(self, level: int) -> None:
        self.zoom = max(0, min(len(self.ZOOM_SIZES) - 1, level))
        self.apply_zoom()

    def apply_zoom(self) -> None:
        self.setIconSize(QSize(self.icon_px, self.icon_px))
        self.configure_thumbnails()

    def configure_thumbnails(self) -> None:
        """Thumbnails instead of type icons, when the icons are big enough to show one (and they are on)."""
        model = self.model()
        if model is not None:
            on = self.ctx.settings.get("view.thumbnails", True) and self.icon_px >= int(self.ctx.settings.get(self.THUMBNAILS_FROM))
            model.thumbnail_size = self.icon_px if on else 0

    def row_height(self) -> int:
        """A row of the views with one item per line (Details, Tree, List, Columns): the icon or a line of text,
        whichever is taller, and air above and below that grows with the font - so an icon never touches the
        row's edge (or the line under pinned items), at any font and size. (How much: view.row_space.)"""
        line = QFontMetrics(self.font()).height()
        least, share = self.ROW_SPACE.get(self.ctx.settings.get("view.row_space"), self.ROW_SPACE["normal"])
        return max(self.icon_px, line) + max(least, round(line * share)) + self.extra_row_space()

    def extra_row_space(self) -> int:
        """Rows in the Computer view are a little taller: room for each drive's usage bar."""
        usage = self.ctx.drive_usage
        return ROW_EXTRA if self.host.path == "computer://" and usage is not None and usage.enabled else 0

    # What only some of the views have to do.
    def on_folder_changed(self, folder: str) -> None:
        """Files changed in ``folder``. (Columns shows other folders than the tab's as well.)"""

    def forget_listings(self) -> None:
        """Files are in another order now, or others are hidden. (Columns remembers the folders beside this one.)"""

    def on_navigate(self) -> None:
        """The tab goes to another folder: what was remembered of this one goes."""

    def update_sort_indicator(self) -> None:
        """The order is another now: the headers show it."""

    def place_name(self) -> None:
        """Name was put somewhere else among the columns."""

    def set_match_column(self, column: Optional[int]) -> None:
        """Search: this column (None: there is none) shows the line that matched, in a way of its own."""

    # ======================================================================
    # Mouse & keyboard
    # ======================================================================
    def _on_entered(self, index: QModelIndex) -> None:
        self._hover_item, self._hover_group = index.row(), index.internalId()     # (views drawing their own items light it up)
        if self.full_row_hover and index.row() != self._hover_row:
            old, self._hover_row = self._hover_row, index.row()
            self._update_row(old)                 # only the two rows that changed, not the whole view
            self._update_row(self._hover_row)

    def _off_items(self) -> None:
        self._hover_item = -1                         # the mouse is over empty space

    def cell_option(self, rect: QRect) -> QStyleOptionViewItem:
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.rect = rect
        return option

    def _update_row(self, row: int) -> None:
        model = self.model()
        if row < 0 or model is None:
            return
        rect = self.visualRect(model.index(row, 0))
        if rect.isValid():
            vp = self.viewport()
            vp.update(0, rect.y(), vp.width(), rect.height())

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hover_item = -1
        self._eject_over(None)
        if self._hover_row != -1:
            old, self._hover_row = self._hover_row, -1
            self._update_row(old)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        if not self.ctx.settings.get("behaviour.single_click_open"):
            e = self.entry_at(index)
            if e:
                self.host.on_view_activate([e], False)

    def _on_clicked(self, index: QModelIndex) -> None:
        if self.ctx.settings.get("behaviour.single_click_open") and \
                QApplication.keyboardModifiers() == Qt.KeyboardModifier.NoModifier:
            e = self.entry_at(index)
            if e:
                self.host.on_view_activate([e], False)

    def _eject_at(self, pos: QPoint) -> Optional[str]:           # (ui/eject_button.py; only the Computer view has any)
        if self.host.path != "computer://":
            return None
        index = self.indexAt(pos)
        button = FileDelegate.eject_rect(self, self.visualRect(index), index) if index.isValid() else None
        return self.model().entry(index).path if button is not None and button.contains(pos) else None

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._band_press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._band_move(pos)
            event.accept()
            return
        if event.buttons() not in (Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton):
            event.accept()                       # only the left button drags files (Qt would with any)
            return
        self._eject_over(self._eject_at(pos))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._band_press is not None and event.button() == Qt.MouseButton.LeftButton:
            dragged = self._band_end is not None
            self._band_finish()
            if dragged:                          # a drag box, not a click on whatever is under the mouse
                event.accept()
                return
        if self._eject_pressed and event.button() == Qt.MouseButton.LeftButton:
            self._eject_pressed = False          # the click unmounted a drive: not a click on the row
            event.accept()
            return
        if self._dragged and event.button() == Qt.MouseButton.LeftButton:
            # The end of a drag, not of a click. (Windows sends none after a drag, so Qt makes one up -
            # and over empty space it cleared the selection that had just been dragged.)
            self._dragged = False
            self.setState(QAbstractItemView.State.NoState)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._eject_at(pos):
            event.accept()                       # a quick second click on the button: not "open"
            return
        at, left = self.indexAt(pos), event.button() == Qt.MouseButton.LeftButton
        heading = self.heading_at(at)
        if heading is not None:
            if left and pos.x() >= self.heading_rect(self.visualRect(at)).left() + self.heading_arrow_room():
                self.host.on_view_heading(heading.name)
            event.accept()
            return
        if left and not at.isValid() and gestures.run(self.ctx, gestures.EMPTY_DOUBLE_CLICK, host=self.host):
            event.accept()                       # e.g. "double-click empty space to go up" (Settings -> Keyboard and mouse -> Gestures)
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        button, pos = event.button(), event.position().toPoint()
        left, right = button == Qt.MouseButton.LeftButton, button == Qt.MouseButton.RightButton
        at = self.indexAt(pos)
        if (left or right) and self.heading_at(at) is not None:
            self._band_finish()
            self._dragged = False
            self._press_heading(at, event)
            event.accept()
            return
        if self._eject_press(event):
            return
        if button == Qt.MouseButton.BackButton:
            self.host.go_back()
            return
        if button == Qt.MouseButton.ForwardButton:
            self.host.go_forward()
            return
        entry = self.entry_at(at)
        if button == Qt.MouseButton.MiddleButton:
            if entry is not None and entry.is_dir:
                self.host.on_view_activate([entry], True)
            return
        self._band_finish()
        self._dragged = False
        if right:
            self._menu_for = entry.path if entry is not None else ""
        elif left and self._band_can_start(pos, at):
            self._band_press = (pos + self._content_offset(), event.modifiers())
        super().mousePressEvent(event)      # (a click still selects / clears as before)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and self.ctx.settings.get("mouse.ctrl_wheel_zoom", True):
            delta = event.angleDelta().y()
            if delta:
                self.host.on_view_zoom(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.state() != QAbstractItemView.State.EditingState:
            entries = self.selected_entries()
            if entries:
                new_tab = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self.host.on_view_activate(entries, new_tab)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyboardSearch(self, text: str) -> None:
        """Typing letters in a view: open the instant filter (or jump to a name)."""
        if self.ctx.settings.get("behaviour.type_to_filter", True) and text.strip():
            self.host.on_view_type(text)
        else:
            super().keyboardSearch(text)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.host.on_view_focus()

    def contextMenuEvent(self, event) -> None:
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            idx = self.currentIndex()
            rect = self.visualRect(idx) if idx.isValid() else self.viewport().rect()
            global_pos = self.viewport().mapToGlobal(rect.center() if idx.isValid() else QPoint(30, 30))
            entries = self.selected_entries()
        else:
            global_pos = event.globalPos()
            idx = self.indexAt(self.viewport().mapFromGlobal(global_pos))
            # The menu is for what the button went DOWN on. (Windows opens it when the button comes up:
            # with the mouse moved meanwhile, it was the menu of some other item.)
            pressed, self._menu_for = self._menu_for, None
            if pressed is None and _menu_on_release():
                event.accept()               # the button went down somewhere else and was dragged here
                return
            if pressed is not None:
                idx = self.model().index_for_path(pressed) if pressed else QModelIndex()
            entry = self.entry_at(idx)
            if entry is None:
                self.clearSelection()
                entries = []
            else:
                if not self.selectionModel().isSelected(idx):
                    self.selectionModel().setCurrentIndex(idx, SEL.ClearAndSelect | SEL.Rows)
                entries = self.selected_entries()
        self.host.on_view_context_menu(global_pos, entries)
        event.accept()

    # ======================================================================
    # "Loading…" / "This folder is empty" / error message
    # ======================================================================
    def set_message(self, text: str) -> None:
        if text != self._message:
            self._message = text
            self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        self.paint_overlays()

    def paint_overlays(self) -> None:
        """What goes on top of the items: the drag box, where dragged files would land, and
        "Loading..." / "This folder is empty"."""
        if self._band_end is not None:
            self._paint_band()
        if self._drop_on is not None:
            self._paint_drop()
        if self._message and self.model() is not None and self.model().rowCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor(self.ctx.theme.palette.get("fg_dim", "#888888")))
            rect = self.viewport().rect().adjusted(20, 20, -20, -20)      # in the middle of the view
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self._message)
            p.end()

    # ======================================================================
    def refresh_look(self) -> None:
        """Theme / folder colour / clipboard changed: repaint."""
        self.itemDelegate().reset_caches()
        self.viewport().update()
