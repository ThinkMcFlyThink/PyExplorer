"""
ThemesPage - every colour theme as a small picture of PyExplorer in it (Settings -> Appearance -> Themes).

    [⌕ Find a theme        ]  [All] [Dark] [Light]
    ┌────────────────┐  ┌────────────────┐  ┌────────────────┐
    │ ▭ ▭ ▭      (  )│  │                │  │                │
    │ ▪ ──│▔▔▔▔│     │  │                │  │                │
    │ ▪ ──│ ▪ ────── │  │                │  │                │
    └────────────────┘  └────────────────┘  └────────────────┘
      System              Andromeda          ✓ Nord

A click uses it, and so does Enter on the one the arrow keys went to (typing a name goes to that one). The pictures are
drawn by ui/theme_preview.py from the themes' palettes: nothing is switched to show them.
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QScrollArea, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ...core.settings_schema import matches
from .. import theme_preview
from ..segments import Segments
from ..themes import display_name, grouped

KEY = Qt.ItemDataRole.UserRole
LEAST = 215                                        # a picture is at least this wide: as many beside each other as fit
GAP = 12
RING = 3                                           # room around a picture for the line that says the arrow keys are there


class _Card(QStyledItemDelegate):
    """One theme: its picture, a line around it if it is the one in use, and its name."""

    def __init__(self, gallery: "Gallery") -> None:
        super().__init__(gallery)
        self.gallery = gallery

    def paint(self, painter: QPainter, option, index) -> None:
        gallery, key = self.gallery, index.data(KEY)
        now = gallery.ctx.theme.palette
        in_use = key == gallery.ctx.theme.name
        column = round(option.rect.x() / max(1, option.rect.width()))
        wide = gallery.card_width()
        picture = QRect(column * (wide + GAP) + RING, option.rect.y() + RING, wide - 2 * RING, theme_preview.HEIGHT)
        theme_preview.draw(painter, picture, gallery.palette_of(key), gallery.font())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        width = 2.5 if in_use else 1.0
        painter.setPen(QPen(QColor(now["accent" if in_use else "fg_dim" if hover else "border"]), width))
        painter.drawPath(theme_preview.outline(picture, width / 2))
        if option.state & QStyle.StateFlag.State_HasFocus and index == gallery.currentIndex():     # (the arrow keys are here)
            painter.setPen(QPen(QColor(now["fg"]), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(QRectF(picture).adjusted(-2.5, -2.5, 2.5, 2.5), 9, 9)
        font = gallery.font()
        font.setBold(in_use)
        painter.setFont(font)
        painter.setPen(QColor(now["fg"]))
        line = QRect(picture.x() + 2, picture.bottom() + 7, picture.width() - 4, painter.fontMetrics().height())
        name = ("✓  " if in_use else "") + index.data(Qt.ItemDataRole.DisplayRole)
        painter.drawText(line, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, line.width()))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        return self.gallery.gridSize()


class Gallery(QListWidget):
    """The pictures. As high as all of them: the page around it scrolls."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent, objectName="ThemeGallery")
        self.ctx = ctx
        self._system: Dict[str, str] = {}
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)     # (the one in use has a line around it)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.setItemDelegate(_Card(self))
        for key in ["system"] + [k for _group, keys in grouped() for k in keys]:
            item = QListWidgetItem("System (your desktop's look)" if key == "system" else display_name(key), self)
            item.setData(KEY, key)
        self.itemClicked.connect(self.use)
        self.show_in_use()

    # -- sizes ---------------------------------------------------------------------
    def _columns(self) -> int:
        return max(1, (self.width() + GAP) // (LEAST + GAP))

    def _cell_width(self) -> int:
        """(A pixel to spare: Qt starts a new line for a card that would end exactly at the edge.)"""
        return max(1, (self.width() - 1) // self._columns())

    def card_width(self) -> int:
        columns = self._columns()
        return (columns * self._cell_width() - (columns - 1) * GAP) // columns

    def fit(self) -> None:
        """Cards as wide as they fit beside each other, and the list as high as its rows."""
        shown = sum(not self.item(i).isHidden() for i in range(self.count()))
        columns = self._columns()
        high = theme_preview.HEIGHT + self.fontMetrics().height() + 28
        self.setGridSize(QSize(self._cell_width(), high))
        self.setFixedHeight(max(1, -(-shown // columns)) * high)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit()

    # -- the themes ------------------------------------------------------------------
    def palette_of(self, key: str) -> Dict[str, str]:
        if key != "system":
            return self.ctx.theme.palette_of(key)
        self._system = self._system or self.ctx.theme.palette_of(key)          # (worked out anew each time it is asked)
        return self._system

    def show_in_use(self) -> None:
        """Another theme is in use, or another font."""
        for i in range(self.count()):
            if self.item(i).data(KEY) == self.ctx.theme.name:
                self.setCurrentRow(i)                  # (where the arrow keys start)
        self.fit()
        self.viewport().update()

    def use(self, item) -> None:
        if item is not None and not item.isHidden() and item.data(KEY) != self.ctx.theme.name:
            self.ctx.commands.set_theme(item.data(KEY))

    def keep(self, wanted) -> int:
        """Show the themes whose key ``wanted`` says yes to; how many those are."""
        count = 0
        for i in range(self.count()):
            hit = wanted(self.item(i).data(KEY), self.item(i).text())
            self.item(i).setHidden(not hit)
            count += hit
        self.fit()
        return count

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.use(self.currentItem())
            return
        super().keyPressEvent(event)
        area = self.parentWidget()                     # the page scrolls along with the arrow keys
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None and self.currentItem() is not None:
            at = self.visualItemRect(self.currentItem())
            middle = self.viewport().mapTo(area.widget(), at.center())
            area.ensureVisible(middle.x(), middle.y(), 0, at.height() // 2 + 8)


class ThemesPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._groups = {key: group.lower() for group, keys in grouped() for key in keys}
        self._outside = ""                             # what Settings' own search box looks for
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self.controls = QWidget(self)
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.search = QLineEdit(self.controls, clearButtonEnabled=True)
        self.search.setPlaceholderText("Find a theme")
        self.search.addAction(ctx.icons.symbol("search", force=True), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda _t: self._show())
        self.search.installEventFilter(self)
        row.addWidget(self.search)
        self.kinds = Segments([("all", "All"), ("dark", "Dark"), ("light", "Light")], self.controls)
        self.kinds.set_current("all")
        self.kinds.chosen.connect(lambda _k: self._show())
        row.addWidget(self.kinds)
        row.addStretch(1)
        layout.addWidget(self.controls)
        self.empty = QLabel("No theme has that name.", self, objectName="SettingHelp")
        self.empty.hide()
        layout.addWidget(self.empty)
        self.gallery = Gallery(ctx, self)
        layout.addWidget(self.gallery)

    def _show(self) -> int:
        kind, words = self.kinds.current, self._outside or self.search.text()

        def wanted(key: str, name: str) -> bool:
            in_kind = bool(self._outside) or kind == "all" or self._group(key) == kind
            return in_kind and matches(words, name)
        count = self.gallery.keep(wanted)
        self.empty.setVisible(not count and not self._outside)
        self.gallery.setVisible(bool(count))
        return count

    def _group(self, key: str) -> str:
        if key == "system":                            # (as your desktop is now)
            from ..themes import is_dark
            return "dark" if is_dark(self.gallery.palette_of(key)["bg"]) else "light"
        return self._groups[key]

    def eventFilter(self, obj, event) -> bool:
        if obj is self.search and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down:
            self.gallery.setFocus()                    # from the box down into the pictures
            return True
        return False

    # -- what the Settings tab asks of a page ----------------------------------------------
    def filter(self, query: str) -> bool:
        """The themes with this in their name ("": all, as the page's own box and buttons say)."""
        self._outside = query
        self.controls.setVisible(not query)
        return bool(self._show()) or not query

    def on_theme(self) -> None:
        self.gallery.show_in_use()
