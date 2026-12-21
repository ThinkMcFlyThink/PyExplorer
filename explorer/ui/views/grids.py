"""
Grid views built on QListView:

* IconView - big icons (and image thumbnails) with the name underneath.
* ListView - small icon + name, across and then down, or down and then across (Settings -> Views).

Ctrl + mouse wheel changes the icon size (see base.ViewBehaviour).

Qt's grid has cells of one size, which leaves no room for the headings of a grouped folder
(core/grouping.py). So with groups there is no grid: Qt puts the items one after the other, and a
heading, as wide as the view, gets a line of its own. Where everything is then is worked out here
too (``_blocks``), for drawing: asking Qt for each item is too slow.
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle

from .base import ViewBehaviour


class _Block(NamedTuple):
    """A heading and the items under it, in content coordinates."""
    heading: int                                 # its row
    y: int
    first: int                                   # row of the first item
    count: int
    items_y: int


class _GridBase(ViewBehaviour, QListView):
    _grouped = False

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        QListView.__init__(self, parent)
        self.setup_behaviour(ctx, host, zoom)
        self.setUniformItemSizes(True)              # big speed-up for huge folders
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setSelectionRectVisible(False)         # (our own drag box: views/base.py)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        # Lay out huge folders in chunks between screen updates, so the window never freezes.
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(1000)

    def paintEvent(self, event) -> None:
        if self.draws_items():
            self.paint_items(event)               # every visible item in one go (views/base.py)
        else:
            super().paintEvent(event)

    def apply_zoom(self) -> None:
        super().apply_zoom()
        self._cell = self.cell_size()
        self._cached_blocks: Optional[tuple] = None
        self.setGridSize(QSize() if self._grouped else self._cell)
        self.configure_thumbnails()
        self.doItemsLayout()

    # -- groups ------------------------------------------------------------------------------
    def prepare_headings(self) -> None:
        self._cached_blocks = None
        grouped = bool(self.model().headings)
        if grouped != self._grouped:
            self._grouped = grouped
            self.setGridSize(QSize() if grouped else self._cell)
            self.setUniformItemSizes(not grouped)
            self.doItemsLayout()

    def heading_height(self) -> int:
        return QFontMetrics(self.font()).height() + 14

    def _line_width(self) -> int:
        """How wide a line is when Qt lays the items out: it always keeps the scroll bar's place free."""
        bar = 0 if self.style().styleHint(QStyle.StyleHint.SH_ScrollBar_Transient, None, self) else \
            self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self.verticalScrollBar())
        return max(self._cell.width(), self.maximumViewportSize().width() - bar - 1)

    def _blocks(self) -> tuple:
        """(items in a line, [_Block])"""
        model, width = self.model(), self._line_width()
        if self._cached_blocks is None or self._cached_blocks[0] != width:
            per_line, high, blocks, y = max(1, width // self._cell.width()), self.heading_height(), [], 0
            starts = list(model.headings) + [model.rowCount()]
            for row, following in zip(starts, starts[1:]):
                count = following - row - 1
                blocks.append(_Block(row, y, row + 1, count, y + high))
                y += high + -(-count // per_line) * self._cell.height()
            self._cached_blocks = (width, per_line, blocks)
        return self._cached_blocks[1:]

    def visible_items(self, clip: QRect) -> list:
        if not self._grouped:
            return super().visible_items(clip)
        per_line, blocks = self._blocks()
        wide, tall = self._cell.width(), self._cell.height()
        dx, dy = self.horizontalOffset(), self.verticalOffset()
        top, bottom = clip.top() + dy, clip.bottom() + dy
        out: List[tuple] = []
        for b in blocks:
            end = b.items_y + -(-b.count // per_line) * tall
            if end < top:
                continue
            if b.y > bottom:
                break
            if b.items_y > top:
                out.append((b.heading, QRect(-dx, b.y - dy, self._line_width(), b.items_y - b.y)))
            for line in range(max(0, (top - b.items_y) // tall), (bottom - b.items_y) // tall + 1):
                for n in range(line * per_line, min(b.count, (line + 1) * per_line)):
                    out.append((b.first + n, QRect(n % per_line * wide - dx, b.items_y + line * tall - dy, wide - self.GAP, tall - self.GAP // 2)))
        return out

    def moveCursor(self, action, modifiers):              # noqa: N802
        """Up and Down stay in their column when they step over a heading."""
        CA = QAbstractItemView.CursorAction
        current = self.currentIndex()
        if not self._grouped or action not in (CA.MoveUp, CA.MoveDown) or not current.isValid() or \
                self.heading_at(QListView.moveCursor(self, action, modifiers)) is None:
            return super().moveCursor(action, modifiers)
        per_line, blocks = self._blocks()
        here = next(i for i, b in enumerate(blocks) if b.first <= current.row() < b.first + b.count)
        column = (current.row() - blocks[here].first) % per_line
        for b in (reversed(blocks[:here]) if action == CA.MoveUp else blocks[here + 1:]):
            if b.count:
                line = (b.count - 1) // per_line if action == CA.MoveUp else 0
                return self.model().index(b.first + min(b.count - 1, line * per_line + column), 0)
        return current

    def configure_thumbnails(self) -> None:
        if self.model() is not None:
            self.model().thumbnail_size = 0

    def configure_model(self, model) -> None:
        model.set_tree_enabled(False)
        model.shows_columns = False             # no columns: badges go on the icons
        self.configure_thumbnails()

    def cell_size(self) -> QSize:
        raise NotImplementedError

    GAP = 4   # pixels left free between neighbouring items, so selections never touch

    def fixed_item_size(self, index=None) -> QSize:
        """Every item's size (see FileDelegate.sizeHint): its grid cell, minus a small gap.
        Names that don't fit are shortened with "…". (In groups: the whole cell; a heading: its line.)"""
        if self._grouped:
            return self._cell if index is None or index.row() not in self.model().heading_rows else \
                QSize(self._line_width(), self.heading_height())
        cell = self.gridSize()
        return QSize(max(16, cell.width() - self.GAP), max(16, cell.height() - self.GAP // 2))


class IconView(_GridBase):
    ZOOM_SIZES = [32, 48, 64, 80, 96, 128, 160, 192, 256]
    mode = "icons"

    def __init__(self, ctx, host, zoom: int = 2, parent=None) -> None:
        super().__init__(ctx, host, zoom, parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setSpacing(0)
        self.apply_zoom()

    def cell_size(self) -> QSize:
        line = QFontMetrics(self.font()).lineSpacing()
        icon = self.icon_px
        return QSize(max(icon + 28, 100), icon + 14 + 2 * line + 6)   # room for two lines of name

    def configure_thumbnails(self) -> None:
        if self.model() is not None:
            on = self.ctx.settings.get("view.thumbnails", True) and self.icon_px >= 48
            self.model().thumbnail_size = self.icon_px if on else 0


class ListView(_GridBase):
    ZOOM_SIZES = [16, 20, 24, 32, 40]
    mode = "list"

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        super().__init__(ctx, host, zoom, parent)
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.apply_zoom()

    def apply_zoom(self) -> None:
        self.apply_flow()
        super().apply_zoom()

    def apply_flow(self) -> None:
        """view.list_flow: "across" (then down; it scrolls up and down) or "down" (then across; it scrolls sideways,
        as Windows Explorer's List does). Under headings the items always go across: a group is a band of lines."""
        down = self.ctx.settings.get("view.list_flow", "across") == "down" and not self._grouped
        flow = QListView.Flow.TopToBottom if down else QListView.Flow.LeftToRight
        if self.flow() != flow:
            self.setFlow(flow)

    def prepare_headings(self) -> None:
        super().prepare_headings()
        self.apply_flow()

    def cell_size(self) -> QSize:
        width = int(self.ctx.settings.get("view.list_cell_width", 240))
        return QSize(width, self.row_height())
