"""
Grid views built on QListView:

* IconView - big icons (and thumbnails: ui/thumbnails/) with the name underneath.
* ListView - small icon + name, across and then down, or down and then across (Settings -> Views -> List view).

Ctrl + mouse wheel changes the icon size (see base.ViewBehaviour). Where the items are, and drawing them: list_items.py.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle

from ...core.grid import Grid
from .base import ViewBehaviour
from .list_items import ListItems


class _GridBase(ListItems, ViewBehaviour, QListView):
    GAP = 4                          # pixels left free between neighbouring items, so selections never touch
    INSET = 0                        # ...of these, how many are left of an item

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        QListView.__init__(self, parent)
        self.setup_behaviour(ctx, host, zoom)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(True)
        self.setSelectionRectVisible(False)         # (our own drag box: drag_box.py)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def cell_size(self) -> QSize:
        """What each item takes up, the gap after it included. (Names that don't fit are shortened with "…".)"""
        raise NotImplementedError

    def apply_zoom(self) -> None:
        super().apply_zoom()
        self._cell = self.cell_size()
        self.doItemsLayout()

    def heading_height(self) -> int:
        return QFontMetrics(self.font()).height() + 14

    def make_grid(self) -> Grid:
        """As many in a line as fit beside the scroll bar - also when there is none, or a file more could change them all.
        Under headings, each group begins a new line."""
        cell, down, view, style = self._cell, self.flow() == QListView.Flow.TopToBottom, self.maximumViewportSize(), self.style()
        bar = 0 if style.styleHint(QStyle.StyleHint.SH_ScrollBar_Transient, None, self) else \
            style.pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self.horizontalScrollBar() if down else self.verticalScrollBar())
        room = max(cell.height(), view.height() - bar - 1) if down else max(cell.width(), view.width() - bar - 1)
        model = self.model()
        return Grid(model.rowCount(), room, (cell.width(), cell.height()), (cell.width() - self.GAP, cell.height() - self.GAP // 2),
                    self.INSET, down, model.headings, self.heading_height())


class IconView(_GridBase):
    ZOOM_SIZES = [32, 48, 64, 80, 96, 128, 160, 192, 256]
    mode = "icons"
    INSET = 2
    THUMBNAILS_FROM = "thumbnails.from_icons"       # (bigger than in the others: a small icon's own picture says more)
    ITEM_LEFT = None                 # (centred in their cells, the icons are right of a heading's arrow already)

    def __init__(self, ctx, host, zoom: int = 2, parent=None) -> None:
        super().__init__(ctx, host, zoom, parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.apply_zoom()

    def cell_size(self) -> QSize:
        line, icon, get = QFontMetrics(self.font()).lineSpacing(), self.icon_px, self.ctx.settings.get
        space, lines = int(get("view.icon_space", 28)), int(get("view.icon_name_lines", 2))
        return QSize(max(icon, 72) + space, icon + 14 + lines * line + 6)       # (72: room for some of the name under a small one)


class ListView(_GridBase):
    ZOOM_SIZES = [16, 20, 24, 32, 40]
    mode = "list"
    indents_whole_item = True        # (under a heading every item moves right, its highlight with it)

    def __init__(self, ctx, host, zoom: int = 1, parent=None) -> None:
        super().__init__(ctx, host, zoom, parent)
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.apply_zoom()

    def apply_zoom(self) -> None:
        self.apply_flow()
        super().apply_zoom()

    def apply_flow(self) -> None:
        """view.list_flow: "across" (then down; it scrolls up and down) or "down" (then across; it scrolls sideways,
        as Windows Explorer's List does). Under headings the items always go across: a group is a band of lines."""
        grouped = self.model() is not None and bool(self.model().headings)
        down = self.ctx.settings.get("view.list_flow", "across") == "down" and not grouped
        flow = QListView.Flow.TopToBottom if down else QListView.Flow.LeftToRight
        if self.flow() != flow:
            self.setFlow(flow)

    def prepare_headings(self) -> None:
        self.apply_flow()

    def cell_size(self) -> QSize:
        width = int(self.ctx.settings.get("view.list_cell_width", 240))
        return QSize(width, self.row_height())
