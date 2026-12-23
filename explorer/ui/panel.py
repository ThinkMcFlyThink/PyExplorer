"""
FilePanel - a tab bar plus its tabs. The window shows one panel, or two side
by side in split ("commander") mode - see panel_area.py.

New tabs always open in the panel where the action happened, because every
tab knows its own panel (``tab.panel``) and calls ``tab.panel.open_tab``.

TabBar extras: middle-click closes, double-click on empty space opens a new
tab, drag a tab along the bar to reorder. Drag it out of the bar and drop it
on another panel - its tab bar (where the accent mark shows) or anywhere on
its folder - to move it there. While dragging files, hovering over a tab
switches to it so you can drop into that folder.

Tabs can also run down the left or right side (Settings -> Window -> Tabs):
as tabs turned on their side (Qt's own vertical tabs: the same look, the text
reading upwards or downwards), or as a list, where the bar draws each tab
itself as a row with its icon, name and a close button.

With more than one panel, the active one has an outline in the theme's accent.
"""
from __future__ import annotations

from typing import List, Optional

from typing import Optional as _Optional

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QFrame, QMenu, QStyle, QTabBar, QToolButton, QVBoxLayout, QWidget

from ..core import gestures
from ..core.events import Topics
from . import symbols, utility
from .system_clipboard import INTERNAL_MIME
from .tab import BrowserTab
from .tab_container import TabContainer

MAX_CLOSED = 25
TAB_MIME = "application/x-pyexplorer-tab"


class _MovingTabOverlay(QObject):
    """Paints a dragged tab's tint and accent line onto Qt's floating picture of it.

    Qt draws that picture once, when the drag starts, with the style only - without
    the extras TabBar.paintEvent adds - so without this the accent line stayed behind
    in the tab's empty place while the tab itself moved with the mouse."""

    def __init__(self, bar: "TabBar") -> None:
        super().__init__(bar)
        self.bar = bar

    def eventFilter(self, obj, event) -> bool:       # noqa: N802
        if event.type() != QEvent.Type.Paint:
            return False
        bar = self.bar
        index = bar.panel.tab_widget.indexOf(bar._pressed_page) if bar._pressed_page is not None else -1
        if index < 0:
            return False
        if bar.as_list:                               # a list down a side: we draw the whole tab
            painter = QPainter(obj)
            bar.paint_vertical_tab(painter, index, QRect(obj.rect()), floating=True)
            painter.end()
            return True
        obj.event(event)                              # Qt draws the tab's picture first...
        overlap = bar.style().pixelMetric(QStyle.PixelMetric.PM_TabBarTabOverlap, None, bar)
        painter = QPainter(obj)                       # ...then our extras on top
        rect = obj.rect().adjusted(0, overlap, 0, -overlap) if bar.vertical else \
            obj.rect().adjusted(overlap, 0, -overlap, 0)
        bar.paint_extras(painter, index, rect)
        painter.end()
        return True


