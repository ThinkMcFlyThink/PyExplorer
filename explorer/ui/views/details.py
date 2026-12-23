"""
DetailsView - one row per item with sortable, resizable columns.
TreeView    - the same columns, plus expandable folders (Konqueror/Dolphin style).

Click a column header to sort, drag its edge to resize, drag the header itself
to move the column, right-click it to choose and arrange the columns
(ui/columns.py, as every list with columns does). Widths, columns and their
order are global settings; Name stays first.

Why two different Qt classes? Details uses QTableView, which only ever looks
at the rows on screen - a 100,000-file folder refreshes in milliseconds.
A tree needs QTreeView, which has to visit every row to lay them out, so
it is slower on gigantic folders (still fine for normal ones).
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QItemSelectionRange, QModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import QBrush, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QTableView, QTreeView

from ...core.events import Topics
from ...core.pace import window_first
from ..table_rows import QuickSelection
from .base import ViewBehaviour
from .cells import ACTIVE_I, CHILDREN_I, ENABLED_I, OPEN_I, SELECTED_I
from .delegate import MatchLineDelegate
from .header import own_selection

OPTIONAL_COLUMNS = ["badges", "tags", "size", "type", "modified", "status"]
DEFAULT_ORDER = ["name", "badges", "size", "type", "modified", "tags", "status"]


def file_view_columns(visible: List[str]):
    """The file views' columns as the column list shows them (ui/columns.py): the shown ones in
    their order - Name among them, always shown, wherever you put it - then the others."""
    from ..columns import Column
    from ..models.file_model import COLUMN_TITLES
    shown = [c for c in dict.fromkeys(visible) if c in OPTIONAL_COLUMNS or c == "name"]
    if "name" not in shown:
        shown.insert(0, "name")
    hidden = [c for c in DEFAULT_ORDER if c in OPTIONAL_COLUMNS and c not in shown]
    return [Column(c, COLUMN_TITLES.get(c, c), True, c == "name") for c in shown] + \
        [Column(c, COLUMN_TITLES.get(c, c), False) for c in hidden]


class FileViewColumns:
    """The Details / Tree columns for the column popup (ui/columns.py). They are chosen in
    the model, one set for every view: "view.visible_columns"."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx

    def entries(self):
        return file_view_columns(list(self.ctx.settings.get("view.visible_columns", DEFAULT_ORDER[:5])))

    def apply(self, shown: List[str], _order: List[str]) -> None:
        self.ctx.settings.set("view.visible_columns", shown)


class _RowLook(NamedTuple):
    columns: list                                # [(column, x, width)] of those on show
    left: int                                    # where they start, and how wide they are together
    width: int
    delegate: object
    hover: object                                # colours
    alternate: Optional[QBrush]
    font: QFont
    metrics: QFontMetrics
    decoration: int                              # the icons' size
    state: int                                   # QStyle's flags every row has


