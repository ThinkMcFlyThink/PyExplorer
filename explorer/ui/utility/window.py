"""
Utility windows - any utility tab (Search, Rename, History, Activity, Settings, Disk usage,
Duplicates, Sync, Checksums, Pods) in a window of its own, like Transfers and Compress.

    ctx.utilities.wants_window("search")       its page in Settings, "Opens in": window or tab?
    ctx.utilities.open_window(kind, state)     a new window (or the open one, for those there is one of)
    ctx.utilities.toggle(tab)                  its "Open as tab" / "Open in a window" button

The same UtilityTab widget is used either way. In a window, its ``panel`` is a
small stand-in (_WindowHost) that answers what a tab asks its panel: "open this
folder" goes to the main window's active panel, "my title changed" becomes the
window's title, "close me" closes the window.
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ... import APP_NAME
from ...core.pace import window_first
from ..goes_first import GoesFirst

# Utilities that can live in a window this way (Transfers and Compress have their own).
WINDOWABLE = ("search", "rename", "history", "activity", "settings", "usage", "duplicates", "sync", "checksums", "pods")
SINGLE = ("history", "activity", "settings", "sync", "pods")  # only one of these at a time


class _TabList:
    """What a window offers as ``panel.tab_widget``: one tab."""

    def __init__(self, host: "_WindowHost") -> None:
        self._host = host

    def indexOf(self, tab) -> int:                     # noqa: N802
        return 0 if tab is self._host.tab else -1

    def count(self) -> int:
        return 1

    def widget(self, index: int):
        return self._host.tab if index == 0 else None


class _NoBar:
    def update(self) -> None:
        pass


class _WindowHost:
    """A utility tab's ``panel`` while it is in a window."""

    def __init__(self, ctx, window: "UtilityWindow") -> None:
        self.ctx = ctx
        self.window = self.home = window
        self.tab = None
        self.tab_widget = _TabList(self)
        self.tab_bar = _NoBar()

    @property
    def area(self):
        return self.ctx.main.panel_area

    @property
    def active_tab(self):
        return self.tab

    @property
    def tabs(self) -> list:
        return [self.tab] if self.tab is not None else []

    def open_tab(self, path: Optional[str] = None, state: Optional[dict] = None, activate: bool = True,
                 index: Optional[int] = None):
        """'Open this folder' from a utility window: a tab in the main window's active panel."""
        panel = self.ctx.main.panel_area.active_panel
        tab = panel.open_tab(path, state=state, activate=activate)
        if activate:
            self.ctx.main.raise_()
            self.ctx.main.activateWindow()
        return tab

    def open_utility(self, kind: str, state: Optional[dict] = None, activate: bool = True):
        return self.ctx.main.panel_area.active_panel.open_utility(kind, state, activate)

    def activate(self, index: int = 0, focus: bool = True) -> None:
        self.window.bring_up()

    def close_tab(self, index_or_tab=None, remember: bool = True) -> None:
        self.window.close()

    def tab_updated(self, tab) -> None:
        self.window.update_title()

    def refresh_tab_label(self, tab) -> None:
        self.window.update_title()

    def set_active_panel(self, force_event: bool = False) -> None:
        pass

    def is_active_panel(self) -> bool:
        return False

    def property(self, name: str):                     # (TabBar asks panels whether they are "active")
        return False


