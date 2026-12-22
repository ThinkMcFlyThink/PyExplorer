"""
The panes of a sync, side by side: the same row is the same file in every folder.

    Rows         the rows: those of a comparison (look.Compared) or of a sync that runs (live.Run)
    SideView     one folder's list (Name, Size, Modified: columns like everywhere else)
    Strip        between two of them: which way a file goes
    SidePane     a letter, the folder's address bar, and its list
    Sides        all of them in a splitter; they scroll, select, open and close folders together

A click on a version uses it in every folder; a click on an arrow leaves the file alone, and another
one undoes that. Double-click opens a file (and takes back what its first click chose). Anything that
is chosen goes through ``Sides.chosen``: the tab works it out and calls ``refresh``.

While a sync runs nothing can be chosen. The tab calls ``follow`` several times a second: rows that say
something else now are painted anew, only those, and the list goes along with the file that is copied - until
you scroll it away.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractTableModel, QItemSelectionModel, QModelIndex, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QSplitter, QToolButton,
                               QVBoxLayout, QWidget)

from ...core.fileinfo import FileEntry
from ...services.sync.compare import CHANGES as CHANGE_KINDS
from ...services.sync.compare import LEAVE, SAME, Comparison, Item
from ...services.sync.model import LETTERS, MOST
from ..breadcrumb import BreadcrumbBar
from ..columns import Titles, manage_columns, sort_spec
from ..elided_label import ElidedLabel
from ..table_rows import RowTable, repaint_row, rows_on_show, select_rows
from ..transfers.gauges import fill_row, phase_colours
from ..views.cells import CENTRE, LEFT_MIDDLE, RIGHT_MIDDLE, SELECTED_I, CellDelegate
from . import look
from .live import Run
from .look import NAME, SIZE, WHEN

INDENT, ARROW = 14, 14
STRIP = 38
THIN = 3                                                     # px: how far a folder is, along the bottom of its row
STEP = 0.18                                                  # seconds: the arrow of a file on its way moves on


class Rows:
    """The rows of every pane."""

    def __init__(self) -> None:
        self.found: Optional[Comparison] = None
        self.list: "look.Compared | Run | None" = None       # which rows there are, and what they say
        self.show = look.CHANGES
        self.closed: Set[str] = set()                        # folders that are closed, by their way
        self.items: list = []                                # Items of the comparison, or Lines of a run
        self._sort: look.Sort = None
        self._places: Optional[Dict[int, int]] = None

    def build(self) -> None:
        self.items = self.list.rows(self.show, self.closed, self._sort) if self.list is not None else []
        self._places = None

    def sort(self, side: int, spec: Optional[tuple]) -> None:
        self._sort = (side, spec) if spec is not None else None

    def row_of(self, line) -> int:
        """The row of a Line - or of the folder it is in, if that is closed."""
        if self._places is None:
            self._places = {id(item): row for row, item in enumerate(self.items)}
        while line is not None:
            row = self._places.get(id(line), -1)
            if row >= 0:
                return row
            line = line.up
        return -1


class SideModel(Titles, QAbstractTableModel):
    COLUMNS = ("Name", "Size", "Modified")
    RIGHT = (SIZE,)

    def __init__(self, sides: "Sides", number: int) -> None:
        super().__init__(sides)
        self.sides, self.number = sides, number

    def item(self, row: int):
        items = self.sides.rows.items
        return items[row] if 0 <= row < len(items) else None

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.sides.rows.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        item = self.item(index.row())
        if item is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.sides.rows.list.cell(item, self.number)[index.column()]      # (its first fields: as COLUMNS)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.sides.rows.list.tip(item, self.number)
        return None

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        self.sides.sort_by(self.number, sort_spec(column, order) if column >= 0 else None)


class _Cells(CellDelegate):
    """Paints a row of one pane as its Cell says (look.py)."""

    def paint(self, painter: QPainter, option, index) -> None:
        view, row, column, rect = self._view, index.row(), index.column(), option.rect
        sides, item = view.sides, view.model().item(row)
        if item is None:
            return
        cell, inks = view.cell(row, item), sides.inks
        if cell.fill:
            painter.fillRect(rect, inks[cell.fill])
        if cell.done != (0.0, 0.0) or cell.busy != (0.0, 0.0):
            self._progress(painter, rect, cell)
        if option.state.value & SELECTED_I:
            painter.fillRect(rect, sides.selected_ink)
        if row == view.over and sides.may_choose(item, view.number):
            painter.setPen(inks["accent"])
            if column == view.first_column():
                painter.drawLine(rect.topLeft(), rect.bottomLeft())
            painter.drawLine(rect.topLeft(), rect.topRight())
            painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if column == NAME:
            self._name(painter, rect, item, cell)
            return
        text = cell[column]
        if text:
            plain = cell.says and column == WHEN
            face = self.face(italic=cell.italic and not plain, struck=cell.struck and not plain)
            self.write(painter, rect.adjusted(6, 0, -6, 0), text, inks[cell.ink], face, RIGHT_MIDDLE if column == SIZE else LEFT_MIDDLE)

    def _progress(self, painter: QPainter, rect: QRect, cell: look.Cell) -> None:
        """Over the whole row, whichever column this is."""
        pal, width = self.ctx.theme.palette, self._view.viewport().width()
        painter.save()
        painter.setClipRect(rect)
        if cell.done != (0.0, 0.0):
            fill_row(painter, QRect(0, rect.top(), width, rect.height()), pal, *cell.done)
        for phase, part in zip(phase_colours(pal), cell.busy):
            painter.fillRect(QRect(0, rect.bottom() - THIN + 1, int(width * min(1.0, part)), THIN), QColor(phase.edge))
        painter.restore()

    def _name(self, painter: QPainter, rect: QRect, item, cell: look.Cell) -> None:
        sides = self._view.sides
        inks = sides.inks
        painter.save()
        painter.setClipRect(rect)
        x = rect.left() + 4 + INDENT * item.rel.count("/")
        if cell.mark:                                        # (centred in its place, and never shortened)
            mark = look.CLOSED if cell.mark == look.OPEN and item.rel in sides.rows.closed else cell.mark
            self.write(painter, QRect(x - ARROW, rect.top(), 3 * ARROW, rect.height()), mark, inks[cell.mark_ink],
                       self.face(bold=True), CENTRE)
        x += ARROW + 2
        if cell.there:
            size = sides.icon_size
            painter.setOpacity(0.75 if cell.faint else 1.0)
            self.icon(painter, sides.icon(item), QRect(x, rect.center().y() - size // 2 + 1, size, size))
            painter.setOpacity(1.0)
            x += size + 6
        room = QRect(x, rect.top(), rect.right() - x - 4, rect.height())
        wide = self.write(painter, room, cell.name, inks[cell.name_ink], self.face(cell.bold, cell.italic, cell.struck),
                          elide=Qt.TextElideMode.ElideMiddle)
        if cell.about:                                       # "3 to change, 1 to delete" after the folder's name
            room.setLeft(x + wide + 12)
            if room.width() > 20:
                self.write(painter, room, cell.about, inks[cell.about_ink], self.face())
        painter.restore()


class SideView(RowTable):
    """One folder's list."""
    ROOM = 8

    def __init__(self, sides: "Sides", number: int, parent: QWidget) -> None:
        self.sides, self.number = sides, number
        super().__init__(parent)
        self.setModel(SideModel(sides, number))
        self.setItemDelegate(_Cells(self, sides.ctx))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)       # (else the panes end at other heights)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.columns = manage_columns(self, sides.ctx, "sync", fixed=1, widths={NAME: 300, SIZE: 80, WHEN: 135}, stretch=NAME,
                                      keep_sort=False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self._menu(pos))
        self._pressed: Optional[Tuple[int, int]] = None      # (row, what was chosen for it before)
        self.over = -1                                       # the row the mouse is on
        self._cell: Tuple[int, Optional[look.Cell]] = (-1, None)      # (a row is painted column by column)

    def row_height(self) -> int:
        return max(super().row_height(), self.sides.icon_size + 6)

    def cell(self, row: int, item) -> look.Cell:
        if row != self._cell[0]:
            self._cell = row, self.sides.rows.list.cell(item, self.number)
        return self._cell[1]

    def paintEvent(self, event) -> None:
        self._cell = (-1, None)
        super().paintEvent(event)

    def first_column(self) -> int:
        return self.horizontalHeader().logicalIndex(0)

    def _menu(self, pos) -> None:
        item = self.model().item(self.rowAt(pos.y()))
        if item is not None:
            self.sides.menu_wanted.emit(self.number, item, self.viewport().mapToGlobal(pos))

    # -- the mouse: a click chooses, with Ctrl or Shift (or dragging) it selects ---------------------------
    def _hover(self, row: int) -> None:
        if row != self.over:
            repaint_row(self, self.over)
            self.over = row
            repaint_row(self, row)
            item = self.model().item(row)
            able = item is not None and (item.is_dir and bool(item.children) or self.sides.may_choose(item, self.number))
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if able else Qt.CursorShape.ArrowCursor)

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        self._hover(self.rowAt(event.position().toPoint().y()))

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hover(-1)

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        row = self.rowAt(event.position().toPoint().y())
        plain = event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier
        item = self.model().item(row)
        self._pressed = (row, item.choice) if plain and item is not None else None

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        pressed, row = self._pressed, self.rowAt(event.position().toPoint().y())
        if pressed is None or pressed[0] != row or event.button() != Qt.MouseButton.LeftButton:
            return
        item = self.model().item(row)
        if item.is_dir:
            self.sides.toggle(item)
        elif self.sides.may_choose(item, self.number) and item.src != self.number:
            self.sides.chosen.emit([item], self.number)

    def mouseDoubleClickEvent(self, event) -> None:
        pressed, row = self._pressed, self.rowAt(event.position().toPoint().y())
        item = self.model().item(row)
        self._pressed = None
        if item is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if item.is_dir:
            self.sides.toggle(item)                          # (twice: as it was)
            return
        if pressed is not None and pressed[0] == row and item.choice != pressed[1]:
            self.sides.chosen.emit([item], pressed[1])       # (it was meant to be opened)
        if item.versions[self.number] is not None:
            self.sides.opened.emit(item.versions[self.number].path)


    def keyPressEvent(self, event) -> None:
        self.sides.taken_over_soon()
        item = self.model().item(self.currentIndex().row())
        key = event.key()
        if item is not None and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
            closed = item.rel in self.sides.rows.closed
            if item.is_dir and (key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) or
                                key == Qt.Key.Key_Left and not closed or key == Qt.Key.Key_Right and closed):
                self.sides.toggle(item)
                return
            if not item.is_dir and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                if self.sides.may_choose(item, self.number):
                    self.sides.chosen.emit([item], self.number)
                return
        super().keyPressEvent(event)


