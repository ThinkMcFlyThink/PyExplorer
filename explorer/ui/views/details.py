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

from typing import List

from PySide6.QtCore import QModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView, QTreeView

from ...core.events import Topics
from .base import _ACTIVE_I, _ENABLED_I, _SELECTED_I, CellRect, ViewBehaviour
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


class _ColumnsMixin:
    """Header behaviour shared by DetailsView and TreeView."""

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

    def columns(self) -> List[str]:
        return self.model().columns if self.model() is not None else []

    def apply_column_widths(self) -> None:
        widths = self.ctx.settings.get("view.columns", {})
        self._applying_widths = True
        for i, col in enumerate(self.columns()):
            self.column_header().setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
            self.setColumnWidth(i, int(widths.get(col, 120)))
        self.place_name()
        self._filler.fill()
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

    def configure_model(self, model) -> None:
        model.set_tree_enabled(False)
        model.thumbnail_size = 0
        model.shows_columns = True              # a Badges column, if shown, takes the badges off the icons
        self.connect_model(model.modelReset, self.apply_column_widths)
        self.apply_column_widths()

    def prepare_headings(self) -> None:
        self.clearSpans()
        columns = self.model().columnCount()
        for row in self.model().headings if columns > 1 else ():
            self.setSpan(row, 0, 1, columns)                # a heading takes the whole row

    def apply_zoom(self) -> None:
        super().apply_zoom()
        line = QFontMetrics(self.font()).height()
        self.verticalHeader().setDefaultSectionSize(max(self.icon_px + 6, line + 8) + self.extra_row_space())

    # -- drawing ------------------------------------------------------------------------
    # The rows are drawn here, all in one go, rather than by Qt calling the delegate once per
    # cell: each of those calls copies a style option into Python and draws a row panel through
    # the style sheet's style - more than the cell's own drawing. The cells look exactly as the
    # delegate draws them (FileDelegate.draw_cell, which this uses). Qt draws instead whenever
    # something here is unusual: the "system" theme, the drives view, a
    # column with a delegate of its own (Search's matching line).

    def _draws_rows(self) -> bool:
        delegate = self.itemDelegate()
        model = self.model()
        if model is None or not hasattr(delegate, "draw_cell") or self.ctx.theme.name == "system" \
                or self.host.path == "computer://":
            return False
        return not any(self.itemDelegateForColumn(c) is not None for c in range(model.columnCount()))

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
        columns = []
        for logical in range(header.count()):
            if header.isSectionHidden(logical):
                continue
            x, width = header.sectionViewportPosition(logical), header.sectionSize(logical)
            if x + width > clip.left() and x <= clip.right():
                columns.append((logical, x, width))
        if not columns:
            return
        span_left = min(x for _l, x, _w in columns)              # (columns can be in any order on screen)
        span_width = max(x + w for _l, x, w in columns) - span_left
        delegate = self.itemDelegate()
        palette = delegate._palette(self)
        hover_colour = palette[5]
        alternate = self.palette().alternateBase() if self.alternatingRowColors() else None
        selection = self.selectionModel()
        font, metrics, decoration = self.font(), self.fontMetrics(), self.iconSize().width()
        base_state = _ENABLED_I | (_ACTIVE_I if self.isActiveWindow() else 0)
        hover_row = self._hover_row
        headings = model.heading_rows
        for row in range(first, last + 1):
            y, height = vertical.sectionViewportPosition(row), vertical.sectionSize(row)
            if row in headings:
                delegate.draw_heading(self, painter, QRect(span_left, y, span_width, height), model.entry(model.index(row, 0)), row == hover_row)
                continue
            if alternate is not None and row % 2:
                painter.fillRect(QRect(span_left, y, span_width, height), alternate)
            if row == hover_row and not selection.isSelected(model.index(row, 0)):
                painter.fillRect(QRect(span_left, y, span_width, height), hover_colour)
            for logical, x, width in columns:
                rect = QRect(x, y, width, height)
                index = model.index(row, logical)
                state = base_state | (_SELECTED_I if selection.isSelected(index) else 0)
                if delegate.draw_cell(self, painter, rect, index, model, state, font, metrics, decoration,
                                      lambda rect=rect: self.cell_option(rect)):
                    delegate.paint_extras(self, painter, CellRect(rect), index)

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


class TreeView(_ColumnsMixin, ViewBehaviour, QTreeView):
    ZOOM_SIZES = [16, 20, 24, 32, 48, 64]
    mode = "tree"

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
        self.setIndentation(18)
        self.setTreePosition(0)                  # the arrows go with Name (column 0), wherever it is shown
        self.setup_columns()
        self._expanded = set()
        self.expanded.connect(self._on_expanded)
        self.collapsed.connect(self._on_collapsed)

    def column_header(self) -> QHeaderView:
        return self.header()

    def configure_model(self, model) -> None:
        model.thumbnail_size = 0
        model.shows_columns = True
        model.set_tree_enabled(True)
        self.connect_model(model.modelReset, self.apply_column_widths)
        self.connect_model(model.rowsInserted, self._on_rows_inserted)
        self.apply_column_widths()

    def apply_zoom(self) -> None:
        super().apply_zoom()
        self.doItemsLayout()

    def prepare_headings(self) -> None:
        for row in self.model().headings:
            self.setFirstColumnSpanned(row, QModelIndex(), True)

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

    def reset_tree(self) -> None:
        """The tab navigated elsewhere."""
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