class TabBar(QTabBar):
    def __init__(self, panel: "FilePanel") -> None:
        super().__init__()
        self.panel = panel
        self.setMovable(True)
        self.setTabsClosable(True)
        self.setDocumentMode(True)
        self.setExpanding(False)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setUsesScrollButtons(True)
        self.setAcceptDrops(True)
        self._press_pos = None
        self._pressed_page = None          # the tab (its page) a left press started on: the one dragged
        self._moving_hooked = None         # Qt's floating copy of a dragged tab, once we paint on it too
        self._moving_overlay = _MovingTabOverlay(self)
        self.vertical: _Optional[str] = None    # None (along the top) | "left" | "right"
        self.as_list = False               # at a side: a list of rows (else tabs turned on their side)
        self._hover = -1                   # a list: the row under the mouse
        self._close_pressed = -1           # ...and a press on its close button
        self._drop_at = -1                 # a tab from another panel hovering here: where it would go
        self._held_over = -1               # files being dragged are over this tab
        self._hold_timer = QTimer(self, singleShot=True, timeout=self._open_held)

    ACTIVE_LINE = 2           # px: the accent line along the top of the current tab

    # -- tabs down the left / right side ----------------------------------------------
    def set_vertical(self, side: _Optional[str], as_list: bool = False) -> None:
        """None: along the top. "left" / "right": down that side of the panel - tabs turned on
        their side, or (``as_list``) a list with a row per tab."""
        self.vertical = side if side in ("left", "right") else None
        self.as_list = self.vertical is not None and as_list
        if self.vertical is None:
            self.setShape(QTabBar.Shape.RoundedNorth)
        else:
            self.setShape(QTabBar.Shape.RoundedWest if self.vertical == "left" else QTabBar.Shape.RoundedEast)
        self.show_close_buttons()
        self.setMouseTracking(self.as_list)
        self._hover = -1
        self.updateGeometry()
        self.update()

    def has_close_buttons(self) -> bool:
        return bool(self.panel.ctx.settings.get("tabs.close_buttons", True))

    def show_close_buttons(self) -> None:
        self.setTabsClosable(not self.as_list and self.has_close_buttons())      # (a list draws its own: Qt centres them in a vertical tab)
        self.update()

    def row_height(self) -> int:
        return max(28, self.fontMetrics().height() + 14)

    def tabSizeHint(self, index: int) -> QSize:          # noqa: N802
        if not self.as_list:                                  # (a long name: not a tab as wide as the window)
            size, most = super().tabSizeHint(index), int(self.panel.ctx.settings.get("tabs.max_width", 240))
            return size.boundedTo(QSize(size.width(), most) if self.vertical else QSize(most, size.height()))
        return QSize(max(120, self.width()), self.row_height())

    def minimumTabSizeHint(self, index: int) -> QSize:   # noqa: N802
        if not self.as_list:
            return super().minimumTabSizeHint(index)
        return QSize(120, self.row_height())

    def sizeHint(self) -> QSize:                          # noqa: N802
        if not self.as_list:
            return super().sizeHint()
        return QSize(220, self.row_height() * max(1, self.count()))

    def minimumSizeHint(self) -> QSize:                   # noqa: N802
        if not self.as_list:
            return super().minimumSizeHint()
        return QSize(120, self.row_height())

    def _close_rect(self, rect: QRect) -> QRect:
        side = 16
        return QRect(rect.right() - side - 8, rect.top() + (rect.height() - side) // 2, side, side)

    def paint_vertical_tab(self, painter: QPainter, index: int, rect: QRect, floating: bool = False) -> None:
        """One tab as a row: background, utility tint / progress, accent bar on the current tab,
        icon, name (shortened to fit) and, on the current or hovered row, a close button."""
        panel = self.panel
        pal = panel.ctx.theme.palette
        page = panel.tab_widget.widget(index)
        current = index == self.currentIndex()
        hovered = index == self._hover and not floating
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if current or floating:
            painter.fillRect(rect, QColor(pal.get("bg", "#202020")))
        elif hovered:
            painter.fillRect(rect, QColor(pal.get("chrome_hover", "#303030")))
        accent = QColor(pal.get("accent", "#3d8ee8"))
        self._tint_tool(painter, page, rect, current, accent)
        if current and panel.property("active"):    # the marker on the side facing the page
            bar = 3
            x = rect.right() - bar + 1 if self.vertical != "right" else rect.left()
            painter.fillRect(QRect(x, rect.top(), bar, rect.height()), accent)
        icon = self.tabIcon(index)
        size = self.iconSize().width() or 16
        x = rect.left() + 12
        if not icon.isNull():
            icon.paint(painter, QRect(x, rect.top() + (rect.height() - size) // 2, size, size))
        x += size + 8
        show_close = (current or hovered) and not floating and self.has_close_buttons()
        right = (self._close_rect(rect).left() - 6) if show_close else rect.right() - 8
        text_colour = QColor(pal.get("fg" if (current or hovered or floating) else "fg_dim", "#cccccc"))
        painter.setPen(text_colour)
        text = self.fontMetrics().elidedText(self.tabText(index), self.elideMode(), max(10, right - x))
        painter.drawText(QRect(x, rect.top(), max(10, right - x), rect.height()),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        if show_close:
            box = self._close_rect(rect)
            symbols.draw(painter, QRectF(box).adjusted(2, 2, -2, -2), "close",
                         QColor(pal.get("fg" if hovered else "fg_dim", "#cccccc")))
        painter.restore()

    def _paint_vertical(self) -> None:
        painter = QPainter(self)
        pal = self.panel.ctx.theme.palette
        painter.setPen(QPen(QColor(pal.get("line_soft", pal.get("border", "#444444"))), 1))
        dragged = self.dragged_index()
        for i in range(self.count()):
            if i != dragged:
                self.paint_vertical_tab(painter, i, self.tabRect(i))
        painter.end()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if self._hover != -1:
            self._hover = -1
            self.update()

    def paintEvent(self, event) -> None:
        """Tabs as the theme draws them, plus:
        * UTILITY tabs (Search, Rename...) get an accent tint, so they never look like a folder;
        * the current tab of the active panel - folder or utility alike - gets an accent
          line along its top. Drawn here rather than by the style sheet: a style sheet rule
          that depends on the panel's "active" property only applied after something
          happened to re-polish the tab bar, so the line came and went.
        While a tab is dragged sideways, its place in the bar is empty and Qt draws the tab
        as a floating picture that follows the mouse: its tint and line go with that picture
        (_MovingTabOverlay), not into the empty place."""
        if self.as_list:
            self._paint_vertical()
        else:
            super().paintEvent(event)
            dragged = self.dragged_index()
            painter = QPainter(self)
            for i in range(self.count()):
                if i != dragged:
                    self.paint_extras(painter, i, self.tabRect(i))
            painter.end()
        if self._drop_at >= 0:
            self._paint_drop_mark()

    def _paint_drop_mark(self) -> None:
        """Where a tab dragged from another panel would go: an accent bar between two tabs."""
        painter = QPainter(self)
        accent = QColor(self.panel.ctx.theme.palette.get("accent", "#3d8ee8"))
        n = self.count()
        if n == 0:
            edge = 0
        elif self._drop_at < n:
            r = self.tabRect(self._drop_at)
            edge = r.top() if self.vertical else r.left()
        else:
            r = self.tabRect(n - 1)
            edge = r.bottom() + 1 if self.vertical else r.right() + 1
        if self.vertical:
            painter.fillRect(QRect(0, max(0, edge - 2), self.width(), 4), accent)
        else:
            painter.fillRect(QRect(max(0, edge - 2), 0, 4, self.height()), accent)
        painter.end()

    @staticmethod
    def _tint_tool(painter: QPainter, page, rect: QRect, current: bool, accent: QColor, side: str = "") -> None:
        """A utility's tab stands out, and fills up while the tool is at work (Transfers, while copying). ``side``: the
        tab is turned on its side."""
        if page is None or not page.is_utility:
            return
        colour = QColor(accent)
        colour.setAlphaF(0.22 if current else 0.13)
        painter.fillRect(rect, colour)
        if page.progress is None:
            return
        colour.setAlphaF(0.38)
        done = QRect(rect)
        if side:
            done.setHeight(int(rect.height() * page.progress))
            if side == "left":                               # (the text reads upwards: it fills upwards)
                done.moveBottom(rect.bottom())
        else:
            done.setWidth(int(rect.width() * page.progress))
        painter.fillRect(done, colour)

    def paint_extras(self, painter: QPainter, index: int, rect: QRect) -> None:
        """Our additions to tab ``index``, drawn in ``rect``: utility tint (and progress
        shading), and the accent line if it is the current tab of the active panel."""
        panel = self.panel
        page = panel.tab_widget.widget(index)
        theme = panel.ctx.theme
        accent = QColor(theme.palette.get("accent", "#3d8ee8"))
        current = index == self.currentIndex()
        side = self.vertical                                 # tabs turned on their side: so is all of this
        self._tint_tool(painter, page, rect.adjusted(0, 0, 0, -1) if side else rect.adjusted(0, 0, -1, 0), current, accent, side)
        # The "system" theme marks the active side of a split differently (a line along the panel's top).
        if current and theme.name != "system" and panel.property("active"):     # see set_highlight
            line = self.ACTIVE_LINE                          # along the tab's outer edge
            if side == "left":
                painter.fillRect(QRect(rect.left(), rect.top(), line, rect.height() - 1), accent)
            elif side == "right":
                painter.fillRect(QRect(rect.right() - line + 1, rect.top(), line, rect.height() - 1), accent)
            else:
                painter.fillRect(QRect(rect.left(), rect.top(), rect.width() - 1, line), accent)

    # -- dragging a tab sideways ------------------------------------------------------
    def moving_tab(self):
        """Qt's floating picture of the tab being dragged, while a drag is on, else None.
        It is a plain QWidget child of the bar, private to Qt (the only one: the scroll
        arrows are QToolButtons, the close buttons QAbstractButtons)."""
        for child in self.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if type(child) is QWidget and child.isVisible():
                return child
        return None

    def dragged_index(self) -> int:
        """Index of the tab being dragged sideways, or -1."""
        if self._pressed_page is None or self.moving_tab() is None:
            return -1
        return self.panel.tab_widget.indexOf(self._pressed_page)

    def mousePressEvent(self, event) -> None:
        self.panel.set_active_panel()
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            index = self.tabAt(pos)
            if self.as_list and index >= 0 and self.has_close_buttons() and \
                    (index == self.currentIndex() or index == self._hover) and \
                    self._close_rect(self.tabRect(index)).contains(pos):
                self._close_pressed = index           # our close button: closes on release
                event.accept()
                return
            self._press_pos = pos
            self._pressed_page = self.panel.tab_widget.widget(index)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._close_pressed >= 0 and event.button() == Qt.MouseButton.LeftButton:
            index, self._close_pressed = self._close_pressed, -1
            if self._close_rect(self.tabRect(index)).contains(event.position().toPoint()):
                self.panel.close_tab(index)
            return
        self._press_pos = None
        if event.button() == Qt.MouseButton.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.panel.close_tab(index)
                return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:                  # noqa: N802
        if self.panel.ctx.settings.get("tabs.wheel", True):
            super().wheelEvent(event)                     # (Qt goes to the next tab, or the one before)
        else:
            event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        index = self.tabAt(event.position().toPoint())
        if index < 0:
            self.panel.open_tab(None, activate=True)
            return
        if event.button() == Qt.MouseButton.LeftButton and \
                gestures.run(self.panel.ctx, gestures.TAB_DOUBLE_CLICK, panel=self.panel, index=index):
            return                               # e.g. "double-click a tab to close it" (Settings -> Keyboard and mouse -> Gestures)
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.as_list and not event.buttons():
            hover = self.tabAt(event.position().toPoint())
            if hover != self._hover:
                self._hover = hover
                self.update()
        # Dragged out of the bar (with other panels to go to): Qt's own drag only moves a tab
        # along the bar, so it becomes a "move this tab to another panel" drag.
        if self._press_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton) and \
                self.tear_off(event.position().toPoint()):
            index = self.tabAt(self._press_pos)
            offset = self._press_pos - self.tabRect(index).topLeft() if index >= 0 else QPoint()
            self._press_pos = None
            # End Qt's own "reorder" drag cleanly before starting ours.
            release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(event.position()),
                                  event.globalPosition(), Qt.MouseButton.LeftButton,
                                  Qt.MouseButton.NoButton, event.modifiers())
            super().mouseReleaseEvent(release)
            if index >= 0:
                self._drag_tab(index, offset)
            return
        super().mouseMoveEvent(event)
        moving = self.moving_tab()              # (Qt creates it once a sideways drag really starts)
        if moving is not None and moving is not self._moving_hooked:
            moving.installEventFilter(self._moving_overlay)
            self._moving_hooked = moving

    TEAR_OFF = 24             # px out of the bar before a tab drag leaves for another panel

    def tear_off(self, pos: QPoint) -> bool:
        """Has a tab pressed in this bar been dragged far enough out of it to go to another
        panel? Out of the bar in any direction - so also sideways past its end, straight
        towards the panel next to this one."""
        if len(self.panel.area.panels) < 2:
            return False
        m = self.TEAR_OFF
        return not QRect(0, 0, self.width(), self.height()).adjusted(-m, -m, m, m).contains(pos)

    def _drag_tab(self, index: int, offset: QPoint = QPoint()) -> None:
        mime = QMimeData()
        mime.setData(TAB_MIME, f"{id(self.panel)}:{index}".encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        picture = self.grab(self.tabRect(index))          # the tab itself follows the mouse
        if picture.isNull():
            picture = self.tabIcon(index).pixmap(24, 24)
        drag.setPixmap(picture)
        drag.setHotSpot(offset if picture.rect().contains(offset) else QPoint(12, 12))
        drag.exec(Qt.DropAction.MoveAction)

    def drop_index(self, pos: QPoint) -> int:
        """Where a tab dropped at ``pos`` goes: before the tab under it (its first half) or
        after it (its second half); past the last tab, at the end."""
        for i in range(self.count()):
            r = self.tabRect(i)
            if r.contains(pos):
                before = pos.y() < r.center().y() if self.vertical else pos.x() < r.center().x()
                return i if before else i + 1
        return self.count()

    # -- drops: tabs from another panel, or files hovering over a tab ---------
    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasFormat(TAB_MIME):
            if tab_source(self.panel, mime) is None:
                event.ignore()                     # (one of our own: Qt's own reordering handles it)
                return
            event.acceptProposedAction()
            self.panel.show_drop_target(True)
        elif mime.hasFormat(INTERNAL_MIME) or mime.hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasFormat(TAB_MIME):
            event.acceptProposedAction()
            at = self.drop_index(event.position().toPoint())
            if at != self._drop_at:
                self._drop_at = at
                self.update()
            return
        # Files held over a tab for a moment: it comes to the front, to drop them in its folder. (At
        # once, every tab on the way to the address bar opened as the mouse passed over it.)
        index = self.tabAt(event.position().toPoint())
        if index != self._held_over:
            self._held_over = index
            wait = int(self.panel.ctx.settings.get("tabs.hold_ms", 500))
            if index >= 0 and index != self.currentIndex() and wait:             # (0: never)
                self._hold_timer.start(wait)
            else:
                self._hold_timer.stop()
        event.ignore()

    def _open_held(self) -> None:
        if 0 <= self._held_over < self.count():
            self.panel.activate(self._held_over, focus=False)

    def _end_hold(self) -> None:
        self._held_over = -1
        self._hold_timer.stop()

    def dragLeaveEvent(self, event) -> None:
        self._end_hold()
        self._end_drop_mark()
        super().dragLeaveEvent(event)

    def _end_drop_mark(self) -> None:
        self.panel.show_drop_target(False)
        if self._drop_at != -1:
            self._drop_at = -1
            self.update()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        self._end_hold()
        self._end_drop_mark()
        source = tab_source(self.panel, mime) if mime.hasFormat(TAB_MIME) else None
        if source is None:
            event.ignore()
            return
        source[0].move_tab_to_panel(source[1], self.panel, at=self.drop_index(event.position().toPoint()))
        event.acceptProposedAction()

    def contextMenuEvent(self, event) -> None:
        index = self.tabAt(event.pos())
        panel = self.panel
        cmds = panel.ctx.commands
        menu = QMenu(self)
        menu.addAction("New tab").triggered.connect(lambda: panel.open_tab(None, activate=True))
        if index >= 0:
            tab = panel.tabs[index]
            menu.addAction("Duplicate tab").triggered.connect(
                lambda: panel.open_tab(None, state=tab.get_state(), index=index + 1))
            menu.addAction("Move to other panel").triggered.connect(lambda: cmds.move_tab_to_other_panel(tab))
            menu.addSeparator()
            menu.addAction("Close tab").triggered.connect(lambda: panel.close_tab(tab))
            menu.addAction("Close other tabs").triggered.connect(lambda: panel.close_others(tab))
            menu.addAction("Close tabs to the right").triggered.connect(lambda: panel.close_right_of(tab))
        menu.addSeparator()
        reopen = menu.addAction("Reopen closed tab")
        reopen.setEnabled(bool(panel.ctx.closed_tabs))
        reopen.triggered.connect(cmds.reopen_closed_tab)
        menu.exec(event.globalPos())


def tab_source(panel: "FilePanel", mime) -> _Optional[tuple]:
    """A dragged tab (TAB_MIME): (its panel, its index) - None if it is one of ``panel``'s own,
    or its panel is gone."""
    panel_id, _, index = bytes(mime.data(TAB_MIME)).decode().partition(":")
    source = next((p for p in panel.area.panels if str(id(p)) == panel_id), None)
    if source is None or source is panel or not index.isdigit():
        return None
    return source, int(index)


class _ActiveOutline(QWidget):
    """The outline around the active panel (with more than one panel): drawn on top of the
    panel's contents, letting every click through, so nothing moves when it comes and goes."""

    def __init__(self, panel: "FilePanel") -> None:
        super().__init__(panel)
        self.panel = panel
        self.drop = False              # a tab dragged from another panel is over this one
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        colour = QColor(self.panel.ctx.theme.palette.get("accent", "#3d8ee8"))
        if self.drop:                  # "drop the tab here": a soft wash and a dashed outline
            wash = QColor(colour)
            wash.setAlphaF(0.10)
            painter.fillRect(self.rect(), wash)
            pen = QPen(colour, 2)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
        else:
            painter.setPen(QPen(colour, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        painter.end()


class FilePanel(QFrame):
    def __init__(self, ctx, area) -> None:
        super().__init__()
        self.setObjectName("PanelFrame")
        self.setProperty("active", False)
        self.setProperty("marked", False)
        self.ctx = ctx
        self.area = area
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tab_bar = TabBar(self)
        self.new_tab_button = plus = QToolButton(self, autoRaise=True, toolTip="New tab (Ctrl+T)")
        plus.setObjectName("NewTabButton")
        plus.setIcon(ctx.icons.symbol("plus", "list-add"))
        plus.clicked.connect(lambda: self.open_tab(None, activate=True))
        # The split menu, right of "+": split this panel, close it, or pick a layout.
        self.split_button = split = QToolButton(self, autoRaise=True, toolTip="Split view and panel layouts")
        split.setObjectName("SplitTabButton")
        split.setIcon(ctx.icons.symbol("split", "view-split-left-right"))
        split.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        split_menu = QMenu(split)
        split_menu.aboutToShow.connect(lambda: self._fill_split_menu(split_menu))
        split.setMenu(split_menu)
        self.tab_widget = TabContainer(self.tab_bar, [plus, split], self)
        self.tab_widget.tabCloseRequested.connect(self.close_tab)
        self.tab_widget.currentChanged.connect(self._on_current_changed)
        self.tab_widget.widthChanged.connect(lambda w: ctx.settings.set("tabs.vertical_width", int(w)))
        layout.addWidget(self.tab_widget)
        self._outline = _ActiveOutline(self)
        self.setAcceptDrops(True)                     # a tab dragged from another panel, dropped anywhere here
        self.apply_tab_position()
        unsub = ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: (self.tab_widget.fit_plus_button(),
                                                                     self._outline.update()))
        self.destroyed.connect(lambda *_: unsub())

    def apply_tab_position(self) -> None:
        """Tabs along the top, or down the left / right side (Settings -> Window -> Tabs)."""
        s = self.ctx.settings
        self.tab_widget.set_position(s.get("tabs.position", "top"), int(s.get("tabs.vertical_width", 220) or 220))
        self.tab_bar.show_close_buttons()
        self.show_titles()

    def show_titles(self) -> None:
        """What the tabs say (Settings -> Window -> Tabs -> A tab says)."""
        whole = self.ctx.settings.get("tabs.title", "name") == "path"
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideLeft if whole else Qt.TextElideMode.ElideRight)      # (the end of a path tells more)
        for tab in self.tabs:
            self.refresh_tab_label(tab)
        self._show_outline()

    def label_of(self, tab) -> str:
        """...the folder's name, or more of the way to it."""
        way = self.ctx.settings.get("tabs.title", "name")
        return tab.title if way == "name" or tab.is_utility else tab.long_title(way == "path")

    def _fill_split_menu(self, menu: QMenu) -> None:
        from .panel_area import LAYOUTS
        self.set_active_panel()                       # the commands act on the active panel: this one
        a = self.ctx.actions.qaction
        menu.clear()
        menu.addAction(a("window.split"))
        menu.addSeparator()
        for action_id in ("window.split_right", "window.split_down", "window.close_panel"):
            menu.addAction(a(action_id))
        menu.addSeparator()
        for name in LAYOUTS:
            menu.addAction(a(f"layout.{name}"))
        self.ctx.actions.sync_checks()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._outline.setGeometry(self.rect())
        self._outline.raise_()

    # -- queries --------------------------------------------------------------
    @property
    def tabs(self) -> List[BrowserTab]:
        return [self.tab_widget.widget(i) for i in range(self.tab_widget.count())]

    @property
    def active_index(self) -> int:
        return self.tab_widget.currentIndex()

    @property
    def active_tab(self) -> Optional[BrowserTab]:
        return self.tab_widget.currentWidget()

    def is_active_panel(self) -> bool:
        return self.area.active_panel is self

    def set_highlight(self, active: bool, split: bool) -> None:
        """The active panel: its current tab gets the accent line (themes). With the
        "system" theme, the active side of a split gets a line along its top instead."""
        marked = active and split
        if self.property("active") != active or self.property("marked") != marked:
            self.setProperty("active", active)
            self.setProperty("marked", marked)
            self.style().unpolish(self)
            self.style().polish(self)
            self.tab_bar.update()
        self._show_outline()

    def _show_outline(self) -> None:
        """Several panels: an outline round the active one - and round one a tab is being dragged to."""
        outline = self._outline
        outline.setGeometry(self.rect())
        marked = bool(self.property("marked")) and self.ctx.settings.get("appearance.panel_outline", True)
        outline.setVisible(marked or outline.drop)
        if outline.isVisible():
            outline.raise_()
        outline.update()

    def show_drop_target(self, on: bool) -> None:
        if self._outline.drop != on:
            self._outline.drop = on
            self._show_outline()

    # -- a tab dragged here from another panel (dropped on the folder, not the tab bar) -----
    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasFormat(TAB_MIME) and tab_source(self, mime) is not None:
            event.acceptProposedAction()
            self.show_drop_target(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(TAB_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.show_drop_target(False)

    def dropEvent(self, event) -> None:
        self.show_drop_target(False)
        mime = event.mimeData()
        source = tab_source(self, mime) if mime.hasFormat(TAB_MIME) else None
        if source is None:
            event.ignore()
            return
        source[0].move_tab_to_panel(source[1], self)            # (at the end of its tabs)
        event.acceptProposedAction()

    # -- tab management --------------------------------------------------------
    @property
    def home(self) -> QWidget:
        return self.tab_widget.home

    def open_tab(self, path: Optional[str] = None, state: Optional[dict] = None,
                 activate: bool = True, index: Optional[int] = None) -> BrowserTab:
        if state is None:
            if path is None:      # "new tab": the current tab's folder (like Dolphin), or what Settings -> Window -> Tabs says
                current, wanted = self.active_tab, self.ctx.settings.get("behaviour.new_tab_folder", "current")
                same = wanted == "current" and current and current.current_folder
                path = "computer://" if wanted == "computer" else current.current_folder if same else self.ctx.commands.start_folder()
            state = {"path": path}
        if utility.is_utility_state(state):
            tab = utility.create(state["utility"], self, self.ctx, state)
        else:
            tab = BrowserTab(self, self.ctx, state)
        self._insert(tab, index, activate)
        return tab

    def open_beside(self, path: str, index: Optional[int] = None, first: bool = True) -> BrowserTab:
        """A folder opened in a new tab from the one on show (a middle click, "Open in new tab"): behind it, or in front at
        once (Settings -> Window -> Tabs). ``first``: of several."""
        return self.open_tab(path, activate=first and bool(self.ctx.settings.get("tabs.to_front", False)), index=index)

    def open_utility(self, kind: str, state: Optional[dict] = None, activate: bool = True,
                     as_tab: bool = False):
        """Open a utility (Search, Rename...): in a window of its own, or as a tab right after the
        current tab - as its page in Settings says (``as_tab``: a tab whatever it says)."""
        utilities = self.ctx.utilities
        if not as_tab and utilities is not None and utilities.wants_window(kind):
            return utilities.open_window(kind, state, activate)
        return self.open_tab(state=dict(state or {}, utility=kind), activate=activate)

    def _insert(self, tab: BrowserTab, index: Optional[int], activate: bool) -> None:
        tab.panel = self
        if index is None:              # next to the current tab, or at the end (Settings -> Window -> Tabs)
            at_end = self.ctx.settings.get("behaviour.new_tab_position", "next") == "end"
            index = self.tab_widget.count() if at_end or not self.tab_widget.count() else self.active_index + 1
        index = self.tab_widget.insertTab(index, tab, tab.icon, self.label_of(tab))
        self.tab_widget.setTabToolTip(index, tab.path)
        if activate or self.tab_widget.count() == 1:
            self.activate(index, focus=activate)

    def activate(self, index: int, focus: bool = True) -> None:
        if 0 <= index < self.tab_widget.count():
            self.tab_widget.setCurrentIndex(index)
            self.set_active_panel(force_event=True)
            if focus:      # keyboard focus and "active panel" must always agree
                self.active_tab.focus_view()

    def cycle_tab(self, delta: int) -> None:
        count = self.tab_widget.count()
        if count:
            self.activate((self.active_index + delta) % count)

    def _index_of(self, index_or_tab) -> int:
        return index_or_tab if isinstance(index_or_tab, int) else self.tab_widget.indexOf(index_or_tab)

    def close_tab(self, index_or_tab, remember: bool = True) -> None:
        index = self._index_of(index_or_tab)
        if not 0 <= index < self.tab_widget.count():
            return
        tab = self.tab_widget.widget(index)
        if remember:
            self.ctx.closed_tabs.append(tab.get_state())
            del self.ctx.closed_tabs[:-MAX_CLOSED]
        self.tab_widget.removeTab(index)
        tab.shutdown()
        tab.deleteLater()
        last = self.tab_widget.count() == 0 and not self.area.is_split
        self._never_empty()
        if last and self.ctx.settings.get("tabs.last_closed", "home") == "quit":
            QTimer.singleShot(0, self.ctx.commands.quit)            # (the click that closed it is over by then)

    def _never_empty(self) -> None:
        """The last tab went: a split side closes, the only one gets a new tab."""
        if self.tab_widget.count() == 0:
            if self.area.is_split:
                self.area.remove_panel(self)
            else:
                self.open_tab(self.ctx.commands.start_folder())

    def close_others(self, keep: BrowserTab) -> None:
        for tab in [t for t in self.tabs if t is not keep]:
            self.close_tab(tab)

    def close_right_of(self, tab: BrowserTab) -> None:
        index = self.tab_widget.indexOf(tab)
        for other in self.tabs[index + 1:]:
            self.close_tab(other)

    def take_tab(self, index_or_tab) -> Optional[BrowserTab]:
        """Remove a tab WITHOUT destroying it (it is moving to another panel)."""
        index = self._index_of(index_or_tab)
        if not 0 <= index < self.tab_widget.count():
            return None
        tab = self.tab_widget.widget(index)
        self.tab_widget.removeTab(index)
        return tab

    def add_existing(self, tab: BrowserTab, activate: bool = True, index: Optional[int] = None) -> None:
        self._insert(tab, self.tab_widget.count() if index is None else index, activate)

    def move_tab_to_panel(self, index_or_tab, other: "FilePanel", at: Optional[int] = None) -> None:
        """Move a tab (and its history, selection...) to ``other``: at the end, or at ``at``."""
        tab = self.take_tab(index_or_tab)
        if tab is None:
            return
        other.add_existing(tab, activate=True, index=at)
        other.set_active_panel(force_event=True)
        tab.focus_view()
        self._never_empty()

    # -- notifications from tabs ---------------------------------------------
    def tab_updated(self, tab: BrowserTab) -> None:
        """A tab's folder/title changed."""
        self.refresh_tab_label(tab)
        if tab is self.active_tab and self.is_active_panel():
            self.ctx.bus.publish(Topics.ACTIVE_LOCATION_CHANGED, path=tab.path, tab=tab)

    def refresh_tab_label(self, tab) -> None:
        """Redraw a tab's title, icon and tooltip - nothing else. For tabs that change their
        look often (the Transfers tab while copying): tab_updated() also tells the whole
        window the location changed, which made the status bar re-measure and flicker."""
        index = self.tab_widget.indexOf(tab)
        if index >= 0:
            label = self.label_of(tab)
            if self.tab_widget.tabBar().tabText(index) != label:
                self.tab_widget.setTabText(index, label)
            self.tab_widget.setTabIcon(index, tab.icon)
            self.tab_widget.setTabToolTip(index, tab.path)

    def refresh_tab_icons(self) -> None:
        for i, tab in enumerate(self.tabs):
            self.tab_widget.setTabIcon(i, tab.icon)

    def _on_current_changed(self, index: int) -> None:
        tab = self.active_tab
        if tab is not None and self.is_active_panel():
            self.ctx.bus.publish(Topics.ACTIVE_LOCATION_CHANGED, path=tab.path, tab=tab)
            self.ctx.bus.publish(Topics.SELECTION_CHANGED, tab=tab)

    def set_active_panel(self, force_event: bool = False) -> None:
        self.area.set_active(self, force_event)

    # -- session ---------------------------------------------------------------
    def get_state(self) -> dict:
        return {"active": self.active_index, "tabs": [t.get_state() for t in self.tabs]}

    def restore(self, state: dict) -> None:
        for tab_state in state.get("tabs") or []:
            if tab_state.get("path") or utility.is_utility_state(tab_state):
                self.open_tab(state=tab_state, activate=False, index=self.tab_widget.count())
        if not self.tabs:
            self.open_tab(self.ctx.commands.start_folder())
        self.activate(int(state.get("active", 0) or 0), focus=False)
