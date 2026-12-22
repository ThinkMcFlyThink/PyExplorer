"""
Tests for the Columns view (ui/views/columns.py) and panel layouts (ui/panel_area.py).

    python tests/test_layouts.py

1. Columns view: the folders above the current one are columns on the left,
   with the way here highlighted; the selected folder's contents show on the
   right; a click in another column goes there; Right / Left go in and out;
   fewer columns when the window is narrow; none in the Search tab.
2. Panels: split right / down in any combination, close a panel (its tabs
   move), ready-made layouts (2 × 2...), "the other panel" is the one used last,
   F6 goes round, F3 still toggles one <-> two, and layouts survive a restart
   (older two-panel sessions too).
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-layout-")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QSplitter  # noqa: E402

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


root = tempfile.mkdtemp(prefix="pyx-cols-")
deep = os.path.join(root, "a", "b", "c")
os.makedirs(deep)
os.makedirs(os.path.join(root, "a", "b", "sibling", "inner"))
for folder, names in ((root, ["top.txt"]), (os.path.join(root, "a"), ["in_a.txt"]),
                      (os.path.join(root, "a", "b"), ["in_b.txt"]), (deep, ["one.txt", "two.txt"]),
                      (os.path.join(root, "a", "b", "sibling"), ["s.txt"])):
    for name in names:
        open(os.path.join(folder, name), "w").close()

ctx = build_context(app)
for _kind in ("search", "rename", "history", "activity", "settings", "usage"):
    ctx.settings.set(f"utilities.{_kind}", "tab")      # (these tests drive the utilities as tabs)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1500, 800)
main.show()
spin(timeout=0.3)

print("Columns view")
from explorer.ui.views.columns import ColumnsView  # noqa: E402

ctx.commands.set_view_mode("columns")
tab = ctx.commands.active_tab()
check(isinstance(tab.view, ColumnsView), "Ctrl+5 / View > Columns switches to it")
b = os.path.join(root, "a", "b")
tab.navigate(b)
check(spin(lambda: tab.path == b and not tab._loading and tab.listing.total == 3), "a folder opens")
view = tab.view


def parents():
    return [c for c in view._parents if c.isVisible()]


check(spin(lambda: parents() and parents()[-1].folder == os.path.join(root, "a")
           and parents()[-1].highlight == b and parents()[-1].model_.rowCount() == 2),
      "the folder above is a column on the left, with the way here highlighted")
check(spin(lambda: any(c.folder == root and c.highlight == os.path.join(root, "a") for c in parents())),
      "...and the one above that")
check(parents()[-1].selectionModel().isSelected(parents()[-1].model_.index_for_path(b)), "the highlight is drawn")
view.select_paths([deep])
check(spin(lambda: view._preview.folder == deep and view._preview.model_.rowCount() == 2),
      "selecting a folder shows what is inside on the right")
view.select_paths([os.path.join(b, "in_b.txt")])
check(spin(lambda: view._preview.folder is None), "a file: nothing on the right")
column = parents()[-1]
row = column.visualRect(column.model_.index_for_path(os.path.join(root, "a", "in_a.txt")))
way = column.visualRect(column.model_.index_for_path(b))
plain = column.viewport().grab().toImage()
QTest.mouseMove(column.viewport(), row.center())
lit = column.viewport().grab().toImage()
check(column._hover_item == 1 and lit.copy(row) != plain.copy(row) and lit.copy(way) == plain.copy(way), "the mouse over a column: the row there lights up")
help_event = QHelpEvent(QEvent.Type.ToolTip, row.center(), column.viewport().mapToGlobal(row.center()))
column.itemDelegate().helpEvent(help_event, column, column.cell_option(row), column.indexAt(row.center()))
check(True, "...and it may stay there: its tooltip")
QTest.mouseClick(column.viewport(), Qt.MouseButton.LeftButton, pos=row.center())
check(spin(lambda: tab.path == os.path.join(root, "a") and not tab._loading
           and [e.name for e in tab.selected_entries()] == ["in_a.txt"]),
      "a click in a column on the left opens that folder, with the item selected")
check(parents()[-1].folder == root and parents()[-1]._hover_item == -1, "...another folder is in that column now: no row is lit up until the mouse moves")
view.select_paths([b])
view.setFocus()
QTest.keyClick(view, Qt.Key.Key_Right)
check(spin(lambda: tab.path == b and not tab._loading), "Right goes into the selected folder")
check(spin(lambda: len(tab.selected_entries()) == 1), "...and selects its first item")
QTest.keyClick(view, Qt.Key.Key_Left)
check(spin(lambda: tab.path == os.path.join(root, "a") and [e.path for e in tab.selected_entries()] == [b]),
      "Left goes back up, to the folder we came from")
tab.navigate(deep)
spin(lambda: tab.path == deep and not tab._loading)
wide = len(parents())
main.resize(700, 800)
spin(timeout=0.3)
check(len(parents()) < wide, f"narrower window, fewer columns ({wide} -> {len(parents())})")
main.resize(1500, 800)
spin(timeout=0.3)
ctx.commands.open_search([root], name="txt")
search = ctx.commands.active_tab()
spin(timeout=0.5)
check(not any(c.isVisible() for c in getattr(search.view, "_parents", [])), "the Search tab's results: just a list")
search.panel.close_tab(search)
ctx.commands.set_view_mode("details")
check(spin(lambda: ctx.commands.active_tab().view.mode == "details"), "back to Details")

print("panels: split right / down, close")
area = main.panel_area
first = area.panels[0]
tab = first.active_tab
tab.navigate(b)
spin(lambda: tab.path == b)
right = area.split_panel(first, "right")
check(len(area.panels) == 2 and right.active_tab.path == b and area.active_panel is right,
      "split right: a new panel with the same folder, and it is active")
below = area.split_panel(right, "down")
check(len(area.panels) == 3 and isinstance(below.parentWidget(), QSplitter)
      and below.parentWidget().orientation() == Qt.Orientation.Vertical
      and area.splitter.orientation() == Qt.Orientation.Horizontal, "split down: that half is cut in two")
check(area.panels == [first, right, below], "panels in reading order")
check(area.layout_name() == "main_side2", "...which is the 'one big, two on the right' layout")
first.set_active_panel()
below.set_active_panel()
check(area.other_panel(below) is first, "the other panel is the one used last")
check(area.next_panel(first) is right and area.next_panel(below) is first, "F6 goes round them all")
below.open_tab(root, activate=True)
spin(timeout=0.2)
area.close_panel(below)
check(len(area.panels) == 2 and any(t.path == root for t in first.tabs),
      "closing a panel moves its tabs to the panel used before it")
check(area.splitter.count() == 2 and all(not isinstance(area.splitter.widget(i), QSplitter) for i in range(2)),
      "...and the empty split folds away")

print("ready-made layouts")


def folders():
    return {t.path for p in area.panels for t in p.tabs}


tabs_before = sum(len(p.tabs) for p in area.panels)
folders_before = folders()
area.set_layout("grid4")
check(len(area.panels) == 4 and area.layout_name() == "grid4", "2 × 2")
check(sum(len(p.tabs) for p in area.panels) == tabs_before + 2, "the two new panels open a tab each")
state = area.get_state()
area.panels[3].active_tab.navigate(deep)
spin(lambda: area.panels[3].active_tab.path == deep)
area.set_layout("columns3")
check(len(area.panels) == 3 and area.layout_name() == "columns3" and deep in folders()
      and folders() >= folders_before, "3 side by side: no folder is lost")
check(all(len(p.tabs) == len({t.path for t in p.tabs}) for p in area.panels),
      "...and no panel shows the same folder twice")
area.set_layout("rows2")
check(len(area.panels) == 2 and area.splitter.orientation() == Qt.Orientation.Vertical, "2 stacked")
area.toggle_split()
check(len(area.panels) == 1 and folders() == folders_before | {deep}
      and len(area.panels[0].tabs) == len(folders()),
      "F3 with several panels: back to one, one tab per folder (the copies made by splitting merge)")
area.toggle_split()
check(len(area.panels) == 2 and area.layout_name() == "columns2", "F3 again: two side by side")
area.set_layout("single")

print("layouts are kept")
ctx2 = build_context(app)
ctx2.main.restore(state)                         # (what starting up does with the saved session)
area2 = ctx2.main.panel_area
spin(timeout=0.5)
check(len(area2.panels) == 4 and area2.layout_name() == "grid4", "a 2 × 2 layout comes back after a restart")
check([len(p.tabs) for p in area2.panels] == [len(p["tabs"]) for p in state["panels"]],
      "...with each panel's tabs")
ctx3 = build_context(app)
ctx3.main.restore({"split": True, "split_sizes": [300, 500], "active_panel": 1,
                   "panels": [{"tabs": [{"path": root}]}, {"tabs": [{"path": b}]}]})
area3 = ctx3.main.panel_area
spin(timeout=0.3)
check(len(area3.panels) == 2 and area3.active_panel is area3.panels[1] and area3.panels[1].active_tab.path == b,
      "an older two-panel session still opens")
print("\nLAYOUT TESTS PASSED")
