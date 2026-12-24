"""
Tests for the window's chrome: utility windows, vertical tabs (turned, or a list),
dragging tabs between panels, the split button on the tab bar, the active panel's
outline, the side panes, the Badges column, the status bar, the transfer speed
graph, columns in an order of your own, the terminal's colours, and pasted items
being selected.

    python tests/test_chrome.py
"""
from __future__ import annotations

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
panel.activate(0)
ctx.settings.set("tabs.position", "left")
ctx.commands.apply_tabs()
spin(timeout=0.3)
bar = panel.tab_bar
r0, r1 = bar.tabRect(0), bar.tabRect(1)
check(bar.vertical == "left" and not bar.as_list and bar.shape() == bar.Shape.RoundedWest and bar.tabsClosable(),
      "down the left side: the same tabs, turned on their side, each with its own ×")
check(r1.top() >= r0.bottom() and r0.height() > 2 * r0.width(), "...one under the other, the text running upwards")
strip, stack = panel.tab_widget.strip, panel.tab_widget._stack
check(strip.x() < stack.x() and strip.width() <= r0.width() + 6, "...in a narrow strip left of the folder")
plus, split_btn = panel.new_tab_button, panel.split_button
check(split_btn.y() > plus.y() and abs(plus.width() - r0.width()) <= 2 and plus.width() == plus.height(),
      "+ and the split button stand above the tabs, as wide as them")
picture = bar.grab().toImage()
accent = ctx.theme.palette["accent"]
check(picture.pixelColor(r0.left(), r0.center().y()).name() == accent and
      picture.pixelColor(r0.right(), r0.center().y()).name() != accent,
      "the current tab's accent line runs along its outer (left) edge")
ctx.settings.set("tabs.position", "right")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical == "right" and bar.shape() == bar.Shape.RoundedEast and strip.x() > stack.x(),
      "or down the right side (the text running downwards)")
ctx.settings.set("tabs.position", "list_left")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical == "left" and bar.as_list and not bar.tabsClosable(), "or as a list down the left side")
check(strip.x() < stack.x(), "...the list is left of the folder")
rect = bar.tabRect(1)
check(rect.width() >= 120 and rect.height() == bar.row_height() and bar.tabRect(0).bottom() < rect.top(),
      "each tab is a row, one under the other")
count = bar.count()
bar._hover = 1
close = bar._close_rect(rect).center()
QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, close)
check(spin(lambda: bar.count() == count - 1), "the × on a row closes that tab")
ctx.settings.set("tabs.position", "list_right")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical == "right" and bar.as_list and strip.x() > stack.x(), "or a list down the right side")
ctx.settings.set("tabs.position", "top")
ctx.commands.apply_tabs()
spin(timeout=0.3)
check(bar.vertical is None and bar.tabsClosable() and bar.shape() == bar.Shape.RoundedNorth, "and back along the top")

print("dragging a tab to another panel")
from PySide6.QtCore import QMimeData  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent  # noqa: E402
from explorer.ui.panel import TAB_MIME  # noqa: E402

