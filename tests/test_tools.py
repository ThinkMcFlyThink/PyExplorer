"""
Tests for what the tools show, each on its own: the map of Disk usage and Duplicates (ui/treemap.py), the list of History,
the list of Transfers, the box of Compress.

    python tests/test_tools.py [seed]

1. The map: every block as big as its share, inside the folder it is in, the tiny ones together in one; the one under the
   mouse; while the window is resized the last picture is stretched, and drawn anew once.
2. History: what is new comes in at the top, and what is open, selected and scrolled to stays; filters and orders.
3. Transfers: a transfer that has ended is written down once, and again when its date reads differently or the theme changes.
4. Compress: thousands of items are packed, the first five hundred are named.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-tools-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-tools-share-")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import transfer_model as tm  # noqa: E402
from explorer.ui.compress import panel as compress_panel  # noqa: E402
from explorer.ui.transfers import panel as transfers_panel  # noqa: E402
from explorer.ui.treemap import Look, Treemap, squarify  # noqa: E402

rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 4)
app = QApplication([])
ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.resize(1200, 700)
ctx.main.show()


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


print("the map")


class Sizes(Treemap):
    """A folder is a dict {name: size or another folder}."""

    def __init__(self):
        super().__init__(ctx)
        self.root, self.layouts, self.coloured = {}, 0, 0

    def top(self):
        return self.root or None

    def inside(self, folder, share):
        total = in_all(folder)
        shares.append(share)
        return total, [(in_all(v), (id(folder), name), False, name) if not isinstance(v, dict) else (in_all(v), v, True, name)
                       for name, v in folder.items() if in_all(v) >= share * total]

    def look(self):
        return Look("#000000", "#222222", "#333333", "#ffffff", "#ff0000", "#00ff00")

    def colours(self):
        self.coloured += 1
        return lambda block: "#444444" if block.item is None else "#5588cc"

    def _layout(self):
        self.layouts += 1
        super()._layout()


def in_all(what):
    return sum(map(in_all, what.values())) if isinstance(what, dict) else what


shares = []
tree = {f"f{n}": rnd.randint(1, 9000) for n in range(300)}
tree["sub"] = {f"s{n}": rnd.randint(1, 2000) for n in range(120)}
tree["sub"]["deep"] = {f"d{n}": 40_000 for n in range(4)}
tree.update({f"tiny{n}": 1 for n in range(5000)})
box = Sizes()
box.root = tree
box.resize(800, 500)
box.show()
check(spin(lambda: bool(box._blocks)), "it draws itself")
total, area = in_all(tree), 798.0 * 498.0
tops = []
n = 0
while n < len(box._blocks):
    tops.append(box._blocks[n])
    n = box._blocks[n].end
sizes = {name: in_all(v) for name, v in tree.items()}
wrong = [b.name for b in tops if b.item is not None and abs(b.w * b.h - sizes[b.name] / total * area) > 0.01]
rest = [b for b in tops if b.item is None]
check(not wrong and len(rest) == 1 and abs(sum(b.w * b.h for b in tops) - area) < 0.1 and
      abs(rest[0].w * rest[0].h / area - (total - sum(sizes[b.name] for b in tops if b.item is not None)) / total) < 1e-9,
      f"each block has its share of the room, what is too small to be drawn is one block together {wrong[:3]}")
check(max(shares) <= 1.0 and len(tops) < 320, f"thousands of tiny files cost nothing ({len(tops)} blocks for {len(tree):,})")
out = []


def within(first, last, around):
    n = first
    while n < last:
        b = box._blocks[n]
        if around is not None and not (b.x >= around.x and b.y >= around.y and b.x + b.w <= around.x + around.w + 1e-6 and b.y + b.h <= around.y + around.h + 1e-6):
            out.append(b.name)
        within(n + 1, b.end, b)
        n = b.end


within(0, len(box._blocks), None)
check(not out and any(b.name == "d3" for b in box._blocks), f"what is in a folder is inside its block, also deeper {out[:3]}")
for _ in range(300):
    at = QPointF(rnd.uniform(0, 800), rnd.uniform(0, 500))
    slow = [b for b in box._blocks if b.holds(at.x(), at.y())]
    if box.block_at(at) is not (slow[-1] if slow else None):
        raise AssertionError(f"the block at {at}")
print("  ok - the block under the mouse is the innermost one there")
b = next(b for b in box._blocks if b.name == "d1")
box.set_selected(b.item)
check(box._outlined is b, "one is selected")
drawn = box.layouts
for width in range(790, 600, -10):
    box.resize(width, 480)
    app.processEvents()
check(box.layouts == drawn, "resized step by step: the last picture is stretched")
check(spin(lambda: box.layouts > drawn, 2), "...then it is drawn for the new size")
spin(timeout=0.2)
check(box.layouts == drawn + 1 and box._outlined is not None and box._outlined.name == "d1" and max(b.x + b.w for b in box._blocks) <= box.width(),
      "...once, with the same one selected")
box.root = {}
box.refresh()
box.repaint()
check(box._blocks and box.top() is None, "nothing to show: no map")
box.close()
for _ in range(200):
    w, h = rnd.uniform(1, 900), rnd.uniform(1, 900)
    parts = sorted((rnd.random() ** 3 + 1e-6 for _ in range(rnd.randint(1, 60))), reverse=True)
    areas = [p * w * h / sum(parts) for p in parts]
    boxes = squarify(areas, 5, 7, w, h)
    if len(boxes) != len(areas) or any(abs(bw * bh - a) > 1e-6 * w * h for (_x, _y, bw, bh), a in zip(boxes, areas)) or \
            any(x < 5 - 1e-6 or y < 7 - 1e-6 or x + bw > 5 + w + 1e-6 or y + bh > 7 + h + 1e-6 for x, y, bw, bh in boxes):
        raise AssertionError(f"boxes for {areas} in {w} x {h}")
print("  ok - blocks fill their room, whatever their sizes")


print("History")
history = ctx.history


def happened(kind, count, name):
    return history.record(kind, [{"src": f"/a/{name} {n}.txt", "dst": f"/b/{name} {n}.txt"} for n in range(count)])


for n in range(60):
    happened("copy" if n % 2 else "move", 1 + n % 4, f"thing {n}")
ctx.commands.open_history()
tab = ctx.utilities.windows[-1].tab
model, view = tab.model, tab.tree
check(model.rowCount() == 60 and model.index(0, 1).data() == "4 items" and model.rowCount(model.index(0, 0)) == 4, "sixty actions, each with its files")


def row_of(rec):
    return model.index(next(n for n, r in enumerate(model.rows) if r is rec), 0)


opened, chosen = history.records()[24], history.records()[28]
check(len(opened.items) > 1, "...")
view.setExpanded(row_of(opened), True)
flags = view.selectionModel().SelectionFlag
view.selectionModel().select(model.index(1, 0, row_of(opened)), flags.Select | flags.Rows)
view.selectionModel().select(row_of(chosen), flags.Select | flags.Rows)
view.scrollTo(row_of(opened), view.ScrollHint.PositionAtTop)
spin(timeout=0.05)
top = view.indexAt(view.viewport().rect().topLeft())
before = model.record_at(top)
new = happened("rename", 2, "the newest")
spin(timeout=0.05)
top = view.indexAt(view.viewport().rect().topLeft())
check(model.rows[0] is new and model.rowCount() == 61, "something happens: it is there, at the top")
check(view.isExpanded(row_of(opened)) and tab._selected_keys() == {opened.id: [1], chosen.id: [None]}, "...what was open and selected still is")
check(model.record_at(top)[0] is before[0] or view.verticalScrollBar().value() > 0, "...and the list hasn't jumped to its start")
check(model.index(1, 1, row_of(opened)).data() and model.parent(model.index(1, 1, row_of(opened))) == row_of(opened), "the files know the action they belong to")
tab.show_combo.setCurrentIndex(tab.show_combo.findData("copy"))
check({r.kind for r in model.rows} == {"copy"} and len(model.rows) == 30, "only the copies")
tab.show_combo.setCurrentIndex(0)
check(len(model.rows) == 61, "all of them again")
tab.find_edit.setText("thing 7 ")
check([r.items[0]["src"] for r in model.rows] == ["/a/thing 7 0.txt"], "found by a part of a name")
tab.find_edit.clear()
view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
check([r.label for r in model.rows] == sorted(r.label for r in model.rows), "sorted by what was done")
view.setExpanded(row_of(opened), True)
latest = happened("copy", 1, "later")
spin(timeout=0.05)
check([r.label for r in model.rows] == sorted(r.label for r in model.rows) and latest in model.rows and view.isExpanded(row_of(opened)),
      "...something new goes where it belongs, and what is open stays open")
view.sortByColumn(3, Qt.SortOrder.DescendingOrder)
view.selectionModel().clear()
view.selectionModel().select(row_of(latest), flags.Select | flags.Rows)
check(tab.undo_btn.isEnabled(), "it can be undone")
history.mark_undone(latest.id, [0])
spin(timeout=0.05)
check(row_of(latest).siblingAtColumn(4).data() == "Undone" and not tab.undo_btn.isEnabled(), "undone: its row says so")
ctx.utilities.windows[-1].close()

print("Transfers")
log = ctx.transfer_log


def transfer(name, state=tm.DONE, files=3):
    t = tm.Transfer("copy", [f"/a/{name}"], "/b", verify=False)
    t.files = [tm.FileItem(f"/a/{name}/{n}", f"/b/{name}/{n}", f"{name}/{n}", 100, state=tm.COPIED if state == tm.DONE else tm.PENDING) for n in range(files)]
    t.total_bytes = 100 * files
    t.state = state
    t.done_bytes = t.total_bytes if state == tm.DONE else 0
    log.add(t)
    return t


ended = [transfer(f"ended {n}") for n in range(20)]
going = transfer("going", tm.RUNNING)
ctx.commands.open_transfers()
panel = ctx.transfer_ui.panel
panel.refresh()
asked = []
result_of, transfers_panel.result_of = transfers_panel.result_of, lambda t: (asked.append(t), result_of(t))[1]
for _ in range(5):
    panel.refresh()
check(set(asked) == {going} and len(asked) == 5, "only the one that is running is looked at again and again")
row = panel._items[going.id]
check(row.text(6) == "0 %" and panel._items[ended[0].id].text(6) == "Done", "...the others say how they ended")
going.files[0].state, going.done_bytes = tm.COPIED, 100
going._tally_until = 0.0
panel.refresh()
check(row.text(6) == "33 %", f"it goes on: {row.text(6)}")
going.done_bytes, going.state = 300, tm.DONE
for f in going.files:
    f.state = tm.COPIED
asked.clear()
for _ in range(3):
    panel.refresh()
check(row.text(6) == "Done" and asked == [going], "it ends: written once more, and then left alone")
ink = panel._items[ended[0].id].foreground(6).color().name()
ctx.theme.apply("github_light")
panel.refresh()
check(panel._items[ended[0].id].foreground(6).color().name() != ink and len(set(asked)) == 21, "another theme: all of them in its colours")
asked.clear()
panel._stamp = (panel._stamp[0] - 1, panel._stamp[1])
panel.refresh()
check(len(asked) == 21, "a minute later: their dates may read differently")
log.clear([ended[3].id])
panel.refresh()
check(ended[3].id not in panel._items and panel.list.topLevelItemCount() == 20, "taken off the list: its row goes")
transfers_panel.result_of = result_of

print("Compress")
folder = tempfile.mkdtemp(prefix="pyx-tools-files-")
MANY = compress_panel.NAMED + 700
paths = [os.path.join(folder, f"item {n:04}.txt") for n in range(MANY)]
for path in paths:
    with open(path, "w") as fh:
        fh.write("x" * 10)
box = compress_panel.CompressPanel(ctx)
box.resize(700, 600)
box.show()
box.add_sources(paths)
check(box.items.count() == compress_panel.NAMED + 1 and box.items.item(compress_panel.NAMED).text() == "… and 700 more", "the first five hundred are named, the others counted")
box.add_sources(paths[:50] + [folder])
check(len(box.sources) == MANY + 1 and box.sources[:MANY] == paths, "added once more: none of them twice")
box.items.item(0).setSelected(True)
box.items.item(2).setSelected(True)
box._remove(box.items.selectedItems())
check(len(box.sources) == MANY - 1 and box.sources[0] == paths[1] and box.items.item(0).text() == "item 0001.txt" and
      box.items.item(compress_panel.NAMED).text() == "… and 699 more", "two taken off: the next ones move up")
box.renamed(paths[1], paths[1] + ".bak")
check(box.items.item(0).text() == "item 0001.txt.bak", "one is renamed: it says so")
box.set_sources(paths)
check(spin(lambda: box.estimate.text().startswith(f"{MANY:,} files"), 5), f"what will be packed is all of them: {box.estimate.text()}")
box.close()

print("\nAll tool tests passed.")
sys.stdout.flush()
os._exit(0)
