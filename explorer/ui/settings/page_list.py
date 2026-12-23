"""
PageList - the pages of Settings, down its left side.

    ◐ Appearance      ⌄      a heading: a click (or Enter, ← and →) unfolds and folds the pages under it
        A Fonts
        ◒ Themes
    ▱ Files           ›
    ⛁ Network                a page under no heading
    …
    ────────────────
    ≡ Advanced               the pages that are ``last``

Which pages there are, under which heading, and in which order, comes from core/settings_schema.py. Headings are folded
until you unfold them (remembered: "settings.unfolded"), or something opens a page under one. While the page you are on
is folded away, its heading is marked instead.
"""
from __future__ import annotations

from typing import Dict, List

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem

from ...core.settings_schema import SECTIONS, Page
from .. import symbols

PAGE_ROLE = Qt.ItemDataRole.UserRole
INDENT = 16
ARROW = 12


class _Row(QStyledItemDelegate):
    """A heading has an arrow at the end of its row, and the pages under it start further in. (With the tree's own
    indentation, Qt marks the space before the page you are on as well, as a piece of its own.)"""

    def paint(self, painter, option, index) -> None:
        tree, pal = self.parent(), self.parent().ctx.theme.palette
        item = tree.itemFromIndex(index)
        if item is tree.line:
            y = option.rect.center().y()
            painter.fillRect(option.rect.left() + 8, y, option.rect.width() - 16, 1, QColor(pal["border"]))
            return
        option = QStyleOptionViewItem(option)
        if item.parent() is not None:
            option.rect.setLeft(option.rect.left() + INDENT)
        super().paint(painter, option, index)
        if tree.is_heading(item):
            chosen = bool(option.state & QStyle.StateFlag.State_Selected)
            where = QRectF(option.rect.right() - ARROW - 9, option.rect.center().y() - ARROW / 2 + 0.5, ARROW, ARROW)
            painter.save()
            painter.setRenderHint(painter.RenderHint.Antialiasing)
            symbols.draw(painter, where, "chevron-down" if item.isExpanded() else "chevron-right",
                         QColor(pal["select_fg" if chosen else "fg_dim"]))
            painter.restore()


class PageList(QTreeWidget):
    chosen = Signal(str)                               # a page's id: you went to it

    def __init__(self, ctx, pages: List[Page], parent=None) -> None:
        super().__init__(parent, objectName="SettingsNav")
        self.ctx = ctx
        self.items: Dict[str, QTreeWidgetItem] = {}    # page id -> its row
        self.headings: Dict[str, QTreeWidgetItem] = {}
        self.line = None                               # the row above the pages that are ``last``
        self._page = ""                                # the one on show ("": the results of a search)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)                         # (_Row does that)
        self.setItemDelegate(_Row(self))
        self.setExpandsOnDoubleClick(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedWidth(210)
        self.setIconSize(QSize(16, 16))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for page in pages:
            if page.last and self.line is None:
                self.line = QTreeWidgetItem([""])
                self.line.setFlags(Qt.ItemFlag.NoItemFlags)       # (the arrow keys go past it)
                self.line.setSizeHint(0, QSize(0, 15))
                self.addTopLevelItem(self.line)
            item = self._row(page.title, page.icon)
            item.setData(0, PAGE_ROLE, page.id)
            self.items[page.id] = item
            if page.section:
                self._heading(page.section).addChild(item)
            else:
                self.addTopLevelItem(item)
        unfolded = ctx.settings.get("settings.unfolded") or []
        for title, heading in self.headings.items():
            heading.setExpanded(title in unfolded)
        self.itemExpanded.connect(self._folded)
        self.itemCollapsed.connect(self._folded)
        self.currentItemChanged.connect(self._moved)

    def _row(self, title: str, icon: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([title])
        item.setIcon(0, self.ctx.icons.symbol(icon, force=True))
        return item

    def _heading(self, title: str) -> QTreeWidgetItem:
        if title not in self.headings:
            self.headings[title] = self._row(title, SECTIONS[title])
            self.addTopLevelItem(self.headings[title])
        return self.headings[title]

    # -- the page on show ------------------------------------------------------------
    def show_page(self, page_id: str) -> None:
        """Mark this page ("": none), and unfold its heading to do so."""
        self._page = page_id
        item = self.items.get(page_id)
        self.blockSignals(True)                        # (nobody chose it here, nor folded anything)
        if item is not None and item.parent() is not None:
            item.parent().setExpanded(True)
        self.setCurrentItem(item)
        if item is None:
            self.clearSelection()
        self.blockSignals(False)

    def _moved(self, item, _before) -> None:
        page_id = item.data(0, PAGE_ROLE) if item is not None else None
        if page_id and page_id != self._page:          # (on a heading, the page stays)
            self.chosen.emit(page_id)

    # -- folding -----------------------------------------------------------------------
    def is_heading(self, item) -> bool:
        return item is not None and item is not self.line and not item.data(0, PAGE_ROLE)

    def _folded(self, heading: QTreeWidgetItem) -> None:
        title = heading.text(0)                        # (only this one: another may be open just for the page on show)
        others = [t for t in self.ctx.settings.get("settings.unfolded") or [] if t != title]
        self.ctx.settings.set("settings.unfolded", others + [title] if heading.isExpanded() else others)
        page = self.items.get(self._page)
        if page is not None and page.parent() is heading:
            self.blockSignals(True)
            self.setCurrentItem(page if heading.isExpanded() else heading)
            self.blockSignals(False)

    def mousePressEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if self.is_heading(item):                      # folds, and the page you are on stays marked
            if event.button() == Qt.MouseButton.LeftButton:
                item.setExpanded(not item.isExpanded())
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self.mousePressEvent(event)                    # (two quick clicks are two clicks)

    def keyPressEvent(self, event) -> None:
        item = self.currentItem()
        if self.is_heading(item) and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            item.setExpanded(not item.isExpanded())
            return
        super().keyPressEvent(event)