class Strip(QWidget):
    """Between two panes: an arrow from the version used to where it goes."""

    def __init__(self, sides: "Sides", view: SideView, left: int, parent: QWidget) -> None:
        super().__init__(parent)
        self.sides, self.view, self.left = sides, view, left
        self.setFixedWidth(STRIP)
        self.setMouseTracking(True)
        self._over = -1

    def _top(self) -> int:
        return self.mapFromGlobal(self.view.viewport().mapToGlobal(self.view.viewport().rect().topLeft())).y()

    def repaint_row(self, row: int) -> None:
        if row >= 0:
            self.update(0, self._top() + self.view.rowViewportPosition(row), self.width(), self.view.rowHeight(row))

    def paintEvent(self, event) -> None:
        inks, view, top = self.sides.inks, self.view, self._top()
        p = QPainter(self)
        p.fillRect(event.rect(), inks["strip"])
        p.setPen(inks["line"])
        p.drawLine(0, 0, 0, self.height())
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        p.setClipRect(QRect(0, top, self.width(), view.viewport().height()) & event.rect())
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        p.setFont(font)
        rows, end = self.sides.rows, min(view.viewport().height(), event.rect().bottom() - top)
        row = max(0, view.rowAt(max(0, event.rect().top() - top)))
        while row < len(rows.items):
            y = view.rowViewportPosition(row)
            if y > end:
                break
            item, cell = rows.items[row], QRect(1, top + y, self.width() - 2, view.rowHeight(row))
            if item.is_dir and not item.counted:
                p.fillRect(cell, inks["folder"])
            between = rows.list.between(item, self.left)
            if item.choice is not None and item.kind != SAME and not (item.is_dir and not item.counted):
                p.fillRect(cell, inks["chosen"])             # (your own choice)
            elif row == self._over and self._may(item):
                p.fillRect(cell, inks["folder"])
            if between.moving:
                self._moving(p, cell, between)
            elif between.sign:
                p.setPen(inks[between.ink])
                p.drawText(cell, CENTRE, between.sign)
            row += 1

    def _moving(self, p: QPainter, cell: QRect, between: look.Between) -> None:
        """Three arrow heads, one of them bright: it goes the way the file goes."""
        signs, at = between.sign, int(time.monotonic() / STEP) % 4
        bright = at if signs[0] == "›" else len(signs) - 1 - at
        wide = p.fontMetrics().horizontalAdvance(signs[0])
        x = cell.center().x() - wide * len(signs) // 2
        for n, sign in enumerate(signs):
            ink = QColor(self.sides.inks[between.ink])
            ink.setAlphaF(1.0 if n == bright else 0.35)
            p.setPen(ink)
            p.drawText(QRect(x + n * wide, cell.top(), wide, cell.height()), CENTRE, sign)

    def _may(self, item: Optional[Item]) -> bool:
        return item is not None and self.sides.may_choose(item) and (item.kind in CHANGE_KINDS or item.choice is not None) and \
            (not item.is_dir or item.counted or item.choice is not None)

    def _at(self, event) -> Optional[Item]:
        y = int(event.position().y()) - self._top()
        row = self.view.rowAt(y) if y >= 0 else -1
        if row != self._over:
            self.repaint_row(self._over)
            self._over = row
            self.repaint_row(row)
        return self.view.model().item(row)

    def mouseMoveEvent(self, event) -> None:
        item = self._at(event)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._may(item) else Qt.CursorShape.ArrowCursor)
        self.setToolTip(self.sides.rows.list.between(item, self.left).tip if item is not None else "")

    def leaveEvent(self, event) -> None:
        self.repaint_row(self._over)
        self._over = -1

    def mouseReleaseEvent(self, event) -> None:
        item = self._at(event)
        if event.button() == Qt.MouseButton.LeftButton and self._may(item):
            self.sides.chosen.emit([item], None if item.choice == LEAVE else LEAVE)

    def wheelEvent(self, event) -> None:
        self.view.wheelEvent(event)