panel = area.panels[0]
bar = panel.tab_bar
far = QPoint(bar.width() + 60, bar.height() // 2)
check(not bar.tear_off(far), "with one panel, a tab stays in its bar")
alpha = panel.open_tab(os.path.join(root, "alpha"), activate=True)
other = area.split_panel(panel, "right", focus=False)
spin(timeout=0.3)
check(bar.tear_off(far) and bar.tear_off(QPoint(10, bar.height() + 40))
      and not bar.tear_off(QPoint(bar.width() // 2, bar.height() // 2)),
      "with two, dragging a tab out of its bar - sideways past its end too - takes it to another panel")
started = []
bar._drag_tab = lambda index, offset=QPoint(): started.append(index)
at = bar.tabRect(panel.tab_widget.indexOf(alpha)).center()
QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)
for x in (at.x() + 10, bar.width() + 60):
    bar.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(x, at.y()), QPointF(bar.mapToGlobal(QPoint(x, at.y()))),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(bar.width() + 60, at.y()))
del bar._drag_tab
check(started == [panel.tab_widget.indexOf(alpha)], "...the drag starts as the mouse leaves the bar sideways")


def tab_mime(source, tab):
    mime = QMimeData()
    mime.setData(TAB_MIME, f"{id(source)}:{source.tab_widget.indexOf(tab)}".encode())
    return mime


L, MOVE, NOMOD = Qt.MouseButton.LeftButton, Qt.DropAction.MoveAction, Qt.KeyboardModifier.NoModifier
target_bar = other.tab_bar
spot = QPointF(target_bar.tabRect(0).topLeft() + QPoint(3, 3))
mime = tab_mime(panel, alpha)
enter = QDragEnterEvent(spot, MOVE, mime, L, NOMOD)
target_bar.dragEnterEvent(enter)
target_bar.dragMoveEvent(QDragMoveEvent(spot, MOVE, mime, L, NOMOD))
check(enter.isAccepted() and other._outline.isVisible() and other._outline.drop and target_bar._drop_at == 0,
      "over another panel's tabs: that panel lights up, and a mark shows where the tab will go")
target_bar.dropEvent(QDropEvent(spot, MOVE, mime, L, NOMOD))
check(other.tabs[0] is alpha and alpha not in panel.tabs and alpha.panel is other and not other._outline.drop,
      "dropped there, the tab moves to that place (with its folder and history)")
own_mime = tab_mime(other, alpha)              # (kept: an event only points at its data)
mine = QDragEnterEvent(spot, MOVE, own_mime, L, NOMOD)
target_bar.dragEnterEvent(mine)
check(not mine.isAccepted(), "its own tabs are left to the bar's ordinary reordering")
first = panel.tabs[0]
mime = tab_mime(panel, first)
in_view = QDragEnterEvent(QPointF(40, 40), MOVE, mime, L, NOMOD)
other.active_tab.view.dragEnterEvent(in_view)
on_panel = QDragEnterEvent(QPointF(40, 40), MOVE, mime, L, NOMOD)
other.dragEnterEvent(on_panel)
check(not in_view.isAccepted() and on_panel.isAccepted() and other._outline.drop,
      "the folder itself takes a tab too (the file view passes it on to its panel)")
other.dropEvent(QDropEvent(QPointF(40, 40), MOVE, mime, L, NOMOD))
check(other.tabs[-1] is first and first.panel is other and not other._outline.drop, "...at the end of its tabs")
while panel.tabs:                                  # the rest too
    rest = tab_mime(panel, panel.tabs[0])
    other.dropEvent(QDropEvent(QPointF(40, 40), MOVE, rest, L, NOMOD))
check(spin(lambda: len(area.panels) == 1) and area.panels[0] is other, "a panel left with no tabs closes")
panel = area.panels[0]
print("the side panes and the terminal")
docks = (main.sidebar_dock, main.terminal_dock, main.info_dock)
check(all(d.features() & QDockWidget.DockWidgetFeature.DockWidgetMovable for d in docks),
      "the sidebar, terminal and Info panel can be dragged elsewhere")
check("terminal" not in main.__dict__ and "info" not in main.__dict__ and main.info_dock.widget() is None,
      "the terminal and the Info panel aren't made before they are shown")
terminal, info_panel = main.terminal, main.info
check(main.sidebar_dock.titleBarWidget() is main._sidebar_title and main.terminal_dock.titleBarWidget()
      is terminal.bar and main.info_dock.titleBarWidget() is info_panel.bar, "...all three by their title bars")
check(main.terminal is terminal and main.terminal_dock.widget() is terminal and main.info_dock.widget() is info_panel,
      "...and are made once")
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
label = main.statusBar().message
check("…" in label.shown_text() and label.toolTip() == label.text() and label.text().endswith("with VLC"),
      "...it is shortened, the full text in its tooltip")
# Regression: the item count is set after the bar is laid out; the label kept its empty
# width (4 px) and showed nothing.
tab = ctx.commands.active_tab()
tab.view.clearSelection()
spin(timeout=0.2)
info = main.statusBar().info
check(info.text().endswith("items") and info.shown_text() == info.text() and info.isVisible(),
      f"the item count shows in full on the left ({info.shown_text()!r}, {info.width()} px)")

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
columns = ctx.settings.get("view.visible_columns")
ctx.settings.set("view.visible_columns", [c for c in columns if c != "badges"])
spin(timeout=0.2)
check("badges" not in tab.qmodel.columns and tab.qmodel.badge_overlays, "without the column: back on the icons")
ctx.settings.set("view.visible_columns", columns)

print("the speed graph")
from explorer.ui.transfers.gauges import clean_samples, monotone_path  # noqa: E402
samples = [(0, 10), (1, 50), (1, 60), (2, -40), (3, float("inf")), (4, 30), (5, 0), (6, 80)]
clean = clean_samples(samples)
check([t for t, *_v in clean] == [0, 1, 2, 4, 5, 6] and min(v for _t, *speeds in clean for v in speeds) >= 0,
      "samples: times only forwards, speeds never below zero, no infinities")
points = [QPointF(t * 20, 100 - v) for t, v, _checked in clean]
path = monotone_path(points)
box = path.boundingRect()
check(box.top() >= 100 - 80 - 0.01 and box.bottom() <= 100 + 0.01,
      "the smooth curve never overshoots (no dip below zero, nothing above the peak)")
from PySide6.QtGui import QColor  # noqa: E402
from explorer.ui.transfers.gauges import SpeedPlot  # noqa: E402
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

print("columns: drag them into order")
from PySide6.QtWidgets import QHeaderView  # noqa: E402
from explorer.ui.columns import ColumnChecklist, ColumnsPopup  # noqa: E402

ctx.settings.set("view.mode", "details")
ctx.commands.apply_view_mode() if hasattr(ctx.commands, "apply_view_mode") else None
tab = panel.active_tab
tab.navigate(root)
spin(lambda: tab.path == root and not tab._loading and tab.view is not None)
ctx.settings.set("view.visible_columns", ["name", "badges", "size", "type", "modified"])
spin(timeout=0.2)
header = tab.view.column_header()
check(header.sectionsMovable() and header.isFirstSectionMovable(),
      "column headers can be dragged - Name too")
check(all(header.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive for i in range(header.count())) and
      not header.stretchLastSection(), "every column can be resized (the last one fills the room left, by hand too)")
header.resizeSection(header.logicalIndex(header.count() - 1), 50)
spin(timeout=0.1)
check(header.sectionSize(header.logicalIndex(header.count() - 1)) == 50, "...the last one as well")
tab.view.resize(tab.view.width() + 40, tab.view.height())
spin(timeout=0.1)
last = header.logicalIndex(header.count() - 1)
check(header.sectionPosition(last) + header.sectionSize(last) >= tab.view.viewport().width() - 1,
      "...and it fills the room left when the list is resized")
header.moveSection(header.visualIndex(tab.qmodel.columns.index("modified")), 1)
spin(timeout=0.2)
check(ctx.settings.get("view.visible_columns") == ["name", "modified", "badges", "size", "type"]
      and tab.qmodel.columns == ["name", "modified", "badges", "size", "type"],
      "dragging Modified's header next to Name moves it there (saved, for every view)")
check(all(header.visualIndex(i) == i for i in range(header.count())), "...and the header matches the columns again")
header.moveSection(header.visualIndex(0), 2)                     # Name, dragged to third place
spin(timeout=0.2)
check(ctx.settings.get("view.visible_columns") == ["modified", "badges", "name", "size", "type"] and
      tab.qmodel.columns[0] == "name" and header.visualIndex(0) == 2,
      "Name can be dragged anywhere: shown third (saved), while the model keeps it as column 0")
ctx.commands.set_view_mode("tree")
spin(lambda: tab.view is not None and tab.view.mode == "tree")
tree_header = tab.view.column_header()
check(tree_header.visualIndex(0) == 2 and tab.view.treePosition() == 0,
      "the Tree view shows it there too, with its arrows in the Name column")
ctx.commands.set_view_mode("details")
spin(lambda: tab.view is not None and tab.view.mode == "details")
header = tab.view.column_header()
popup = ColumnsPopup(tab.view.column_layout(), tab.view)
listing = popup.list
check(listing.order() == ["modified", "badges", "name", "size", "type", "tags", "status"],
      "right-click a header: the columns in their order, Name among them")
popup.close()
ctx.settings.set("view.visible_columns", ["name", "modified", "badges", "size", "type"])
spin(timeout=0.2)
check(header.visualIndex(0) == 0, "...and back to the front")
popup = ColumnsPopup(tab.view.column_layout(), tab.view)
listing = popup.list
check(listing.order() == ["name"] + [c for c in ctx.settings.get("view.visible_columns") if c != "name"] + ["tags", "status"],
      "...shown ones first, as they are, then the others")


def row_point(row):
    return listing.visualItemRect(listing.item(row)).center()


def drag_row(src_row, dst_row):
    start, end = row_point(src_row), row_point(dst_row)
    QTest.mousePress(listing.viewport(), L, NOMOD, start)
    for y in (start.y() + (8 if end.y() > start.y() else -8), end.y()):
        listing.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(start.x(), y),
                                           QPointF(listing.viewport().mapToGlobal(QPoint(start.x(), y))),
                                           Qt.MouseButton.NoButton, L, NOMOD))
    QTest.mouseRelease(listing.viewport(), L, NOMOD, end)


