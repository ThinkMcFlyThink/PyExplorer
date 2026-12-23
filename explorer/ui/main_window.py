"""
MainWindow - lays out the pieces:

    ┌ menu bar / toolbar ─────────────────────────────────────────────────┐
    │ sidebar  │  panel area (1 or 2 FilePanels, each with tabs)  │ info    │
    │ (dock)   │──────────────────────────────────────────────────│ (dock,  │
    │          │  terminal (dock, F4)                             │  Alt+P) │
    └ status bar ──────────────────────────────────────────────────────────┘

The sidebar, terminal and info panel are QDockWidgets: they can be resized,
moved to another edge or floated (drag them by their title: "Places", the
terminal's bar, the Info bar), and Qt remembers their layout between sessions.
Settings -> Window -> Layout -> "Lock the side panes" keeps them where they are.
The terminal fits between the sidebar and the Info panel, or spans the whole
width (Settings -> Window -> Terminal).

This class owns very little logic: showing/hiding things, and saving the
window + session on exit. The toolbar is its own piece (toolbar.py).
"""
from __future__ import annotations

import base64
import logging
from functools import cached_property

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QMainWindow, QWidget

from .. import APP_NAME
from ..core.events import Topics
from .goes_first import GoesFirst
from .menubar import build_menubar
from .panel_area import PanelArea
from .sidebar import Sidebar
from .statusbar import StatusBar
from .toolbar import MainToolbar

log = logging.getLogger(__name__)


def _b64(data: QByteArray) -> str:
    return base64.b64encode(bytes(data)).decode("ascii")


def _unb64(text: str) -> QByteArray:
    try:
        return QByteArray(base64.b64decode(text.encode("ascii")))
    except Exception:  # noqa: BLE001
        return QByteArray()


class _DockTitle(QWidget):
    """A slim grip along the top of a dock that has no bar of its own (the sidebar): drag it
    to move the dock, double-click it to float it (QDockWidget does both: we ignore the mouse)."""

    def __init__(self, what: str, parent=None) -> None:
        super().__init__(parent, objectName="DockTitle")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        grip = QLabel("⠶⠶⠶", self, objectName="DockTitleLabel")
        grip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(grip, 1)
        self.setFixedHeight(10)
        self.setToolTip(f"Drag to move the {what} to another side of the window, or out of it")
        self.setCursor(Qt.CursorShape.OpenHandCursor)


