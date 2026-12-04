"""
Tests for the window's chrome: utility windows, vertical tabs, the split button
on the tab bar, the active panel's outline, the side panes, the Badges column,
the status bar and the transfer speed graph.

    python tests/test_chrome.py
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-chrome-")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDockWidget, QToolButton  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
spin(timeout=0.3)
root = tempfile.mkdtemp(prefix="pyx-chrome-data-")
for name in ("alpha", "beta"):
    os.mkdir(os.path.join(root, name))
open(os.path.join(root, "notes.txt"), "w").close()
area = main.panel_area
tab = ctx.commands.active_tab()
tab.navigate(root)
spin(lambda: tab.path == root and not tab._loading)

print("utility windows")
ctx.commands.open_history()
check(spin(lambda: len(ctx.utilities.windows) == 1) and ctx.utilities.windows[0].tab.KIND == "history",
      "History opens in a window of its own (the default)")
ctx.commands.open_history()
check(len(ctx.utilities.windows) == 1, "...and there is only one")
history = ctx.utilities.windows[0].tab
check(history in list(ctx.commands.all_tabs()), "the app knows it (e.g. for refreshes)")
check(history.mode_btn.text() == "Open as tab", "its button says it can become a tab")
history.mode_btn.click()
check(spin(lambda: not ctx.utilities.windows and area.active_panel.active_tab is history),
      "'Open as tab' puts it in the main window")
check(history.mode_btn.text() == "Open in a window", "...and the button turns round")
history.mode_btn.click()
check(spin(lambda: len(ctx.utilities.windows) == 1 and ctx.utilities.windows[0].tab is history)
      and history not in area.active_panel.tabs, "'Open in a window' takes it back out")
window = ctx.utilities.windows[0]
window.close()
check(spin(lambda: not ctx.utilities.windows), "closing the window closes it")
ctx.settings.set("utilities.search", "tab")
ctx.commands.open_search([root])
check(spin(lambda: getattr(ctx.commands.active_tab(), "KIND", "") == "search") and not ctx.utilities.windows,
      "Settings: a utility set to 'tab' opens as a tab")
area.active_panel.close_tab(ctx.commands.active_tab())
ctx.settings.set("utilities.search", "window")
ctx.commands.open_search([root])
spin(lambda: ctx.utilities.windows)
search = ctx.utilities.windows[-1].tab
search.navigate(os.path.join(root, "alpha"))
check(spin(lambda: ctx.commands.active_tab().path == os.path.join(root, "alpha")),
      "opening a folder from a utility window opens it in the main window")
ctx.utilities.close_all()

print("the split button on the tab bar")
panel = area.panels[0]
check(isinstance(panel.split_button, QToolButton) and panel.split_button.text() == ""
      and not panel.split_button.icon().isNull()
      and panel.split_button.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup,
      "each panel has a split button next to +, an icon that opens a menu")
buttons = panel.tab_widget._button_box.findChildren(QToolButton)
check(buttons == [panel.new_tab_button, panel.split_button] or
      [b for b in buttons if b in (panel.new_tab_button, panel.split_button)] == [panel.new_tab_button,
                                                                               panel.split_button],
      "...to the right of the + button")
menu = panel.split_button.menu()
menu.aboutToShow.emit()
texts = [a.text() for a in menu.actions() if a.text()]
check("Split right" in texts and "Four (2 × 2)" in texts and "Split view" in texts, "the menu: splits and layouts")
from explorer.ui import toolbar as toolbar_mod  # noqa: E402
check("@split" not in toolbar_mod.DEFAULT and "@split" in toolbar_mod.WIDGETS,
      "it is off the default toolbar, but can still be added")

print("splitting: the outline, the tick, closing the last tab")
right = area.split_panel(panel, "right")
spin(timeout=0.2)
check(right._outline.isVisible() and not panel._outline.isVisible(), "the active panel has an outline")
panel.set_active_panel()
spin(timeout=0.1)
check(panel._outline.isVisible() and not right._outline.isVisible(), "...which follows the active panel")
check(ctx.actions.qaction("window.split").isChecked(), "Split view is ticked with two panels")
right.close_tab(right.active_tab)
check(spin(lambda: len(area.panels) == 1), "closing the last tab of a side closes that side")
check(not ctx.actions.qaction("window.split").isChecked(), "...and Split view is no longer ticked")
check(not area.panels[0]._outline.isVisible(), "one panel: no outline")

print("vertical tabs")
panel = area.panels[0]
panel.open_tab(os.path.join(root, "beta"), activate=False)
ctx.settings.set("tabs.position", "left")
ctx.commands.apply_tabs()
spin(timeout=0.3)
bar = panel.tab_bar
check(bar.vertical == "left" and bar.shape() == bar.Shape.RoundedWest and not bar.tabsClosable(),
      "tabs down the left side")
check(panel.tab_widget.strip.x() < panel.tab_widget._stack.x(), "...the list is left of the folder")
rect = bar.tabRect(1)
check(rect.width() >= 120 and rect.height() == bar.row_height() and bar.tabRect(0).bottom() < rect.top(),
      "each tab is a row, one under the other")
count = bar.count()
bar._hover = 1
close = bar._close_rect(rect).center()
QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, close)
check(spin(lambda: bar.count() == count - 1), "the × on a row closes that tab")
ctx.settings.set("tabs.position", "right")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical == "right" and panel.tab_widget.strip.x() > panel.tab_widget._stack.x(), "or down the right side")
ctx.settings.set("tabs.position", "top")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical is None and bar.tabsClosable() and bar.shape() == bar.Shape.RoundedNorth, "and back along the top")

print("the side panes and the terminal")
docks = (main.sidebar_dock, main.terminal_dock, main.info_dock)
check(all(d.features() & QDockWidget.DockWidgetFeature.DockWidgetMovable for d in docks),
      "the sidebar, terminal and Info panel can be dragged elsewhere")
check(main.sidebar_dock.titleBarWidget() is main._sidebar_title and main.terminal_dock.titleBarWidget()
      is main.terminal.bar and main.info_dock.titleBarWidget() is main.info.bar, "...by their title bars")
ctx.settings.set("appearance.lock_panes", True)
ctx.commands.apply_docks()
check(all(not (d.features() & QDockWidget.DockWidgetFeature.DockWidgetMovable) for d in docks)
      and main.sidebar_dock.titleBarWidget() is main._no_title, "locked: they stay put, no grip")
ctx.settings.set("appearance.lock_panes", False)
check(main.corner(Qt.Corner.BottomLeftCorner) == Qt.DockWidgetArea.LeftDockWidgetArea,
      "the terminal fits between the side panes (default)")
ctx.settings.set("terminal.span", "full")
ctx.commands.apply_docks()
check(main.corner(Qt.Corner.BottomLeftCorner) == Qt.DockWidgetArea.BottomDockWidgetArea
      and main.corner(Qt.Corner.BottomRightCorner) == Qt.DockWidgetArea.BottomDockWidgetArea,
      "...or takes the window's whole width")

print("the status bar")
main.resize(900, 600)
spin(timeout=0.2)
ctx.commands.status("Streaming " + "a long media file name " * 12 + "with VLC")
spin(timeout=0.2)
check(main.width() == 900, "a long message doesn't make the window wider")
from PySide6.QtWidgets import QLabel  # noqa: E402
label = main.statusBar().message
check("…" in QLabel.text(label) and label.toolTip() == label.full_text() and label.full_text().endswith("with VLC"),
      "...it is shortened, the full text in its tooltip")

print("the Badges column")
tab = ctx.commands.active_tab()
tab.navigate(root)
spin(lambda: tab.path == root and not tab._loading)
ctx.commands.set_view_mode("details")
spin(timeout=0.2)
check("badges" in tab.qmodel.columns and tab.qmodel.columns.index("badges") == 1,
      "Details shows a Badges column (after Name)")
ctx.commands.set_pinned([os.path.join(root, "notes.txt")], True)
spin(lambda: tab.listing.visible and tab.listing.visible[0].name == "notes.txt")
index = tab.qmodel.index_for_path(os.path.join(root, "notes.txt"))
plain = ctx.icons.for_entry(tab.listing.visible[0]).cacheKey()
check(not tab.qmodel.badge_overlays and tab.qmodel.data(index, Qt.ItemDataRole.DecorationRole).cacheKey() == plain,
      "with the column, icons stay clean")
check("Pinned" in tab.qmodel.data(index.siblingAtColumn(1), Qt.ItemDataRole.ToolTipRole),
      "the column says what each badge means")
ctx.commands.set_view_mode("icons")
spin(timeout=0.2)
check(tab.qmodel.badge_overlays and tab.qmodel.data(index, Qt.ItemDataRole.DecorationRole).cacheKey() != plain,
      "Icons view: the badges are on the icons again")
ctx.commands.set_view_mode("details")
ctx.commands.toggle_column("badges")
spin(timeout=0.2)
check("badges" not in tab.qmodel.columns and tab.qmodel.badge_overlays, "without the column: back on the icons")
ctx.commands.toggle_column("badges")

print("the speed graph")
from explorer.ui.transfers.speed_plot import clean_samples, monotone_path  # noqa: E402
samples = [(0, 10), (1, 50), (1, 60), (2, -40), (3, float("inf")), (4, 30), (5, 0), (6, 80)]
clean = clean_samples(samples)
check([t for t, _v in clean] == [0, 1, 2, 4, 5, 6] and min(v for _t, v in clean) >= 0,
      "samples: times only forwards, speeds never below zero, no infinities")
points = [QPointF(t * 20, 100 - v) for t, v in clean]
path = monotone_path(points)
box = path.boundingRect()
check(box.top() >= 100 - 80 - 0.01 and box.bottom() <= 100 + 0.01,
      "the smooth curve never overshoots (no dip below zero, nothing above the peak)")
from PySide6.QtGui import QColor  # noqa: E402
from explorer.ui.transfers.speed_plot import SpeedPlot  # noqa: E402
for style in ("smooth", "lines"):
    ctx.settings.set("transfers.plot", style)
    plot = SpeedPlot(ctx)
    plot.resize(400, 64)
    plot.set_samples([(0, 10.0), (1, 100.0), (2, 100.0), (3, 100.0), (4, 10.0)], 0)    # low - high - low
    image = plot.grab().toImage()
    bg = QColor(ctx.theme.palette["bg"])
    # Under the high middle, ABOVE the straight line from the first sample to the last: shaded.
    pixel = image.pixelColor(200, 30)
    check(pixel.rgb() != bg.rgb(),
          f"{style}: the shading fills right under the curve (not cut off at a straight line)")

print("Windows: files open through Explorer")
from explorer.services import platform_ops  # noqa: E402
launched = []
real_popen, real_win = platform_ops.subprocess.Popen, platform_ops.IS_WINDOWS
platform_ops.subprocess.Popen = lambda cmd, **kw: launched.append(cmd)
platform_ops.IS_WINDOWS = True
real_photos = platform_ops.opens_in_windows_photos
platform_ops.opens_in_windows_photos = lambda path: False
try:
    platform_ops.open_path(r"\\nas\media\Films\movie, part 1.mkv")
finally:
    platform_ops.subprocess.Popen, platform_ops.IS_WINDOWS = real_popen, real_win
    platform_ops.opens_in_windows_photos = real_photos
check(launched == ['explorer.exe "\\\\nas\\media\\Films\\movie, part 1.mkv"'],
      "a media file is started by Explorer, not as PyExplorer's child (quoted: commas are safe)")
print("\nCHROME TESTS PASSED")
