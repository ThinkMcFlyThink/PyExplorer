"""
FilePanel - a tab bar plus its tabs. The window shows one panel, or two side
by side in split ("commander") mode - see panel_area.py.

New tabs always open in the panel where the action happened, because every
tab knows its own panel (``tab.panel``) and calls ``tab.panel.open_tab``.

TabBar extras: middle-click closes, double-click on empty space opens a new
tab, drag a tab sideways to reorder, drag it down/away and drop it on the
other panel's tab bar to move it there. While dragging files, hovering over
a tab switches to it so you can drop into that folder.

Tabs can also run down the left or right side (Settings -> Behaviour -> Tabs):
then the bar draws each tab itself, as a row with its icon, name and a close
button (Qt's own vertical tabs turn the text sideways).

With more than one panel, the active one has an outline in the theme's accent.
"""
from __future__ import annotations

from typing import List, Optional

from typing import Optional as _Optional

from PySide6.QtCore import QEvent, QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QDrag, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QFrame, QMenu, QStyle, QTabBar, QToolButton, QVBoxLayout, QWidget

from ..core import gestures
from ..core.events import Topics
from ..core.platform_info import home
from .models.file_model import INTERNAL_MIME
from . import symbols, utility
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
        if bar.vertical:                              # tabs down a side: we draw the whole tab
            painter = QPainter(obj)
            bar.paint_vertical_tab(painter, index, QRect(obj.rect()), floating=True)
            painter.end()
            return True
        obj.event(event)                              # Qt draws the tab's picture first...
        overlap = bar.style().pixelMetric(QStyle.PixelMetric.PM_TabBarTabOverlap, None, bar)
        painter = QPainter(obj)                       # ...then our extras on top
        bar.paint_extras(painter, index, obj.rect().adjusted(overlap, 0, -overlap, 0))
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
        self._hover = -1                   # vertical tabs: the row under the mouse
        self._close_pressed = -1           # ...and a press on its close button

    ACTIVE_LINE = 2           # px: the accent line along the top of the current tab

    # -- tabs down the left / right side ----------------------------------------------
    def set_vertical(self, side: _Optional[str]) -> None:
        """None: along the top. "left" / "right": a list down that side of the panel."""
        self.vertical = side if side in ("left", "right") else None
        if self.vertical is None:
            self.setShape(QTabBar.Shape.RoundedNorth)
            self.setTabsClosable(True)
        else:
            self.setShape(QTabBar.Shape.RoundedWest if self.vertical == "left" else QTabBar.Shape.RoundedEast)
            self.setTabsClosable(False)            # (we draw our own: Qt centres them in a vertical tab)
        self.setMouseTracking(self.vertical is not None)
        self._hover = -1
        self.updateGeometry()
        self.update()

    def row_height(self) -> int:
        return max(28, self.fontMetrics().height() + 14)

    def tabSizeHint(self, index: int) -> QSize:          # noqa: N802
        if self.vertical is None:
            return super().tabSizeHint(index)
        return QSize(max(120, self.width()), self.row_height())

    def minimumTabSizeHint(self, index: int) -> QSize:   # noqa: N802
        if self.vertical is None:
            return super().minimumTabSizeHint(index)
        return QSize(120, self.row_height())

    def sizeHint(self) -> QSize:                          # noqa: N802
        if self.vertical is None:
            return super().sizeHint()
        return QSize(220, self.row_height() * max(1, self.count()))

    def minimumSizeHint(self) -> QSize:                   # noqa: N802
        if self.vertical is None:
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
        if getattr(page, "is_utility", False):
            tint = QColor(accent)
            tint.setAlphaF(0.22 if current else 0.13)
            painter.fillRect(rect, tint)
            progress = getattr(page, "progress", None)
            if progress is not None:
                done = QColor(accent)
                done.setAlphaF(0.38)
                painter.fillRect(QRect(rect.left(), rect.top(), int(rect.width() * progress), rect.height()), done)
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
        show_close = (current or hovered) and not floating
        right = (self._close_rect(rect).left() - 6) if show_close else rect.right() - 8
        text_colour = QColor(pal.get("fg" if (current or hovered or floating) else "fg_dim", "#cccccc"))
        painter.setPen(text_colour)
        text = self.fontMetrics().elidedText(self.tabText(index), Qt.TextElideMode.ElideRight, max(10, right - x))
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
        if self.vertical is not None:
            self._paint_vertical()
            return
        super().paintEvent(event)
        dragged = self.dragged_index()
        painter = QPainter(self)
        for i in range(self.count()):
            if i != dragged:
                self.paint_extras(painter, i, self.tabRect(i))
        painter.end()

    def paint_extras(self, painter: QPainter, index: int, rect: QRect) -> None:
        """Our additions to tab ``index``, drawn in ``rect``: utility tint (and progress
        shading), and the accent line if it is the current tab of the active panel."""
        panel = self.panel
        page = panel.tab_widget.widget(index)
        theme = panel.ctx.theme
        accent = QColor(theme.palette.get("accent", "#3d8ee8"))
        current = index == self.currentIndex()
        if getattr(page, "is_utility", False):
            tint = QColor(accent)
            tint.setAlphaF(0.22 if current else 0.13)
            painter.fillRect(rect.adjusted(0, 0, -1, 0), tint)
            progress = getattr(page, "progress", None)       # e.g. the Transfers tab while copying
            if progress is not None:
                done = QColor(accent)
                done.setAlphaF(0.38)
                painter.fillRect(QRect(rect.left(), rect.top(), int((rect.width() - 1) * progress), rect.height()), done)
        # The "system" theme marks the active side of a split differently (a line along the panel's top).
        if current and theme.name != "system" and panel.property("active"):     # see set_highlight
            painter.fillRect(QRect(rect.left(), rect.top(), rect.width() - 1, self.ACTIVE_LINE), accent)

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
            if self.vertical is not None and index >= 0 and \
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

    def mouseDoubleClickEvent(self, event) -> None:
        index = self.tabAt(event.position().toPoint())
        if index < 0:
            self.panel.open_tab(None, activate=True)
            return
        if event.button() == Qt.MouseButton.LeftButton and \
                gestures.run(self.panel.ctx, gestures.TAB_DOUBLE_CLICK, panel=self.panel, index=index):
            return                               # e.g. "double-click a tab to close it" (Settings -> Gestures)
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.vertical is not None and not event.buttons():
            hover = self.tabAt(event.position().toPoint())
            if hover != self._hover:
                self._hover = hover
                self.update()
        # Dragged far out of the bar (below / above it, or beside a vertical one):
        # turn it into a "move tab to other panel" drag.
        if self._press_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if self.vertical is None:
                pos, limit = event.position().y(), self.height()
            else:
                pos, limit = event.position().x(), self.width()
            if pos < -30 or pos > limit + 30:
                index = self.tabAt(self._press_pos)
                self._press_pos = None
                # End Qt's own "reorder" drag cleanly before starting ours.
                release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(event.position()),
                                      event.globalPosition(), Qt.MouseButton.LeftButton,
                                      Qt.MouseButton.NoButton, event.modifiers())
                super().mouseReleaseEvent(release)
                if index >= 0:
                    self._drag_tab(index)
                return
        super().mouseMoveEvent(event)
        moving = self.moving_tab()              # (Qt creates it once a sideways drag really starts)
        if moving is not None and moving is not self._moving_hooked:
            moving.installEventFilter(self._moving_overlay)
            self._moving_hooked = moving

    def _drag_tab(self, index: int) -> None:
        mime = QMimeData()
        mime.setData(TAB_MIME, f"{id(self.panel)}:{index}".encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.tabIcon(index).pixmap(24, 24))
        drag.exec(Qt.DropAction.MoveAction)

    # -- drops: tabs from the other panel, or files hovering over a tab ---------
    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasFormat(TAB_MIME) or mime.hasFormat(INTERNAL_MIME) or mime.hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasFormat(TAB_MIME):
            event.acceptProposedAction()
            return
        index = self.tabAt(event.position().toPoint())      # files: switch to the hovered tab
        if index >= 0 and index != self.currentIndex():
            self.panel.activate(index, focus=False)
        event.ignore()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        if not mime.hasFormat(TAB_MIME):
            event.ignore()
            return
        panel_id, _, index = bytes(mime.data(TAB_MIME)).decode().partition(":")
        source = next((p for p in self.panel.area.panels if str(id(p)) == panel_id), None)
        if source is not None and source is not self.panel:
            source.move_tab_to_panel(int(index), self.panel)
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