class _ColumnsMixin(QuickSelection):
    """Header behaviour shared by DetailsView and TreeView."""
    shows_columns = True
    _arranged: Optional[tuple] = None              # (columns, widths) as they were set last
    _match_column: Optional[int] = None
    _match_delegate: Optional[MatchLineDelegate] = None

    def setup_columns(self) -> None:
        from ..columns import FillColumn, prepare_header
        # Drag a header to move its column (any of them, Name too), right-click it to choose the
        # columns; bold titles, the scroll bar below the header - as every list. Every column can
        # be resized; the last one takes the room left (FillColumn).
        header = prepare_header(self, self.column_layout)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        self._filler = FillColumn(self)
        header.sectionClicked.connect(self._on_header_clicked)
        header.sectionResized.connect(self._on_section_resized)
        header.sectionMoved.connect(self._on_section_moved)
        self._applying_widths = False
        self._moving_back = False
        self._save_timer = QTimer(self, singleShot=True, interval=400, timeout=self._save_widths)
        unsub = self.ctx.bus.subscribe(Topics.SORT_CHANGED, lambda **_: self.update_sort_indicator())
        self.destroyed.connect(lambda *_: unsub())

    def column_layout(self) -> FileViewColumns:
        return FileViewColumns(self.ctx)

    def column_header(self) -> QHeaderView:
        raise NotImplementedError

    def configure_model(self, model) -> None:
        own_selection(self)
        self.connect_model(model.modelReset, self._arrange_columns)
        self._arrange_columns()

    # -- drawing ------------------------------------------------------------------------
    # The rows are drawn here, all in one go, rather than by Qt calling the delegate once per
    # cell: each of those calls copies a style option into Python and draws a row panel through
    # the style sheet's style - more than the cell's own drawing. The cells look exactly as the
    # delegate draws them (FileDelegate.draw_cell, which this uses). Qt draws instead whenever
    # something here is unusual: the "system" theme, the drives view, a
    # column with a delegate of its own (Search's matching line).

    def _draws_rows(self) -> bool:
        return self._match_column is None and self.model() is not None and self.ctx.theme.name != "system" \
            and self.host.path != "computer://"

    def set_match_column(self, column: Optional[int]) -> None:
        if column == self._match_column:
            return
        if self._match_column is not None:
            self.setItemDelegateForColumn(self._match_column, None)
        self._match_column = column
        if column is not None:
            self._match_delegate = self._match_delegate or MatchLineDelegate(self)
            self.setItemDelegateForColumn(column, self._match_delegate)

    def _row_look(self, clip: QRect) -> Optional["_RowLook"]:
        """What drawing the rows of one frame needs, asked once. None: no column is in ``clip``."""
        header, columns = self.column_header(), []
        for logical in range(header.count()):
            if header.isSectionHidden(logical):
                continue
            x, width = header.sectionViewportPosition(logical), header.sectionSize(logical)
            if x + width > clip.left() and x <= clip.right():
                columns.append((logical, x, width))
        if not columns:
            return None
        left = min(x for _l, x, _w in columns)                   # (columns can be in any order on screen)
        delegate = self.itemDelegate()
        return _RowLook(columns, left, max(x + w for _l, x, w in columns) - left, delegate, delegate.colours().hover,
                        self.palette().alternateBase() if self.alternatingRowColors() else None, self.font(), self.fontMetrics(),
                        self.iconSize().width(), ENABLED_I | (ACTIVE_I if self.isActiveWindow() else 0))

    def columns(self) -> List[str]:
        return self.model().columns if self.model() is not None else []

    def _arrange_columns(self) -> None:
        """The rows are others now, and the columns may be. (Setting a width again makes Qt draw the whole list once
        more: only when there is something new to set.)"""
        columns, widths = self.columns(), self.ctx.settings.get("view.columns", {})
        if self._arranged != (columns, widths):
            self._arranged = list(columns), dict(widths)
            self._applying_widths = True
            for i, col in enumerate(columns):
                self.column_header().setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
                self.setColumnWidth(i, int(widths.get(col, 120)))
            self.place_name()
            self._applying_widths = False
        self.update_sort_indicator()

    def place_name(self) -> None:
        """Show Name where you put it. The model always has it first (column 0 is the name, for
        renaming, dragging and the tree's arrows); only where the header SHOWS it moves. A search's
        Location and Matching line stay right after it."""
        header, cols = self.column_header(), self.columns()
        if not cols or header.count() != len(cols):
            return
        visible = list(self.ctx.settings.get("view.visible_columns", DEFAULT_ORDER[:5]))
        before = [c for c in visible[:visible.index("name")] if c in cols] if "name" in visible else []
        group = [0] + [i for i, c in enumerate(cols) if c in ("location", "match")]
        rest = [i for i in range(len(cols)) if i not in group]
        first = [cols.index(c) for c in before]
        target = first + group + [i for i in rest if i not in first]
        moving, self._moving_back = self._moving_back, True
        try:
            for v, logical in enumerate(target):
                if header.visualIndex(logical) != v:
                    header.moveSection(header.visualIndex(logical), v)
        finally:
            self._moving_back = moving
        self._filler.fill()

    def update_sort_indicator(self) -> None:
        if self.model() is None:
            return
        key, reverse = self.host.sort_order()[:2]
        order = Qt.SortOrder.DescendingOrder if reverse else Qt.SortOrder.AscendingOrder
        cols = self.columns()
        self.column_header().setSortIndicator(cols.index(key) if key in cols else -1, order)

    def _on_header_clicked(self, section: int) -> None:
        cols = self.columns()
        if 0 <= section < len(cols) and cols[section] not in ("location", "status", "badges", "tags"):
            self.host.on_view_sort(cols[section])
        QTimer.singleShot(0, self.update_sort_indicator)    # undo Qt's own indicator flip

    def _on_section_resized(self, *_) -> None:
        if not self._applying_widths:
            self._save_timer.start()

    def _save_widths(self) -> None:
        from ..columns import last_shown
        widths = dict(self.ctx.settings.get("view.columns", {}))
        cols = self.columns()
        filled = last_shown(self.column_header())
        for i, col in enumerate(cols):
            if i != filled:                          # the last column fills the room left; don't store it
                widths[col] = self.columnWidth(i)
        self.ctx.settings.set("view.columns", widths)

    def _on_section_moved(self, _logical: int, _old: int, _new: int) -> None:
        """A header was dragged to a new place: that becomes the columns' order (for every view).
        The header goes back to the model's order at once - the model is about to follow."""
        if self._moving_back:
            return
        header = self.column_header()
        cols = self.columns()
        order = [cols[header.logicalIndex(v)] for v in range(header.count()) if header.logicalIndex(v) < len(cols)]
        self._moving_back = True
        try:
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
        finally:
            self._moving_back = False
        self.ctx.commands.set_column_order(order)
        self.place_name()                            # (the model keeps Name first: show it where it went)


