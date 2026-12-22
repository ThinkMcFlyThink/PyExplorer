"""
Columns - one way to arrange the columns of every list in PyExplorer.

    drag a header        moves its column - any column, Name too
    right-click a header the columns, to tick (shown or not) and drag into order (ColumnsPopup)
    drag a header's edge resizes its column - every column; one of them (the list says which, else the
                         last) takes the room left when the list is resized (FillColumn)
    click a header       sorts by that column; again, the other way (sort_key: numbers, sizes, percentages
                         and dates in their order, names naturally; a list can give exact keys, SORT_ROLE)
    ...and the list remembers its columns: order, shown, widths.

The pieces:

    Column            one column as the list of columns shows it: id, title, shown, fixed (always shown)
    ColumnChecklist   the columns, ticked if shown; drag a row up or down to move its column
    ColumnsPopup      what a right-click on a header opens: that list, applied as you go
    prepare_header()  what every list's header gets: movable sections, the right-click, bold
                      titles and the scroll bar below the header (views/header.py)
    ColumnManager     all of it for a list whose model has a fixed set of columns (the
                      utilities: Disk usage, History, Activity, Rename, Transfers, Compress):
                      sections are moved and hidden in the header, the model never changes.
                      Saved per list in the settings, under "lists.<key>".
    manage_columns()  sets a list up with a ColumnManager (and has its cells drawn the quick way: views/cells.py)

The file views (Details / Tree) choose their columns in the MODEL (one set for every view,
"view.visible_columns"); they use the same list, popup and header set-up through
views/details.py's FileViewColumns. Anything with columns to arrange only has to answer
``entries()`` (the columns, in order) and ``apply(shown, order)``.

The rows of the list are dragged here with the mouse, not with Qt's drag and drop: that runs a
loop of its own, which a pop-up (it closes when the mouse "leaves" it) doesn't survive everywhere.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set

from PySide6.QtCore import QAbstractItemModel, QEvent, QModelIndex, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHeaderView, QLabel, QListWidget, QListWidgetItem,
                               QStyledItemDelegate, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from ..core.sorting import in_steps, natural_key

from .views.cells import LEFT_MIDDLE, RIGHT_MIDDLE, CellDelegate
from .views.header import column_header, match_file_view_header, own_selection

# A cell's exact sort key, when its text isn't enough (a date written "Today 13:59"): any list can set it.
SORT_ROLE = Qt.ItemDataRole.UserRole + 90
# Set (True, column 0) on a QTreeWidget row whose children keep their order whatever the sort (copies A, B, C).
KEEP_ORDER_ROLE = Qt.ItemDataRole.UserRole + 91
_UNITS = {"b": 1, "bytes": 1, "byte": 1, "kb": 1 << 10, "mb": 1 << 20, "gb": 1 << 30, "tb": 1 << 40, "%": 1}
_NUMBER = re.compile(r"^[^\w]*?(-?\d[\d,]*(?:\.\d+)?)\s*(bytes|byte|[kmgt]?b|%)?(?![\w:-])", re.IGNORECASE)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
EMPTY = (3, 0, "")                               # how a cell with nothing in it sorts: last


def sort_key(value) -> tuple:
    """How a cell sorts: numbers by value - "1.2 MB" (and KB, GB...), "1,286 of 1,840", "98.9 %" -
    ISO dates in order, other text naturally ("file 9" before "file 10"), empty cells last."""
    if value is None or value == "":
        return EMPTY
    if type(value) is tuple:                     # (a key already: as_it_is)
        return value
    if isinstance(value, (int, float)):
        return (0, float(value), "")
    text = str(value).strip()
    if _DATE.match(text):
        return (1, 0, text)
    m = _NUMBER.match(text)
    if m:
        number = float(m.group(1).replace(",", ""))
        return (0, number * _UNITS.get((m.group(2) or "").lower(), 1), natural_key(text))
    return (2, 0, natural_key(text))


def as_it_is(text: str) -> tuple:
    """The key of a text that is no name, no number and no date (a checksum)."""
    return (2, 0, text) if text else EMPTY


@dataclass
class Column:
    id: str
    title: str
    shown: bool = True
    fixed: bool = False             # always shown (Name) - it can still be moved


# ----------------------------------------------------------------------------------- the list
def _grip_icon(colour: QColor) -> QIcon:
    """Six dots: "this row can be dragged"."""
    pixmap = QPixmap(QSize(12, 16))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour)
    for x in (3, 8):
        for y in (4, 8, 12):
            painter.drawEllipse(QPoint(x, y), 1, 1)
    painter.end()
    return QIcon(pixmap)


class ColumnChecklist(QListWidget):
    """The columns in their order, each ticked if shown. Any row can be dragged; fixed columns
    (Name) can't be unticked."""
    changed = Signal(list)          # the shown columns' ids, in order

    def __init__(self, ctx=None, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("ColumnChecklist")
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self._press: Optional[QPoint] = None
        self._dragged: Optional[QListWidgetItem] = None
        self._filling = False
        self.itemChanged.connect(self._on_item_changed)

    # -- value ---------------------------------------------------------------------
    def set_columns(self, columns: Iterable[Column]) -> None:
        columns = list(columns)
        colour = QColor(self.palette().color(self.foregroundRole()))
        colour.setAlphaF(0.45)
        grip = _grip_icon(colour)
        self._filling = True
        self.clear()
        for col in columns:
            item = QListWidgetItem(grip, col.title, self)
            item.setData(Qt.ItemDataRole.UserRole, col.id)
            if col.fixed:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked)
                item.setToolTip(f"The {col.title} column is always shown; drag the row up or down to move it")
            else:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if col.shown else Qt.CheckState.Unchecked)
                item.setToolTip("Tick to show this column; drag the row up or down to move it")
        self._filling = False
        rows = sum(self.sizeHintForRow(r) for r in range(self.count())) + self.spacing() * 2 * self.count()
        self.setFixedHeight(rows + 2 * self.frameWidth() + 4)

    def value(self) -> List[str]:
        """The shown columns' ids, in order."""
        return [self.item(r).data(Qt.ItemDataRole.UserRole) for r in range(self.count())
                if self.item(r).checkState() == Qt.CheckState.Checked]

    def order(self) -> List[str]:
        """Every column's id, in order (shown or not)."""
        return [self.item(r).data(Qt.ItemDataRole.UserRole) for r in range(self.count())]

    def _on_item_changed(self, _item) -> None:
        if not self._filling:
            self.changed.emit(self.value())

    # -- dragging a row -----------------------------------------------------------------
    def move_row(self, src: int, dst: int) -> None:
        """Move row ``src`` to ``dst``."""
        dst = max(0, min(dst, self.count() - 1))
        if src == dst:
            return
        self._filling = True
        item = self.takeItem(src)
        self.insertItem(dst, item)
        self._filling = False

    def mousePressEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            self._press = event.position().toPoint()
            self._dragged = item
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._dragged is None:
            item = self.itemAt(pos)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if item is not None
                                      else Qt.CursorShape.ArrowCursor)
            super().mouseMoveEvent(event)
            return
        if self._press is not None and (pos - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None                                       # now it is a drag: follow the mouse
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        target = self.itemAt(QPoint(4, pos.y()))
        row = self.row(target) if target is not None else (self.count() - 1 if pos.y() > 0 else 0)
        src = self.row(self._dragged)
        if row != src:
            self.move_row(src, row)

    def mouseReleaseEvent(self, event) -> None:
        dragged, was_click = self._dragged, self._press is not None
        self._dragged = self._press = None
        if dragged is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if was_click:                                            # a click anywhere on a row ticks it, as in a menu
            if self.itemAt(event.position().toPoint()) is dragged and \
                    dragged.flags() & Qt.ItemFlag.ItemIsUserCheckable:      # (an always-shown column stays ticked)
                checked = dragged.checkState() == Qt.CheckState.Checked
                dragged.setCheckState(Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked)
            return
        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)    # the end of a drag
        self.changed.emit(self.value())


