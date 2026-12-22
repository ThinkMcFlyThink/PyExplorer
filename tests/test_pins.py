"""
Tests for pinning items to the top of their folder (core/pins.py).

    python tests/test_pins.py

1. The store: pin, unpin, by folder, kept between sessions, follows renames,
   works for remote and archive paths.
2. Sorting: pinned items come first, sorted among themselves like the rest
   (name, size, descending, folders first or not); hidden / filtered-out pinned
   items stay hidden.
3. In the interface: right-click Pin to top / Unpin, the pin on the icon and in
   the tooltip, the order in Details, Tree (inside an opened folder) and the
   Columns view, and a rename keeps the pin.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-pins-")

from explorer.core.events import EventBus, Topics  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.folder_model import FolderModel  # noqa: E402
from explorer.core.pins import Pins, split  # noqa: E402
from explorer.core.query import compile_query  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


print("the store")
store_file = os.path.join(tempfile.mkdtemp(), "pins.json")
bus = EventBus()
heard = []
bus.subscribe(Topics.PINS_CHANGED, lambda folders: heard.append(folders))
pins = Pins(JsonStore(store_file), bus)
check(not pins.has_any() and pins.names_in("/x") == frozenset(), "nothing pinned at first")
pins.set_pinned(["/home/me/b.txt", "/home/me/Projects"], True)
check(pins.names_in("/home/me") == {"b.txt", "Projects"} and pins.names_in("/home/me/") == {"b.txt", "Projects"},
      "pinned by folder (a trailing slash doesn't matter)")
check(pins.is_pinned("/home/me/b.txt") and not pins.is_pinned("/home/other/b.txt"), "only in its own folder")
check(heard == [["/home/me"]], "the change is announced with its folder")
check(Pins(JsonStore(store_file), EventBus()).names_in("/home/me") == {"b.txt", "Projects"}, "kept between sessions")
pins.renamed([("/home/me/b.txt", "/home/me/c.txt")])
check(pins.names_in("/home/me") == {"c.txt", "Projects"}, "a rename takes the pin along")
pins.renamed([("/home/me/c.txt", "/home/me/d.txt"), ("/home/me/d.txt", "/home/me/c.txt"), ("/home/me/x", "/home/me/y")])
check(pins.names_in("/home/me") == {"d.txt", "Projects"}, "...also when two change places")
pins.renamed([("/home/me/d.txt", "/home/me/c.txt")])
pins.set_pinned(["/home/me/c.txt", "/home/me/Projects"], False)
check(not pins.has_any(), "unpinning the last one leaves nothing behind")
check(split("sftp://me@host/srv/www/") == ("sftp://me@host/srv", "www")
      and split("archive:///x.zip!/a.txt") == ("archive:///x.zip!/", "a.txt"), "remote and archive paths")
pins.set_pinned(["sftp://me@host/srv/www"], True)
check(pins.contains(FileEntry("www", "sftp://me@host/srv/www", "sftp://me@host/srv", True)), "...pin too")

print("sorting")


def entry(name, is_dir=False, size=0, hidden=False):
    return FileEntry(name, f"/d/{name}", "/d", is_dir, size, 0.0, hidden=hidden)


items = [entry("alpha", True), entry("zeta", True), entry("b.txt", size=5), entry("y.txt", size=50),
         entry("a.txt", size=500), entry(".secret", size=1, hidden=True)]
model = FolderModel()
model.reset(items)
model.change(pinned=frozenset({"zeta", "y.txt", ".secret"}))
check([e.name for e in model.visible] == ["zeta", "y.txt", "alpha", "a.txt", "b.txt"],
      "pinned first; among themselves folders first, then by name")
model.change(sort_key="size", reverse=True)
check([e.name for e in model.visible][:2] == ["zeta", "y.txt"] and [e.name for e in model.visible][2:] ==
      ["alpha", "a.txt", "b.txt"], "descending by size: pinned still on top")
model.change(sort_key="name", reverse=False, folders_first=False, pinned=frozenset({"zeta", "b.txt"}))
check([e.name for e in model.visible] == ["b.txt", "zeta", "a.txt", "alpha", "y.txt"],
      "folders mixed with files: pinned ones mixed too, still first")
model.change(show_hidden=True, pinned=frozenset({".secret"}))
check([e.name for e in model.visible][0] == ".secret", "a hidden pinned item, when hidden items are shown")
model.change(pinned=frozenset({".secret", "y.txt"}), query=compile_query("txt"))
check([e.name for e in model.visible] == ["y.txt", "a.txt", "b.txt"],
      "with a filter: matching pinned items first, the others filtered out")

# ---------------------------------------------------------------------------
print("in the interface")
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


root = tempfile.mkdtemp(prefix="pyx-pinui-")
for name in ("Alpha", "Beta", "Zeta"):
    os.mkdir(os.path.join(root, name))
for name in ("a.txt", "m.txt", "z.txt"):
    open(os.path.join(root, name), "w").close()
for name in ("one.txt", "two.txt", "zzz.txt"):
    open(os.path.join(root, "Beta", name), "w").close()
tab = ctx.commands.active_tab()
tab.navigate(root)
spin(lambda: tab.path == root and not tab._loading and tab.listing.total == 6)


def names():
    return [e.name for e in tab.listing.visible]


check(names() == ["Alpha", "Beta", "Zeta", "a.txt", "m.txt", "z.txt"], "before: the usual order")
from explorer.ui.context_menu import build_item_menu  # noqa: E402
z = next(e for e in tab.listing.visible if e.name == "z.txt")
labels = [a.text() for a in build_item_menu(ctx, tab, [z]).actions()]
check("Pin to top" in labels and "Unpin" not in labels, "right-click: Pin to top")
ctx.commands.set_pinned([z.path, os.path.join(root, "Zeta")], True)
check(spin(lambda: names() == ["Zeta", "z.txt", "Alpha", "Beta", "a.txt", "m.txt"]),
      "pinned: Zeta and z.txt move to the top (folder first)")
z = next(e for e in tab.listing.visible if e.name == "z.txt")
labels = [a.text() for a in build_item_menu(ctx, tab, [z]).actions()]
check("Unpin" in labels and "Pin to top" not in labels, "...and right-click now offers Unpin")
model = tab.qmodel
row = model.index_for_path(z.path)
plain = model.index_for_path(os.path.join(root, "a.txt"))
from PySide6.QtCore import Qt  # noqa: E402
check("Pinned" in model.data(row, Qt.ItemDataRole.ToolTipRole), "the tooltip says it is pinned")
from explorer.ui.badges import badges_for  # noqa: E402
check([b.kind for b in badges_for(ctx, model, z)] == ["pin"] and
      "Pinned" in model.data(row.siblingAtColumn(model.columns.index("badges")), Qt.ItemDataRole.ToolTipRole),
      "Details: a pin in its Badges column")
ctx.commands.set_view_mode("icons")
spin(timeout=0.2)
check(model.data(row, Qt.ItemDataRole.DecorationRole).cacheKey()
      != ctx.icons.for_entry(z).cacheKey(), "Icons view: its icon carries a pin")
check(model.data(plain, Qt.ItemDataRole.DecorationRole).cacheKey()
      == ctx.icons.for_entry(tab.listing.visible[4]).cacheKey(), "others don't")
ctx.commands.set_view_mode("details")
spin(timeout=0.2)
ctx.commands.toggle_sort_reverse()
check(spin(lambda: names()[:2] == ["Zeta", "z.txt"] and names()[2:] == ["Beta", "Alpha", "m.txt", "a.txt"]),
      "Z to A: the pinned ones stay on top")
ctx.commands.toggle_sort_reverse()
spin(timeout=0.2)

print("tree and columns")
ctx.commands.set_view_mode("tree")
ctx.commands.set_pinned([os.path.join(root, "Beta", "zzz.txt")], True)
beta = model.index_for_path(os.path.join(root, "Beta"))
tab.view.expand(beta)
check(spin(lambda: model.rowCount(model.index_for_path(os.path.join(root, "Beta"))) == 3), "a folder opens in Tree")
beta = model.index_for_path(os.path.join(root, "Beta"))
check([model.entry(model.index(r, 0, beta)).name for r in range(3)] == ["zzz.txt", "one.txt", "two.txt"],
      "inside it, its pinned file comes first")
ctx.commands.set_view_mode("columns")
tab.view.select_paths([os.path.join(root, "Beta")])
check(spin(lambda: tab.view._preview.folder == os.path.join(root, "Beta")
           and tab.view._preview.model_.rowCount() == 3), "Columns view: the next column shows Beta")
column = tab.view._preview.model_
check(column.entry(column.index(0, 0)).name == "zzz.txt", "...with its pinned file first")
ctx.commands.set_view_mode("details")

print("renaming keeps the pin")
ctx.commands.rename_to(tab, os.path.join(root, "z.txt"), "zz.txt")
check(spin(lambda: names()[:2] == ["Zeta", "zz.txt"]), "renamed z.txt -> zz.txt: still pinned")
ctx.commands.set_pinned([os.path.join(root, "zz.txt"), os.path.join(root, "Zeta")], False)
check(spin(lambda: names() == ["Alpha", "Beta", "Zeta", "a.txt", "m.txt", "zz.txt"]), "Unpin: back in its place")
print("\nPIN TESTS PASSED")
