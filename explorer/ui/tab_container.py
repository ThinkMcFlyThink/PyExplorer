"""
TabContainer - a tab bar with its buttons ("+" and the split menu), above or
beside the pages.

It offers the same small set of methods as Qt's QTabWidget (count, widget,
insertTab, removeTab, setCurrentIndex...), so FilePanel uses it the same way.
We lay it out ourselves instead of using QTabWidget because QTabWidget lets
each visual style position its "corner" buttons differently - on some (like
Linux Mint's) the "+" ended up smaller than the tabs and a few pixels low.
Here every button is a square exactly as tall as the tabs.

Along the top (Settings -> Behaviour -> Tabs):

    ┌ tab ┬ tab ┬ tab ┐┌─┐┌─┐
    │                  ││+││◫│   <- "TabStrip": the tab bar (stretches) + square buttons
    ├──────────────────┴┴─┴┴─┤
    │  current page          │   <- QStackedWidget
    └────────────────────────┘

Down the left (or right) side: the same tabs turned on their side, the
buttons above them -

    ┌──┬─────────────┐
    │+ │             │
    │◫ │ current     │
    ├──┤ page        │
    │sc│             │
    │oD│             │
    ├──┤             │

- or a list ("list_left" / "list_right") you can make wider or narrower:

    ┌──────────┬─────────────┐
    │ [+][◫]   │             │
    │ ▌ Docs   │ current     │
    │   Music  │ page        │
    └──────────┴─────────────┘
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QBoxLayout, QHBoxLayout, QSizePolicy, QSplitter, QStackedWidget, QTabBar,
                               QToolButton, QVBoxLayout, QWidget)

POSITIONS = ("top", "left", "right", "list_left", "list_right")


def side_of(position: str) -> Optional[str]:
    """"left" / "right" for tabs down a side (turned, or a list), None along the top."""
    return "left" if position in ("left", "list_left") else "right" if position in ("right", "list_right") else None


class TabContainer(QWidget):
    currentChanged = Signal(int)
    tabCloseRequested = Signal(int)
    widthChanged = Signal(int)            # vertical tabs: the user dragged the list wider / narrower

    def __init__(self, tab_bar: QTabBar, buttons, parent=None) -> None:
        super().__init__(parent)
        self._pages: List[QWidget] = []       # in the same order as the tabs
        self._bar = tab_bar
        self._buttons: List[QToolButton] = list(buttons) if isinstance(buttons, (list, tuple)) else [buttons]
        self._stack = QStackedWidget(self)
        self._position = "top"
        self._vertical_width = 220
        # The strip behind the tabs: themes style "QWidget#TabStrip" (background + a line along
        # the bottom - or the inner side - that the current tab opens into).
        self.strip = QWidget(self, objectName="TabStrip")
        self.strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._button_box = QWidget(self.strip, objectName="TabButtons")
        brow = QHBoxLayout(self._button_box)
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(0)
        for button in self._buttons:
            brow.addWidget(button, 0, Qt.AlignmentFlag.AlignBottom)
        self._splitter: Optional[QSplitter] = None       # a list down a side: it and the pages
        self._side_row: Optional[QWidget] = None         # turned tabs down a side: the strip and the pages
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)
        self._save_width = QTimer(self, singleShot=True, interval=400,
                                  timeout=lambda: self.widthChanged.emit(self._vertical_width))
        self._arrange()
        tab_bar.currentChanged.connect(self._on_current)
        tab_bar.tabCloseRequested.connect(self.tabCloseRequested)
        tab_bar.tabMoved.connect(self._on_moved)

    # -- where the tabs are --------------------------------------------------------
    @property
    def position(self) -> str:
        return self._position

    def set_position(self, position: str, width: Optional[int] = None) -> None:
        """'top', 'left', 'right' (tabs turned on their side), 'list_left' or 'list_right'
        (Settings -> Behaviour -> Tabs). ``width``: a list's width."""
        position = position if position in POSITIONS else "top"
        if width:
            self._vertical_width = max(120, int(width))
        if position == self._position:
            if self._splitter is not None and width:
                self._apply_width()
            return
        self._position = position
        self._arrange()

    def _arrange(self) -> None:
        """Put the strip and the pages where ``position`` says."""
        while self._outer.count():
            self._outer.takeAt(0)
        old_splitter, self._splitter = self._splitter, None
        old_row, self._side_row = self._side_row, None
        for holder in (old_splitter, old_row):         # take the strip and pages out before it goes
            if holder is not None:
                self.strip.setParent(self)
                self._stack.setParent(self)
        old_layout = self.strip.layout()
        if old_layout is not None:
            while old_layout.count():
                old_layout.takeAt(0)
            QWidget().setLayout(old_layout)            # (the only way to drop a widget's layout)
        side = side_of(self._position)
        as_list = self._position.startswith("list_")
        vertical = side is not None
        self._bar.set_vertical(side, as_list)
        self.strip.setProperty("side", side or "top")
        self.strip.setProperty("list", as_list)
        self.strip.style().unpolish(self.strip)
        self.strip.style().polish(self.strip)
        P = QSizePolicy.Policy
        self._bar.setSizePolicy(P.Preferred, P.Expanding if vertical else P.Fixed)
        self.strip.setSizePolicy(P.Fixed if vertical and not as_list else P.Preferred, P.Preferred)
        buttons = self._button_box.layout()            # in a row - or, beside turned tabs, a column
        buttons.setDirection(QBoxLayout.Direction.TopToBottom if vertical and not as_list
                             else QBoxLayout.Direction.LeftToRight)
        for button in self._buttons:
            buttons.setAlignment(button, Qt.AlignmentFlag.AlignHCenter if vertical and not as_list
                                 else Qt.AlignmentFlag.AlignBottom)
        if vertical and not as_list:
            column = QVBoxLayout(self.strip)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            column.addWidget(self._button_box, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addWidget(self._bar, 1)
            holder = QWidget(self)
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            if side == "left":
                row.addWidget(self.strip)
                row.addWidget(self._stack, 1)
            else:
                row.addWidget(self._stack, 1)
                row.addWidget(self.strip)
            self._side_row = holder
            self._outer.addWidget(holder)
            self.strip.show()
            self._stack.show()
        elif not vertical:
            row = QHBoxLayout(self.strip)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            row.addWidget(self._bar, 1, Qt.AlignmentFlag.AlignBottom)
            row.addWidget(self._button_box, 0, Qt.AlignmentFlag.AlignBottom)
            self._outer.addWidget(self.strip)
            self._outer.addWidget(self._stack, 1)
        else:
            column = QVBoxLayout(self.strip)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            column.addWidget(self._button_box, 0, Qt.AlignmentFlag.AlignLeft if side == "left"
                             else Qt.AlignmentFlag.AlignRight)
            column.addWidget(self._bar, 1, Qt.AlignmentFlag.AlignTop)
            splitter = QSplitter(Qt.Orientation.Horizontal, self)
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(1)
            if side == "left":
                splitter.addWidget(self.strip)
                splitter.addWidget(self._stack)
            else:
                splitter.addWidget(self._stack)
                splitter.addWidget(self.strip)
            splitter.setStretchFactor(0 if side == "right" else 1, 1)
            splitter.splitterMoved.connect(self._on_splitter_moved)
            self._splitter = splitter
            self._outer.addWidget(splitter)
            self.strip.show()
            self._stack.show()
            QTimer.singleShot(0, self._apply_width)
        for holder in (old_splitter, old_row):
            if holder is not None:
                holder.setParent(None)
                holder.deleteLater()
        self.strip.show()                              # (moving to another parent hides a widget)
        self._stack.show()
        self.fit_plus_button()
        self._bar.updateGeometry()

    def _apply_width(self) -> None:
        splitter = self._splitter
        if splitter is None:
            return
        total = max(splitter.width(), self._vertical_width + 200)
        width = min(self._vertical_width, max(120, total - 160))
        sizes = [width, total - width] if side_of(self._position) == "left" else [total - width, width]
        splitter.setSizes(sizes)

    def _on_splitter_moved(self, *_args) -> None:
        if self._splitter is None:
            return
        self._vertical_width = self.strip.width()
        self._save_width.start()

    # -- QTabWidget-like API -------------------------------------------------
    def tabBar(self) -> QTabBar:
        return self._bar

    def count(self) -> int:
        return len(self._pages)

    def widget(self, index: int) -> Optional[QWidget]:
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def indexOf(self, page) -> int:
        try:
            return self._pages.index(page)
        except ValueError:
            return -1

    def currentIndex(self) -> int:
        return self._bar.currentIndex()

    def currentWidget(self) -> Optional[QWidget]:
        return self.widget(self.currentIndex())

    def setCurrentIndex(self, index: int) -> None:
        self._bar.setCurrentIndex(index)

    @property
    def home(self) -> QWidget:
        """What a page is best made in (as its parent): one that is moved here later is styled all over again."""
        return self._stack

    def insertTab(self, index: int, page: QWidget, icon: QIcon, text: str) -> int:
        index = max(0, min(index, len(self._pages)))
        self._pages.insert(index, page)          # before the bar: it may emit currentChanged
        self._stack.addWidget(page)
        self._bar.insertTab(index, icon, text)
        if self._bar.currentIndex() == index:
            self._stack.setCurrentWidget(page)
        self._relayout()
        return index

    def removeTab(self, index: int) -> None:
        if not 0 <= index < len(self._pages):
            return
        page = self._pages.pop(index)
        self._stack.removeWidget(page)
        self._bar.removeTab(index)
        self._relayout()

    def setTabText(self, index: int, text: str) -> None:
        self._bar.setTabText(index, text)

    def setTabIcon(self, index: int, icon: QIcon) -> None:
        self._bar.setTabIcon(index, icon)

    def setTabToolTip(self, index: int, tip: str) -> None:
        self._bar.setTabToolTip(index, tip)

    # -- internals -------------------------------------------------------------
    def _on_current(self, index: int) -> None:
        page = self.widget(index)
        if page is not None:
            self._stack.setCurrentWidget(page)
        self.currentChanged.emit(index)

    def _on_moved(self, src: int, dst: int) -> None:
        """Tabs were dragged into a new order: keep our page list in step."""
        self._pages.insert(dst, self._pages.pop(src))

    def _relayout(self) -> None:
        """Make the layout re-measure the tab bar.

        QTabBar only tells its layout "my size changed" while it is visible.
        At startup the saved tabs are all added BEFORE the window appears, so
        without this the layout keeps the size of an empty bar (0 pixels tall)
        and the tabs stay invisible until something else forces a re-measure.
        """
        self._bar.updateGeometry()
        self.fit_plus_button()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._relayout()          # first appearance: measure the tabs added while hidden

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_plus_button()

    def fit_plus_button(self) -> None:
        """Square, and exactly as tall as the tabs (along the top), as wide as them (turned on
        their side), or as tall as a list's row."""
        if self._position == "top":
            height = self._bar.sizeHint().height()
        elif self._position in ("left", "right"):
            height = self._bar.sizeHint().width()
        else:
            height = self._bar.row_height()
        if height <= 0:
            return
        for button in self._buttons:
            if (button.width(), button.height()) != (height, height):
                button.setFixedSize(height, height)