class ColumnsPopup(QFrame):
    """Right-click on a column header: the columns to tick and drag, applied as you go.
    ``columns`` is anything with entries() -> [Column] and apply(shown, order)."""

    def __init__(self, columns, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.columns = columns
        self.setObjectName("ColumnsPopup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(QLabel("Columns - tick to show, drag to move", self, objectName="Dim"))
        self.list = ColumnChecklist(None, self)
        self.list.set_columns(columns.entries())
        self.list.changed.connect(lambda shown: columns.apply(shown, self.list.order()))
        layout.addWidget(self.list)
        self.setMinimumWidth(240)

    def show_at(self, global_pos: QPoint) -> None:
        self.adjustSize()
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(global_pos.x(), area.right() - self.width())
        y = min(global_pos.y(), area.bottom() - self.height())
        self.move(max(area.left(), x), max(area.top(), y))
        self.show()


def open_columns_popup(view: QAbstractItemView, columns, pos: QPoint) -> ColumnsPopup:
    """The popup for ``columns``, under the mouse on ``view``'s header."""
    popup = ColumnsPopup(columns, view)
    popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    popup.show_at(column_header(view).mapToGlobal(pos))
    return popup


# ----------------------------------------------------------------------------------- headers
def prepare_header(view: QAbstractItemView, columns: Callable[[], object]) -> QHeaderView:
    """What every list's header gets: every section can be dragged (the first too), a right-click
    opens the columns popup for ``columns()``, the titles are bold and the scroll bar starts below
    the header (views/header.py)."""
    header = column_header(view)
    header.setSectionsMovable(True)
    header.setFirstSectionMovable(True)
    own_selection(view)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.customContextMenuRequested.connect(lambda pos: open_columns_popup(view, columns(), pos))
    view._header_cap = match_file_view_header(view)
    return header


def last_shown(header: QHeaderView) -> int:
    """The logical index of the right-most column on show (-1: none)."""
    for visual in range(header.count() - 1, -1, -1):
        logical = header.logicalIndex(visual)
        if not header.isSectionHidden(logical):
            return logical
    return -1


class FillColumn(QObject):
    """One column takes the room left in the list whenever the list changes width - while every
    column, that one too, stays resizable by hand (Qt's "stretch" modes can't be resized). Used by
    every list: the ColumnManager lists and the file views."""

    MIN = 60

    def __init__(self, view: QAbstractItemView, column: Optional[Callable[[], int]] = None) -> None:
        super().__init__(view)
        self.view = view
        self.header = column_header(view)
        self.column = column or (lambda: last_shown(self.header))
        self.header.setStretchLastSection(False)
        self.header.installEventFilter(self)                 # (as wide as what is below it, which gets many more events)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Resize:               # (the list is about to be drawn at its new size. Were Qt told
            quiet = self.header.blockSignals(True)           # of the column's, it would draw all of it a second time)
            self.fill()
            self.header.blockSignals(quiet)
        return False

    def fill(self) -> None:
        h = self.header
        col = self.column()
        if col is None or not 0 <= col < h.count() or h.isSectionHidden(col):
            return
        if h.sectionResizeMode(col) != QHeaderView.ResizeMode.Interactive:
            h.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        others = sum(h.sectionSize(i) for i in range(h.count()) if i != col and not h.isSectionHidden(i))
        room = self.view.viewport().width() - others
        h.resizeSection(col, max(self.MIN, room))


class ColumnManager(QObject):
    """A list's columns arranged in its header (see the module docstring).

    ``key``     where they are remembered: settings "lists.<key>"
    ``fixed``   how many columns at the start are always shown (they can still be moved)
    ``widths``  {column: width} to start with; ``stretch``: the column that takes the room left
                (FillColumn; None: the last one on show). Every column can be resized.
    ``keep_sort``  False: the order isn't remembered (lists that show one set of rows together, as Sync)
    """
    saved = Signal()                              # they were changed by hand, and are remembered

    def __init__(self, view: QAbstractItemView, ctx, key: str, fixed: int = 1,
                 widths: Optional[Dict[int, int]] = None, stretch: Optional[int] = None, keep_sort: bool = True) -> None:
        super().__init__(view)
        self._keep_sort = keep_sort
        self.view, self.ctx, self.key = view, ctx, f"lists.{key}"
        self.fixed = fixed
        self.stretch = stretch
        self.header = header = prepare_header(view, lambda: self)
        view.setFrameShape(QFrame.Shape.NoFrame)                 # (here, not in the theme: see ui/theme.py, fast scrolling)
        if type(view.itemDelegate()) is QStyledItemDelegate:     # (Qt's own: the list has none that is special)
            view.setItemDelegate(CellDelegate(view, ctx))
        self._unavailable: Set[int] = set()       # hidden by the list itself (nothing to show in them)
        self._hidden: Set[str] = set()            # hidden by you
        self._busy = False
        self._save_timer = QTimer(self, singleShot=True, interval=400, timeout=self.save)
        self.filler = FillColumn(view, self._fill_column)
        self._sort: Optional[tuple] = None        # (column id, Qt.SortOrder) - by a click on a header
        self._sorting = False
        self._resort_timer = QTimer(self, singleShot=True, interval=0, timeout=self.apply_sort)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self._lay_out(widths, stretch)
        self.restore()
        header.sectionMoved.connect(self._on_moved)
        header.sectionResized.connect(self._on_resized)     # (a method: disconnected when this goes)
        header.sectionClicked.connect(self._on_clicked)
        if isinstance(view, QTreeWidget):                    # (filled again later: sorted again)
            view.model().rowsInserted.connect(self._on_rows_inserted)

    def _fill_column(self) -> int:
        if self.stretch is not None and not self.header.isSectionHidden(self.stretch):
            return self.stretch
        return last_shown(self.header)

    def _lay_out(self, widths: Optional[Dict[int, int]], stretch: Optional[int]) -> None:
        header = self.header
        self.stretch = stretch if stretch is None or stretch < header.count() else None
        header.setStretchLastSection(False)
        for logical in range(header.count()):              # every column can be resized by hand
            header.setSectionResizeMode(logical, QHeaderView.ResizeMode.Interactive)
        for logical, width in (widths or {}).items():
            if logical < header.count():
                header.resizeSection(logical, width)

    def columns_changed(self, widths: Optional[Dict[int, int]] = None, stretch: Optional[int] = None) -> None:
        """The list's model now has other columns (the Merge table: one per copy). Lay them out
        afresh and put back what was remembered for them."""
        self._unavailable.clear()
        self._lay_out(widths, stretch)
        self.restore()

    def _on_resized(self, *_) -> None:
        if not self._busy:
            self._save_timer.start()

    # -- the columns --------------------------------------------------------------
    def _count(self) -> int:
        return self.header.count()

    def column_id(self, logical: int) -> str:
        title = self.title(logical)
        return title.lower() if title else f"#{logical}"

    def title(self, logical: int) -> str:
        model = self.view.model()
        title = model.headerData(logical, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) if model else None
        return str(title or "").strip()

    def _logical(self, column: str) -> int:
        return next((i for i in range(self._count()) if self.column_id(i) == column), -1)

    def entries(self) -> List[Column]:
        """The columns you can arrange, in their order (untitled ones - a status mark - and
        those the list has hidden itself aren't among them)."""
        out = []
        for visual in range(self._count()):
            logical = self.header.logicalIndex(visual)
            if logical in self._unavailable or not self.title(logical):
                continue
            out.append(Column(self.column_id(logical), self.title(logical),
                              not self.header.isSectionHidden(logical), logical < self.fixed))
        return out

    def _arrange(self, order: List[str]) -> None:
        """Put the columns you can arrange in ``order`` (ids); untitled columns and those the
        list hides itself keep their places, and columns ``order`` doesn't name follow in theirs."""
        header = self.header
        visual = [header.logicalIndex(v) for v in range(self._count())]
        movable = [lg for lg in visual if self.title(lg) and lg not in self._unavailable]
        wanted = []
        for column in order:
            logical = self._logical(column)
            if logical in movable and logical not in wanted:
                wanted.append(logical)
        wanted += [lg for lg in movable if lg not in wanted]
        slots = [v for v, lg in enumerate(visual) if lg in movable]
        target = list(visual)
        for slot, logical in zip(slots, wanted):
            target[slot] = logical
        for v, logical in enumerate(target):
            if header.visualIndex(logical) != v:
                header.moveSection(header.visualIndex(logical), v)

    def apply(self, shown: List[str], order: List[str]) -> None:
        """The popup changed: columns in ``order``, those in ``shown`` shown."""
        self._busy = True
        try:
            self._arrange(order)
            self._hidden = {c for c in order if c not in shown and self._logical(c) >= self.fixed}
            self._show_hide()
        finally:
            self._busy = False
        self.filler.fill()
        self.save()

    def set_available(self, logical: int, available: bool) -> None:
        """The list itself hides a column with nothing to show (Disk usage's "Allocated" when
        the size on disk isn't known), or shows it again - unless you have hidden it."""
        if available:
            self._unavailable.discard(logical)
        else:
            self._unavailable.add(logical)
        self._show_hide()
        self.filler.fill()

    def _show_hide(self) -> None:
        for logical in range(self._count()):
            hide = logical in self._unavailable or (logical >= self.fixed and self.column_id(logical) in self._hidden)
            if self.header.isSectionHidden(logical) != hide:
                self.header.setSectionHidden(logical, hide)

    # -- sorting: a click on a header -----------------------------------------------------
    def _on_clicked(self, logical: int) -> None:
        if not self.title(logical):
            return
        column = self.column_id(logical)
        ascending = Qt.SortOrder.AscendingOrder
        order = Qt.SortOrder.DescendingOrder if self._sort == (column, ascending) else ascending
        self._sort = (column, order)
        self.apply_sort()
        self.save()

    def apply_sort(self) -> None:
        """Sort the list as last asked (header click): a QTreeWidget here, item by item (children within
        their parents); a model that can sort (its sort()) by itself."""
        if self._sort is None or self._sorting:
            return
        logical = self._logical(self._sort[0])
        if logical < 0:
            return
        order = self._sort[1]
        self.header.setSortIndicator(logical, order)
        self._sorting = True
        try:
            if isinstance(self.view, QTreeWidget):
                sort_tree_widget(self.view, logical, order)
            else:
                model = self.view.model()
                if model is not None and type(model).sort is not QAbstractItemModel.sort:
                    model.sort(logical, order)
        finally:
            self._sorting = False
        self._resort_timer.stop()

    def forget_sort(self) -> None:
        self._sort = None
        self.header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)

    def _on_rows_inserted(self, *_a) -> None:
        if self._sort is not None and not self._sorting:
            self._resort_timer.start()

    # -- dragging a header ------------------------------------------------------------
    def _on_moved(self, *_) -> None:
        if not self._busy:
            self.filler.fill()                    # (another column may be the last now)
            self.save()

    # -- remembering ------------------------------------------------------------------
    def save(self) -> None:
        header = self.header
        order = [self.column_id(header.logicalIndex(v)) for v in range(self._count())]
        filled = self._fill_column()
        widths = {}
        for logical in range(self._count()):
            if header.isSectionHidden(logical) or logical == filled:
                continue                          # (it fills the room left: its width isn't yours)
            widths[self.column_id(logical)] = header.sectionSize(logical)
        saved = dict(self.ctx.settings.get(self.key, {}) or {})
        saved_widths = dict(saved.get("widths", {}))
        saved_widths.update(widths)
        state = {"order": order, "hidden": sorted(self._hidden), "widths": saved_widths}
        if self._sort is not None and self._keep_sort:
            state["sort"] = [self._sort[0], 1 if self._sort[1] == Qt.SortOrder.DescendingOrder else 0]
        self.ctx.settings.set(self.key, state)
        self.saved.emit()

    def restore(self) -> None:
        saved = self.ctx.settings.get(self.key, {}) or {}
        self._busy = True
        try:
            for column, width in (saved.get("widths") or {}).items():
                logical = self._logical(column)
                if logical >= 0:
                    self.header.resizeSection(logical, int(width))
            if saved.get("order"):
                self._arrange(list(saved["order"]))
            self._hidden = {c for c in saved.get("hidden") or [] if self._logical(c) >= self.fixed}
            self._show_hide()
        finally:
            self._busy = False
        self.filler.fill()
        sort = saved.get("sort")
        if sort and self._keep_sort and self._logical(sort[0]) >= 0:
            self._sort = (sort[0], Qt.SortOrder.DescendingOrder if sort[1] else Qt.SortOrder.AscendingOrder)
            self.apply_sort()


class Titles:
    """For the model of a list, mixed in before Qt's class: its columns are those in COLUMNS. The titles of those in RIGHT
    stand at the right, as the figures in them do."""
    COLUMNS: Sequence[str] = ()
    RIGHT: Sequence[int] = ()

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:                # noqa: N802
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):    # noqa: N802
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.COLUMNS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return RIGHT_MIDDLE if section in self.RIGHT else LEFT_MIDDLE
        return None


