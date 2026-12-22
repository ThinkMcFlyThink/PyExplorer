"""
Flow - widgets in a row, which goes on in a second line when there is no room left for them.

It is made of Qt's own boxes, and moves the widgets to other lines when its width or one of them changes. (It was a
QLayout of our own, which Qt asked for its height 17 times whenever anything in the window was laid out again. Each
time it had to wait for Python: with four of them in Sync, 50 ms while a folder was being read.)
"""
from __future__ import annotations

from typing import List, Sequence

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget, QWidgetItem

_WHEN = (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide,
         QEvent.Type.LayoutRequest)                                  # (one of them says something else, or was hidden)
_ROOM_FOR_ALL = 1 << 20


class Flow(QWidget):
    def __init__(self, parent=None, spacing: int = 4) -> None:
        super().__init__(parent)
        self.widgets: List[QWidget] = []
        self._lines: List[List[QWidget]] = []
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(spacing)
        self._column.setAlignment(Qt.AlignmentFlag.AlignVCenter)     # (beside something with more lines)
        self._wish = QSpacerItem(0, 0)                               # as wide as all of them in one line
        self._column.addItem(self._wish)
        self._asks = (0, 0)

    def fill(self, widgets: Sequence[QWidget]) -> None:
        """These, in this order: children of this one. (What was in it before belongs to the caller.)"""
        self.widgets = list(widgets)
        self._arrange()

    def event(self, event) -> bool:
        done = super().event(event)
        if event.type() in _WHEN:
            self._arrange()
        return done

    def _arrange(self) -> None:
        # (On a page that isn't shown it is one line. It has the width of long ago, and the page on show would be
        # given the height of the highest.)
        room, gap = self.width() if self.isVisible() else _ROOM_FOR_ALL, self._column.spacing()
        lines: List[List[QWidget]] = [[]]
        x = wish = least = 0
        for widget in self.widgets:
            if not widget.isHidden():
                item = QWidgetItem(widget)
                wide = item.sizeHint().width()
                if x and x + wide > room:
                    lines.append([])
                    x = 0
                x += wide + gap
                wish += wide + gap
                least = max(least, item.minimumSize().width())
            lines[-1].append(widget)
        if lines != self._lines:
            self._lines = lines
            old = [self._column.takeAt(1) for _ in range(self._column.count() - 1)]
            for widgets in lines:
                line = QHBoxLayout()
                line.setSpacing(gap)
                line.setAlignment(Qt.AlignmentFlag.AlignLeft)
                self._column.addLayout(line)
                for widget in widgets:                               # (it leaves the line it was in)
                    line.addWidget(widget, 0, Qt.AlignmentFlag.AlignTop)
            for line in old:
                while line.count():                                  # (what isn't among them any more. It may be deleted
                    line.takeAt(0)                                   # before the line is, which then crashed in Qt)
                line.deleteLater()
        if self._asks != (wish, least):
            self._asks = (wish, least)
            self._wish.changeSize(max(0, wish - gap), 0, QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            self._column.invalidate()
            self.setMinimumWidth(least)
