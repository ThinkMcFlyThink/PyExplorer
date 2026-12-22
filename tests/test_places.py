"""
Tests for where the items of the Icons, List and Columns views are (core/grid.py, ui/views/list_items.py), and that what
was in view stays in view.

    python tests/test_places.py

1. The same places as in a list that Qt lays out itself, in views of many widths; the same scroll bars, the same item under
   the mouse, the same one for each key, the same ones in a box or with Shift.
2. With headings: against places worked out one after the other.
3. In a folder of thousands: what is to be seen is scrolled to; another size of the window, of the icons or another
   view, F5: the first file in view is the first one still, and the selected one is in view.
4. A step of resizing the window draws the list once. A thumbnail that arrives draws its item.
5. A screen reader is told what is selected.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-places-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-places-share-")

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, QPoint, QRect, QSize, QStringListModel, Qt  # noqa: E402
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListView, QStyledItemDelegate  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core.grid import Grid  # noqa: E402
from explorer.ui.models.file_model import FileModel  # noqa: E402

random.seed(5)
Go, State, SEL = QAbstractItemView.CursorAction, QAbstractItemView.State, QItemSelectionModel.SelectionFlag
NONE = Qt.KeyboardModifier.NoModifier
app = QApplication([])
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
c = ctx.commands
tab = c.active_tab()


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def spin(cond=lambda: False, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.002)
    return cond()


def goes_to(path, **how):
    tab.navigate(path, **how)
    if not spin(lambda: tab.path == path and not tab._loading and tab.qmodel.rowCount() > 0):
        check(False, f"in {path}")
    spin(timeout=0.05)


class Sizes(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(*self.parent().item)


class ByQt(QListView):
    """A list of as many items as in ``view``, of the same size, laid out by Qt."""

    def __init__(self, view):
        super().__init__()
        grid = view.grid()
        self.item = grid.item
        self.setFrameShape(self.Shape.NoFrame)
        self.setModel(QStringListModel([str(n) for n in range(grid.count)], self))
        self.setItemDelegate(Sizes(self))
        self.setMovement(self.Movement.Static)
        self.setResizeMode(self.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(self.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setViewMode(view.viewMode())
        self.setFlow(view.flow())
        self.setGridSize(QSize(*grid.cell))
        self.resize(view.size())
        self.show()
        app.processEvents()
        self.doItemsLayout()
        app.processEvents()


def bars(view):
    return [(b.maximum(), b.pageStep(), b.singleStep()) for b in (view.verticalScrollBar(), view.horizontalScrollBar())]


def rows_in(view):
    return sorted({index.row() for index in view.selectedIndexes()})


print("as Qt lays them out")
few = tempfile.mkdtemp(prefix="pyx-places-few-")
for n in range(137):
    open(os.path.join(few, f"file {n:03}.txt"), "w").close()
goes_to(few)
ACTIONS = [a for a in Go]
for mode, flow, zoom, sizes in (("icons", "across", 2, [(900 + 13 * n, 700) for n in range(18)]), ("icons", "across", 5, [(1000, 650), (1190, 800)]),
                                ("list", "across", 1, [(900 + 31 * n, 640) for n in range(14)]), ("list", "down", 1, [(1100, 500 + 7 * n) for n in range(14)]),
                                ("list", "down", 3, [(800, 560), (1300, 777)])):
    ctx.settings.set("view.list_flow", flow)
    c.set_view_mode(mode)
    c.set_zoom(zoom)
    lines, moved, exceptions = set(), 0, 0
    for size in sizes:
        main.resize(*size)
        spin(timeout=0.02)
        view, model = tab.view, tab.qmodel
        qt = ByQt(view)
        name = f"{mode} {flow} {size}"
        lines.add(view.grid().per_line)
        if bars(view) != bars(qt) or view.viewport().size() != qt.viewport().size():
            check(False, f"{name}: scroll bars {bars(view)}, Qt's {bars(qt)}")
        for value in (0, 77, 10**6):
            for v in (view, qt):
                v.verticalScrollBar().setValue(value)
                v.horizontalScrollBar().setValue(value)
            for row in range(137):
                ours, theirs = view.visualRect(model.index(row, 0)), qt.visualRect(qt.model().index(row, 0))
                if ours.topLeft() != theirs.topLeft() or ours.height() != theirs.height() or (flow == "across" and ours.width() != theirs.width()):
                    check(False, f"{name}: row {row} is at {ours}, in Qt's list at {theirs}")
            for _ in range(60):
                at = QPoint(random.randrange(view.viewport().width()), random.randrange(view.viewport().height()))
                ours, theirs = view.indexAt(at).row(), qt.indexAt(at).row()
                if ours != theirs and not (flow == "down" and ours == -1):       # (Qt's items fill the gap there)
                    check(False, f"{name}: at {at} is row {ours}, in Qt's list {theirs}")
        # The keyboard. (Two things are other than in Qt's list: see below.)
        per_line = view.grid().per_line
        for row in range(0, 137, 1 if size == sizes[0] else 5):
            for v in (view, qt):
                v.selectionModel().setCurrentIndex(v.model().index(row, 0), SEL.NoUpdate)
            for action in ACTIONS:
                ours, theirs = view.moveCursor(action, NONE).row(), qt.moveCursor(action, NONE).row()
                moved += 1
                if ours == theirs:
                    continue
                exceptions += 1
                last_line = 136 // per_line
                into_last = ours == 136 and theirs == row and row // per_line == last_line - 1 and row % per_line > 136 % per_line
                at_end = flow == "down" and action in (Go.MovePageDown, Go.MovePageUp) and theirs == row and \
                    row % per_line == (0 if action == Go.MovePageUp else per_line - 1)
                if not into_last and not at_end and not (action == Go.MovePageDown and ours == 136 and row % per_line > 136 % per_line):
                    check(False, f"{name}: {action} from {row} goes to {ours}, in Qt's list to {theirs}")
        # Boxes, and Shift: from any row to one that is in view.
        for v in (view, qt):
            v.verticalScrollBar().setValue(view.verticalScrollBar().maximum() // 2)
            v.horizontalScrollBar().setValue(view.horizontalScrollBar().maximum() // 2)
        for _ in range(12):
            corners, inside = [], view.viewport().rect()
            for row in (random.randrange(137), random.choice(view.visible_items(inside))[0]):
                rect = view.visualRect(model.index(row, 0))
                rect = rect & inside if corners else rect
                corners.append(QPoint(random.randrange(rect.left(), rect.right() + 1), random.randrange(rect.top(), rect.bottom() + 1)))
            box = QRect(QPoint(min(p.x() for p in corners), min(p.y() for p in corners)), QPoint(max(p.x() for p in corners), max(p.y() for p in corners)))
            for state, rect in ((State.DragSelectingState, box), (State.NoState, QRect(*corners))):
                for v in (view, qt):
                    v.setState(state)
                    v.setSelection(rect, SEL.ClearAndSelect | SEL.Rows)
                    v.setState(State.NoState)
                if rows_in(view) != rows_in(qt):
                    check(False, f"{name}: {state} {rect} selects {rows_in(view)}, in Qt's list {rows_in(qt)}")
        qt.hide()
        qt.deleteLater()
    check(len(lines) >= min(3, len(sizes)), f"{mode}, {flow}, icons of {view.icon_px} px: the same places, scroll bars, keys ({moved:,}, {exceptions} better), "
          f"boxes, with {', '.join(map(str, sorted(lines)))} in a line")

ctx.settings.set("view.list_flow", "across")
c.set_view_mode("icons")
c.set_zoom(2)
main.resize(1200, 700)
spin(timeout=0.05)
view, model = tab.view, tab.qmodel
per_line = view.grid().per_line
last = 136 // per_line * per_line
check(136 % per_line < per_line - 1, f"the last line is a short one ({137 - last} of {per_line})")
view.select_paths([os.path.join(few, f"file {last - 1:03}.txt")])
check(view.moveCursor(Go.MoveDown, NONE).row() == 136, "Down, with nothing right below: the last one there is (Qt stays)")
view.selectionModel().setCurrentIndex(model.index(136, 0), SEL.NoUpdate)
check(view.moveCursor(Go.MoveDown, NONE).row() == view.moveCursor(Go.MoveRight, NONE).row() == view.moveCursor(Go.MoveNext, NONE).row() == 136, "...and stays there")
ctx.settings.set("view.list_flow", "down")
c.set_view_mode("list")
c.set_zoom(1)
spin(timeout=0.05)
view, high = tab.view, tab.view.grid().per_line
view.selectionModel().setCurrentIndex(model.index(3, 0), SEL.NoUpdate)
steps = []
for _ in range(3):
    steps.append(view.moveCursor(Go.MovePageDown, NONE).row())
    view.selectionModel().setCurrentIndex(model.index(steps[-1], 0), SEL.NoUpdate)
wide = max(1, (view.viewport().width() - view.grid().item[0]) // view.grid().cell[0])
check(steps == [high - 1, min(136, high - 1 + wide * high), min(136, high - 1 + 2 * wide * high)], f"Page down in lines that go down: to the end of this one, then a view further {steps}")
ctx.settings.set("view.list_flow", "across")

# ======================================================================
print("with headings")


def slowly(count, room, cell, item, inset, headings, high):
    """[(x, y, width, height)] of every row: one after the other."""
    out, x, y = [], 0, 0
    per_line = max(1, room // cell[0])
    for row in range(count):
        if row in headings:
            y += cell[1] if x else 0
            out.append((0, y, room, high))
            x, y = 0, y + high
            continue
        out.append((x * cell[0] + inset, y, *item))
        x += 1
        if x == per_line:
            x, y = 0, y + cell[1]
    return out, y + (cell[1] if x else 0)


tried = 0
for _ in range(400):
    count = random.randrange(1, 60)
    headings = sorted({0, *random.sample(range(count), random.randrange(0, min(count, 8)))}) if random.random() < 0.8 else []
    cell = random.randrange(20, 60), random.randrange(10, 40)
    item, inset, high, room = (cell[0] - 4, cell[1] - 2), random.choice((0, 2)), random.randrange(12, 30), random.randrange(cell[0], 400)
    grid = Grid(count, room, cell, item, inset, False, headings, high)
    places, length = slowly(count, room, cell, item, inset, headings, high)
    if [grid.rect(row) for row in range(count)] != places or grid.size != (max(1, room // cell[0]) * cell[0], length):
        check(False, f"{count} rows, headings {headings}, {room} px, cells {cell}: {grid.size} {[(r, grid.rect(r), p) for r, p in enumerate(places) if grid.rect(r) != p][:3]}")
    touches = lambda p, l, t, r, b: p[0] <= r and p[0] + p[2] - 1 >= l and p[1] <= b and p[1] + p[3] - 1 >= t      # noqa: E731
    for _ in range(12):
        left, top = random.randrange(-20, room + 20), random.randrange(-20, length + 20)
        right, bottom = left + random.randrange(0, 200), top + random.randrange(0, 200)
        wanted = [(row, p) for row, p in enumerate(places) if touches(p, left, top, right, bottom)]
        found = grid.within(left, top, right, bottom)
        if sorted(found) != wanted:
            check(False, f"in {left, top, right, bottom}: {found}, not {wanted}")
        runs = grid.runs(left, top, right, bottom)
        if [row for a, b in runs for row in range(a, b + 1)] != [row for row, _p in wanted if row not in headings] or \
                any(b[0] <= a[1] + 1 for a, b in zip(runs, runs[1:])):
            check(False, f"in {left, top, right, bottom}: the rows {runs}, not {wanted}")
        if grid.at(left, top) != next((row for row, p in enumerate(places) if touches(p, left, top, left, top)), -1):
            check(False, f"at {left, top}: {grid.at(left, top)}")
        tried += 1
    for row in range(count):
        if row in headings:
            continue
        lines = {}
        for other, p in enumerate(places):
            if other not in headings:
                lines.setdefault(p[1], []).append(other)
        order = sorted(lines)
        at = order.index(places[row][1])
        place = lines[order[at]].index(row)
        beside = lambda n: lines[order[n]][min(place, len(lines[order[n]]) - 1)] if 0 <= n < len(order) else row      # noqa: E731
        if (grid.next_line(row, 1), grid.next_line(row, -1)) != (beside(at + 1), beside(at - 1)):
            check(False, f"beside {row}: {grid.next_line(row, -1), grid.next_line(row, 1)}")
        page = random.randrange(20, 200)
        for way in (1, -1):
            n = at + way
            while 0 <= n + way < len(order) and abs(order[n + way] - order[at]) + item[1] <= page:
                n += way
            if grid.next_page(row, way, page) != beside(max(0, min(len(order) - 1, n))):
                check(False, f"a page of {page} from {row}, {way}: {grid.next_page(row, way, page)}, not {beside(n)}")
check(tried == 4800, f"400 of them, in {tried:,} areas: every place, what touches an area, what is beside it, a page further")

# ======================================================================
print("in a folder of 3,600")
many = tempfile.mkdtemp(prefix="pyx-places-many-")
for n in range(1800):
    os.mkdir(os.path.join(many, f"dir {n:04}"))
    open(os.path.join(many, f"file {n:04}.{'txt' if n % 3 else 'jpg'}"), "w").close()
FILE = lambda n: os.path.join(many, f"file {n:04}.{'txt' if n % 3 else 'jpg'}")      # noqa: E731


def first():
    """The first item in view, how far from the top."""
    v = tab.view
    seen = [(rect.top(), rect.left(), row) for row, rect in v.visible_items(v.viewport().rect()) if row not in tab.qmodel.heading_rows]
    return min(seen)[2] if not v.grid().down else min((left, top, row) for top, left, row in seen)[2]


def in_view(path):
    v = tab.view
    rect = v.visualRect(tab.qmodel.index_for_path(path))
    return rect.isValid() and v.viewport().rect().adjusted(0, 0, 1, 0).contains(rect)      # (sideways, Qt scrolls a pixel less)


def there(row, line):
    """Is this row in the first line, or (it was cut off) the one after?"""
    return abs(first() - row) <= line


for mode, flow, group in (("icons", "across", "none"), ("icons", "across", "type"), ("list", "across", "none"), ("list", "across", "type"),
                          ("list", "down", "none"), ("columns", "across", "none")):
    main.resize(1200, 700)
    ctx.settings.set("view.list_flow", flow)
    c.set_view_mode(mode)
    c.set_group(group)
    goes_to(few)
    tab.navigate(many)
    spin(lambda: tab.path == many and not tab._loading)
    app.processEvents()
    view = tab.view
    name = f"{mode}{' down' if flow == 'down' else ''}{' in groups' if group != 'none' else ''}"
    bar = view.horizontalScrollBar() if view.grid().down else view.verticalScrollBar()
    whole = view.grid().size[0 if view.grid().down else 1]
    check(bar.maximum() == whole - bar.pageStep() > 5000, f"{name}: the scroll bar is right at once")
    view.select_paths([FILE(1500)])
    check(in_view(FILE(1500)), "a file selected far down is scrolled to")
    spin(timeout=0.02)
    # A size, there and back again in small steps, as an edge is dragged.
    line = view.grid().per_line
    bar.setValue(int(bar.maximum() * 0.7))
    app.processEvents()
    row, value = first(), bar.value()
    view.selectionModel().clearSelection()
    view.selectionModel().clearCurrentIndex()
    at_most = 0
    for width in [*range(1200, 900, -37), *range(900, 1500, 41), *range(1500, 1200, -29), 1200]:
        main.resize(width, 700 if not view.grid().down else 700 + (1200 - width) // 3)
        app.processEvents()
        at_most = max(at_most, abs(first() - row))
    check(bar.value() == value and first() == row and at_most <= 2 * line, f"the window's edge dragged about: the same files in view (within {at_most}), and in the end the very same")
    # One near the end of what is in view. (In lines that go down, a narrower view just ends sooner: one in the first half.)
    area = view.viewport().rect().adjusted(0, 0, -view.grid().cell[0] if view.grid().per_line > 1 else 0, -view.grid().cell[1])
    chosen = view.visible_items(area if not view.grid().down else QRect(0, 0, area.width() // 2, area.height()))[-1][0]
    path = tab.qmodel.entry(tab.qmodel.index(chosen, 0)).path
    view.select_paths([path])
    was = bar.value()
    for less in (200, 350, 170, 0):
        main.resize(*((1200 - less, 700) if not view.grid().down else (1200, 700 - less // 2)))
        app.processEvents()
        if not in_view(path):
            check(False, f"{name}, {less} px less: the selected file isn't in view")
    check(bar.value() == was, "a selected file that is in view is in view all the time")
    main.set_info_visible(True)
    spin(timeout=0.05)
    check(in_view(path), "...also beside the Info panel")
    main.set_info_visible(False)
    spin(timeout=0.05)
    check(bar.value() == was, "...without it: as before")
    c.zoom(+1)
    app.processEvents()
    check(there(row, 4 * line) and in_view(path), "larger icons: the same files, the selected one among them")
    c.zoom(-1)
    app.processEvents()
    check(bar.value() == was, "...as large as before: the very same")
    tab.refresh()
    spin(timeout=0.3)
    check(bar.value() == was and in_view(path), "F5: nothing moves")
    bar.setValue(int(bar.maximum() * 0.5))
    app.processEvents()
    row, line = first(), max(line, 12)
    c.set_view_mode("details" if mode != "columns" else "icons")
    app.processEvents()
    check(abs(tab.view.model().index_for_path(tab.view.top_path()).row() - row) <= line, "another view: the same files")
    c.set_view_mode(mode)
    app.processEvents()
    check(there(row, 2 * line), "...and back in this one")
    view = tab.view
    for shown in [view, *(column for column in (*getattr(view, "_parents", ()), getattr(view, "_preview", view)) if column.isVisible())]:
        wide = shown.viewport().width()
        spots = [rect for _row, rect in shown.visible_items(shown.viewport().rect())]
        # (While a view is shown for the first time, Qt doesn't tell it what room its scroll bar takes.)
        if not spots and shown is view or mode == "columns" and {(rect.left(), rect.width()) for rect in spots} - {(0, wide)} or \
                not view.grid().down and any(rect.right() >= wide for rect in spots):
            check(False, f"{name}: just made, {wide} px wide, its items are at {spots[:3]}")
    check(True, "...where they fit into its width, beside the scroll bar")
    tab.navigate(os.path.join(many, "dir 1500"))
    spin(lambda: tab.path.endswith("dir 1500") and not tab._loading)
    c.go_up()
    spin(lambda: tab.path == many and not tab._loading)
    app.processEvents()
    check(in_view(os.path.join(many, "dir 1500")), "going up: the folder it came from is in view")
    tab.navigate(few)
    spin(lambda: tab.path == few and not tab._loading)
    tab.navigate(many, select=[FILE(1200)])
    spin(lambda: tab.path == many and not tab._loading)
    app.processEvents()
    check(in_view(FILE(1200)), "opened to show a file: it is in view")
    c.set_zoom({"icons": 2}.get(mode, 1))
c.set_group("none")
ctx.settings.set("view.list_flow", "across")

# In Columns, a folder that is beside 3,600 others.
c.set_view_mode("columns")
goes_to(few)
asked, real_methods = [], {name: getattr(FileModel, name) for name in ("index", "data")}
for name, real in real_methods.items():
    setattr(FileModel, name, lambda self, *args, _real=real: asked.append(1) or _real(self, *args))
open(os.path.join(many, "dir 0900", "inside.txt"), "w").close()
goes_to(os.path.join(many, "dir 0900"))
column = next(column for column in tab.view._parents if column.folder == many)
spin(lambda: column.model_.rowCount() == 3600)
app.processEvents()
way = column.visualRect(column.model_.index_for_path(tab.path))
check(column.isVisible() and column.model_.rowCount() == 3600 and column.verticalScrollBar().maximum() == 3600 * way.height() - column.viewport().height() and
      abs(way.center().y() - column.viewport().height() // 2) <= way.height(), "Columns, a folder beside 3,600 others: the way here is in the middle of its column")
lines = sum(len(v.visible_items(v.viewport().rect())) for v in (tab.view, tab.view._preview, *tab.view._parents) if v.isVisible())
check(len(asked) < 10 * lines < 1800, f"...without asking about every one of them ({len(asked)} questions, {lines} rows in view)")
for name, real in real_methods.items():
    setattr(FileModel, name, real)

# ======================================================================
print("drawn once")


class Paints(QObject):
    def __init__(self, view):
        super().__init__()
        self.view, self.areas = view, []
        view.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.areas.append(event.rect())
        return False


for mode in ("icons", "list", "columns", "details", "tree"):
    main.resize(1200, 700)
    c.set_view_mode(mode)
    goes_to(few)
    spin(timeout=0.15)
    view = tab.view
    paints, steps = Paints(view), 0
    for width in range(1160, 960, -40):
        main.resize(width, 700)
        spin(timeout=0.13)                                    # (Qt's own list views: again after 100 ms)
        steps += 1
    check(len(paints.areas) == steps, f"{mode}: {steps} steps of resizing the window draw it {len(paints.areas)} times")
    paints.areas.clear()
    tab.qmodel.refresh_path(os.path.join(few, "file 005.txt"))
    spin(timeout=0.03)
    check(paints.areas and all(area.height() <= view.visualRect(tab.qmodel.index(5, 0)).height() + 4 for area in paints.areas),
          "a thumbnail that arrives: its item, nothing else")
    view.viewport().removeEventFilter(paints)

# ======================================================================
print("for a screen reader")
from explorer.ui.views import list_items  # noqa: E402

told = []


class Reader:
    """Stands in for QAccessible: one is listening."""
    Event = list_items.QAccessible.Event

    @staticmethod
    def isActive():
        return True

    @staticmethod
    def updateAccessibility(event):
        told.append((event.type(), event.child()))


real, list_items.QAccessible = list_items.QAccessible, Reader
for mode in ("icons", "list", "columns"):
    c.set_view_mode(mode)
    spin(timeout=0.05)
    view = tab.view
    main.activateWindow()
    view.setFocus()
    spin(view.hasFocus, 1)
    view.select_paths([os.path.join(few, "file 003.txt")])
    told.clear()
    view.select_paths([os.path.join(few, "file 007.txt")])
    check((Reader.Event.SelectionAdd, 7) in told and (Reader.Event.SelectionRemove, 3) in told and
          ((Reader.Event.Focus, 7) in told or not view.hasFocus()), f"{mode}: told which item was selected, and which isn't any more")
list_items.QAccessible = real

print("\nPLACES TESTS PASSED")
sys.stdout.flush()
os._exit(0)
