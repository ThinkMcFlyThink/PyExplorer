"""
Tests for grouping (View → Group by): core/grouping.py, and the headings in every view - where they are, what a
click on them does, that the keyboard, selecting, counting and dragging treat them as if they weren't there.

    python tests/test_groups.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-groups-cfg-")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="pyx-groups-"))
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-groups-share-")

from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.grouping import GROUPS, arrange, is_heading  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


print("which group")
NOW = datetime(2026, 12, 16, 15, 0).timestamp()              # a Wednesday


def E(name, when=None, size=5, folder=False):
    return FileEntry(name, "/x/" + name, "/x", folder, size, datetime(*when).timestamp() if when else NOW)


def titles(entries, by, **kw):
    rows, headings = arrange(entries, by, now=NOW, **kw)
    return [rows[i].name for i in headings]


days = [E("a", (2026, 12, 17)), E("b", (2026, 12, 16, 0, 0)), E("c", (2026, 12, 15, 23, 59)), E("d", (2026, 12, 14)), E("e", (2026, 12, 13)),
        E("f", (2026, 12, 6)), E("g", (2026, 11, 30)), E("h", (2026, 10, 31)), E("i", (2025, 12, 31)), E("j", (2019, 5, 5))]
check(titles(days, "modified") == ["In the future", "Today", "Yesterday", "Earlier this week", "Last week", "Earlier this month", "Last month",
                                  "Earlier this year", "2025", "2019"], "dates: from the future back to years long gone")
check(titles(days, "modified", sort_key="modified", descending=False)[0] == "2019", "sorted by date, oldest first: the groups go the same way")
check(titles(days, "modified", sort_key="modified", descending=True) == titles(days, "modified"), "...newest first: that way")
check(titles([E("ab"), E("Äpfel"), E("7z"), E("_x"), E("Zoo")], "name") == ["0 – 9", "A", "Z", "Other"], "names: by letter, Ä with A")
check(titles([E("x", size=s) for s in (0, 1, 16 * 1024, 16 * 1024 + 1, 5 * 10**6, 2 * 10**9, 9 * 10**9)] + [E("d", folder=True)], "size") ==
      ["Folders", "Gigantic  (over 4 GB)", "Huge  (1 – 4 GB)", "Medium  (1 – 128 MB)", "Small  (16 KB – 1 MB)", "Tiny  (up to 16 KB)", "Empty"], "sizes: the biggest first")
check(titles([E("b.txt"), E("d", folder=True), E("a.py"), E("x")], "type") == ["Folders", "File", "Python script", "Text file"], "types")
having = {"/x/a": ("Work", "Urgent"), "/x/b": ("Work",)}
rows, headings = arrange([E("b"), E("a"), E("c")], "tags", tags=lambda p: having.get(p, ()), tag_order=["Urgent", "Work"])
check([r.name for r in rows] == ["Urgent", "a", "Work", "b", "No tag", "c"], "tags: in your order, an item once, under its first")
rows, headings = arrange([E("z"), E("a"), E("b")], "name", folded={"B"}, pinned={"z"})
check([r.name for r in rows] == ["Pinned", "z", "A", "a", "B"] and rows[-1].extra["count"] == 1 and rows[-1].extra["folded"], "pinned ones stay on top; a folded group shows how many it holds")
check(titles([E("a")], "nonsense") == titles([E("a")], "none") == [] and arrange([], "name") == ([], []), "no groups")

# ======================================================================
print("in the views")
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QListView  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402


def spin(cond=lambda: False, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    app.processEvents()
    return cond()


for n in range(23):
    open(os.path.join(ROOT, f"photo {n:02d}.jpg"), "w").write("x" * n)
for n in range(9):
    open(os.path.join(ROOT, f"notes {n}.txt"), "w").close()
for n in range(5):
    os.mkdir(os.path.join(ROOT, f"folder {n}"))
open(os.path.join(ROOT, "folder 1", "inside.txt"), "w").close()
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 760)
main.show()
c = ctx.commands
tab = c.active_tab()
tab.navigate(ROOT)
spin(lambda: tab.path == ROOT and not tab._loading)
plain = [e.name for e in tab.listing.visible]
c.set_group("type")
SEL = lambda: sorted(e.name for e in tab.selected_entries())      # noqa: E731


def row_of(title):
    return next(r for r in tab.qmodel.headings if tab.qmodel.entry(tab.qmodel.index(r, 0)).name == title)


def click(view, index, x=80, button=Qt.MouseButton.LeftButton, keys=Qt.KeyboardModifier.NoModifier, double=False):
    rect = view.visualRect(index)
    if view.heading_at(index) is not None:
        rect = view.heading_rect(rect)                  # (Tree: a heading starts at the row's left edge)
    pos = QPoint(rect.left() + x, rect.center().y())
    (QTest.mouseDClick if double else QTest.mouseClick)(view.viewport(), button, keys, pos)


for mode in ("details", "tree", "icons", "list", "columns"):
    c.set_view_mode(mode)
    spin(lambda: tab.view is not None and tab.view.mode == mode, 2)
    spin(timeout=0.15)
    view, model = tab.view, tab.qmodel
    own_line = view.visualRect(model.index(0, 0)).width() > 600 or mode in ("details", "tree", "columns")
    if tab.group_titles() != ["Folders", "JPEG image", "Text file"] or model.rowCount() != 37 + 3 or not own_line:
        check(False, f"{mode}: {tab.group_titles()} {model.rowCount()}")
    tab.view.clearSelection()
    view.scrollTo(model.index(0, 0))
    click(view, model.index(row_of("Folders"), 0))
    check(SEL() == [f"folder {n}" for n in range(5)], f"{mode}: a click on a heading selects what is under it, and nothing else")
    click(view, model.index(row_of("Folders"), 0), x=12)
    check(spin(lambda: model.rowCount() == 35, 1) and model.entry(model.index(0, 0)).extra["folded"], f"{mode}: on its arrow: folded")
    click(view, model.index(0, 0), x=12)
    check(spin(lambda: model.rowCount() == 40, 1), f"{mode}: ...and unfolded")
    view.select_all()
    check(len(SEL()) == 37 and "37 selected" in tab.summary() and "37 items" in tab.summary(), f"{mode}: Select all: the 37 files and folders; headings don't count")
    view.setFocus()
    view.select_paths([os.path.join(ROOT, "folder 4")])
    QTest.keyClick(view, Qt.Key.Key_Down if mode not in ("icons", "list") else Qt.Key.Key_Right)
    check(SEL() == ["photo 00.jpg"], f"{mode}: the arrow keys step over headings {SEL()}")
    QTest.keyClick(view, Qt.Key.Key_Up if mode not in ("icons", "list") else Qt.Key.Key_Left)
    check(SEL() == ["folder 4"], f"{mode}: ...both ways {SEL()}")
    QTest.keyClick(view, Qt.Key.Key_Home)
    check(SEL() == ["folder 0"], f"{mode}: Home goes to the first file, not the heading {SEL()}")
    QTest.keyClick(view, Qt.Key.Key_End)
    check(SEL() == ["notes 8.txt"], f"{mode}: End")
    view.invert_selection()
    check(len(SEL()) == 36, f"{mode}: Invert selection")
    view.scrollTo(model.index(0, 0))
    app.processEvents()
    heading = view.visualRect(model.index(0, 0))
    check(view.entry_at(model.index(0, 0)) is None and view.drop_target(heading.center())[0] == ROOT, f"{mode}: files dropped on a heading go into the folder on show")
    picture = view.viewport().grab(heading).toImage()
    colours = {picture.pixel(x, y) for x in range(0, picture.width(), 3) for y in range(picture.height())}
    check(len(colours) > 3, f"{mode}: the heading is drawn")

print("the lines of the Icons and List views")
for mode, widths in (("icons", (1200, 900, 700)), ("list", (1200, 830))):
    c.set_view_mode(mode)
    for width in widths:
        main.resize(width, 600)
        spin(timeout=0.15)
        view, model = tab.view, tab.qmodel
        for at in (0, 10_000):
            view.verticalScrollBar().setValue(at)
            app.processEvents()
            whole = QRect(0, -view.verticalOffset(), view.viewport().width(), view.verticalOffset() + view.viewport().height() + 5000)
            ours = dict(view.visible_items(whole))
            for row in range(model.rowCount()):
                qt = view.visualRect(model.index(row, 0))
                if row not in ours or ours[row].topLeft() != qt.topLeft():
                    check(False, f"{mode} {width}: row {row} is at {qt}, drawn at {ours.get(row)}")
            some = view.visible_items(view.viewport().rect())
            seen = {r for r in range(model.rowCount()) if view.visualRect(model.index(r, 0)).intersects(view.viewport().rect())}
            if not seen <= {r for r, _rect in some}:
                check(False, f"{mode} {width}: not drawn: {seen - {r for r, _x in some}}")
    check(view.horizontalScrollBar().maximum() == 0, f"{mode}: drawn exactly where Qt has them, at every width; a heading has its own line")
main.resize(1200, 760)
c.set_view_mode("icons")
spin(timeout=0.15)
view, model = tab.view, tab.qmodel
per_line = view._blocks()[0]
view.select_paths([os.path.join(ROOT, "photo 02.jpg")])
QTest.keyClick(view, Qt.Key.Key_Up)
check(SEL() == ["folder 2"], "Up from the first line of a group: the last of the group above, in the same column")
QTest.keyClick(view, Qt.Key.Key_Down)
check(SEL() == ["photo 02.jpg"], "...and Down again")
check(isinstance(view, QListView) and not view.gridSize().isValid(), "(no grid while there are groups)")
c.set_group("none")
spin(timeout=0.1)
check(view.gridSize().isValid() and [e.name for e in model.top_entries()] == plain and not model.headings, "No groups: the grid is back, and the folder as it was")
check(view.group_indent == 0, "...and the items at the left edge again")

print("a heading at the left edge; under its title's first letter, what is in it")
L, NONE_ = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def ink(view, index, width=120):
    """[(from, to)] x of what is drawn in a row's left part (not its background): an arrow, an icon, a word..."""
    rect = view.visualRect(index)
    picture = view.viewport().grab(QRect(0, rect.top(), width, rect.height())).toImage()
    ground = picture.pixel(width - 1, 1)
    drawn = [any(abs((picture.pixel(x, y) & 0xff) - (ground & 0xff)) > 25 for y in range(picture.height())) for x in range(width)]
    runs, start = [], None
    for x, on in enumerate(drawn + [False]):
        if on and start is None:
            start = x
        elif not on and start is not None:
            runs.append((start, x - 1))
            start = None
    return runs