class _ActiveOutline(QWidget):
    """The outline around the active panel (with more than one panel): drawn on top of the
    panel's contents, letting every click through, so nothing moves when it comes and goes."""

    def __init__(self, panel: "FilePanel") -> None:
        super().__init__(panel)
        self.panel = panel
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        colour = QColor(self.panel.ctx.theme.palette.get("accent", "#3d8ee8"))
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
        self._plus = plus
        self._outline = _ActiveOutline(self)
        self.apply_tab_position()
        unsub = ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: (self.tab_widget.fit_plus_button(),
                                                                     self._outline.update()))
        self.destroyed.connect(lambda *_: unsub())

    def apply_tab_position(self) -> None:
        """Tabs along the top, or down the left / right side (Settings -> Behaviour -> Tabs)."""
        s = self.ctx.settings
        self.tab_widget.set_position(s.get("tabs.position", "top"), int(s.get("tabs.vertical_width", 220) or 220))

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
        self._outline.setGeometry(self.rect())
        self._outline.setVisible(marked)              # several panels: an outline round the active one
        if marked:
            self._outline.raise_()

    # -- tab management --------------------------------------------------------
    def open_tab(self, path: Optional[str] = None, state: Optional[dict] = None,
                 activate: bool = True, index: Optional[int] = None) -> BrowserTab:
        if state is None:
            if path is None:      # "new tab": the current tab's folder (like Dolphin), or home (Settings -> Behaviour)
                current = self.active_tab
                same = self.ctx.settings.get("behaviour.new_tab_folder", "current") != "home"
                path = current.current_folder if same and current and current.current_folder else home()
            state = {"path": path}
        if utility.is_utility_state(state):
            tab = utility.create(state["utility"], self, self.ctx, state)
        else:
            tab = BrowserTab(self, self.ctx, state)
        self._insert(tab, index, activate)
        return tab

    def open_utility(self, kind: str, state: Optional[dict] = None, activate: bool = True,
                     as_tab: bool = False):
        """Open a utility (Search, Rename...): in a window of its own, or as a tab right after the
        current tab - as Settings -> Behaviour -> Utilities says (``as_tab``: a tab whatever it says)."""
        utilities = self.ctx.utilities
        if not as_tab and utilities is not None and utilities.wants_window(kind):
            return utilities.open_window(kind, state, activate)
        return self.open_tab(state=dict(state or {}, utility=kind), activate=activate)

    def _insert(self, tab: BrowserTab, index: Optional[int], activate: bool) -> None:
        tab.panel = self
        if index is None:              # next to the current tab, or at the end (Settings -> Behaviour)
            at_end = self.ctx.settings.get("behaviour.new_tab_position", "next") == "end"
            index = self.tab_widget.count() if at_end or not self.tab_widget.count() else self.active_index + 1
        index = self.tab_widget.insertTab(index, tab, tab.icon, tab.title)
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
        if self.tab_widget.count() == 0:
            if self.area.is_split:
                self.area.remove_panel(self)      # last tab of a split side closes that side
            else:
                self.open_tab(home())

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

    def add_existing(self, tab: BrowserTab, activate: bool = True) -> None:
        self._insert(tab, self.tab_widget.count(), activate)

    def move_tab_to_panel(self, index_or_tab, other: "FilePanel") -> None:
        tab = self.take_tab(index_or_tab)
        if tab is None:
            return
        other.add_existing(tab, activate=True)
        other.set_active_panel(force_event=True)
        tab.focus_view()
        if self.tab_widget.count() == 0:
            if self.area.is_split:
                self.area.remove_panel(self)
            else:
                self.open_tab(home())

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
            if self.tab_widget.tabBar().tabText(index) != tab.title:
                self.tab_widget.setTabText(index, tab.title)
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
            self.open_tab(home())
        self.activate(int(state.get("active", 0) or 0), focus=False)
