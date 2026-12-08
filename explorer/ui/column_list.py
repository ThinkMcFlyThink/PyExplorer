"""
Choosing and arranging the Details / Tree views' columns.

    ColumnChecklist   every column with a tick (shown or not) - drag a row up or down to move
                      that column. Name stays first. Used in Settings -> Views -> Columns and in
                      the popup below.
    ColumnsPopup      what a right-click on a column header opens: that list, applied as you go.

(The headers themselves can be dragged too: views/details.py.)

``view.visible_columns`` is the order the columns are shown in. Columns that are not
shown keep their place in this list while it is open; ticked again, a column goes where
its row is.

The dragging is done here with the mouse, not with Qt's drag and drop: that runs a loop
of its own, which a pop-up (it closes when the mouse "leaves" it) doesn't survive everywhere.
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QLabel, QListWidget, QListWidgetItem,
                               QVBoxLayout)

DEFAULT_ORDER = ["name", "badges", "size", "type", "modified", "status"]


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
    """The columns in their order, each ticked if shown. Name is first and always shown."""
    changed = Signal(list)          # the shown columns, in order (Name first)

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
    def set_value(self, visible: List[str]) -> None:
        from .models.file_model import COLUMN_TITLES
        from .views.details import OPTIONAL_COLUMNS
        shown = [c for c in visible if c in OPTIONAL_COLUMNS]
        hidden = [c for c in DEFAULT_ORDER if c in OPTIONAL_COLUMNS and c not in shown]
        colour = QColor(self.palette().color(self.foregroundRole()))
        colour.setAlphaF(0.45)
        grip = _grip_icon(colour)
        self._filling = True
        self.clear()
        blank = QPixmap(QSize(12, 16))                               # (Name lines up with the others)
        blank.fill(Qt.GlobalColor.transparent)
        name = QListWidgetItem(QIcon(blank), COLUMN_TITLES["name"], self)
        name.setData(Qt.ItemDataRole.UserRole, "name")
        name.setFlags(Qt.ItemFlag.ItemIsEnabled)                    # always first, always shown
        name.setCheckState(Qt.CheckState.Checked)
        name.setToolTip("The Name column is always shown, first")
        for col in shown + hidden:
            item = QListWidgetItem(grip, COLUMN_TITLES.get(col, col), self)
            item.setData(Qt.ItemDataRole.UserRole, col)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if col in shown else Qt.CheckState.Unchecked)
            item.setToolTip("Tick to show this column; drag the row up or down to move it")
        self._filling = False
        rows = sum(self.sizeHintForRow(r) for r in range(self.count())) + self.spacing() * 2 * self.count()
        self.setFixedHeight(rows + 2 * self.frameWidth() + 4)

    def value(self) -> List[str]:
        out = []
        for row in range(self.count()):
            item = self.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def order(self) -> List[str]:
        return [self.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.count())]

    def _on_item_changed(self, _item) -> None:
        if not self._filling:
            self.changed.emit(self.value())

    # -- dragging a row -----------------------------------------------------------------
    def move_row(self, src: int, dst: int) -> None:
        """Move row ``src`` to ``dst`` (Name's row 0 stays where it is)."""
        dst = max(1, min(dst, self.count() - 1))
        if src < 1 or src == dst:
            return
        self._filling = True
        item = self.takeItem(src)
        self.insertItem(dst, item)
        self._filling = False

    def mousePressEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and item is not None and self.row(item) > 0:
            self._press = event.position().toPoint()
            self._dragged = item
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._dragged is None:
            item = self.itemAt(pos)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if item is not None and self.row(item) > 0
                                      else Qt.CursorShape.ArrowCursor)
            super().mouseMoveEvent(event)
            return
        if self._press is not None and (pos - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None                                       # now it is a drag: follow the mouse
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        target = self.itemAt(QPoint(4, pos.y()))
        row = self.row(target) if target is not None else (self.count() - 1 if pos.y() > 0 else 1)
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
    """Right-click on a column header: the columns to tick and drag, applied as you go."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.ctx = ctx
        self.setObjectName("ColumnsPopup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        title = QLabel("Columns - tick to show, drag to move", self, objectName="Dim")
        layout.addWidget(title)
        self.list = ColumnChecklist(ctx, self)
        self.list.set_value(list(ctx.settings.get("view.visible_columns", DEFAULT_ORDER[:5])))
        self.list.changed.connect(lambda cols: ctx.settings.set("view.visible_columns", cols))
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
