"""
The panes of a sync, side by side: the same line is the same file in every folder.

    Rows         the lines: the items that the Show filter lets through, with the folders they are in
    SideView     one folder's list (Name, Size, Modified: columns like everywhere else)
    Strip        between two of them: which way a file goes
    SidePane     a letter, the folder's address bar, and its list
    Sides        all of them in a splitter; they scroll, select, open and close folders together

A click on a version uses it in every folder; a click on an arrow leaves the file alone, and another
one undoes that. Double-click opens a file (and takes back what its first click chose). Anything that
is chosen goes through ``Sides.chosen``: the tab works it out and calls ``refresh``.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractTableModel, QItemSelection, QItemSelectionModel, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QSplitter, QStyledItemDelegate, QStyle,
                               QTableView, QToolButton, QVBoxLayout, QWidget)

from ...core.fileinfo import FileEntry
from ...core.formatting import human_size, human_time
from ...services.sync.compare import CHANGES as CHANGE_KINDS
from ...services.sync.compare import DECIDE, DELETED, LEAVE, LEFT, NEW, SAME, Comparison, Item
from ...services.sync.model import LETTERS, MOST
from ..breadcrumb import BreadcrumbBar
from ..columns import manage_columns, sort_spec, sorted_by
from ..elided_label import ElidedLabel
from . import look

NAME, SIZE, WHEN = range(3)
INDENT, ARROW = 14, 14
STRIP = 38


class Rows:
    """The lines of every pane."""

    def __init__(self) -> None:
        self.found: Optional[Comparison] = None
        self.show = look.CHANGES
        self.closed: Set[str] = set()                        # folders that are closed, by their way
        self.items: List[Item] = []
        self._sort: Optional[Tuple[int, tuple]] = None       # (folder, a column and which way): a click on a header

    def shown(self, item: Item) -> bool:
        """Does the Show filter let it through - by itself, not for what is in it?"""
        if item.into is not None and item.kind == SAME:      # (the old name of a renamed file: on the new one's line)
            return False
        if self.show == look.ALL:
            return True
        if self.show == look.CHANGES:
            return item.counted if item.is_dir else item.kind in CHANGE_KINDS or item.kind == LEFT and item.choice == LEAVE
        if item.is_dir and item.kind in (SAME, *CHANGE_KINDS):
            return item.counted and item.kind == self.show
        return item.kind == self.show

    def build(self) -> None:
        self.items = []
        if self.found is None:
            return
        top = self.found.top
        holds = {id(top)}                                    # folders with something to show in them
        for item in (top.walk() if self.show in (look.ALL, SAME) else self.found.differing):
            if item is not top and self.shown(item):
                up = item if item.is_dir else item.parent
                while id(up) not in holds:
                    holds.add(id(up))
                    up = up.parent
        stack = [iter(self._inside(top))]
        while stack:
            item = next(stack[-1], None)
            if item is None:
                stack.pop()
            elif item.is_dir:
                if id(item) in holds:
                    self.items.append(item)
                    if item.rel not in self.closed:
                        stack.append(iter(self._inside(item)))
            elif self.shown(item):
                self.items.append(item)

    def _inside(self, folder: Item) -> List[Item]:
        if self._sort is None:
            return folder.children
        side, spec = self._sort
        folders = [c for c in folder.children if c.is_dir]
        files = [c for c in folder.children if not c.is_dir]
        return sorted_by(folders, lambda c, column: self._key(c, side, column), spec) + \
            sorted_by(files, lambda c, column: self._key(c, side, column), spec)

    @staticmethod
    def _key(item: Item, side: int, column: int):
        v = look.shown_version(item, side)
        if column == NAME:
            return item.name
        return None if v is None else v.size if column == SIZE else v.mtime

    def sort(self, side: int, spec: Optional[tuple]) -> None:
        self._sort = (side, spec) if spec is not None else None


class SideModel(QAbstractTableModel):
    COLUMNS = ("Name", "Size", "Modified")

    def __init__(self, sides: "Sides", number: int) -> None:
        super().__init__(sides)
        self.sides, self.number = sides, number

    def item(self, row: int) -> Optional[Item]:
        items = self.sides.rows.items
        return items[row] if 0 <= row < len(items) else None

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.sides.rows.items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.COLUMNS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int((Qt.AlignmentFlag.AlignRight if section == SIZE else Qt.AlignmentFlag.AlignLeft) |
                           Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        item = self.item(index.row())
        if item is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text(item, index.column())
        if role == Qt.ItemDataRole.ToolTipRole and self.sides.rows.found is not None:
            return look.tip(self.sides.rows.found, item, self.number)
        return None

    def text(self, item: Item, column: int) -> str:
        if column == NAME:
            return item.name if item.is_dir else look.name_text(item, self.number)
        v = look.shown_version(item, self.number)
        if v is None or item.is_dir:
            return ""
        return human_size(v.size) if column == SIZE else human_time(v.mtime)

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        self.sides.sort_by(self.number, sort_spec(column, order) if column >= 0 else None)


class _Cells(QStyledItemDelegate):
    """Paints a line of one pane: the colour says what happens to the file in this folder."""

    def __init__(self, view: "SideView") -> None:
        super().__init__(view)
        self.view = view

    def paint(self, painter: QPainter, option, index) -> None:
        sides, i = self.view.sides, self.view.number
        item, column = self.view.model().item(index.row()), index.column()
        if item is None:
            return
        pal, act, rect = sides.colours, item.act(i), option.rect
        kind = act or (DECIDE if item.kind == DECIDE and item.versions[i] is not None else "")
        ink = pal[kind + "_ink"] if kind else pal["fg"] if item.kind in CHANGE_KINDS else pal["dim"]
        fill = pal[kind] if kind and (not item.is_dir or item.counted) else pal["folder"] if item.is_dir else None
        painter.save()
        if fill is not None:
            painter.fillRect(rect, QColor(fill))
        if option.state & QStyle.StateFlag.State_Selected:
            over = QColor(pal["accent"])
            over.setAlphaF(0.28)
            painter.fillRect(rect, over)
        if index.row() == self.view.over and sides.may_choose(item, i):
            painter.setPen(QColor(pal["accent"]))
            if column == self.view.first_column():
                painter.drawLine(rect.topLeft(), rect.bottomLeft())
            painter.drawLine(rect.topLeft(), rect.topRight())
            painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        font = QFont(option.font)
        used = not item.is_dir and item.kind in CHANGE_KINDS and item.src == i
        font.setBold(item.is_dir or used)
        font.setItalic(act == NEW)
        font.setStrikeOut(act == DELETED)
        if column == NAME:
            self._name(painter, rect, item, i, kind, ink, font, used)
        else:
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(QColor(ink))
            area = rect.adjusted(6, 0, -6, 0)
            text = painter.fontMetrics().elidedText(self.view.model().text(item, column), Qt.TextElideMode.ElideRight, area.width())
            painter.drawText(area, int(Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if column == SIZE
                                                                        else Qt.AlignmentFlag.AlignLeft)), text)
        painter.restore()

    def _name(self, painter: QPainter, rect: QRect, item: Item, i: int, kind: str, ink: str, font: QFont, used: bool) -> None:
        sides, pal = self.view.sides, self.view.sides.colours
        middle = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        centre = int(Qt.AlignmentFlag.AlignCenter)
        painter.setClipRect(rect)
        there = look.shown_version(item, i) is not None
        x = rect.left() + 4 + INDENT * item.rel.count("/")
        sign = QFont(font)
        sign.setStrikeOut(False)
        sign.setItalic(False)
        sign.setBold(True)
        painter.setFont(sign)
        painter.setPen(QColor(pal["dim"] if item.is_dir else ink))
        mark = ("▸" if item.rel in sides.rows.closed else "▾") if item.is_dir and item.children else \
            look.MARKS.get(kind, look.USED if used else "")
        painter.drawText(QRect(x, rect.top(), ARROW, rect.height()), centre, mark)
        x += ARROW + 2
        if there:
            size = sides.icon_size
            painter.setOpacity(1.0 if item.kind != SAME or item.is_dir else 0.75)
            sides.icon(item).paint(painter, QRect(x, rect.center().y() - size // 2 + 1, size, size))
            painter.setOpacity(1.0)
            x += size + 6
        painter.setFont(font)
        painter.setPen(QColor((pal["fg"] if there else pal["dim"]) if item.is_dir else pal["fg"] if used else ink if there else pal["dim"]))
        text = self.view.model().text(item, NAME) if there or not item.is_dir else "–"
        room = QRect(x, rect.top(), rect.right() - x - 4, rect.height())
        shown = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, room.width())
        painter.drawText(room, middle, shown)
        if item.is_dir:                                      # "3 to change, 1 to delete" after the folder's name
            about = look.folder_text(item, i)
            if about:
                x += painter.fontMetrics().horizontalAdvance(shown) + 12
                plain = QFont(font)
                plain.setBold(False)
                plain.setItalic(False)
                painter.setFont(plain)
                painter.setPen(QColor(pal["dim"]))
                room = QRect(x, rect.top(), rect.right() - x - 4, rect.height())
                if room.width() > 20:
                    painter.drawText(room, middle, painter.fontMetrics().elidedText(about, Qt.TextElideMode.ElideRight, room.width()))


class SideView(QTableView):
    """One folder's list."""

    def __init__(self, sides: "Sides", number: int) -> None:
        super().__init__(sides)
        self.sides, self.number = sides, number
        self.setModel(SideModel(sides, number))
        self.setItemDelegate(_Cells(self))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)       # (else the panes end at other heights)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.verticalHeader().hide()
        self.set_row_height()
        self.columns = manage_columns(self, sides.ctx, "sync", fixed=1, widths={NAME: 300, SIZE: 80, WHEN: 135}, stretch=NAME,
                                      keep_sort=False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self._menu(pos))
        self._pressed: Optional[Tuple[int, int]] = None      # (row, what was chosen for it before)
        self.over = -1                                       # the row the mouse is on

    def set_row_height(self) -> None:
        self.verticalHeader().setDefaultSectionSize(max(self.fontMetrics().height() + 8, self.sides.icon_size + 6))

    def first_column(self) -> int:
        return self.horizontalHeader().logicalIndex(0)

    def _menu(self, pos) -> None:
        item = self.model().item(self.rowAt(pos.y()))
        if item is not None:
            self.sides.menu_wanted.emit(self.number, item, self.viewport().mapToGlobal(pos))

    # -- the mouse: a click chooses, with Ctrl or Shift (or dragging) it selects ---------------------------
    def _hover(self, row: int) -> None:
        if row != self.over:
            self.over = row
            self.viewport().update()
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

    def __init__(self, sides: "Sides", view: SideView, left: int) -> None:
        super().__init__()
        self.sides, self.view, self.left = sides, view, left
        self.setFixedWidth(STRIP)
        self.setMouseTracking(True)
        self._over = -1

    def _top(self) -> int:
        return self.mapFromGlobal(self.view.viewport().mapToGlobal(self.view.viewport().rect().topLeft())).y()

    def paintEvent(self, event) -> None:
        pal, view, top = self.sides.colours, self.view, self._top()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(pal["strip"]))
        p.setPen(QColor(pal["line"]))
        p.drawLine(0, 0, 0, self.height())
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        p.setClipRect(0, top, self.width(), view.viewport().height())
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        p.setFont(font)
        row, items = max(0, view.rowAt(0)), self.sides.rows.items
        while row < len(items):
            y = view.rowViewportPosition(row)
            if y > view.viewport().height():
                break
            item, cell = items[row], QRect(1, top + y, self.width() - 2, view.rowHeight(row))
            if item.is_dir and not item.counted:
                p.fillRect(cell, QColor(pal["folder"]))
            sign, colour, _tip = look.between(item, self.left)
            if item.choice is not None and item.kind != SAME and not (item.is_dir and not item.counted):
                p.fillRect(cell, QColor(pal["chosen"]))      # (your own choice)
            elif row == self._over and self._may(item):
                p.fillRect(cell, QColor(pal["folder"]))
            p.setPen(QColor(pal[colour]))
            p.drawText(cell, int(Qt.AlignmentFlag.AlignCenter), sign)
            row += 1

    def _may(self, item: Optional[Item]) -> bool:
        return item is not None and self.sides.may_choose(item) and (item.kind in CHANGE_KINDS or item.choice is not None) and \
            (not item.is_dir or item.counted or item.choice is not None)

    def _at(self, event) -> Optional[Item]:
        y = int(event.position().y()) - self._top()
        row = self.view.rowAt(y) if y >= 0 else -1
        if row != self._over:
            self._over = row
            self.update()
        return self.view.model().item(row)

    def mouseMoveEvent(self, event) -> None:
        item = self._at(event)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._may(item) else Qt.CursorShape.ArrowCursor)
        self.setToolTip(look.between(item, self.left)[2] if item is not None else "")

    def leaveEvent(self, event) -> None:
        self._over = -1
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        item = self._at(event)
        if event.button() == Qt.MouseButton.LeftButton and self._may(item):
            self.sides.chosen.emit([item], None if item.choice == LEAVE else LEAVE)

    def wheelEvent(self, event) -> None:
        self.view.wheelEvent(event)