before = ctx.settings.get("view.visible_columns")
moving = listing.order()[3]
drag_row(3, 1)
spin(timeout=0.2)
check(listing.order()[1] == moving and ctx.settings.get("view.visible_columns")[1] == moving
      and tab.qmodel.columns[1] == moving, f"dragging a row in it moves the column ({moving} to the front), at once")
status_row = listing.order().index("status")
QTest.mouseClick(listing.viewport(), L, NOMOD, row_point(status_row))
spin(timeout=0.2)
check(ctx.settings.get("view.visible_columns")[-1] == "status" and "status" in tab.qmodel.columns,
      "a click on a row ticks it: the column appears")
QTest.mouseClick(listing.viewport(), L, NOMOD, row_point(0))
check(ctx.settings.get("view.visible_columns")[0] == "name", "Name can't be hidden")
popup.close()
from explorer.core import settings_schema as schema  # noqa: E402
from explorer.ui.settings.editors import make_editor  # noqa: E402
setting = next(s for _p, _g, s in schema.all_settings() if s.key == "view.visible_columns")
seen = []
editor = make_editor(setting, ctx, seen.append)
editor.set(["name", "type", "size"])
check(isinstance(editor.widget, ColumnChecklist) and editor.get() == ["name", "type", "size"],
      "Settings -> Views -> Details and Tree -> Columns: the same list, ticks and order")