c.set_group("type")
for mode in ("details", "tree", "columns", "list", "icons"):
    c.set_view_mode(mode)
    spin(lambda: tab.view is not None and tab.view.mode == mode, 2)
    spin(timeout=0.15)
    view, model = tab.view, tab.qmodel
    view.clearSelection()
    view.scrollTo(model.index(0, 0))
    app.processEvents()
    heading = model.index(row_of("Folders"), 0)
    arrow, title = ink(view, heading)[:2]
    check(view.heading_rect(view.visualRect(heading)).left() == 0 and arrow[0] <= 6 and arrow[1] < title[0] - 3,
          f"{mode}: a heading's arrow is at the left edge ({arrow}), its title right of it ({title[0]} px)")
    if mode == "icons":
        check(view.group_indent == 0, "icons: the items stay where they are (centred in their cells, right of the arrow already)")
        continue
    first = ink(view, model.index_for_path(os.path.join(ROOT, "folder 0")))[0]
    what = "a folder's arrow" if mode == "tree" else "an icon"
    check(abs(first[0] - title[0]) <= 2, f"{mode}: {what} starts under the title's first letter ({first[0]} px, the title {title[0]} px)")
c.set_view_mode("tree")
spin(lambda: tab.view.mode == "tree", 2)
view, model = tab.view, tab.qmodel
view.scrollTo(model.index(0, 0))
app.processEvents()
folder = model.index_for_path(os.path.join(ROOT, "folder 1"))
cell, step = view.visualRect(folder), view.indentation()
moved = QPoint(cell.left() - step // 2 + view.group_indent, cell.center().y())          # the middle of the arrow
qt_place = QPoint(cell.left() - step + view.group_indent // 2, cell.center().y())       # where Qt keeps it, left of that
check(view.arrow_at(moved) == folder and view.arrow_at(qt_place, moved=False) == folder and not view.arrow_at(qt_place).isValid(),
      "Tree: the arrows are where they are drawn, not where Qt keeps them")
empty = view.viewport().grab(QRect(0, cell.top(), cell.left() - step + view.group_indent, cell.height())).toImage()
colours = lambda picture: len({picture.pixel(x, y) for x in range(picture.width()) for y in range(picture.height())})   # noqa: E731
check(colours(empty) == 1, "...nothing is drawn left of them")
QTest.mouseClick(view.viewport(), L, NONE_, moved)
check(spin(lambda: view.isExpanded(folder), 1) and SEL() == [], "a click on the arrow opens the folder, and selects nothing")
QTest.mouseClick(view.viewport(), L, NONE_, moved)
check(not view.isExpanded(folder), "...a second click closes it")
QTest.mouseClick(view.viewport(), L, NONE_, qt_place)
check(not view.isExpanded(folder) and SEL() == ["folder 1"], "where Qt keeps the arrow, a click is a click on the row")
view.clearSelection()
QTest.mouseDClick(view.viewport(), L, NONE_, moved)
spin(timeout=0.2)
check(tab.path == ROOT and not view.isExpanded(folder), "a double click on the arrow doesn't open the folder")
QTest.mouseClick(view.viewport(), L, NONE_, QPoint(cell.left() + 60, cell.center().y()))
check(SEL() == ["folder 1"], "...and the next click is a click as ever")
QTest.mouseDClick(view.viewport(), L, NONE_, qt_place)
check(spin(lambda: tab.path == os.path.join(ROOT, "folder 1"), 2), "a double click where Qt keeps it opens the folder, as on the rest of the row")
tab.go_back()
spin(lambda: tab.path == ROOT and not tab._loading and "Folders" in tab.group_titles())
view, model = tab.view, tab.qmodel
heading = model.index(row_of("Folders"), 0)
rect = view.heading_rect(view.visualRect(heading))
QTest.mouseClick(view.viewport(), L, NONE_, QPoint(rect.left() + 8, rect.center().y()))
check(spin(lambda: model.rowCount() == 35, 1), "the heading's own arrow, at the left edge, folds the group")
c.fold_groups(False)
spin(timeout=0.1)
for mode in ("details", "tree"):
    c.set_view_mode(mode)
    spin(lambda: tab.view is not None and tab.view.mode == mode, 2)
    view, model = tab.view, tab.qmodel
    path = os.path.join(ROOT, "notes 0.txt")
    view.select_paths([path])
    view.begin_rename(path)
    spin(timeout=0.1)
    editor = view.viewport().findChild(QLineEdit)
    shown = editor is not None and editor.isVisible()
    left = editor.geometry().left() if shown else -1
    if shown:
        QTest.keyClick(editor, Qt.Key.Key_Escape)
    check(shown and left > view.visualRect(model.index_for_path(path)).left() + view.group_indent,
          f"{mode}: renaming, the box is where the name is ({left} px)")
pinned = os.path.join(ROOT, "notes 3.txt")
c.set_pinned([pinned], True)
spin(lambda: tab.group_titles()[0] == "Pinned", 1)
view, model = tab.view, tab.qmodel
view.clearSelection()
view.scrollTo(model.index(0, 0))
spin(timeout=0.1)
rect = view.visualRect(model.index_for_path(pinned))
picture = view.viewport().grab().toImage()
accent = QColor(ctx.theme.palette["accent"])


def towards_accent(x):
    """Is the bottom of the pinned row, at x, clearly nearer the accent colour than the row above it?"""
    def far(y):
        colour = picture.pixelColor(x, y)
        return abs(colour.red() - accent.red()) + abs(colour.green() - accent.green()) + abs(colour.blue() - accent.blue())
    return far(rect.bottom()) + 40 < far(rect.bottom() - 3)


gaps = [x for x in (1, 8, view.group_indent + 4, rect.left() + 30) if not towards_accent(x)]
check(not gaps, "Tree in groups: the line under pinned items runs from the left edge" + (f" (missing at {gaps})" if gaps else ""))
c.set_pinned([pinned], False)
spin(lambda: tab.group_titles()[0] != "Pinned", 1)
c.set_group("none")
spin(timeout=0.1)

print("together with the rest")
c.set_view_mode("details")
spin(timeout=0.1)
c.set_group("modified")
check(tab.group_titles() == ["Today"], "by date")
old = os.path.join(ROOT, "photo 05.jpg")
os.utime(old, (1_500_000_000, 1_500_000_000))
tab.refresh()
check(spin(lambda: tab.group_titles() == ["Today", "2017"]), "a file that changes goes to its group")
c.set_sort("modified")
c.set_sort("modified")
check(tab.group_titles() == ["2017", "Today"], "sorted by date, oldest first: so are the groups")
c.set_sort("name")
tab.show_filter()
tab.filter_edit.setText("photo 05")
check(tab.group_titles() == ["2017"] and tab.qmodel.rowCount() == 2, "with a filter: only the groups that have something")
tab.filter_edit.setText("nothing like that")
check(tab.qmodel.rowCount() == 0, "...and none, if there is nothing")
tab.hide_filter()
c.set_tag([old], "Work")
c.set_group("tags")
check(tab.group_titles() == ["Work", "No tag"], "by tag")
c.set_tag([old], "Work", False)
check(spin(lambda: tab.group_titles() == ["No tag"]), "a tag taken off: the groups follow")
c.set_group("type")
c.fold_groups(True)
check(tab.qmodel.rowCount() == 3 and "37 items" in tab.summary(), "Fold all groups: the headings are left, and the status bar still counts everything")
c.fold_groups(False)
tab.view.select_paths([old])
tab.view.begin_rename(old)
c.rename_to(tab, old, "renamed.jpg")
check(spin(lambda: SEL() == ["renamed.jpg"]), "renamed in a group: still selected")
c.set_view_mode("tree")
spin(timeout=0.1)
index = tab.qmodel.index_for_path(os.path.join(ROOT, "folder 1"))
tab.view.expand(index)
check(spin(lambda: tab.qmodel.index_for_path(os.path.join(ROOT, "folder 1", "inside.txt")).isValid()), "Tree: a folder in a group opens")
tab.view.select_paths([os.path.join(ROOT, "folder 1", "inside.txt")])
check(SEL() == ["inside.txt"], "...with its own items")
state = tab.get_state()
check(all(not p.startswith("group://") for p in state["selection"]), "no heading gets into the session")
c.set_pinned([os.path.join(ROOT, "notes 3.txt")], True)
check(tab.group_titles()[0] == "Pinned", "pinned items are a group on top")
big = [E(f"f{n}.txt", size=n) for n in range(60_000)]
c.set_view_mode("details")
spin(timeout=0.1)
began = time.perf_counter()
tab.show_entries(big)
app.processEvents()
took = time.perf_counter() - began
check(took < 2.0 and is_heading(tab.qmodel.entry(tab.qmodel.index(0, 0))), f"60,000 files in groups: {took * 1000:.0f} ms")
c.open_search([ROOT], name="photo")
search = ctx.utilities.windows[-1].tab
check(spin(lambda: not search._running and search.qmodel.headings and search.group_titles() == ["JPEG image"]), "Search results are grouped, too")
ctx.utilities.close_all()
check(set(GROUPS) == {"name", "type", "size", "modified", "tags"}, "the ways to group")

print("\nGROUPS TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
