"""
Lists with columns and very many rows.

    table = RowTable(parent)             a list without folders in it: a table whose rows are what counts. A table only ever
                                         looks at the rows on the screen; a tree asks its model for every one, whenever it
                                         is laid out (50,000 rows: half a second)
    class Files(LongList)                what is in it: those that are wanted, in the order a header asked for. Long lists
                                         are put in order by a thread
    tree = RowTree(parent)               a tree with very many rows
    class Mine(QuickSelection, QTableView)       selecting very many rows, with a screen reader listening (these two have it)
    chosen_rows(list, pos)               what a right-click is about; selected_rows(list); select_rows(table, [3, 4, 9]);
                                         select_all_rows(tree)
    fresh = FreshRows(table, look)       drawing again only what changed, while a tool works on what is in the list.
                                         look(row): what a row says - anything that can be compared
    fresh.update()                       on a timer: of the rows on show, those that say something else than the last time

A model's dataChanged for all rows has all of them drawn, ten times a second, and mostly for nothing.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from PySide6.QtCore import QAbstractTableModel, QEvent, QItemSelection, QItemSelectionRange, QModelIndex, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView, QTreeView

from ..core.pace import give_way
from ..core.tasks import CancelToken
from .columns import Titles, sort_spec, sorted_by

AT_ONCE = 4000                               # rows the window's thread puts in order itself: 10 ms
STEP = 4000                                  # rows looked at between two turns for the other threads
_Go = QAbstractItemView.CursorAction


class LongList(Titles, QAbstractTableModel):
    """What there is, is numbered from 0 as it comes. A subclass says how many there are, which of them are wanted, what
    they are sorted by, and calls ``arrange`` when something of that is new."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._shown: Optional[List[int]] = None      # row -> the number of what it shows; None: all, as they come
        self._count = 0
        self._sort: Optional[tuple] = None
        self._arranging: Optional[CancelToken] = None                # a thread is putting them in order
        self.took = 0.0                              # seconds, the last time

    # -- for the subclass ------------------------------------------------------------------------
    def size(self) -> int:
        raise NotImplementedError

    def wanted(self) -> Optional[Callable[[int], bool]]:
        """None: all of them."""

    def key(self, number: int, column: int):
        """See columns.sorted_by. (Asked by a thread as well.)"""
        raise NotImplementedError

    # -- which, and in what order ----------------------------------------------------------------
    def arrange(self, another: bool = False) -> None:
        """``another``: it is another list than before."""
        if self._arranging is not None:
            self._arranging.cancel()
            self._arranging = None
        count, wanted, spec, began = self.size(), self.wanted(), self._sort, time.monotonic()
        if wanted is None and spec is None:
            self._show(None, count, another)
        elif count <= AT_ONCE:
            self._show(self._in_order(count, wanted, spec, lambda: None), 0, another)
            self.took = time.monotonic() - began
        else:
            if another:
                self._show([], 0, True)
            self._arranging = token = CancelToken()

            def done(shown: List[int]) -> None:
                self._arranging, self.took = None, time.monotonic() - began
                self._show(shown, 0, False)
            self.ctx.runner.submit(lambda: self._in_order(count, wanted, spec, token.check), pool="misc", token=token, on_done=done)

    def _in_order(self, count: int, wanted, spec, check: Callable[[], None]) -> List[int]:
        shown: Sequence[int] = range(count)
        if wanted is not None:
            shown = []
            for start in range(0, count, STEP):
                check()
                shown += [n for n in range(start, min(count, start + STEP)) if wanted(n)]
                give_way()
        return sorted_by(shown, self.key, spec, check)

    def _show(self, shown: Optional[List[int]], count: int, another: bool) -> None:
        before, had = self._shown, self._count
        count = count if shown is None else len(shown)
        if another or count < had or (before is None) != (shown is None) or shown is not None and shown[:had] != before:
            self.beginResetModel()
            self._shown, self._count = shown, count
            self.endResetModel()
        elif count > had:                            # (more of them at the end: the list stays where it is scrolled to)
            self.beginInsertRows(QModelIndex(), had, count - 1)
            self._shown, self._count = shown, count
            self.endInsertRows()

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        self._sort = sort_spec(column, order)
        self.arrange()

    def number(self, row: int) -> int:
        """Of what a row shows; -1: there is no such row."""
        return -1 if not 0 <= row < self._count else row if self._shown is None else self._shown[row]

    # -- a table ---------------------------------------------------------------------------------
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else self._count


def first_chosen(selection: QItemSelection) -> QModelIndex:
    """The first cell in it that can be selected (a group's heading can't)."""
    for block in selection:
        for row in range(block.top(), block.bottom() + 1):
            index = block.model().index(row, block.left(), block.parent())
            if index.flags() & Qt.ItemFlag.ItemIsSelectable:
                return index
    return QModelIndex()


class QuickSelection:
    """Mixed in before QTableView or QTreeView. While something like a screen reader is listening (on Windows, a touch
    keyboard is enough), these tell it of the first cell selected - and list every cell of the selection to find that one:
    over a second for "select all" with 50,000 files."""

    def selectionChanged(self, selected: QItemSelection, deselected: QItemSelection) -> None:      # noqa: N802
        if QAccessible.isActive():
            first, first_not = first_chosen(selected), first_chosen(deselected)
            super().selectionChanged(QItemSelection(first, first), QItemSelection(first_not, first_not))
        QAbstractItemView.selectionChanged(self, selected, deselected)