ctx.settings.set("view.visible_columns", ["name", "badges", "size", "type", "modified"])
ctx.settings.set("utilities.search", "tab")
ctx.settings.set("view.visible_columns", ["name", "modified", "size"])
ctx.commands.open_search([root])
spin(lambda: getattr(ctx.commands.active_tab(), "KIND", "") == "search")
found = ctx.commands.active_tab()
check(found.qmodel.columns == ["name", "location", "modified", "size"],
      "a search shows them in the same order (its Location right after the name)")
found.panel.close_tab(found)
ctx.settings.set("view.visible_columns", ["name", "badges", "size", "type", "modified"])

print("every list with columns arranges them the same way (ui/columns.py)")
from PySide6.QtWidgets import QAbstractItemView, QTableView  # noqa: E402
from explorer.ui.compress.panel import CompressPanel  # noqa: E402
from explorer.ui.utility.hosted import PanelWindow  # noqa: E402
ctx.commands.open_history()
ctx.commands.open_activity()
ctx.commands.open_rename([os.path.join(root, "notes.txt")])
ctx.commands.open_transfers()
ctx.commands.open_disk_usage(root)
ctx.commands.open_duplicates([root])
ctx.commands.open_checksums([root])
ctx.commands.open_sync([root, os.path.join(root, "nowhere")])
from explorer.services.pod_links import create_pod  # noqa: E402
ctx.pods.add(create_pod(root, "A Pod"))
ctx.commands.open_pods(show=os.path.join(root, "A Pod"))
compress = PanelWindow(ctx, "Compress", "archives.window_geometry")
compress.set_panel(CompressPanel(ctx, compress))
compress.show()
spin(timeout=0.6)
lists = []
for top in app.topLevelWidgets():
    if not top.isVisible():
        continue
    for view in top.findChildren(QAbstractItemView):
        header = view.horizontalHeader() if isinstance(view, QTableView) else getattr(view, "header", lambda: None)()
        if header is None or header.isHidden() or view.objectName() == "SettingsTable":
            continue                               # (no titles to arrange; Settings' two-column tables are fields)
        lists.append((type(view).__name__, view.window().windowTitle() or type(view.window()).__name__, header))
odd = [(kind, where) for kind, where, header in lists
       if not (header.sectionsMovable() and header.isFirstSectionMovable() and
               header.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu and
               header.font().bold() and header.viewport().font().bold() and
               not header.stretchLastSection() and header.sectionsClickable() and header.isSortIndicatorShown() and
               all(header.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive for i in range(header.count())))]
