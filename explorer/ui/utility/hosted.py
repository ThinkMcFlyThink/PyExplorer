"""
One panel for the whole app that lives in a window of its own or in a utility tab: Transfers and
Compress. The other utilities (window.py) are made anew each time they are opened; this is always the
same panel, with its list. Closing its window or its tab only puts it away, and the work goes on.

    class TransferPanel(HostedPanel)      what is shown: a bar with "Open as tab" and "Clear finished",
                                          and below it ``self.split`` for the rest
    class TransferUI(PanelHost)           where it is: show(), toggle_mode() (the panel's button)
    class TransfersTab(PanelTab)          the tab it can be in (registered in ui/utility/__init__.py)

While something runs, the tab is shaded like a progress bar (TabBar.paintEvent reads ``progress``),
and both the tab and the window say how far it is.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSplitter, QVBoxLayout, QWidget

from ..file_rows import FileRows
from ..goes_first import GoesFirst
from .base import UtilityTab

TICK_MS = 250
FIGURE_SPACE = "\u2007"                       # as wide as a digit: the tab keeps its width from 5 % to 100 %


class HostedPanel(FileRows, QWidget):
    mode_requested = Signal()                     # the "Open as tab / in a window" button

    def __init__(self, ctx, summary: str = "", clear_tip: str = "", parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QFrame(self, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        self.summary_label = QLabel(summary, self, objectName="Dim")
        row.addWidget(self.summary_label, 1)
        self.mode_btn = QPushButton("Open as tab", self)
        self.mode_btn.clicked.connect(self.mode_requested.emit)
        self.clear_btn = QPushButton("Clear finished", self)
        self.clear_btn.setToolTip(clear_tip)
        self.clear_btn.clicked.connect(self._clear)
        row.addWidget(self.mode_btn)
        row.addWidget(self.clear_btn)
        outer.addWidget(bar)
        self.split = QSplitter(Qt.Orientation.Vertical, self)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)              # a 1px line like everywhere else (Qt keeps a 5px grab area)
        outer.addWidget(self.split, 1)

    @property
    def panel(self):
        """Where folders open from here (file_rows.py)."""
        return self.ctx.main.panel_area.active_panel

    def _open_tab(self, path: str, n: int = 0, activate: bool = True):
        tab = super()._open_tab(path, n, activate)
        if activate:
            self.ctx.main.raise_()
            self.ctx.main.activateWindow()
        return tab

    def set_mode_label(self, in_tab: bool) -> None:
        self.mode_btn.setText("Open in a window" if in_tab else "Open as tab")
        self.mode_btn.setToolTip("Move this to its own window" if in_tab else "Move this into the main window, as a tab")

    def _clear(self) -> None:
        raise NotImplementedError

    def refresh(self) -> None:
        raise NotImplementedError


class PanelWindow(GoesFirst, QWidget):
    """Closing it only hides it."""

    def __init__(self, ctx, title: str, geometry_key: str, size=(900, 640)) -> None:
        # A child window of the main window: it stays with it (and on Windows shares its taskbar button).
        super().__init__(ctx.main, Qt.WindowType.Window)
        self.ctx, self._title, self._key = ctx, title, geometry_key
        self.setWindowTitle(title)
        # (no setWindowIcon with our painted icons: Qt keeps window icons until after Python has
        #  shut down, and a Python icon engine destroyed then crashes the exit. The app icon is used.)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        geometry = ctx.settings.get(geometry_key) or ""
        if not geometry or not self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            self.resize(*size)

    def set_panel(self, panel: QWidget) -> None:
        self.layout().addWidget(panel)
        panel.show()

    def set_progress(self, progress: Optional[float]) -> None:
        self.setWindowTitle(self._title if progress is None else f"{progress * 100:.0f} % · {self._title}")

    def closeEvent(self, event) -> None:
        self.ctx.settings.set(self._key, bytes(self.saveGeometry().toBase64()).decode())
        super().closeEvent(event)


class PanelTab(UtilityTab):
    HOST = ""                                     # the PanelHost's name in the AppContext

    def __init__(self, panel, ctx, state: Optional[dict] = None) -> None:
        super().__init__(panel, ctx, state)
        self.header.hide()                        # the panel has its own bar; the tab itself says what it is
        self.host.adopt_tab(self)

    @property
    def host(self) -> "Optional[PanelHost]":
        return getattr(self.ctx, self.HOST, None)

    def build(self, body: QVBoxLayout) -> None:
        self._body = body

    def set_panel(self, panel: QWidget) -> None:
        self._body.addWidget(panel)
        panel.show()

    @property
    def progress(self) -> Optional[float]:
        """0..1 while something runs, else None."""
        return self.host.progress() if self.host else None

    @property
    def title(self) -> str:
        p = self.progress
        return self.TITLE if p is None else f"{self.TITLE} {f'{p * 100:.0f}'.rjust(3, FIGURE_SPACE)} %"

    def focus_view(self) -> None:
        panel = self.host.panel if self.host else None
        (panel.list if panel is not None else self).setFocus()

    def shutdown(self) -> None:
        if self.host:
            self.host.tab_closing(self)
        super().shutdown()


class PanelHost:
    KIND = ""                                     # the utility's kind
    TITLE = ""
    WHERE = ""                                    # the setting that says where it starts: "window" | "tab"
    GEOMETRY = ""                                 # ...and the one that keeps the window's size and place
    SIZE = (900, 640)

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.panel: Optional[HostedPanel] = None
        self.window: Optional[PanelWindow] = None
        self.tab: Optional[PanelTab] = None
        self.in_tab = self._starts_in_tab()
        self.timer = QTimer(ctx.main)             # runs while something is going on (see _tick)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)

    # -- for subclasses ----------------------------------------------------------------
    def make_panel(self) -> HostedPanel:
        raise NotImplementedError

    def progress(self) -> Optional[float]:
        """0..1 over everything that runs, or None: nothing does."""
        raise NotImplementedError

    # -- where the panel is ------------------------------------------------------------
    def _starts_in_tab(self) -> bool:
        return self.ctx.settings.get(self.WHERE, "window") == "tab"

    def _ensure_panel(self) -> HostedPanel:
        if self.panel is None:
            self.panel = self.make_panel()
            self.panel.mode_requested.connect(self.toggle_mode)
        self.panel.set_mode_label(self.in_tab)
        return self.panel

    def show(self, activate: bool = True) -> None:
        panel = self._ensure_panel()
        if self.in_tab:
            self._show_tab(activate)
        else:
            self._show_window(activate)
        panel.refresh()

    def _show_window(self, activate: bool) -> None:
        if self.window is None:
            self.window = PanelWindow(self.ctx, self.TITLE, self.GEOMETRY, self.SIZE)
        if self.panel.parent() is not self.window:
            self.window.set_panel(self.panel)
        if not self.window.isVisible():
            self.window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
            if self.window.windowHandle() is not None:
                # Qt passes the attribute on only when it creates the window, the first time: opened
                # once by hand, it then took the keyboard away whenever it opened by itself.
                self.window.windowHandle().setProperty("_q_showWithoutActivating", not activate)
            self.window.show()
            self.window.raise_()
        if activate:
            self.window.raise_()
            self.window.activateWindow()

    def _show_tab(self, activate: bool) -> None:
        if self.tab is None:
            self.ctx.main.panel_area.active_panel.open_utility(self.KIND, activate=activate)     # -> adopt_tab
        elif activate:
            self.tab.panel.activate(self.tab.panel.tab_widget.indexOf(self.tab))

    def adopt_tab(self, tab: PanelTab) -> None:
        """Its tab was created (by show(), the menu, or session restore): the panel moves in."""
        if self.tab is not None and self.tab is not tab:
            old, self.tab = self.tab, None
            old.panel.close_tab(old, remember=False)
        self.tab = tab
        self.in_tab = True
        tab.set_panel(self._ensure_panel())
        if self.window is not None:
            self.window.hide()
        self._tick()

    def tab_closing(self, tab: PanelTab) -> None:
        if tab is not self.tab:
            return
        self.tab = None
        if self.panel is not None:
            self.panel.setParent(None)            # keep it (and its list) for next time
        self.in_tab = self._starts_in_tab()

    def toggle_mode(self) -> None:
        """The panel's "Open as tab / in a window" button."""
        if self.in_tab:
            tab, self.in_tab = self.tab, False
            self._show_window(True)               # moves the panel out of the tab first
            if tab is not None:
                self.tab = None
                tab.panel.close_tab(tab, remember=False)
        else:
            self.in_tab = True
            if self.window is not None:
                self.window.hide()
            self._show_tab(True)
        if self.panel is not None:
            self.panel.set_mode_label(self.in_tab)

    # -- how far it is (timer) ---------------------------------------------------------------
    def _tick(self) -> None:
        progress = self.progress()
        if self.panel is not None and self.panel.isVisible():
            self.panel.refresh()
        if self.window is not None:
            self.window.set_progress(progress)
        if self.tab is not None:
            self.tab.panel.refresh_tab_label(self.tab)      # not tab_updated(): see there
            self.tab.panel.tab_bar.update()
        if progress is None and self.timer.isActive():
            self.timer.stop()