class SidePane(QWidget):
    """One folder: the strip to the one before it, its letter and address bar, and its list."""

    def __init__(self, sides: "Sides", number: int) -> None:
        super().__init__(sides.splitter)
        self.number = number
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.view = SideView(sides, number, self)
        self.strip = Strip(sides, self.view, number - 1, self) if number else None
        if self.strip is not None:
            row.addWidget(self.strip)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QFrame(self, objectName="UtilityPanel")
        lines = QVBoxLayout(head)
        lines.setContentsMargins(8, 6, 8, 4)
        lines.setSpacing(3)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.letter = QLabel(LETTERS[number], head, objectName="SyncLetter")
        self.letter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.letter.setFixedWidth(22)
        self.address = BreadcrumbBar(sides.ctx, lambda path, _new_tab: sides.folder_chosen.emit(number, path), head)
        self.address.setToolTip("The folder. Click a part of it to go there, or the empty space to type another one")
        browse = QToolButton(head, text="…", toolTip="Choose the folder")
        browse.clicked.connect(lambda: sides.browse_wanted.emit(number))
        self.remove = QToolButton(head, text="✕", toolTip="Take this folder out of the sync")
        self.remove.clicked.connect(lambda: sides.remove_wanted.emit(number))
        self.add = QToolButton(head, text="+", toolTip=f"One more folder (up to {MOST} can be kept the same)")
        self.add.clicked.connect(sides.add_wanted)
        for w in (browse, self.remove, self.add):
            w.setAutoRaise(True)
        line.addWidget(self.letter)
        line.addWidget(self.address, 1)
        line.addWidget(browse)
        line.addWidget(self.remove)
        line.addWidget(self.add)
        lines.addLayout(line)
        self.about = ElidedLabel("", head, objectName="Dim")
        lines.addWidget(self.about)
        column.addWidget(head)
        column.addWidget(self.view, 1)
        row.addLayout(column, 1)

    def set_folder(self, path: str) -> None:
        if path:
            self.address.set_path(path)
        else:
            self.address.path, self.address.crumbs = "", []
            self.address.crumb_widget.update()


