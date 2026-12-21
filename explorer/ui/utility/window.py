"""
Utility windows - any utility tab (Search, Rename, History, Activity, Settings,
Disk usage, Duplicates, Checksums) in a window of its own, like Transfers and Compress.

    ctx.utilities.wants_window("search")       Settings -> Behaviour -> Utilities: window or tab?
    ctx.utilities.open_window(kind, state)     a new window (or the open one, for those there is one of)
    ctx.utilities.toggle(tab)                  its "Open as tab" / "Open in a window" button

Sync works with several folders side by side, which needs the width: instead of a tab it
takes the place of all the panels (UtilityCover). They are back as they were with its "Back
to the panels", or when you open a folder; so is Sync, when you open it again.

The same UtilityTab widget is used either way. In a window, its ``panel`` is a
small stand-in (_WindowHost) that answers what a tab asks its panel: "open this
folder" goes to the main window's active panel, "my title changed" becomes the
window's title, "close me" closes the window.
"""
from __future__ import annotations

from typing import List, Optional, Union

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ... import APP_NAME
from ...core.events import Topics

# Utilities that can live in a window this way (Transfers and Compress have their own).
WINDOWABLE = ("search", "rename", "history", "activity", "settings", "usage", "duplicates", "sync", "checksums")
SINGLE = ("history", "activity", "settings", "sync")  # only one of these at a time
IN_PLACE = ("sync",)                                  # in place of the panels, where the others are a tab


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
    """A utility tab's ``panel`` while it is in a window (or in place of the panels)."""

    def __init__(self, ctx, window: "Union[UtilityWindow, UtilityCover]") -> None:
        self.ctx = ctx
        self.window = window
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


class UtilityWindow(QWidget):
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
        self._layout.addWidget(tab)
        tab.show()
        geometry = (self.ctx.settings.get("utilities.geometry") or {}).get(tab.KIND, "")
        if not geometry or not self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            self.resize(1000, 680)
        self.update_title()
        if hasattr(tab, "set_mode_label"):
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


class UtilityCover(QWidget):
    """In place of the panels: a "window" inside the main one, with the same few functions."""

    def __init__(self, ctx, manager: "UtilityWindows") -> None:
        super().__init__()
        self.ctx = ctx
        self.manager = manager
        self.host = _WindowHost(ctx, self)
        self.tab = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)

    @property
    def area(self):
        return self.ctx.main.panel_area

    def hold(self, tab) -> None:
        self.tab = self.host.tab = tab
        tab.panel = self.host
        self._layout.addWidget(tab)
        tab.show()
        tab.set_mode_label(in_window=False)

    def release(self):
        tab, self.tab, self.host.tab = self.tab, None, None
        if tab is not None:
            self._layout.removeWidget(tab)
            tab.setParent(None)
        self.put_away()
        return tab

    def update_title(self) -> None:
        if self.tab is not None and self.area.covered_by is self:
            self.ctx.bus.publish(Topics.ACTIVE_LOCATION_CHANGED, path=self.tab.path, tab=self.tab)

    def bring_up(self) -> None:
        self.area.cover(self)
        self.update_title()
        if self.tab is not None:
            self.tab.focus_view()

    def put_away(self) -> None:
        """The panels again. (It is still here, as it is.)"""
        if self.area.covered_by is self:
            self.area.uncover()

    def close(self) -> bool:
        tab = self.release()
        if tab is not None:
            tab.shutdown()
            tab.deleteLater()
        self.manager.closed(self)
        self.setParent(None)
        self.deleteLater()
        return True


class UtilityWindows:
    """Opens utilities in windows, and moves them between a window and a tab."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.windows: List[Union[UtilityWindow, UtilityCover]] = []

    def wants_window(self, kind: str) -> bool:
        """...or the place of the panels: not a tab."""
        return kind in IN_PLACE or kind in WINDOWABLE and self.ctx.settings.get(f"utilities.{kind}", "window") == "window"

    def tabs(self) -> list:
        """The utility tabs that are in windows (Commands.all_tabs() adds them)."""
        return [w.tab for w in self.windows if w.tab is not None]

    def open_window(self, kind: str, state: Optional[dict] = None, activate: bool = True):
        from . import create
        if kind in SINGLE:
            for window in self.windows:
                if window.tab is not None and window.tab.KIND == kind:
                    window.bring_up()
                    return window.tab
        in_place = kind in IN_PLACE and self.ctx.settings.get(f"utilities.{kind}", "panels") != "window"
        window = UtilityCover(self.ctx, self) if in_place else UtilityWindow(self.ctx, self)
        tab = create(kind, window.host, self.ctx, dict(state or {}, utility=kind))
        window.hold(tab)
        self.windows.append(window)
        if activate:
            window.bring_up()
        else:
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            window.show()
        return tab

    def adopt(self, tab, in_place: bool = False) -> None:
        """Put an existing tab (taken out of a panel) into a new window."""
        window = UtilityCover(self.ctx, self) if in_place else UtilityWindow(self.ctx, self)
        window.hold(tab)
        self.windows.append(window)
        window.bring_up()

    def window_of(self, tab) -> "Union[UtilityWindow, UtilityCover, None]":
        return next((w for w in self.windows if w.tab is tab), None)

    def toggle(self, tab) -> None:
        """The tab's "Open as tab" / "Open in a window" button."""
        window = self.window_of(tab)
        if window is not None:                           # window -> a tab in the active panel
            was_window = isinstance(window, UtilityWindow)
            window.release()
            self.windows.remove(window)
            window.hide()
            window.deleteLater()
            if tab.KIND in IN_PLACE:                     # (or in place of the panels, and back)
                self.adopt(tab, in_place=was_window)
                if was_window:
                    self.ctx.main.raise_()
                    self.ctx.main.activateWindow()
                return
            panel = self.ctx.main.panel_area.active_panel
            panel.add_existing(tab, activate=True)
            if hasattr(tab, "set_mode_label"):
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

    def closed(self, window: "Union[UtilityWindow, UtilityCover]") -> None:
        if window in self.windows:
            self.windows.remove(window)

    def close_all(self) -> None:
        for window in list(self.windows):
            window.close()