class MainWindow(GoesFirst, QMainWindow):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        ctx.main = self
        self.on_exit = None                  # set by app.py: saves everything
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
        self.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowTabbedDocks)

        self.panel_area = PanelArea(ctx, self)
        self.setCentralWidget(self.panel_area)

        self.sidebar = Sidebar(ctx)
        self.sidebar_dock = QDockWidget("Places", self, objectName="SidebarDock")
        self.sidebar_dock.setWidget(self.sidebar)
        self._sidebar_title = _DockTitle("sidebar")              # (when the panes may be moved)
        self._no_title = QWidget()                               # (when they are locked: cleaner)
        self.sidebar_dock.setTitleBarWidget(self._no_title)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.sidebar_dock)
        self.resizeDocks([self.sidebar_dock], [230], Qt.Orientation.Horizontal)

        self.terminal_dock = QDockWidget("Terminal", self, objectName="TerminalDock")      # (empty: see terminal)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.terminal_dock)
        self.resizeDocks([self.terminal_dock], [240], Qt.Orientation.Vertical)
        self.terminal_dock.hide()

        self.info_dock = QDockWidget("Info", self, objectName="InfoDock")
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.info_dock)
        self.resizeDocks([self.info_dock], [310], Qt.Orientation.Horizontal)
        self.info_dock.hide()

        self.setStatusBar(StatusBar(ctx, self))
        self.apply_docks()
        self._unsubs = [ctx.bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, self._on_location)]
        self.destroyed.connect(lambda *_: [u() for u in self._unsubs])

    # -- the panes that start closed: each is made when it is first shown ------------
    @cached_property
    def terminal(self):
        from .terminal_pane import TerminalPane                  # (its terminal emulator alone takes 20 ms to load)
        return self._into(self.terminal_dock, TerminalPane(self.ctx, self.terminal_dock))

    @cached_property
    def info(self):
        from .info_panel import InfoPanel
        return self._into(self.info_dock, InfoPanel(self.ctx, self.info_dock))

    @staticmethod
    def _into(dock: QDockWidget, pane):
        dock.setWidget(pane)
        pane.layout().removeWidget(pane.bar)
        dock.setTitleBarWidget(pane.bar)                         # (its own bar is its title: drag it)
        return pane

    def shutdown(self) -> None:
        """Quitting: the shell ends, and any ffprobe / 7z the Info panel is waiting for."""
        for name in ("terminal", "info"):
            if name in self.__dict__:
                getattr(self, name).shutdown()

    # -- built after actions exist (they need ctx.main) --------------------------
    def build_chrome(self) -> None:
        build_menubar(self, self.ctx)
        self.toolbar = MainToolbar(self.ctx, self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)
        self.apply_chrome()
        self.ctx.actions.sync_checks()

    def apply_chrome(self) -> None:
        """Show / hide the toolbar, status bar and sidebar as the settings say."""
        s = self.ctx.settings
        self.menuBar().setVisible(bool(s.get("appearance.show_menubar", True)))        # (its shortcuts are the window's: they stay)
        self.statusBar().show_parts()
        self.toolbar.setVisible(bool(s.get("appearance.show_toolbar", True)))
        self.statusBar().setVisible(bool(s.get("appearance.show_statusbar", True)))
        if self.isVisible():                            # (before the first show, restore() decides)
            self.sidebar_dock.setVisible(bool(s.get("appearance.show_sidebar", True)))
        self.ctx.actions.sync_checks()

    def apply_docks(self) -> None:
        """The side panes: movable or locked, and how wide the terminal is (settings)."""
        s = self.ctx.settings
        D, F = Qt.DockWidgetArea, QDockWidget.DockWidgetFeature
        full = s.get("terminal.span", "between") == "full"
        self.setCorner(Qt.Corner.BottomLeftCorner, D.BottomDockWidgetArea if full else D.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, D.BottomDockWidgetArea if full else D.RightDockWidgetArea)
        locked = bool(s.get("appearance.lock_panes", False))
        features = F.NoDockWidgetFeatures if locked else F.DockWidgetMovable | F.DockWidgetFloatable
        for dock in (self.sidebar_dock, self.terminal_dock, self.info_dock):
            dock.setFeatures(features)
            dock.setAllowedAreas(D.AllDockWidgetAreas)
        wanted = self._no_title if locked else self._sidebar_title
        if self.sidebar_dock.titleBarWidget() is not wanted:
            self.sidebar_dock.setTitleBarWidget(wanted)

    def createPopupMenu(self):                          # noqa: N802 - right-click on the toolbar or a bar
        return self.toolbar.context_menu(self)

    def on_theme_changed(self) -> None:
        for panel in self.panel_area.panels:
            panel.refresh_tab_icons()

    def _on_location(self, path: str = "", tab=None, **_) -> None:
        """The window title names the current folder (handy in the taskbar and window switcher)."""
        self.show_title(tab)
        if self.ctx.actions is not None:
            self.ctx.actions.sync_checks()               # (some are of the tab: "Changes only")

    def show_title(self, tab=None) -> None:
        tab = tab if tab is not None else self.ctx.commands.active_tab()
        whole = self.ctx.settings.get("appearance.title", "name") == "path"
        title = "" if tab is None else tab.long_title(True) if whole and not tab.is_utility else tab.title
        self.setWindowTitle(f"{title} — {APP_NAME}" if title else APP_NAME)

    # -- terminal / sidebar ----------------------------------------------------
    @property
    def terminal_visible(self) -> bool:
        return self.terminal_dock.isVisible()

    def set_terminal_visible(self, visible: bool) -> None:
        self._show_pane(self.terminal_dock, self.terminal, "terminal.visible", visible)

    @property
    def info_visible(self) -> bool:
        return self.info_dock.isVisible()

    def set_info_visible(self, visible: bool) -> None:
        self._show_pane(self.info_dock, self.info, "info_panel.visible", visible)

    def _show_pane(self, dock: QDockWidget, pane, setting: str, visible: bool) -> None:
        """While hidden, a pane does no work at all (ui/info_panel.py, ui/terminal_pane.py)."""
        dock.setVisible(visible)
        if visible:
            pane.on_shown()
        else:
            pane.on_hidden()
            tab = self.ctx.commands.active_tab()
            if tab:
                tab.focus_view()
        self.ctx.settings.set(setting, visible)
        self.ctx.actions.sync_checks()

    @property
    def sidebar_visible(self) -> bool:
        return self.sidebar_dock.isVisible()

    def set_sidebar_visible(self, visible: bool) -> None:
        self.sidebar_dock.setVisible(visible)
        self.ctx.settings.set("appearance.show_sidebar", visible)
        self.ctx.actions.sync_checks()

    # -- session ---------------------------------------------------------------
    def restore(self, session) -> None:
        s = self.ctx.settings
        if s.get("window.geometry"):
            self.restoreGeometry(_unb64(s.get("window.geometry")))
        if s.get("window.state"):
            self.restoreState(_unb64(s.get("window.state")))
        self.panel_area.restore(session)
        self.sidebar_dock.setVisible(bool(s.get("appearance.show_sidebar", True)))
        self.terminal_dock.setVisible(False)
        if s.get("terminal.visible"):
            self.set_terminal_visible(True)
        self.info_dock.setVisible(False)
        if s.get("info_panel.visible"):
            self.set_info_visible(True)
        self.ctx.actions.sync_checks()

    def session_state(self) -> dict:
        state = self.panel_area.get_state()
        state["closed_tabs"] = self.ctx.closed_tabs[-10:]
        return state

    def save_window_state(self) -> None:
        self.ctx.settings.set("window.geometry", _b64(self.saveGeometry()))
        self.ctx.settings.set("window.state", _b64(self.saveState()))

    confirm_close = None          # set by app.py: e.g. "transfers are running - quit anyway?"

    def _tabs_may_go(self) -> bool:
        count = sum(len(panel.tabs) for panel in self.panel_area.panels)
        if count < 2 or not self.ctx.settings.get("tabs.confirm_quit", False):
            return True
        from . import dialogs
        again = " They will be open again next time." if self.ctx.settings.get("behaviour.restore_session", True) else ""
        return dialogs.confirm(self, "Close PyExplorer", f"{count} tabs are open.{again}", "Close them")

    def closeEvent(self, event) -> None:
        if not self._tabs_may_go() or (self.confirm_close is not None and not self.confirm_close()):
            event.ignore()
            return
        try:
            self.save_window_state()
            if self.on_exit:
                self.on_exit()
        except Exception:  # noqa: BLE001 - never block closing the window
            log.exception("Error while saving on exit")
        super().closeEvent(event)