class DetailsView(_ColumnsMixin, ViewBehaviour, QTableView):
    ZOOM_SIZES = [16, 20, 24, 32, 48, 64]
    mode = "details"
    ITEM_LEFT = 7                                # (a cell has 3 px of padding: ui/theme.py)
    full_row_hover = True

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        QTableView.__init__(self, parent)
        self.setup_behaviour(ctx, host, zoom)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setCornerButtonEnabled(False)
        self.setTabKeyNavigation(False)
        self.setAlternatingRowColors(bool(ctx.settings.get("view.alternate_rows", True)))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        rows = self.verticalHeader()
        rows.hide()
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)      # constant row height = fast
        self.setup_columns()

    def column_header(self) -> QHeaderView:
        return self.horizontalHeader()

    def prepare_headings(self) -> None:
        self.clearSpans()
        columns = self.model().columnCount()
        for row in self.model().headings if columns > 1 else ():
            self.setSpan(row, 0, 1, columns)                # a heading takes the whole row

    def apply_zoom(self) -> None:
        super().apply_zoom()
        self.verticalHeader().setDefaultSectionSize(self.row_height())

    @window_first()
    def paintEvent(self, event) -> None:
        if not self._draws_rows():
            super().paintEvent(event)
            return
        model = self.model()
        rows = model.rowCount()
        painter = QPainter(self.viewport())
        if rows:
            self._paint_rows(painter, model, rows, event.rect())
        painter.end()
        self.paint_overlays()

    def _paint_rows(self, painter: QPainter, model, rows: int, clip: QRect) -> None:
        vertical, header = self.verticalHeader(), self.horizontalHeader()
        first = vertical.logicalIndexAt(clip.top())
        if first < 0:
            return                                       # (below the last row: nothing to draw)
        last = vertical.logicalIndexAt(clip.bottom())
        last = rows - 1 if last < 0 else last
        look = self._row_look(clip)
        if look is None:
            return
        columns, span_left, span_width, delegate, hover_colour, alternate, font, metrics, decoration, base_state = look
        # A heading goes across the whole row, wherever the part to repaint is (its arrow at the left edge).
        heading_left, heading_width = -header.offset(), header.length()
        hover_row = self._hover_row
        headings = model.heading_rows
        for row in range(first, last + 1):
            y, height = vertical.sectionViewportPosition(row), vertical.sectionSize(row)
            if row in headings:
                delegate.draw_heading(self, painter, QRect(heading_left, y, heading_width, height),
                                      model.entry(model.index(row, 0)), row == hover_row)
                continue
            if alternate is not None and row % 2:
                painter.fillRect(QRect(span_left, y, span_width, height), alternate)
            selected = self.row_selected(row)
            if row == hover_row and not selected:
                painter.fillRect(QRect(span_left, y, span_width, height), hover_colour)
            state = base_state | (SELECTED_I if selected else 0)
            for logical, x, width in columns:
                rect = QRect(x, y, width, height)
                index = model.index(row, logical)
                if delegate.draw_cell(self, painter, rect, index, model, state, font, metrics, decoration,
                                      lambda rect=rect: self.cell_option(rect)):
                    delegate.paint_extras(self, painter, rect, index)

    def moveCursor(self, action, modifiers):
        """Left/Right don't wander between columns (a row is one item), and
        Home/End jump to the first/last item rather than the row's ends."""
        CA = QAbstractItemView.CursorAction
        if action in (CA.MoveLeft, CA.MoveRight):
            return self.currentIndex()
        model = self.model()
        if action in (CA.MoveHome, CA.MoveEnd) and model is not None and model.rowCount() > 0:
            row = 0 if action == CA.MoveHome else model.rowCount() - 1
            if row in model.heading_rows:
                row = self._beyond_heading(row, 1 if action == CA.MoveHome else -1) or row
            return model.index(row, 0)
        index = super().moveCursor(action, modifiers)
        return index.siblingAtColumn(0) if index.isValid() else index


