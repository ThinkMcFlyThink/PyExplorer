"""
DragBox - press on empty space and drag: everything the shaded box touches is selected.

In Details and Tree "empty space" is anywhere but an item's icon and name, or a selected row. Ctrl / Shift add to the
selection. Near an edge the view scrolls. The box is drawn in the theme's accent colour.

Mixed into the file views (base.py), whose mouse handlers say when a button goes down (``_band_can_start``, then
``_band_press`` is set), moves (``_band_move``) and comes up (``_band_finish``).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QModelIndex, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QRegion
from PySide6.QtWidgets import QAbstractItemView, QApplication, QStyle, QStyleOptionViewItem

SEL = QItemSelectionModel.SelectionFlag


class DragBox:
    BAND_FILL = 0.18                                 # opacity of the shading (the border is the accent itself)
    _band_press: Optional[tuple] = None              # (start in content coords, modifiers)
    _band_end: Optional[QPoint] = None               # its other corner (content coords) once dragging
    _band_base: Optional[QItemSelection] = None      # what was selected before, if the box adds to it
    _band_mouse = QPoint()                           # where auto-scroll looks (QCursor.pos() is unreliable on Wayland)
    _band_timer: Optional[QTimer] = None
    _band_notify: Optional[QTimer] = None            # passes selection changes on while dragging

    def _content_offset(self) -> QPoint:
        """Viewport -> content coordinates (the box keeps its start while the view scrolls)."""
        return QPoint(self.horizontalOffset(), self.verticalOffset())

    def _band_can_start(self, pos: QPoint, index: QModelIndex) -> bool:
        if self.selectionMode() != QAbstractItemView.SelectionMode.ExtendedSelection or self.model() is None:
            return False
        if not index.isValid():
            return True
        if not self.shows_columns:
            return False                     # Icons / List: pressing an item drags the item
        if self.selectionModel().isSelected(index):
            return False                     # a selected row: drags the selection, wherever it is taken
        return index.column() != 0 or pos.x() > self._name_right(index)

    def _name_right(self, index: QModelIndex) -> int:
        """Where the icon and name in a Name cell end (past them, a press starts a drag box)."""
        opt = QStyleOptionViewItem()
        self.initViewItemOption(opt)
        opt.rect = self.visualRect(index)
        if index.column() == 0 and self.group_indent:
            opt.rect.setLeft(opt.rect.left() + self.group_indent)       # (under a heading: further right)
        self.itemDelegate().initStyleOption(opt, index)
        text = self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, self)
        return min(text.right(), text.left() + opt.fontMetrics.horizontalAdvance(opt.text) + 8)

    def _band_move(self, pos: QPoint) -> None:
        self._band_mouse = pos
        start, modifiers = self._band_press
        offset = self._content_offset()
        if self._band_end is None:                       # not a box yet: only past the drag distance
            if (pos - (start - offset)).manhattanLength() < QApplication.startDragDistance():
                return
            adding = modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self._band_base = QItemSelection(self.selectionModel().selection()) if adding else None
            if self._band_timer is None:
                self._band_timer = QTimer(self, interval=30, timeout=self._band_autoscroll)
            self._band_timer.start()
            # (Icons / List select exactly what a rectangle touches only in this state; otherwise
            # "from the item at one corner to the item at the other")
            self.setState(QAbstractItemView.State.DragSelectingState)
        old = self._band_rect() if self._band_end is not None else None
        self._band_end = pos + offset
        self._band_select()
        self._band_repaint(old, self._band_rect())

    def _band_repaint(self, old: Optional[QRect], new: QRect) -> None:
        """Repaint only what the box changed. (Painting the whole view on every mouse move redrew
        every visible cell - ~20 ms a frame in Details - and the Tree view redraws every row a
        repaint region touches, so a full-height strip costs as much as the whole view.)

        Edge by edge: an edge that moved is repainted along its old and its new line; one that
        stayed put only where it got longer or shorter. Plus the area the box gained or lost.
        Each line is repainted 2 px either side (the outline sits on the box's last pixels, and
        scaled screens draw a line a little wider). The rows whose selection changed Qt
        repaints by itself."""
        if old is None:
            self.viewport().update(new.adjusted(-2, -2, 2, 2))
            return
        changed = QRegion(old).xored(QRegion(new))

        def line(x0: int, y0: int, x1: int, y1: int) -> None:
            nonlocal changed
            changed += QRegion(QRect(QPoint(min(x0, x1) - 2, min(y0, y1) - 2), QPoint(max(x0, x1) + 2, max(y0, y1) + 2)))

        for was, now in ((old.left(), new.left()), (old.right(), new.right())):
            if was != now:
                line(was, old.top(), was, old.bottom())
                line(now, new.top(), now, new.bottom())
                continue
            for end, other in ((old.top(), new.top()), (old.bottom(), new.bottom())):
                if end != other:
                    line(was, end, was, other)
        for was, now in ((old.top(), new.top()), (old.bottom(), new.bottom())):
            if was != now:
                line(old.left(), was, old.right(), was)
                line(new.left(), now, new.right(), now)
                continue
            for end, other in ((old.left(), new.left()), (old.right(), new.right())):
                if end != other:
                    line(end, was, other, was)
        if not changed.isEmpty():
            self.viewport().update(changed)

    def _band_rect(self) -> QRect:
        """The box in viewport coordinates."""
        offset = self._content_offset()
        a, b = self._band_press[0] - offset, self._band_end - offset
        # (from its corners: QRect.normalized() is a pixel off for a box drawn leftwards or up)
        return QRect(QPoint(min(a.x(), b.x()), min(a.y(), b.y())), QPoint(max(a.x(), b.x()), max(a.y(), b.y())))

    def _band_select(self) -> None:
        rect, selection = self._band_rect(), self.selectionModel()
        if self._band_base is not None:
            selection.select(self._band_base, SEL.ClearAndSelect)
        if self.shows_columns:
            rect = self._rows_rect(rect)
            if rect is None:                             # the box only covers empty space
                if self._band_base is None:
                    selection.clearSelection()
                return
        self.setSelection(rect, (SEL.ClearAndSelect if self._band_base is None else SEL.Select) | SEL.Rows)

    def _rows_rect(self, rect: QRect) -> Optional[QRect]:
        """Details / Tree select whole rows, and Qt only selects when both corners of the
        rectangle are on a row: the box is narrowed to the Name column and cut to the rows."""
        model = self.model()
        rows = model.rowCount()
        if rows == 0:
            return None
        last = model.index(rows - 1, 0)
        if self.opens_folders:                           # the last row shown: deepest open last child
            while self.isExpanded(last) and model.rowCount(last):
                last = model.index(model.rowCount(last) - 1, 0, last)
        first = self.visualRect(model.index(0, 0))
        top, bottom = max(rect.top(), first.top()), min(rect.bottom(), self.visualRect(last).bottom())
        return QRect(first.left() + 1, top, 1, bottom - top + 1) if top <= bottom else None

    def _band_autoscroll(self) -> None:
        """The mouse is held beyond an edge: scroll that way, the box growing with it."""
        if self._band_end is None:
            return
        pos, area = self._band_mouse, self.viewport().rect()
        old, offset = self._band_rect(), self._content_offset()
        moved = False
        for bar, value, low, high, mode in (
                (self.verticalScrollBar(), pos.y(), area.top(), area.bottom(), self.verticalScrollMode()),
                (self.horizontalScrollBar(), pos.x(), area.left(), area.right(), self.horizontalScrollMode())):
            beyond = value - low if value < low else value - high if value > high else 0
            if not beyond:
                continue
            by_item = mode == QAbstractItemView.ScrollMode.ScrollPerItem
            step = max(1, abs(beyond) // 20) if by_item else min(60, max(4, abs(beyond) // 2))
            before = bar.value()
            bar.setValue(before + (step if beyond > 0 else -step))
            moved = moved or bar.value() != before
        if moved:
            # Qt scrolls by moving the pixels already drawn (the box among them) and draws only
            # the strip that comes into view: repaint just what changed from where the old box
            # now sits, not the whole view.
            after = self._content_offset()
            self._band_end = pos + after
            self._band_select()
            self._band_repaint(old.translated(offset - after), self._band_rect())

    def _band_finish(self) -> None:
        if self._band_timer is not None:
            self._band_timer.stop()
        drawn = self._band_rect() if self._band_end is not None else None
        self._band_press = self._band_end = self._band_base = None
        if drawn is not None:
            self.setState(QAbstractItemView.State.NoState)
            self.viewport().update(drawn.adjusted(-1, -1, 1, 1))
        if self._band_notify is not None and self._band_notify.isActive():
            self._band_notify.stop()                     # the final selection, straight away
            self.host.on_view_selection_changed()

    def _band_selects(self) -> bool:
        """Is it a drag box that changes the selection? That is on every mouse move: the status bar and the Info
        panel hear about it at most every 50 ms (and once more when it ends)."""
        if self._band_end is None:
            return False
        if self._band_notify is None:
            self._band_notify = QTimer(self, singleShot=True, interval=50, timeout=lambda: self.host.on_view_selection_changed())
        if not self._band_notify.isActive():
            self._band_notify.start()
        return True

    def _paint_band(self) -> None:
        rect = self._band_rect()
        accent = QColor(self.ctx.theme.palette.get("accent", "#3d8ee8"))
        fill = QColor(accent)
        fill.setAlphaF(self.BAND_FILL)
        p = QPainter(self.viewport())
        p.fillRect(rect, fill)
        p.setPen(QPen(accent, 1))
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        p.end()