def sorted_by(items, cell: Callable[[object, int], object], spec: Optional[tuple], check: Callable[[], None] = lambda: None) -> list:
    """``items`` in the order a click on a header asked for - for models that sort their own rows.
    ``spec``: (column, descending) or None (as they are); ``cell(item, column)``: what the cell shows
    (or its exact key). Empty cells go last, either way. (In steps, for threads; ``check()`` may stop it.)"""
    items = list(items)
    if spec is None:
        return items
    column, descending = spec
    if descending:                               # (turned round before and after: those that are the same stay as they are)
        items.reverse()
    keys, items = in_steps(items, lambda item: sort_key(cell(item, column)), check)
    empty = bisect_left(keys, EMPTY)
    return items[:empty][::-1] + items[empty:][::-1] if descending else items


def sort_spec(column: int, order) -> tuple:
    return (column, order == Qt.SortOrder.DescendingOrder)


def rows_below(item: QTreeWidgetItem) -> List[QTreeWidgetItem]:
    """All rows in ``item``, and in those: a row comes before what is in it."""
    rows = [item.child(i) for i in range(item.childCount())]
    for row in rows:                               # (it grows meanwhile)
        rows += [row.child(i) for i in range(row.childCount())]
    return rows


def sort_tree_widget(tree: QTreeWidget, column: int, order) -> None:
    """Sort a QTreeWidget by ``column`` (sort_key of each cell, or its SORT_ROLE): the top rows, and
    each row's children among themselves. Open rows stay open, the current row stays current."""
    current, top = tree.currentItem(), tree.invisibleRootItem()
    rows = rows_below(top)
    opened = [row for row in rows if row.isExpanded()]

    def cell(item: QTreeWidgetItem, column: int):
        value = item.data(column, SORT_ROLE)
        return value if value is not None else item.text(column)

    for item in (top, *rows):
        if item.childCount() > 1 and not item.data(0, KEEP_ORDER_ROLE):     # (else what is in it keeps its order)
            item.addChildren(sorted_by(item.takeChildren(), cell, sort_spec(column, order)))
    for item in opened:
        item.setExpanded(True)
    if current is not None:
        tree.setCurrentItem(current)


def manage_columns(view: QAbstractItemView, ctx, key: str, fixed: int = 1,
                   widths: Optional[Dict[int, int]] = None, stretch: Optional[int] = None,
                   keep_sort: bool = True) -> ColumnManager:
    """Drag to move, right-click to choose, widths and all remembered: see ColumnManager.
    Call it once the list has its columns (setHeaderLabels / setModel)."""
    return ColumnManager(view, ctx, key, fixed, widths, stretch, keep_sort)