class _ArrowsQtKeeps(QTreeView):
    """QTreeView - except that in groups, the place where Qt keeps each row's arrow is plain row: the arrows
    are drawn further right (TreeView.drawRow), and Qt's place is partly left of them. A press there would
    open or close the folder, a move over it light up nothing: here they are what they are on the row."""

    def _on_qt_arrow(self, event) -> bool:
        return bool(self.group_indent) and self.arrow_at(event.position().toPoint(), moved=False).isValid()

    def mousePressEvent(self, event) -> None:
        (QAbstractItemView if self._on_qt_arrow(event) else QTreeView).mousePressEvent(self, event)

    def mouseMoveEvent(self, event) -> None:
        (QAbstractItemView if self._on_qt_arrow(event) else QTreeView).mouseMoveEvent(self, event)

    def mouseReleaseEvent(self, event) -> None:
        (QAbstractItemView if self._on_qt_arrow(event) else QTreeView).mouseReleaseEvent(self, event)

    def mouseDoubleClickEvent(self, event) -> None:
        (QAbstractItemView if self._on_qt_arrow(event) else QTreeView).mouseDoubleClickEvent(self, event)


class TreeView(_ColumnsMixin, ViewBehaviour, _ArrowsQtKeeps):
    """In groups, a heading is drawn from the row's left edge, and everything under it - arrows, icons and
    names, at every depth - moves right until the arrows of the folders in it are under its title's first letter.
    (Qt can't be told to indent its rows more: it still has them where they were. So the arrows are drawn
    here, after the row, and clicks on them are taken here; Qt's own place for them is plain row.)"""
    ZOOM_SIZES = [16, 20, 24, 32, 48, 64]
    mode = "tree"
    opens_folders = True
    ITEM_LEFT = 5                                # an open folder's arrow (a closed one's is narrower, at 7 - 10 px)

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        QTreeView.__init__(self, parent)
        self.setup_behaviour(ctx, host, zoom)
        self.setAlternatingRowColors(bool(ctx.settings.get("view.alternate_rows", True)))
        self.setUniformRowHeights(True)          # big speed-up for big folders
        self.setAllColumnsShowFocus(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setExpandsOnDoubleClick(False)      # double-click opens, the arrow expands
        self.setAnimated(False)
        self.setSortingEnabled(False)            # the tab sorts (folders-first, natural order)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setTreePosition(0)                  # the arrows go with Name (column 0), wherever it is shown
        self.setup_columns()
        self._expanded = set()
        self._frame: Optional[_RowLook] = None   # while a frame is drawn (None: Qt draws it)
        self._arrow_held = False                 # the left button went down on a moved arrow (its release is ours)
        self.expanded.connect(self._on_expanded)
        self.collapsed.connect(self._on_collapsed)

    def column_header(self) -> QHeaderView:
        return self.header()

    def configure_model(self, model) -> None:
        super().configure_model(model)
        self.connect_model(model.rowsInserted, self._on_rows_inserted)

    def apply_zoom(self) -> None:
        super().apply_zoom()
        indent = int(self.ctx.settings.get("view.tree_indent", 18))
        if indent != self.indentation():
            self.setIndentation(indent)
        self.scheduleDelayedItemsLayout()        # (when it is needed: laying out visits every row)

    def prepare_headings(self) -> None:
        for row in self.model().headings:
            self.setFirstColumnSpanned(row, QModelIndex(), True)

    def doItemsLayout(self) -> None:                         # noqa: N802
        with window_first():
            super().doItemsLayout()

    # -- groups: headings at the left edge, the rows a little further in -------------
    def heading_rect(self, rect: QRect) -> QRect:
        """From the row's left edge: Qt starts a heading's cell where a folder's icon would be, right of its arrow."""
        left = -self.horizontalOffset()
        return QRect(left, rect.top(), rect.right() + 1 - left, rect.height())

    def arrow_at(self, pos, moved: bool = True) -> QModelIndex:
        """The folder whose arrow is at ``pos``: where it is drawn (``moved``), or where Qt keeps it, left
        of that in groups. An invalid index when there is none."""
        index = self.indexAt(pos)
        if not index.isValid() or self.heading_at(index) is not None:
            return QModelIndex()
        index = index.siblingAtColumn(0)
        if not self.model().hasChildren(index):
            return QModelIndex()
        cell, step = self.visualRect(index), self.indentation()
        box = QRect(cell.left() - step + (self.group_indent if moved else 0), cell.top(), step, cell.height())
        return index if box.contains(pos) else QModelIndex()

    @window_first()
    def paintEvent(self, event) -> None:
        self._frame = self._row_look(event.rect()) if self._draws_rows() else None
        super().paintEvent(event)

    def drawRow(self, painter, option, index) -> None:       # noqa: N802
        """A row, as Details draws them (_ColumnsMixin); Qt says which and where."""
        look, model, gid, row = self._frame, self.model(), index.internalId(), index.row()
        if look is None or not gid and row in model.heading_rows:
            self._draw_row_by_qt(painter, option, index)
            return
        columns, left, width, delegate, hover, alternate, font, metrics, decoration, state = look
        y, height = option.rect.y(), option.rect.height()
        if row == self._hover_item and gid == self._hover_group:
            painter.fillRect(QRect(left, y, width, height), hover)
        elif alternate is not None and (self.verticalScrollBar().value() + y // height) % 2:
            painter.fillRect(QRect(left, y, width, height), alternate)
        flags = option.state.value
        state |= flags & OPEN_I
        if self.row_selected(row, gid):
            state |= SELECTED_I
        for logical, x, wide in columns:
            rect = QRect(x, y, wide, height)
            if logical == 0:
                indent = (model.depth(gid) + 1) * self.indentation()
                delegate.draw_indent(painter, QRect(x, y, min(indent, wide), height), state)
                rect.setLeft(x + indent)
            cell = model.index_at(gid, row, logical)
            if delegate.draw_cell(self, painter, rect, cell, model, state, font, metrics, decoration,
                                  lambda rect=rect: self.cell_option(rect)):
                delegate.paint_extras(self, painter, rect, cell)
            if logical == 0 and flags & CHILDREN_I:
                self._draw_arrow(painter, QRect(x, y, wide, height), rect.left() - self.indentation() + self.group_indent, flags)

    def _draw_arrow(self, painter, column: QRect, x: int, flags: int) -> None:
        """A folder's arrow, at ``x``: over its cell, whose background - selected, under the mouse - goes further left
        in groups. Never into the next column."""
        option = self.cell_option(QRect(x, column.y(), self.indentation(), column.height()))
        option.state = QStyle.StateFlag.State_Item | QStyle.StateFlag.State_Children | QStyle.StateFlag.State_Enabled
        if flags & OPEN_I:
            option.state |= QStyle.StateFlag.State_Open
        inside = column.contains(option.rect)
        if not inside:
            painter.save()
            painter.setClipRect(column, Qt.ClipOperation.IntersectClip)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorBranch, option, painter, self)
        if not inside:
            painter.restore()

    # (Qt's own drawing: the "system" theme, headings, the drives, Search's matching line.)
    def drawBranches(self, painter, rect, index) -> None:    # noqa: N802
        if not self.group_indent:
            super().drawBranches(painter, rect, index)
        # (in groups: drawn by _draw_row_by_qt, over the cell)

    def _draw_row_by_qt(self, painter, option, index) -> None:
        """In groups, the row's arrows further right. Drawn after the row: Qt draws them before
        the cells, so the cell's background - selected, under the mouse - would cover them."""
        super().drawRow(painter, option, index)
        if not self.group_indent or self.heading_at(index) is not None:
            return
        header = self.header()
        left = header.sectionViewportPosition(0)
        cell = self.visualRect(index.siblingAtColumn(0))
        painter.save()
        painter.setClipRect(QRect(left, option.rect.top(), header.sectionSize(0), option.rect.height()),
                            Qt.ClipOperation.IntersectClip)          # (never into the next column)
        painter.translate(self.group_indent, 0)
        QTreeView.drawBranches(self, painter, QRect(left, option.rect.top(), cell.left() - left, option.rect.height()), index)
        painter.restore()

    def mousePressEvent(self, event) -> None:
        self._arrow_held = False
        if self.group_indent and event.button() == Qt.MouseButton.LeftButton:
            index = self.arrow_at(event.position().toPoint())
            if index.isValid():                   # a moved arrow: opens or closes, and selects nothing
                self._arrow_held = True
                self.setExpanded(index, not self.isExpanded(index))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.group_indent and event.button() == Qt.MouseButton.LeftButton and \
                self.arrow_at(event.position().toPoint()).isValid():
            self._arrow_held = True               # as on Qt's own arrows: the second click does nothing
            event.accept()                        # (and doesn't open the folder)
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._arrow_held:
            event.accept()                        # (no drag from an arrow)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._arrow_held and event.button() == Qt.MouseButton.LeftButton:
            self._arrow_held = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # -- expanded folders ----------------------------------------------------------
    def _on_expanded(self, index) -> None:
        e = self.entry_at(index)
        if e:
            self._expanded.add(e.path)

    def _on_collapsed(self, index) -> None:
        e = self.entry_at(index)
        if e:
            self._expanded.discard(e.path)

    def _on_rows_inserted(self, parent, first: int, last: int) -> None:
        """Children arrived: re-open any sub-folders that were open before."""
        if not self._expanded:
            return
        model = self.model()
        for row in range(first, last + 1):
            idx = model.index(row, 0, parent)
            e = model.entry(idx)
            if e is not None and e.path in self._expanded and not self.isExpanded(idx):
                self.expand(idx)

    def selectAll(self) -> None:                             # noqa: N802
        """Every row there is to see. (Qt looks at each of them: half a second for 50,000.)"""
        model, chosen = self.model(), QItemSelection()
        for folder in (QModelIndex(), *filter(QModelIndex.isValid, map(model.index_for_path, self._expanded))):
            above, rows = folder, model.rowCount(folder)
            while above.isValid() and self.isExpanded(above):
                above = above.parent()
            if rows and not above.isValid():                 # (it is open, and so is every folder it is in)
                chosen.append(QItemSelectionRange(model.index(0, 0, folder), model.index(rows - 1, model.columnCount() - 1, folder)))
        self.selectionModel().select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def on_navigate(self) -> None:
        self._expanded.clear()

    def expand_paths(self, paths) -> None:
        model = self.model()
        for path in sorted(paths, key=len):             # parents before children
            idx = model.index_for_path(path)
            if idx.isValid():
                self.expand(idx)                         # loads the folder in the background if needed
            else:
                self._expanded.add(path)                 # parent not loaded yet; opened when it arrives

    # -- state across refreshes & sessions -------------------------------------
    def save_extra_state(self, state: dict) -> None:
        state["expanded"] = set(self._expanded)

    def restore_extra_state(self, state: dict) -> None:
        wanted = state.get("expanded") or set()
        self.expand_paths(wanted)
        self._expanded |= set(wanted)

    def get_state(self) -> dict:
        return {"expanded": sorted(self._expanded)}

    def set_state(self, state: dict) -> None:
        self.expand_paths((state or {}).get("expanded", []))