class UtilityWindow(GoesFirst, QWidget):
    def __init__(self, ctx, manager: "UtilityWindows") -> None:
        super().__init__(ctx.main, Qt.WindowType.Window)  # a child window: stays with the main one
        self.ctx = ctx
        self.manager = manager
        self.host = _WindowHost(ctx, self)
        self.tab = None
        self.setObjectName("UtilityWindow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._layout = layout
        QShortcut(QKeySequence("Ctrl+W"), self, activated=self.close)
        QShortcut(QKeySequence("Esc"), self, activated=self.close)

    def hold(self, tab) -> None:
        self.tab = self.host.tab = tab
        tab.panel = self.host
        self.addActions([self.ctx.actions.qaction(action) for action in tab.WINDOW_KEYS])
        self._layout.addWidget(tab)
        tab.show()
        geometry = (self.ctx.settings.get("utilities.geometry") or {}).get(tab.KIND, "")
        if not geometry or not self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            self.resize(*tab.WINDOW_SIZE)
        self.update_title()
        tab.set_mode_label(in_window=True)

    def release(self):
        """Give the tab back (it is moving into the main window); the window then closes."""
        tab, self.tab, self.host.tab = self.tab, None, None
        if tab is not None:
            self._save_geometry(tab.KIND)
            self._layout.removeWidget(tab)
            tab.setParent(None)
        return tab

    def update_title(self) -> None:
        if self.tab is not None:
            self.setWindowTitle(f"{self.tab.title} — {APP_NAME}")

    def bring_up(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if self.tab is not None:
            self.tab.focus_view()

    def _save_geometry(self, kind: str) -> None:
        saved = dict(self.ctx.settings.get("utilities.geometry") or {})
        saved[kind] = bytes(self.saveGeometry().toBase64()).decode()
        self.ctx.settings.set("utilities.geometry", saved)

    def closeEvent(self, event) -> None:
        tab, self.tab = self.tab, None
        if tab is not None:
            self._save_geometry(tab.KIND)
            tab.shutdown()
        self.manager.closed(self)
        super().closeEvent(event)
        self.deleteLater()


class UtilityWindows:
    """Opens utilities in windows, and moves them between a window and a tab."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.windows: List[UtilityWindow] = []

    def wants_window(self, kind: str) -> bool:
        return kind in WINDOWABLE and self.ctx.settings.get(f"utilities.{kind}", "window") != "tab"

    def tabs(self) -> list:
        """The utility tabs that are in windows (Commands.all_tabs() adds them)."""
        return [w.tab for w in self.windows if w.tab is not None]

    @window_first()
    def open_window(self, kind: str, state: Optional[dict] = None, activate: bool = True):
        from . import create
        if kind in SINGLE:
            for window in self.windows:
                if window.tab is not None and window.tab.KIND == kind:
                    window.bring_up()
                    return window.tab
        window = UtilityWindow(self.ctx, self)
        tab = create(kind, window.host, self.ctx, dict(state or {}, utility=kind))
        window.hold(tab)
        self.windows.append(window)
        if activate:
            window.bring_up()
        else:
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            window.show()
        return tab

    def adopt(self, tab) -> None:
        """Put an existing tab (taken out of a panel) into a new window."""
        window = UtilityWindow(self.ctx, self)
        window.hold(tab)
        self.windows.append(window)
        window.bring_up()

    def window_of(self, tab) -> Optional[UtilityWindow]:
        return next((w for w in self.windows if w.tab is tab), None)

    def toggle(self, tab) -> None:
        """The tab's "Open as tab" / "Open in a window" button."""
        window = self.window_of(tab)
        if window is not None:                           # window -> a tab in the active panel
            window.release()
            self.windows.remove(window)
            window.hide()
            window.deleteLater()
            panel = self.ctx.main.panel_area.active_panel
            panel.add_existing(tab, activate=True)
            tab.set_mode_label(in_window=False)
            self.ctx.main.raise_()
            self.ctx.main.activateWindow()
            return
        panel = tab.panel                                # a tab -> a window of its own
        panel.take_tab(tab)
        if panel.tab_widget.count() == 0:
            if panel.area.is_split:
                panel.area.remove_panel(panel)
            else:
                panel.open_tab(None)
        tab.setParent(None)
        self.adopt(tab)

    def closed(self, window: UtilityWindow) -> None:
        if window in self.windows:
            self.windows.remove(window)

    def close_all(self) -> None:
        for window in list(self.windows):
            window.close()
