"""
ListItems - the views made of a QListView (Icons, List, Columns): where their items are, and drawing them.

All items of such a view are of one size, so their places follow from their numbers (core/grid.py). QListView's own
layout, which asks for the size of each item, isn't used: all of its methods that go by it are replaced here. What it does
by means of these - scrolling to an item, the wheel, the box to rename in - is as ever.

The items in view are drawn in one go, as DetailsView does with its rows (see there): Qt's calls to the delegate, one per
item, cost more than the drawing itself.
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QItemSelectionRange, QModelIndex, QPoint, QRect
from PySide6.QtGui import QAccessible, QAccessibleEvent, QPainter, QRegion
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle

from ...core.grid import Grid
from ...core.pace import window_first
from ..table_rows import first_chosen
from .cells import ACTIVE_I, ENABLED_I, MOUSE_OVER_I, SELECTED_I

_Go = QAbstractItemView.CursorAction
_All = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
_BACK = (_Go.MoveUp, _Go.MoveLeft, _Go.MovePrevious, _Go.MovePageUp, _Go.MoveEnd)     # (from the end, to a file: backwards)
_NOTHING = Grid(0, 1, (1, 1), (1, 1))
_PLAIN, _SELECTED, _MOUSE_OVER = QStyle.StateFlag.State_None, QStyle.StateFlag.State_Selected, QStyle.StateFlag.State_MouseOver


class _Kept(NamedTuple):
    """What stays in view when the lines get another length, or the items another size."""
    scrolled: Tuple[int, int]          # the scroll bars, after that. Something else now: the user has scrolled
    row: int                           # the first item in view...
    below: int                         # ...how far it is from the top (less than 0: part of it is above)
    current: int                       # the keyboard's item, if it was in view (-1)


class ListItems:
    """Mixed in before ViewBehaviour."""
    _grid: Optional[Grid] = None
    _kept: Optional[_Kept] = None

    def make_grid(self) -> Grid:
        """Hook: where the items are, in a view of this size."""
        raise NotImplementedError

    def grid(self) -> Grid:
        model = self.model()
        if model is None:
            return _NOTHING                                  # (Qt asks what is where while the view is being made)
        if self._grid is None or self._grid.count != model.rowCount():
            self._grid = self.make_grid()
        return self._grid

    # -- where the items are ------------------------------------------------------------------------
    def horizontalOffset(self) -> int:                       # noqa: N802
        return self.horizontalScrollBar().value()

    def verticalOffset(self) -> int:                         # noqa: N802
        return self.verticalScrollBar().value()

    def visible_items(self, area: QRect) -> List[Tuple[int, QRect]]:
        """[(row, its place)] of what touches this area of the view."""
        dx, dy = self.horizontalOffset(), self.verticalOffset()
        return [(row, QRect(x - dx, y - dy, wide, high)) for row, (x, y, wide, high) in
                self.grid().within(area.left() + dx, area.top() + dy, area.right() + dx, area.bottom() + dy)]

    def visualRect(self, index: QModelIndex) -> QRect:       # noqa: N802
        if not index.isValid() or index.column() or index.row() >= self.grid().count:
            return QRect()
        x, y, wide, high = self.grid().rect(index.row())
        return QRect(x - self.horizontalOffset(), y - self.verticalOffset(), wide, high)

    def indexAt(self, pos: QPoint) -> QModelIndex:           # noqa: N802
        row = self._row_at(pos)
        return self.model().index(row, 0) if row >= 0 else QModelIndex()

    def _row_at(self, pos: QPoint) -> int:
        return self.grid().at(pos.x() + self.horizontalOffset(), pos.y() + self.verticalOffset())

    def top_path(self) -> Optional[str]:
        seen = self.visible_items(self.viewport().rect())    # (not what is in the corner: it may be between two lines)
        return self.model().entry(self.model().index(seen[0][0], 0)).path if seen else None

    # -- the size of it all, and what stays in view -------------------------------------------------
    def reset(self) -> None:
        self._grid = self._kept = None                       # (other rows)
        super().reset()

    def doItemsLayout(self) -> None:                         # noqa: N802
        QAbstractItemView.doItemsLayout(self)                # (updateGeometries, and it is drawn again)

    def resizeEvent(self, event) -> None:                    # noqa: N802
        QAbstractItemView.resizeEvent(self, event)           # (the same. QListView's lays out a little later: drawn twice)

    def updateGeometries(self) -> None:                      # noqa: N802
        """The view has another size now, or its items have: how far it scrolls. What was at the top is there still."""
        if self.model() is None:
            return
        before, self._grid = self._grid, None
        grid, view = self.grid(), self.viewport()
        moved = before is not None and before.count == grid.count and before.shape != grid.shape
        kept = self._keep(before) if moved else None
        for bar, whole, part, item in ((self.verticalScrollBar(), grid.size[1], view.height(), grid.item[1]),
                                       (self.horizontalScrollBar(), grid.size[0], view.width(), grid.item[0])):
            bar.setSingleStep(item)
            bar.setPageStep(part)
            bar.setRange(0, max(0, whole - part))
        if kept is not None:
            self._put_back(kept, grid)
        QAbstractItemView.updateGeometries(self)             # (the box to rename in)

    def _keep(self, before: Grid) -> Optional[_Kept]:
        """What is in view, in the lines as they were until now."""
        across, down = scrolled = self.horizontalOffset(), self.verticalOffset()
        right, bottom = across + self.horizontalScrollBar().pageStep() - 1, down + self.verticalScrollBar().pageStep() - 1
        current = self.currentIndex().row()
        if current >= 0:
            x, y, wide, high = before.rect(current)
            if x < across or y < down or x + wide - 1 > right or y + high - 1 > bottom:
                current = -1
        if self._kept is not None and self._kept.scrolled == scrolled:       # (nobody has scrolled since the last time: a
            return self._kept._replace(current=current)                      # window's edge is dragged. Not a little less each time)
        seen = before.runs(across, down, right, bottom)
        if not seen:
            return None
        axis = 0 if before.down else 1
        return _Kept(scrolled, seen[0][0], before.rect(seen[0][0])[axis] - scrolled[axis], current)

    def _put_back(self, kept: _Kept, grid: Grid) -> None:
        axis = 0 if grid.down else 1
        bar, page = (self.horizontalScrollBar(), self.viewport().width()) if grid.down else (self.verticalScrollBar(), self.viewport().height())
        size = grid.item[axis]
        bar.setValue(grid.rect(kept.row)[axis] - max(kept.below, 1 - size))
        if kept.current >= 0:
            start = grid.rect(kept.current)[axis]
            bar.setValue(min(start, max(bar.value(), start + size - page)))
        self._kept = kept._replace(scrolled=(self.horizontalOffset(), self.verticalOffset()))

    def scrollContentsBy(self, dx: int, dy: int) -> None:    # noqa: N802
        QListView.scrollContentsBy(self, 0, 0)               # (it won't bring an item just clicked into view: the user scrolls)
        self.scrollDirtyRegion(dx, dy)
        self.viewport().scroll(dx, dy)

    # -- the keyboard, selecting --------------------------------------------------------------------
    def moveCursor(self, action, _modifiers) -> QModelIndex:         # noqa: N802
        """The arrow keys, Page up and down, Home and End. They step over headings."""
        model, grid, current, way = self.model(), self.grid(), self.currentIndex(), -1 if action in _BACK else 1
        if not grid.count:
            return QModelIndex()
        if not current.isValid() or action == _Go.MoveHome:
            row, way = 0, 1
        elif action == _Go.MoveEnd:
            row = grid.count - 1
        elif action in (_Go.MovePageUp, _Go.MovePageDown):
            row = grid.next_page(current.row(), way, self.viewport().width() if grid.down else self.viewport().height())
        elif (action in (_Go.MoveLeft, _Go.MoveRight)) != grid.down:
            row = current.row() + way                        # (along a line, and on in the next)
        else:
            row = grid.next_line(current.row(), way)
        if row in model.heading_rows:
            row = self._beyond_heading(row, way)
        return model.index(row, 0) if row is not None and 0 <= row < grid.count else current

    def setSelection(self, rect: QRect, command) -> None:    # noqa: N802
        """A box selects what it touches; Shift, everything from the item at one of its corners to the one at the other."""
        if self.state() == QAbstractItemView.State.DragSelectingState:
            dx, dy = self.horizontalOffset(), self.verticalOffset()
            rows = self.grid().runs(rect.left() + dx, rect.top() + dy, rect.right() + dx, rect.bottom() + dy)
        else:
            first, last = sorted((self._row_at(rect.topLeft()), self._row_at(rect.bottomRight())))
            rows = [(first, last)] if first >= 0 else []
        model, selection = self.model(), QItemSelection()
        for first, last in rows:
            selection.append(QItemSelectionRange(model.index(first, 0), model.index(last, 0)))
        self.selectionModel().select(selection, command)

    def selectAll(self) -> None:                             # noqa: N802
        """(Qt's asks of every single one whether it is hidden.)"""
        model, count = self.model(), self.grid().count
        if count:
            self.selectionModel().select(QItemSelection(model.index(0, 0), model.index(count - 1, 0)), _All)

    def visualRegionForSelection(self, selection: QItemSelection) -> QRegion:      # noqa: N802
        """What is drawn again when these are selected, or aren't any more."""
        area, region = self.viewport().rect(), QRegion()
        if selection.size() > 9:
            return QRegion(area)
        blocks = [(part.top(), part.bottom()) for part in selection]
        for row, rect in self.visible_items(area) if blocks else ():
            if any(first <= row <= last for first, last in blocks):
                region += rect
        return region

    def dataChanged(self, first: QModelIndex, last: QModelIndex, roles=()) -> None:        # noqa: N802
        """(QListView's lays out everything again, for each thumbnail that arrives.)"""
        QAbstractItemView.dataChanged(self, first, last, list(roles))

    # -- what a screen reader is told (QListView says it by its own layout) --------------------------
    def currentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:         # noqa: N802
        QAbstractItemView.currentChanged(self, current, previous)
        if self.hasFocus():
            self._announce(QAccessible.Event.Focus, current)

    def selectionChanged(self, selected: QItemSelection, deselected: QItemSelection) -> None:      # noqa: N802
        for event, blocks in ((QAccessible.Event.SelectionAdd, selected), (QAccessible.Event.SelectionRemove, deselected)):
            if QAccessible.isActive():
                self._announce(event, first_chosen(blocks))
        QAbstractItemView.selectionChanged(self, selected, deselected)

    def _announce(self, what: QAccessible.Event, index: QModelIndex) -> None:
        if QAccessible.isActive() and index.isValid():
            event = QAccessibleEvent(self, what)
            event.setChild(index.row())
            QAccessible.updateAccessibility(event)

    # -- drawing ------------------------------------------------------------------------------------
    @window_first()
    def paintEvent(self, event) -> None:                     # noqa: N802
        if self.model() is not None:
            self.paint_items(event.rect())
            self.paint_overlays()

    def looks_active(self) -> bool:
        """Is what is selected drawn in the accent's colour?"""
        return self.isActiveWindow()

    def draws_items(self) -> bool:
        """In one go. In the "system" theme, and for the drives, the delegate is asked for each item, as Qt does."""
        return self.ctx.theme.name != "system" and self.host.path != "computer://"

    def paint_items(self, clip: QRect) -> None:
        model, delegate, painter, quick = self.model(), self.itemDelegate(), QPainter(self.viewport()), self.draws_items()
        font, metrics, decoration = self.font(), self.fontMetrics(), self.iconSize().width()
        base_state = ENABLED_I | (ACTIVE_I if self.looks_active() else 0)
        hover, headings = self._hover_item, model.heading_rows
        for row, rect in self.visible_items(clip):
            index, selected = model.index(row, 0), self.row_selected(row)
            if row in headings:
                delegate.draw_heading(self, painter, rect, model.entry(index), row == hover)
            elif not quick:
                option = self.cell_option(rect)
                option.state |= (_SELECTED if selected else _PLAIN) | (_MOUSE_OVER if row == hover else _PLAIN)
                delegate.paint(painter, option, index)
            else:
                state = base_state | (SELECTED_I if selected else 0) | (MOUSE_OVER_I if row == hover else 0)
                if delegate.draw_cell(self, painter, rect, index, model, state, font, metrics, decoration,
                                      lambda rect=rect: self.cell_option(rect)):
                    delegate.paint_extras(self, painter, rect, index)
        painter.end()
