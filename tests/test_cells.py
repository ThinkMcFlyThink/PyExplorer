"""
Tests for the lists with columns: their cells (ui/views/cells.py), long tables (ui/table_rows.py) and what sorts them
(ui/columns.py, core/sorting.py).

    python tests/test_cells.py [seed]

1. A cell is drawn as Qt would draw it: text, icons, tick boxes, colours, fonts, alignments, in lists, trees and tables,
   selected or not, in a dark and a light theme. (What the file views draw is compared in test_gui.py.)
2. Scrolling a list by one step draws the strip that comes into view and nothing else.
3. Sorting in pieces is the same as sorting at once; a long list is put in order by a thread; more rows leave it where it is.
4. Selected rows, blocks of neighbours, Home and End, and drawing only the rows that changed.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-cells-")

from PySide6.QtCore import QEvent, QItemSelection, QModelIndex, QObject, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QStandardItem, QStandardItemModel, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QListView, QTreeView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import sorting  # noqa: E402
from explorer.core.tasks import Cancelled  # noqa: E402
from explorer.ui.columns import (KEEP_ORDER_ROLE, SORT_ROLE, manage_columns, rows_below, sort_key, sort_tree_widget,  # noqa: E402
                                 sorted_by)
from explorer.ui.table_rows import (AT_ONCE, FreshRows, LongList, RowTable, RowTree, chosen_rows, rows_on_show, runs,  # noqa: E402
                                    select_all_rows, select_rows, selected_rows)
from explorer.ui.views.cells import CENTRE, RIGHT_MIDDLE, CellDelegate, path_columns  # noqa: E402

seed = int(sys.argv[1]) if len(sys.argv) > 1 else 4
rnd = random.Random(seed)
app = QApplication([])
ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()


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


# ======================================================================
print("cells look as Qt draws them")
R = Qt.ItemDataRole
bold, other = QFont(), QFont()
bold.setBold(True)
other.setItalic(True)
other.setPointSizeF(app.font().pointSizeF() + 3)
pictures = [ctx.icons.symbol(name, "", None) for name in ("sync", "search")]
CELLS = [
    {}, {R.DisplayRole: "plain"}, {R.DisplayRole: "a text that is far too long for the room there is in its column, so it is cut"},
    {R.DisplayRole: "with an icon", R.DecorationRole: pictures[0]}, {R.DecorationRole: pictures[1]},
    {R.DisplayRole: "ticked", R.CheckStateRole: Qt.CheckState.Checked}, {R.DisplayRole: "not ticked", R.CheckStateRole: Qt.CheckState.Unchecked},
    {R.DisplayRole: "partly", R.CheckStateRole: Qt.CheckState.PartiallyChecked, R.DecorationRole: pictures[0]},
    {R.DisplayRole: 12345}, {R.DisplayRole: 0.25}, {R.DisplayRole: "right", R.TextAlignmentRole: RIGHT_MIDDLE},
    {R.DisplayRole: "right and much too long for its column as well", R.TextAlignmentRole: RIGHT_MIDDLE},
    {R.DisplayRole: "in the middle", R.TextAlignmentRole: CENTRE}, {R.DisplayRole: "red", R.ForegroundRole: QColor("#d04040")},
    {R.DisplayRole: "a brush", R.ForegroundRole: QBrush(QColor("#40a040"))}, {R.DisplayRole: "bold letters", R.FontRole: bold},
    {R.DisplayRole: "larger and slanted", R.FontRole: other}, {R.DisplayRole: "Umlaute äöü, 漢字, \U0001f600"},
    {R.DisplayRole: "<b>no</b> tags & signs"}, {R.DisplayRole: "two\nlines"}, {R.DisplayRole: "\ttab"},
    {R.DisplayRole: "bold, red, an icon, at the right", R.FontRole: bold, R.ForegroundRole: QColor("#d04040"),
     R.DecorationRole: pictures[1], R.TextAlignmentRole: RIGHT_MIDDLE},
]


def model_of(columns: int, rows: int) -> QStandardItemModel:
    model = QStandardItemModel(rows, columns)
    model.setHorizontalHeaderLabels([f"Column {c}" for c in range(columns)])
    for n in range(rows * columns):
        item = QStandardItem()
        for role, value in CELLS[n % len(CELLS)].items():
            item.setData(value, role)
        if n % 31 == 5:
            item.setEnabled(False)
        model.setItem(n // columns, n % columns, item)
    return model


def picture(view, own: bool):
    """The list as it draws itself, or (not ``own``) as Qt and its style draw it."""
    delegate = view.itemDelegate()
    if not own:
        delegate._paint = lambda *a: False
    image = view.viewport().grab().toImage()
    delegate.__dict__.pop("_paint", None)
    return image


def same(view) -> bool:
    """Within what is lost by rounding, when something smooth is drawn on a picture of its own first: a tick box. (In a
    table Qt draws the faint pixels where its corners begin twice, eight at most.)"""
    images = [picture(view, own).convertToFormat(QImage.Format.Format_RGB32) for own in (True, False)]
    one, two = (bytes(image.constBits()) for image in images)
    if one == two:
        return True
    more = [abs(a - b) for a, b in zip(one, two) if abs(a - b) > 2]
    ticks = sum(1 for n in range(view.model().rowCount() * view.model().columnCount()) if R.CheckStateRole in CELLS[n % len(CELLS)])
    return max(more, default=0) <= 45 and len(more) <= 8 * 3 * ticks


page = QWidget()
box = QVBoxLayout(page)
lists = []
for kind in (QTreeView, RowTable, QListView):
    view = kind(page)
    columns = 1 if kind is QListView else 7
    model = model_of(columns, 44 if columns == 1 else 22)
    model.setParent(view)
    view.setModel(model)
    if columns > 1:
        manage_columns(view, ctx, f"test-{kind.__name__}", widths={c: 60 + 25 * c for c in range(columns)})
    else:
        view.setItemDelegate(CellDelegate(view, ctx))
    box.addWidget(view)
    lists.append(view)
page.resize(1100, 900)
page.show()
for theme in (ctx.theme.name, "github_light"):
    ctx.theme.apply(theme)
    spin(timeout=0.1)
    for view in lists:
        kind = {"QTreeView": "tree", "RowTable": "table", "QListView": "list"}[type(view).__name__]
        view.clearSelection()
        view.setCurrentIndex(QModelIndex())
        check(same(view), f"{theme}: a {kind} with every kind of cell")
        selection = view.selectionModel()
        for row in range(0, view.model().rowCount(), 3):
            selection.select(view.model().index(row, 0), selection.SelectionFlag.Select | selection.SelectionFlag.Rows)
        check(same(view), f"{theme}: ...with every third row selected")
        view.clearSelection()
tree, table, _plain = lists
for view in (tree, table):
    header = view.header() if view is tree else view.horizontalHeader()
    widths = [header.sectionSize(c) for c in range(header.count())]
    for width in (10, 47, 60):                                 # (10: as narrow as they go)
        for column in range(3):
            header.resizeSection(column, width)
        spin(timeout=0.02)
        check(same(view), f"{type(view).__name__}: columns {width} px wide, nothing spills into the next one")
    for column, width in enumerate(widths):
        header.resizeSection(column, width)
path_columns(table, (1,))
table.model().setData(table.model().index(3, 1), "/a/very/long/way/to/a/file/that/has/no/room/here/photo.jpg")
spin(timeout=0.02)
picture(table, True)
cut = [drawn[0].text() for key, drawn in table.itemDelegate()._texts.items() if key[0].startswith("/a/very")]
check(cut and cut[0].startswith("…") and cut[0].endswith("photo.jpg"), f"a path is shortened at its start ({cut})")

# ======================================================================
print("one step of the wheel draws one strip")


class Painted(QObject):
    """What of a list is drawn (its viewport)."""

    def __init__(self, view) -> None:
        super().__init__(view)
        self.areas = []
        view.viewport().installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Paint:
            self.areas.append(event.region().boundingRect())
        return False


def wheel(view, steps: int = -1) -> None:
    middle = QPointF(view.viewport().rect().center())
    app.sendEvent(view.viewport(), QWheelEvent(middle, view.viewport().mapToGlobal(middle), QPoint(), QPoint(0, 120 * steps),
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


def strip(view, name: str) -> None:
    view.scrollToTop()
    spin(timeout=0.05)
    seen = Painted(view)
    before = view.verticalScrollBar().value()
    wheel(view)
    spin(timeout=0.05)
    drawn = sum(area.width() * area.height() for area in seen.areas)
    whole = view.viewport().width() * view.viewport().height()
    check(view.verticalScrollBar().value() > before and 0 < drawn < whole * 0.45,
          f"{name}: {drawn / whole:.0%} of the list is drawn for one step")


for view in (tree, table):
    view.setModel(model_of(7, 400))
    strip(view, type(view).__name__)
widget = QTreeWidget(page)
widget.setHeaderLabels(["A", "B"])
widget.addTopLevelItems([QTreeWidgetItem([f"row {n}", f"{n * 7 % 50} KB"]) for n in range(300)])
manage_columns(widget, ctx, "test-widget")
box.addWidget(widget)
spin(timeout=0.05)
strip(widget, "QTreeWidget")

# ======================================================================
print("sorting in pieces")
for count in (0, 1, 2, sorting.PIECE - 1, sorting.PIECE, sorting.PIECE + 1, 3 * sorting.PIECE + 77):
    for spread in (3, count * 2 + 1):
        items = [(rnd.randrange(spread), n) for n in range(count)]
        keys, done = sorting.in_steps(items, lambda item: item[0])
        if done != sorted(items, key=lambda item: item[0]) or keys != [item[0] for item in done]:
            check(False, f"{count} items with {spread} different keys")
check(True, "any number of items, with many or few that are the same: as sorted() does it, those that are the same as they stood")
looks = 0


def stop() -> None:
    global looks
    looks += 1
    if looks == 3:
        raise Cancelled()


try:
    sorting.in_steps(list(range(sorting.PIECE * 10)), lambda n: -n, stop)
    check(False, "it can be stopped")
except Cancelled:
    check(looks == 3, "it can be stopped half way")
VALUES = ["", None, "file 9", "file 10", "File 1", "1.2 MB", "900 KB", "1,286 of 1,840", 12, 3.5, "98.9 %", "2024-05-01 09:12", "2023-12-31", "äpfel"]


def by_hand(items, cell, column, descending):
    full = [i for i in items if sort_key(cell(i, column)) < sort_key("")]
    rest = [i for i in items if sort_key(cell(i, column)) >= sort_key("")]
    full = sorted(full, key=lambda i: sort_key(cell(i, column)), reverse=descending)
    return full + rest


for count in (0, 1, 40, 9000):
    rows = [(n, rnd.choice(VALUES)) for n in range(count)]
    for descending in (False, True):
        if sorted_by(rows, lambda row, c: row[c], (1, descending)) != by_hand(rows, lambda row, c: row[c], 1, descending):
            check(False, f"{count} rows, {'downwards' if descending else 'upwards'}")
check(True, "sorted_by: numbers, sizes, dates and names in their order, empty cells last either way, equal ones as they stood")

# ======================================================================
print("long lists")


class Numbers(LongList):
    COLUMNS, RIGHT = ("Number", "Text"), (0,)

    def __init__(self) -> None:
        super().__init__(ctx)
        self.values = []
        self.only = None

    def size(self) -> int:
        return len(self.values)

    def wanted(self):
        only = self.only
        return None if only is None else lambda n: self.values[n] % only == 0

    def key(self, number: int, column: int):
        return self.values[number] if column == 0 else f"text {self.values[number]}"

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        return str(self.key(self.number(index.row()), index.column())) if role == Qt.ItemDataRole.DisplayRole else None

    def shown(self) -> list:
        return [self.values[self.number(row)] for row in range(self.rowCount())]


for view in (*lists, widget):
    view.hide()
numbers = Numbers()
long = RowTable(page)
long.setModel(numbers)
box.addWidget(long)
resets, inserts = [], []
numbers.modelReset.connect(lambda: resets.append(numbers.rowCount()))
numbers.rowsInserted.connect(lambda _p, first, last: inserts.append((first, last)))
numbers.values = [rnd.randrange(1000) for _ in range(300)]
numbers.arrange(another=True)
check(numbers.shown() == numbers.values and numbers.number(300) == numbers.number(-1) == -1, "as they come")
numbers.sort(0, Qt.SortOrder.DescendingOrder)
check(numbers.shown() == sorted(numbers.values, reverse=True), "sorted by a column")
numbers.only = 3
numbers.arrange()
check(numbers.shown() == sorted((v for v in numbers.values if v % 3 == 0), reverse=True), "only those that are wanted")
numbers.only, numbers._sort = None, None
numbers.values = list(range(5000))
numbers.arrange(another=True)
long.scrollTo(numbers.index(2500, 0))
place = long.verticalScrollBar().value()
resets.clear()
numbers.values += range(5000, 5100)
numbers.arrange()
check(not resets and inserts[-1] == (5000, 5099) and long.verticalScrollBar().value() == place, "more of them at the end: the list stays where it is")
numbers.values = [rnd.randrange(10 ** 6) for _ in range(AT_ONCE * 5)]
numbers.arrange(another=True)
began = time.monotonic()
numbers.sort(1)
took = time.monotonic() - began
check(took < 0.05 and numbers._arranging is not None and numbers.shown() == numbers.values,
      f"{len(numbers.values):,} rows are put in order by a thread; until then they stay as they are")
check(spin(lambda: numbers._arranging is None) and numbers.shown() == sorted_by(numbers.values, lambda v, _c: f"text {v}", (1, False)), "...and then they are in order")
numbers.sort(0)
numbers.sort(0, Qt.SortOrder.DescendingOrder)                  # (before the first one is done: that one is not wanted any more)
check(spin(lambda: numbers._arranging is None) and numbers.shown() == sorted(numbers.values, reverse=True), "another order while a thread is at it: the last one counts")
check(numbers.headerData(0, Qt.Orientation.Horizontal) == "Number" and numbers.columnCount() == 2
      and numbers.headerData(0, Qt.Orientation.Horizontal, R.TextAlignmentRole) == RIGHT_MIDDLE, "its columns' titles")

# ======================================================================
print("rows")
check(list(runs([])) == [] and list(runs([0])) == [(0, 0)] and list(runs([0, 1, 2, 5, 7, 8])) == [(0, 2), (5, 5), (7, 8)], "neighbours are put together")
long.resize(400, 300)
some = sorted(rnd.sample(range(numbers.rowCount()), 4000))
began = time.monotonic()
select_rows(long, some)
found = [index.row() for index in selected_rows(long)]
took = time.monotonic() - began
check(found == some and took < 1.0, f"4,000 rows here and there: selected and asked for in {took * 1000:.0f} ms")
check(sorted(index.row() for index in long.selectionModel().selectedRows()) == some, "...whole rows, as Qt sees it too")
select_rows(long, range(10, 20))
check([i.row() for i in selected_rows(long)] == list(range(10, 20)), "others instead")
long.scrollTo(numbers.index(18, 0), long.ScrollHint.PositionAtTop)
spin(timeout=0.02)
chosen, one = (long.visualRect(numbers.index(row, 0)).center() for row in (19, 20))
check([i.row() for i in chosen_rows(long, chosen)] == list(range(10, 20)), "a right-click on a selected row is about all of them")
check([i.row() for i in chosen_rows(long, one)] == [20] and chosen_rows(long, QPoint(5, 10 ** 7)) == [], "on another one: about that one; on none: about none")
long.setFocus()
long.setCurrentIndex(numbers.index(500, 1))
QTest.keyClick(long, Qt.Key.Key_End)
check(long.currentIndex().row() == numbers.rowCount() - 1 and long.currentIndex().column() == 1, "End: the last row")
QTest.keyClick(long, Qt.Key.Key_Home)
check(long.currentIndex().row() == 0, "Home: the first")
high = long.rowHeight(0)
font = long.font()
font.setPointSizeF(font.pointSizeF() + 8)
long.setFont(font)
spin(timeout=0.05)
check(long.rowHeight(0) > high and long.rowHeight(0) == long.row_height(), "a larger font makes the rows higher")

model = QStandardItemModel()
for n in range(40):
    parent = QStandardItem(f"p{n}")
    model.appendRow(parent)
    for m in range(5):
        child = QStandardItem(f"c{n}.{m}")
        parent.appendRow(child)
        child.appendRows([QStandardItem(f"g{n}.{m}.{k}") for k in range(2)])
deep = RowTree(page)
deep.setModel(model)
deep.setSelectionMode(deep.SelectionMode.ExtendedSelection)
for n in (0, 3, 4, 17):
    deep.expand(model.index(n, 0))
deep.expand(model.index(2, 0, model.index(3, 0)))
QTreeView.selectAll(deep)
theirs = sorted(index.data() for index in deep.selectionModel().selectedRows())
deep.clearSelection()
select_all_rows(deep)
check(sorted(index.data() for index in deep.selectionModel().selectedRows()) == theirs and len(theirs) == 62, "every open row of a tree, as Qt's selectAll")
names = [index.data() for index in selected_rows(deep)]
check(names[:3] == ["p0", "c0.0", "c0.1"] and names.index("g3.2.0") == names.index("c3.2") + 1, "asked for: in the order they are on the screen")
deep.setSelectionMode(deep.SelectionMode.ExtendedSelection)
deep.selectionModel().select(QItemSelection(model.index(1, 0), model.index(2, 0)), deep.selectionModel().SelectionFlag.ClearAndSelect)
check([i.data() for i in selected_rows(deep)] == ["p1", "p2"], "...and only those")

sorted_tree = QTreeWidget(page)
sorted_tree.setHeaderLabels(["Name", "Size"])
for name, size in (("b", "2 MB"), ("a", "10 KB"), ("c", "")):
    item = QTreeWidgetItem([name, size])
    item.addChildren([QTreeWidgetItem([f"{name}{n}", f"{(7 * n) % 5} KB"]) for n in range(5)])
    sorted_tree.addTopLevelItem(item)
sorted_tree.topLevelItem(1).setData(0, KEEP_ORDER_ROLE, True)
sorted_tree.topLevelItem(0).setExpanded(True)
sorted_tree.topLevelItem(2).setData(1, SORT_ROLE, 10 ** 9)
sort_tree_widget(sorted_tree, 1, Qt.SortOrder.AscendingOrder)
top = [sorted_tree.topLevelItem(n) for n in range(3)]
check([i.text(0) for i in top] == ["a", "b", "c"] and top[1].isExpanded(), "a tree's rows by size (an exact key counts before the text); open ones stay open")
check([top[1].child(n).text(0) for n in range(5)] == ["b0", "b3", "b1", "b4", "b2"] and [top[0].child(n).text(0) for n in range(5)] == [f"a{n}" for n in range(5)],
      "...what is in them too, but where the order is to stay")
check([i.text(0) for i in rows_below(sorted_tree.invisibleRootItem())][:3] == ["a", "b", "c"] and len(rows_below(sorted_tree.invisibleRootItem())) == 18, "all rows below one")

# ======================================================================
print("only what changed is drawn")
says = {n: 0 for n in range(numbers.rowCount())}
long.scrollToTop()
spin(timeout=0.05)
fresh = FreshRows(long, says.get)
fresh.update()
spin(timeout=0.05)
seen = Painted(long)
fresh.update()
spin(timeout=0.05)
check(not seen.areas, "nothing new: nothing is drawn")
row = rows_on_show(long)[1]
says[row] = 1
says[row + 1000] = 1
fresh.update()
spin(timeout=0.05)
check(len(seen.areas) == 1 and seen.areas[0].height() == long.rowHeight(row) and seen.areas[0].top() == long.rowViewportPosition(row),
      "one row says something else: that row is drawn")

print("\nALL CELL TESTS PASSED")
sys.stdout.flush()
os._exit(0)