class RowTable(QuickSelection, QTableView):
    ROOM = 6                                 # px a row is higher than its text

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        rows = self.verticalHeader()
        rows.hide()
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.fit_rows()

    def row_height(self) -> int:
        return self.fontMetrics().height() + self.ROOM

    def fit_rows(self) -> None:
        self.verticalHeader().setDefaultSectionSize(self.row_height())

    def changeEvent(self, event) -> None:              # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.fit_rows()

    def moveCursor(self, action, modifiers):           # noqa: N802
        """Home and End are the first and the last row (Qt: the ends of the row), Left and Right scroll."""
        if action in (_Go.MoveLeft, _Go.MoveRight):
            bar = self.horizontalScrollBar()
            bar.triggerAction(bar.SliderAction.SliderSingleStepSub if action == _Go.MoveLeft else bar.SliderAction.SliderSingleStepAdd)
            return self.currentIndex()
        if action in (_Go.MoveHome, _Go.MoveEnd):
            return self.model().index(0 if action == _Go.MoveHome else self.model().rowCount() - 1, max(0, self.currentIndex().column()))
        return super().moveCursor(action, modifiers)


class RowTree(QuickSelection, QTreeView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setUniformRowHeights(True)

    def selectAll(self) -> None:                       # noqa: N802
        select_all_rows(self)


# -- which rows -----------------------------------------------------------------------------------
def chosen_rows(view, pos) -> List[QModelIndex]:
    """What a right-click at ``pos`` is about: the selected rows, in their order, if it is on one of them, else the row
    under it. (Indexes, column 0.)"""
    here = view.indexAt(pos)
    if not here.isValid():
        return []
    here = here.siblingAtColumn(0)
    rows = selected_rows(view)
    return rows if here in rows else [here]


def selected_rows(view) -> List[QModelIndex]:
    """The selected rows of a list or tree, in their order (indexes, column 0). What Qt has for this looks every row up
    in every block of the selection: with 5,000 blocks that took a second."""
    model, blocks = view.model(), []
    for block in view.selectionModel().selection():
        parent = block.parent()
        blocks.append((_place(parent) + (block.top(),), block.bottom(), parent))
    blocks.sort(key=lambda block: block[0])
    rows = [model.index(row, 0, parent) for place, last, parent in blocks for row in range(place[-1], last + 1)]
    if any(parent.isValid() for _place_, _last, parent in blocks):       # (what is in a row comes before the next one)
        rows.sort(key=_place)
    return rows


def runs(rows: Iterable[int]) -> Iterator[Tuple[int, int]]:
    """Neighbouring rows put together: the first and the last of each run. (A selection is made of such blocks, and takes
    long with many of them.) ``rows``: in their order."""
    first = last = -2
    for row in rows:
        if row != last + 1:
            if last >= 0:
                yield first, last
            first = row
        last = row
    if last >= 0:
        yield first, last


def select_rows(table: QTableView, rows: Iterable[int]) -> None:
    """These and no others. ``rows``: in their order."""
    model, chosen = table.model(), QItemSelection()
    end = model.columnCount() - 1
    for first, last in runs(rows):
        chosen.append(QItemSelectionRange(model.index(first, 0), model.index(last, end)))
    # (Whole rows. Told so with SelectionFlag.Rows, Qt works each block out again: half a second for 9,000 of them.)
    selection = table.selectionModel()
    selection.select(chosen, selection.SelectionFlag.ClearAndSelect)


def select_all_rows(tree: QTreeView) -> None:
    """QTreeView.selectAll, for trees with very many open rows: a block for each parent, where Qt makes one for each run
    of neighbours and then compares every two of them (5,000 open rows took a second, now 30 ms)."""
    model, chosen = tree.model(), QItemSelection()
    last, todo = model.columnCount() - 1, [QModelIndex()]
    while todo:
        parent = todo.pop()
        count = model.rowCount(parent)
        if count:
            chosen.select(model.index(0, 0, parent), model.index(count - 1, last, parent))
            todo += [row for row in (model.index(n, 0, parent) for n in range(count)) if tree.isExpanded(row)]
    selection = tree.selectionModel()
    selection.select(chosen, selection.SelectionFlag.ClearAndSelect)


def _place(index: QModelIndex) -> tuple:
    """Where a row is in its list or tree, from the top."""
    place = []
    while index.isValid():
        place.append(index.row())
        index = index.parent()
    return tuple(reversed(place))


# -- drawing only what changed --------------------------------------------------------------------
def rows_on_show(table: QTableView) -> range:
    first, last = table.rowAt(0), table.rowAt(table.viewport().height() - 1)
    return range(0) if first < 0 else range(first, last + 1 if last >= 0 else table.model().rowCount())


def repaint_row(table: QTableView, row: int) -> None:
    if row >= 0:
        table.viewport().update(0, table.rowViewportPosition(row), table.viewport().width(), table.rowHeight(row))


class FreshRows:
    def __init__(self, table: QTableView, look: Callable[[int], object]) -> None:
        self._table, self._look = table, look
        self._seen: Dict[int, object] = {}

    def update(self) -> None:
        now = {row: self._look(row) for row in rows_on_show(self._table)}
        for row, says in now.items():
            if row not in self._seen or self._seen[row] != says:         # (not there: scrolled to since)
                repaint_row(self._table, row)
        self._seen = now