check(any(where == "Compress" for _k, where, _h in lists), "(the Compress window's list is among them)")
check(any(where.startswith("Pods") for _k, where, _h in lists), "(...and the one of the Pods window)")
check(len(lists) >= 12 and not odd, f"{len(lists)} lists with columns in the utilities: each can move every column (the first too), resize every column, sort by "
      f"any column with a click, "
      f"choose them with a right-click, and has bold titles {odd}")
compress.close()
for window in list(ctx.utilities.windows):
    window.close()
spin(timeout=0.2)

print("terminal colours")
from explorer.core import terminal_colors as tc  # noqa: E402
from explorer.ui.settings.terminal_colours import TerminalColoursPage  # noqa: E402

term = main.terminal.term
pal = ctx.theme.palette
theirs = tc.theme_colours(pal)
check(theirs["background"] == pal["terminal_bg"] and theirs["red"] == pal["ansi_red"] and
      term.bg.name() == theirs["background"] and term.ansi["red"] == theirs["red"],
      "by default the terminal has the colour theme's colours")
ctx.settings.set("terminal.colors", {"background": "#102030", "red": "#FF0000", "text": "not a colour"})
spin(timeout=0.1)
check(term.bg.name() == "#102030" and term.ansi["red"] == "#ff0000" and term.fg.name() == theirs["text"],
      "colours of your own replace the theme's one by one (a bad value is ignored)")
theme_before = ctx.theme.name
ctx.commands.set_theme("light" if theme_before != "light" else "dark")
spin(timeout=0.2)
check(term.bg.name() == "#102030" and term.fg.name() == tc.theme_colours(ctx.theme.palette)["text"],
      "...the others keep following the theme when it changes")
page = TerminalColoursPage(ctx)
check(len(page.swatches) == 20 and page.reset_btn.isEnabled(), "Settings -> Window -> Terminal: a swatch for each of the 20")
page.set_colour("red", None)
check(ctx.settings.get("terminal.colors") == {"background": "#102030"}, "...right-click one: back to the theme's")
page.reset_btn.click()
spin(timeout=0.1)
check(ctx.settings.get("terminal.colors") == {} and not page.reset_btn.isEnabled() and
      term.bg.name() == tc.theme_colours(ctx.theme.palette)["background"], "'Use the theme's colours': all of them")
ctx.commands.set_theme(theme_before)
page.deleteLater()

print("pasted items are selected")
from explorer.ui import dialogs  # noqa: E402

src_dir = tempfile.mkdtemp(prefix="pyx-chrome-src-")
dest = tempfile.mkdtemp(prefix="pyx-chrome-dest-")
for name in ("a.txt", "b.txt"):
    with open(os.path.join(src_dir, name), "w") as fh:
        fh.write(name)
os.mkdir(os.path.join(src_dir, "pics"))
with open(os.path.join(dest, "old.txt"), "w") as fh:
    fh.write("old")
items = [os.path.join(src_dir, n) for n in ("a.txt", "b.txt", "pics")]
tab = panel.active_tab
tab.navigate(dest)
spin(lambda: tab.path == dest and not tab._loading)
tab.view.select_paths([os.path.join(dest, "old.txt")])


def selected_names():
    return sorted(e.name for e in tab.selected_entries())


ctx.commands.copy(items)
ctx.commands.paste(dest)
check(spin(lambda: selected_names() == ["a.txt", "b.txt", "pics"], 15), "after a paste, what was pasted is selected")
dialogs.ask_conflict = lambda parent, src, dst: ("rename", True)      # "Keep both", for all
ctx.commands.paste(dest)
check(spin(lambda: selected_names() == ["a (2).txt", "b (2).txt", "pics"], 15),
      "...under the names they got (Keep both; a folder is merged into the one there)")
os.remove(os.path.join(dest, "a (2).txt"))
tab.view.select_paths([os.path.join(dest, "old.txt")])
ctx.commands.start_transfer([os.path.join(src_dir, "a.txt")], dest, move=False)
check(spin(lambda: selected_names() == ["a (2).txt"], 15), "...one file alone too")
ctx.commands._select_arrived([(tab, frozenset({os.path.join(dest, "something else")}))], dest,
                             [os.path.join(dest, "old.txt")])
spin(timeout=0.3)
check(selected_names() == ["a (2).txt"], "not if something else was selected meanwhile - that choice stays")
# Offscreen Qt keeps clipboard data in a static that is destroyed after Python has stopped:
# files left on it crash the test's exit (real platforms keep it with the app). Leave text there.
QApplication.clipboard().setText("")
print("\nCHROME TESTS PASSED")