class Sides(QWidget):
    chosen = Signal(list, object)                 # items, and a folder's number, LEAVE, or None (undo)
    opened = Signal(str)                          # open this file
    menu_wanted = Signal(int, object, object)     # folder, item, where on the screen
    folder_chosen = Signal(int, str)
    browse_wanted = Signal(int)
    remove_wanted = Signal(int)
    add_wanted = Signal()

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.rows = Rows()
        self.icon_size = 16
        self._take_colours()
        self._said: Dict[int, tuple] = {}         # row -> what it said when it was looked at last (follow)
        self._following = True                    # (the list goes along with the file that is copied)
        self.locked = False                       # (while a sync is running: nothing can be chosen)
        self.panes: List[SidePane] = []
        self._icons: Dict[str, object] = {}
        self._together = False                    # (one pane is making the others follow)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        layout.addWidget(self.splitter)

    # -- the panes ------------------------------------------------------------------------------------
    def set_folders(self, folders: List[str], about: Optional[List[str]] = None) -> None:
        if len(self.panes) != len(folders):
            for pane in self.panes:
                pane.setParent(None)
                pane.deleteLater()
            self.panes = [SidePane(self, i) for i in range(len(folders))]
            for pane in self.panes:
                self.splitter.addWidget(pane)
                view = pane.view
                view.verticalScrollBar().valueChanged.connect(lambda value, v=view: self._follow_scroll(v, value))
                view.verticalScrollBar().actionTriggered.connect(self.taken_over_soon)      # (the wheel is one of them)
                view.selectionModel().selectionChanged.connect(lambda _a, _b, v=view: self._follow_selection(v))
                view.selectionModel().currentChanged.connect(lambda new, _old, v=view: self._follow_current(v, new))
                view.horizontalHeader().sectionResized.connect(
                    lambda column, old, new, v=view: self._follow_width(v, column, old, new))
                view.columns.saved.connect(lambda v=view: self._follow_columns(v))
                view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn if pane is self.panes[-1]
                                                else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.splitter.setSizes([1000] * len(self.panes))
            self.restyle()
        for i, pane in enumerate(self.panes):
            pane.set_folder(folders[i])
            pane.about.setText(about[i] if about and i < len(about) else "")
            pane.remove.setVisible(len(folders) > 2)
            pane.add.setVisible(i == len(folders) - 1 and len(folders) < MOST)

    def set_about(self, i: int, text: str) -> None:
        if i < len(self.panes):
            self.panes[i].about.setText(text)

    def _take_colours(self) -> None:
        self.colours = look.colours(self.ctx.theme.palette)
        self.inks = {key: QColor(colour) for key, colour in self.colours.items()}
        self.selected_ink = QColor(self.colours["accent"])
        self.selected_ink.setAlphaF(0.28)

    def restyle(self) -> None:
        self._take_colours()
        pal = self.colours
        self._icons.clear()
        for pane in self.panes:
            pane.letter.setStyleSheet(f"background: {pal['fg']}; color: {pal['bg']}; font-weight: bold; padding: 1px 0;")
        self.repaint_all()

    def repaint_all(self) -> None:
        for pane in self.panes:
            pane.view.viewport().update()
            if pane.strip is not None:
                pane.strip.update()

    # -- the lines ------------------------------------------------------------------------------------
    def set_found(self, found: Optional[Comparison], show: str = look.CHANGES) -> None:
        self.rows.found = found
        self.rows.list = look.Compared(found) if found is not None else None
        self.set_show(show)

    def set_run(self, run: Run, show: str) -> None:
        """A sync that runs: what is on show stays where it is, and goes on from there."""
        self.rows.found, self.rows.list = None, run
        self._following = True
        self.set_show(show)

    def set_show(self, show: str) -> None:
        self.rows.show = show
        self.refresh()

    def refresh(self) -> None:
        """Other rows: a new comparison, filter or order, a folder opened or closed, files that are done. What is at the
        top stays there, and what is selected stays so."""
        chosen = {item.rel for item in self.selected()}
        bar = self.panes[-1].view.verticalScrollBar() if self.panes else None
        at, seen = bar.value() if bar is not None else 0, self._on_show()
        models = [pane.view.model() for pane in self.panes]
        for model in models:
            model.beginResetModel()
        self.rows.build()
        for model in models:
            model.endResetModel()
        self._said.clear()
        if bar is None:
            return
        items = self.rows.items
        if at:                                               # (at the very top it stays there: what comes is to be seen)
            now = {item.rel: row for row, item in enumerate(items) if item.rel in seen}
            still = next((rel for rel in seen if rel in now), None)
            if still is not None:
                at = self.panes[-1].view.verticalHeader().sectionPosition(now[still]) - seen[still]
        bar.setValue(at)
        if chosen:
            select_rows(self.panes[0].view, [row for row, item in enumerate(items) if item.rel in chosen])
        self.repaint_all()

    def _on_show(self) -> Dict[str, int]:
        """The rows on show: the way of each -> how far down it is."""
        if not self.panes:
            return {}
        view, items = self.panes[-1].view, self.rows.items
        return {items[row].rel: view.rowViewportPosition(row) for row in rows_on_show(view)}

    # -- while a sync runs ----------------------------------------------------------------------------
    def follow(self, run: Run) -> None:
        """Paint anew what says something else now."""
        if not self.panes or not self.rows.items:
            return
        if self._following:
            self._go_along(run)
        sides, strips = range(len(self.panes)), range(len(self.panes) - 1)
        for row in rows_on_show(self.panes[0].view):
            item = self.rows.items[row]
            between = [run.between(item, i) for i in strips]
            says = ([run.cell(item, i) for i in sides], between)
            if says != self._said.get(row):
                self._said[row] = says
                for pane in self.panes:
                    repaint_row(pane.view, row)
                    if pane.strip is not None:
                        pane.strip.repaint_row(row)
            elif any(b.moving for b in between):
                for pane in self.panes[1:]:
                    pane.strip.repaint_row(row)

    def _go_along(self, run: Run) -> None:
        """Keep the file that is worked on in view, with those that come next below it."""
        row = self.rows.row_of(run.front) if run.front is not None else -1
        if row < 0:
            return
        view = self.panes[-1].view
        y, height = view.rowViewportPosition(row), view.viewport().height()
        if y < 0 or y + 3 * view.rowHeight(row) > height:
            bar = view.verticalScrollBar()
            bar.setValue(bar.value() + y - height // 3)

    def taken_over_soon(self, _action: int = 0) -> None:
        """You are scrolling it yourself. (Where to is known in a moment.)"""
        if isinstance(self.rows.list, Run):
            QTimer.singleShot(0, self._taken_over)

    def _taken_over(self) -> None:
        """It goes along again once the file that is worked on is back in view."""
        run = self.rows.list
        if self.panes and isinstance(run, Run) and run.front is not None:
            view, row = self.panes[-1].view, self.rows.row_of(run.front)
            self._following = row >= 0 and 0 <= view.rowViewportPosition(row) < view.viewport().height()

    def toggle(self, item: Item) -> None:
        self.rows.closed ^= {item.rel}
        self.refresh()
        row = self.rows.items.index(item) if item in self.rows.items else -1
        if row >= 0 and self.panes:
            self._select_row(row)

    def open_all(self, opened: bool) -> None:
        self.rows.closed = set() if opened or self.rows.list is None else self.rows.list.folders()
        self.refresh()

    def sort_by(self, side: int, spec: Optional[tuple]) -> None:
        for pane in self.panes:                              # (one order for all: the mark is on the header clicked)
            if pane.number != side:
                pane.view.columns.forget_sort()
        self.rows.sort(side, spec)
        self.refresh()

    def may_choose(self, item: Item, i: Optional[int] = None) -> bool:
        found = self.rows.found
        return found is not None and not self.locked and item.kind != SAME and found.may_choose(item) and \
            (i is None or not item.is_dir and item.versions[i] is not None)

    def _selected_rows(self, view: SideView) -> List[int]:
        rows = {i for r in view.selectionModel().selection() for i in range(r.top(), r.bottom() + 1)}
        return [r for r in sorted(rows) if r < len(self.rows.items)]

    def selected(self) -> list:
        return [self.rows.items[r] for r in self._selected_rows(self.panes[0].view)] if self.panes else []

    def icon(self, item):
        path = next((v.path for v in item.versions if v is not None), item.name)
        if item.is_dir:
            return self.ctx.icons.folder_for(path)
        ext = item.name.rpartition(".")[2].lower() if "." in item.name else ""
        icon = self._icons.get(ext)
        if icon is None:
            icon = self._icons[ext] = self.ctx.icons.file(FileEntry(item.name, path, "", False))
        return icon

    # -- all panes do the same ---------------------------------------------------------------------------
    def _follow_scroll(self, view: SideView, value: int) -> None:
        for pane in self.panes:
            if pane.view is not view and pane.view.verticalScrollBar().value() != value:
                pane.view.verticalScrollBar().setValue(value)
            if pane.strip is not None:
                pane.strip.update()

    def _follow_selection(self, view: SideView) -> None:
        if self._together:
            return
        self._together = True
        rows = self._selected_rows(view)
        for pane in self.panes:
            if pane.view is not view:
                select_rows(pane.view, rows)
        self._together = False

    def _follow_current(self, view: SideView, index: QModelIndex) -> None:
        for pane in self.panes:
            if pane.view is not view and pane.view.currentIndex().row() != index.row():
                pane.view.selectionModel().setCurrentIndex(pane.view.model().index(index.row(), 0),
                                                           QItemSelectionModel.SelectionFlag.NoUpdate)

    def _follow_width(self, view: SideView, column: int, old: int, new: int) -> None:
        """Size and Modified are as wide in every pane as in the one where you change them. The edge beside
        Name, which takes the room left, moves the column next to it."""
        if self._together:
            return
        self._together = True
        header = view.horizontalHeader()
        if column == NAME:
            after = header.logicalIndex(header.visualIndex(NAME) + 1)
            if QApplication.mouseButtons() & Qt.MouseButton.LeftButton and header.underMouse() and after >= 0:
                header.resizeSection(after, max(40, header.sectionSize(after) - (new - old)))
            view.columns.filler.fill()
        for pane in self.panes:
            if pane.view is not view:
                for other in (SIZE, WHEN):
                    if not view.isColumnHidden(other) and pane.view.columnWidth(other) != view.columnWidth(other):
                        pane.view.setColumnWidth(other, view.columnWidth(other))
            pane.view.columns.filler.fill()
        self._together = False

    def _follow_columns(self, view: SideView) -> None:
        """Their order, and which are shown."""
        if self._together:
            return
        self._together = True
        for pane in self.panes:
            if pane.view is not view:
                pane.view.columns.restore()
        self._together = False

    def _select_row(self, row: int) -> None:
        view = next((p.view for p in self.panes if p.view.hasFocus()), self.panes[0].view)
        view.setCurrentIndex(view.model().index(row, 0))
        view.selectRow(row)

    def focus_list(self) -> None:
        if self.panes:
            self.panes[0].view.setFocus()
