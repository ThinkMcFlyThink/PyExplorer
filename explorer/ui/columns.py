"""
Columns - one way to arrange the columns of every list in PyExplorer.

    drag a header        moves its column (the first columns of a list can be fixed in place)
    right-click a header the columns, to tick (shown or not) and drag into order (ColumnsPopup)
    drag a header's edge resizes its column
    ...and the list remembers its columns: order, shown, widths.

The pieces:

    Column            one column as the list of columns shows it: id, title, shown, fixed
    ColumnChecklist   the columns, ticked if shown; drag a row up or down to move its column
    ColumnsPopup      what a right-click on a header opens: that list, applied as you go
    prepare_header()  what every list's header gets: movable sections, the right-click, bold
                      titles and the scroll bar below the header (views/header.py)
    ColumnManager     all of it for a list whose model has a fixed set of columns (the
                      utilities: Disk usage, History, Activity, Rename, Transfers, Compress):
                      sections are moved and hidden in the header, the model never changes.
                      Saved per list in the settings, under "lists.<key>".
    manage_columns()  sets a list up with a ColumnManager

The file views (Details / Tree) choose their columns in the MODEL (one set for every view,
"view.visible_columns"); they use the same list, popup and header set-up through
views/details.py's FileViewColumns. Anything with columns to arrange only has to answer
``entries()`` (the columns, in order) and ``apply(shown, order)``.

The rows of the list are dragged here with the mouse, not with Qt's drag and drop: that runs a
loop of its own, which a pop-up (it closes when the mouse "leaves" it) doesn't survive everywhere.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Set

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHeaderView, QLabel, QListWidget,
                               QListWidgetItem, QVBoxLayout)

from .views.header import column_header, match_file_view_header


@dataclass
class Column:
    id: str
    title: str
    shown: bool = True
    fixed: bool = False             # stays where it is, always shown (Name)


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
    """The columns in their order, each ticked if shown. Fixed columns lead, always shown."""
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
        self._fixed = 0                                          # rows at the top that stay put
        self.itemChanged.connect(self._on_item_changed)

    # -- value ---------------------------------------------------------------------
    def set_columns(self, columns: Iterable[Column]) -> None:
        columns = list(columns)
        columns = [c for c in columns if c.fixed] + [c for c in columns if not c.fixed]
        colour = QColor(self.palette().color(self.foregroundRole()))
        colour.setAlphaF(0.45)
        grip = _grip_icon(colour)
        blank = QPixmap(QSize(12, 16))                           # (fixed rows line up with the others)
        blank.fill(Qt.GlobalColor.transparent)
        self._filling = True
        self.clear()
        self._fixed = sum(1 for c in columns if c.fixed)
        for col in columns:
            item = QListWidgetItem(QIcon(blank) if col.fixed else grip, col.title, self)
            item.setData(Qt.ItemDataRole.UserRole, col.id)
            if col.fixed:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked)
                item.setToolTip(f"The {col.title} column is always shown, where it is")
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
        """Move row ``src`` to ``dst`` (the fixed rows at the top stay where they are)."""
        dst = max(self._fixed, min(dst, self.count() - 1))
        if src < self._fixed or src == dst:
            return
        self._filling = True
        item = self.takeItem(src)
        self.insertItem(dst, item)
        self._filling = False

    def mousePressEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and item is not None and self.row(item) >= self._fixed:
            self._press = event.position().toPoint()
            self._dragged = item
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._dragged is None:
            item = self.itemAt(pos)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if item is not None and self.row(item) >= self._fixed
                                      else Qt.CursorShape.ArrowCursor)
            super().mouseMoveEvent(event)
            return
        if self._press is not None and (pos - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None                                       # now it is a drag: follow the mouse
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        target = self.itemAt(QPoint(4, pos.y()))
        row = self.row(target) if target is not None else (self.count() - 1 if pos.y() > 0 else self._fixed)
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
            if self.itemAt(event.position().toPoint()) is dragged:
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
def prepare_header(view: QAbstractItemView, columns: Callable[[], object], first_fixed: bool = True) -> QHeaderView:
    """What every list's header gets: its sections can be dragged (all but the first, if
    ``first_fixed``), a right-click opens the columns popup for ``columns()``, the titles are
    bold and the scroll bar starts below the header (views/header.py)."""
    header = column_header(view)
    header.setSectionsMovable(True)
    header.setFirstSectionMovable(not first_fixed)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.customContextMenuRequested.connect(lambda pos: open_columns_popup(view, columns(), pos))
    view._header_cap = match_file_view_header(view)
    return header


class ColumnManager(QObject):
    """A list's columns arranged in its header (see the module docstring).

    ``key``     where they are remembered: settings "lists.<key>"
    ``fixed``   how many columns at the start stay there and are always shown
    ``widths``  {column: width} to start with; ``stretch``: the column that takes the room left
    """

    def __init__(self, view: QAbstractItemView, ctx, key: str, fixed: int = 1,
                 widths: Optional[Dict[int, int]] = None, stretch: Optional[int] = None) -> None:
        super().__init__(view)
        self.view, self.ctx, self.key = view, ctx, f"lists.{key}"
        self.fixed = fixed
        self.stretch = stretch
        self.header = header = prepare_header(view, lambda: self, first_fixed=fixed > 0)
        self._unavailable: Set[int] = set()       # hidden by the list itself (nothing to show in them)
        self._hidden: Set[str] = set()            # hidden by you
        self._busy = False
        self._save_timer = QTimer(self, singleShot=True, interval=400, timeout=self.save)
        for logical, width in (widths or {}).items():
            header.setSectionResizeMode(logical, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(logical, width)
        if stretch is not None:
            header.setStretchLastSection(False)
            header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
        self.restore()
        header.sectionMoved.connect(self._on_moved)
        header.sectionResized.connect(lambda *_: None if self._busy else self._save_timer.start())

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

    def apply(self, shown: List[str], order: List[str]) -> None:
        """The popup changed: columns in ``order``, those in ``shown`` shown."""
        self._busy = True
        try:
            at = self.fixed
            for column in order:
                logical = self._logical(column)
                if logical < self.fixed:
                    continue
                while at < self._count() and (self.header.logicalIndex(at) < self.fixed or
                                              not self.title(self.header.logicalIndex(at)) or
                                              self.header.logicalIndex(at) in self._unavailable):
                    at += 1                       # (columns not in the list keep their places)
                if at >= self._count():
                    break
                self.header.moveSection(self.header.visualIndex(logical), at)
                at += 1
            self._hidden = {c for c in order if c not in shown and self._logical(c) >= self.fixed}
            self._show_hide()
        finally:
            self._busy = False
        self.save()

    def set_available(self, logical: int, available: bool) -> None:
        """The list itself hides a column with nothing to show (Disk usage's "Allocated" when
        the size on disk isn't known), or shows it again - unless you have hidden it."""
        if available:
            self._unavailable.discard(logical)
        else:
            self._unavailable.add(logical)
        self._show_hide()

    def _show_hide(self) -> None:
        for logical in range(self._count()):
            hide = logical in self._unavailable or (logical >= self.fixed and self.column_id(logical) in self._hidden)
            if self.header.isSectionHidden(logical) != hide:
                self.header.setSectionHidden(logical, hide)

    # -- dragging a header ------------------------------------------------------------
    def _on_moved(self, *_) -> None:
        if self._busy:
            return
        self._busy = True
        try:                                      # the fixed columns stay first, in their order
            for logical in range(self.fixed):
                if self.header.visualIndex(logical) != logical:
                    self.header.moveSection(self.header.visualIndex(logical), logical)
        finally:
            self._busy = False
        self.save()

    # -- remembering ------------------------------------------------------------------
    def save(self) -> None:
        header = self.header
        order = [self.column_id(header.logicalIndex(v)) for v in range(self._count())]
        last = max((v for v in range(self._count()) if not header.isSectionHidden(header.logicalIndex(v))), default=-1)
        widths = {}
        for logical in range(self._count()):
            if header.isSectionHidden(logical) or logical == self.stretch or \
                    header.sectionResizeMode(logical) != QHeaderView.ResizeMode.Interactive or \
                    (header.stretchLastSection() and header.visualIndex(logical) == last):
                continue                          # (stretched to fill: its width isn't yours)
            widths[self.column_id(logical)] = header.sectionSize(logical)
        saved = dict(self.ctx.settings.get(self.key, {}) or {})
        saved_widths = dict(saved.get("widths", {}))
        saved_widths.update(widths)
        self.ctx.settings.set(self.key, {"order": order, "hidden": sorted(self._hidden), "widths": saved_widths})

    def restore(self) -> None:
        saved = self.ctx.settings.get(self.key, {}) or {}
        self._busy = True
        try:
            for column, width in (saved.get("widths") or {}).items():
                logical = self._logical(column)
                if logical >= 0 and logical != self.stretch:
                    self.header.resizeSection(logical, int(width))
            at = self.fixed
            for column in saved.get("order") or []:
                logical = self._logical(column)
                if logical >= self.fixed:
                    self.header.moveSection(self.header.visualIndex(logical), min(at, self._count() - 1))
                    at += 1
            self._hidden = {c for c in saved.get("hidden") or [] if self._logical(c) >= self.fixed}
            self._show_hide()
        finally:
            self._busy = False


def manage_columns(view: QAbstractItemView, ctx, key: str, fixed: int = 1,
                   widths: Optional[Dict[int, int]] = None, stretch: Optional[int] = None) -> ColumnManager:
    """Drag to move, right-click to choose, widths and all remembered: see ColumnManager.
    Call it once the list has its columns (setHeaderLabels / setModel)."""
    return ColumnManager(view, ctx, key, fixed, widths, stretch)