class SidePane(QWidget):
    """One folder: the strip to the one before it, its letter and address bar, and its list."""

    def __init__(self, sides: "Sides", number: int) -> None:
        super().__init__(sides)
        self.number = number
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.view = SideView(sides, number)
        self.strip = Strip(sides, self.view, number - 1) if number else None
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
        self.colours = look.colours(ctx.theme.palette)
        self.icon_size = 16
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

    def restyle(self) -> None:
        self.colours = pal = look.colours(self.ctx.theme.palette)
        self._icons.clear()
        for pane in self.panes:
            pane.letter.setStyleSheet(f"background: {pal['fg']}; color: {pal['bg']}; font-weight: bold; padding: 1px 0;")
            pane.view.set_row_height()
        self.repaint_all()

    def repaint_all(self) -> None:
        for pane in self.panes:
            pane.view.viewport().update()
            if pane.strip is not None:
                pane.strip.update()

    # -- the lines ------------------------------------------------------------------------------------
    def set_found(self, found: Optional[Comparison]) -> None:
        self.rows.found = found
        self.refresh()

    def set_show(self, show: str) -> None:
        self.rows.show = show
        self.refresh()

    def refresh(self) -> None:
        """Other lines: a new comparison, filter or order, a folder opened or closed."""
        at = self.panes[0].view.verticalScrollBar().value() if self.panes else 0
        models = [pane.view.model() for pane in self.panes]
        for model in models:
            model.beginResetModel()
        self.rows.build()
        for model in models:
            model.endResetModel()
        if self.panes:
            self.panes[-1].view.verticalScrollBar().setValue(at)
        self.repaint_all()

    def toggle(self, item: Item) -> None:
        self.rows.closed ^= {item.rel}
        self.refresh()
        row = self.rows.items.index(item) if item in self.rows.items else -1
        if row >= 0 and self.panes:
            self._select_row(row)

    def open_all(self, opened: bool) -> None:
        found = self.rows.found
        self.rows.closed = set() if opened or found is None else {i.rel for i in found.top.walk() if i.is_dir and i.rel}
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

    def selected(self) -> List[Item]:
        if not self.panes:
            return []
        rows = {i for r in self.panes[0].view.selectionModel().selection() for i in range(r.top(), r.bottom() + 1)}
        return [self.rows.items[r] for r in sorted(rows) if r < len(self.rows.items)]

    def icon(self, item: Item):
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
        for pane in self.panes:
            if pane.view is not view:
                model, same = pane.view.model(), QItemSelection()
                for r in view.selectionModel().selection():
                    same.select(model.index(r.top(), 0), model.index(r.bottom(), model.columnCount() - 1))
                pane.view.selectionModel().select(same, QItemSelectionModel.SelectionFlag.ClearAndSelect)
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
