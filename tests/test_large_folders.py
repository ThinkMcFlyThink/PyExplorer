"""
Tests for tabs with very many files: a folder read again while it is still being shown, what waits for the rows
(selecting what was pasted, the keyboard's place) when a thread puts them in order, files selected here and there,
Tree's open folders, and the window coming first while threads work (core/pace.py). (The order itself and the filters:
tests/test_listing.py.)

Large is what the app calls large: the limits are set low here, so that a few hundred files will do.

    python tests/test_large_folders.py
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-large-cfg-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-large-share-")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="pyx-large-"))

from PySide6.QtCore import QItemSelectionModel  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtWidgets import QApplication, QListView, QTableView, QTreeView  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import pace  # noqa: E402
from explorer.ui.models.file_model import FileModel  # noqa: E402
from explorer.ui.views import host  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


app = QApplication([])
ctx = build_context(app)
ctx.app = app
main, c, s = ctx.main, ctx.commands, ctx.settings
main.restore(None)
main.resize(1000, 600)
main.show()
ctx.dispatcher.start()


def spin(cond=None, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond is not None and cond():
            return True
        time.sleep(0.002)
    return cond is None


def folder_of(name, count):
    folder = os.path.join(ROOT, name)
    os.makedirs(folder)
    for i in range(count):
        with open(os.path.join(folder, f"file {i:04}.txt"), "w") as fh:
            fh.write("x")
    return folder


tab = c.active_tab()
ctx.watcher.enabled = False                       # (only what is asked for here reads a folder)
big, other = folder_of("many", 700), folder_of("other", 3)


def shown():
    return [tab.qmodel.entry(tab.qmodel.index(row, 0)).name for row in range(tab.qmodel.rowCount())]


for mode in ("details", "tree"):
    print(f"a part of it still to come when the folder is read again ({mode})")
    c.set_view_mode(mode)
    tab.navigate(big)
    spin(lambda: not tab._loading and tab.qmodel.rowCount() == 700)
    before, counts = tab._arrivals, set()
    before.token = type(before.token)()           # (as if it were still being read, and a part of it on its way)
    part = tab.listing.now._replace(entries=tab.listing.now.entries[:300])
    ctx.dispatcher.post(before._arrived, part)
    tab.refresh(soft=True, quiet=False)
    counts.add(tab.listing.total)
    real = tab.take_list
    tab.take_list = lambda listing, **how: (real(listing, **how), counts.add(tab.listing.total))
    spin(lambda: not tab._loading)
    spin(timeout=0.1)
    del tab.take_list
    check(counts == {700} and shown() == sorted(set(shown())) and len(shown()) == 700,
          f"every file is listed, once ({counts}, {len(shown())} rows)")

print("what waits for the rows, when a thread puts them in order")
real_at_once, host.AT_ONCE = host.AT_ONCE, 100
for mode in ("details", "tree", "icons"):
    c.set_view_mode(mode)
    tab.navigate(other)
    spin(lambda: not tab._loading and len(shown()) == 3)
    tab.navigate(big)
    spin(lambda: not tab._loading and len(shown()) >= 700)
    new = os.path.join(big, f"file 0350 {mode}.txt")
    open(new, "w").close()
    count = len(shown())
    tab.select_when_listed([new])
    spin(lambda: len(shown()) == count + 1)
    spin(timeout=0.1)
    check([e.path for e in tab.selected_entries()] == [new], f"{mode}: what was put there is selected")
    gone = os.path.join(big, "file 0" + {"details": "100", "tree": "200", "icons": "300"}[mode] + ".txt")
    tab.view.setCurrentIndex(tab.qmodel.index_for_path(gone))
    row = tab.view.currentIndex().row()
    os.unlink(gone)
    tab.on_folder_changed(big)
    spin(lambda: len(shown()) == count)
    spin(timeout=0.1)
    check(tab.view.currentIndex().row() == row and not tab.selected_entries(),
          "...and when the current file goes, the keyboard goes on from its neighbour")
    c.set_sort("name")                            # (a click on the column's title: the other way round)
    check(len(shown()) == count and shown()[0] < shown()[-1], "sorted the other way round: the rows stay as they are...")
    tab.select_when_listed([new])
    spin(lambda: shown()[0] > shown()[-1])
    check(shown() == sorted(shown(), reverse=True) and [e.path for e in tab.selected_entries()] == [new] and tab.listing.ready,
          "...until it is done, with the same file selected")
    tab.show_filter("0350")
    tab.filter_edit.setText("035")
    spin(lambda: len(shown()) < 20)
    check(all("035" in name for name in shown()) and len(shown()) >= 10, "a filter: the last one typed counts")
    c.set_sort("name")
    tab.navigate(other)                           # (before that is done)
    spin(lambda: not tab._loading and len(shown()) == 3)
    spin(timeout=0.1)
    check(shown() == sorted(shown()) and tab.path == other and tab.listing.how.query is None, "going elsewhere meanwhile: just what is there")
host.AT_ONCE = real_at_once

print("nothing new, nothing done")
resets = []
tab.qmodel.modelReset.connect(lambda: resets.append(1))
for mode in ("details", "tree"):
    c.set_view_mode(mode)
    spin(timeout=0.1)
    resets.clear()
    tab.refresh(soft=True, quiet=True)
    spin(lambda: not tab._loading)
    spin(timeout=0.1)
    check(not resets, f"{mode}: read again because something moved in it, and all is as it was: the rows stay")
    tab.refresh()
    spin(lambda: not tab._loading)
    spin(timeout=0.1)
    check(len(resets) == 1, "...but F5 shows it afresh")

tree = folder_of("tree", 2)
for name in ("A", "B", "C"):
    folder_of(os.path.join("tree", name), 4)
c.set_view_mode("tree")
tab.navigate(tree)
spin(lambda: not tab._loading and len(shown()) == 5)
for name in ("A", "B", "C"):
    tab.view.expand(tab.qmodel.index_for_path(os.path.join(tree, name)))
spin(lambda: len(tab.qmodel.loaded_folders()) == 3)
spin(timeout=0.1)
resets.clear()
tab.refresh(soft=True, quiet=True)
spin(timeout=0.3)
check(not resets, "Tree: nor for the folders open in it")
open(os.path.join(tree, "B", "new.txt"), "w").close()
tab.on_folder_changed(os.path.join(tree, "B"))
spin(lambda: tab.qmodel.index_for_path(os.path.join(tree, "B", "new.txt")).isValid())
check(len(resets) == 1 and tab.view.isExpanded(tab.qmodel.index_for_path(os.path.join(tree, "C"))),
      "...a new file in one of them shows up, and all stay open")

print("files selected here and there")
for mode in ("details", "tree", "icons", "list"):
    c.set_view_mode(mode)
    tab.navigate(big)
    spin(lambda: not tab._loading and len(shown()) >= 700)
    spin(timeout=0.1)
    view, model = tab.view, tab.qmodel
    wanted = [e.path for i, e in enumerate(tab.listing.visible) if i % 3 == 0]
    random.Random(4).shuffle(wanted)
    view.select_paths(wanted)
    asked = {e.path for e in view.selected_entries()}
    qt = {model.entry(i).path for i in view.selectionModel().selectedIndexes() if i.column() == 0}
    check(asked == set(wanted) == qt and all(view.row_selected(r) == (r % 3 == 0) for r in range(model.rowCount())),
          f"{mode}: {len(wanted)} files, every third one: the view, Qt and the list of files say the same")
    view.selectionModel().select(model.index(1, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    check(view.row_selected(1) and len(view.selected_entries()) == len(wanted) + 1, "...also after one more")

print("everything selected")
# Qt's own "select all" asks about each file (its flags, or whether it is hidden): a second with 50,000 of them. Ours has to
# select the same.
QT_VIEWS = {"icons": QListView, "list": QListView, "columns": QListView, "details": QTableView, "tree": QTreeView}


def chosen(select):
    tab.view.clearSelection()
    select()
    rows = {tab.qmodel.entry(index).path for index in tab.view.selectionModel().selectedIndexes()}
    return rows, sorted(entry.path for entry in tab.view.selected_entries())


for mode, qt in QT_VIEWS.items():
    c.set_view_mode(mode)
    tab.navigate(big)
    spin(lambda: tab.path == big and not tab._loading and tab.qmodel.rowCount() == 700)
    as_qt, asked, questions = chosen(lambda: qt.selectAll(tab.view)), [], []
    index, flags = FileModel.index, FileModel.flags
    FileModel.index = lambda self, *args: asked.append(1) or index(self, *args)
    FileModel.flags = lambda self, *args: asked.append(1) or flags(self, *args)
    for listening in (False, True):                         # (a screen reader)
        QAccessible.setActive(listening)
        tab.view.clearSelection()
        asked.clear()
        tab.view.select_all()
        tab.view.clearSelection()
        questions.append(len(asked))
    QAccessible.setActive(False)
    FileModel.index, FileModel.flags = index, flags
    check(chosen(tab.view.select_all) == as_qt and len(as_qt[1]) == 700, f"{mode}: all 700, as Qt does it")
    check(max(questions) < 100, "...asking {} times, {} with a screen reader listening".format(*questions))
# Tree: folders open in folders, some of them closed again further up.
folders = [os.path.join(ROOT, "nested")]
os.mkdir(folders[0])
for i in range(40):
    folders.append(os.path.join(random.choice(folders), f"folder {i}"))
    os.mkdir(folders[-1])
for i in range(120):
    open(os.path.join(random.choice(folders), f"file {i}"), "w").close()
c.set_view_mode("tree")
tab.navigate(folders[0])
spin(lambda: tab.path == folders[0] and not tab._loading)
counts = set()
for step in range(24):
    known = [index for index in map(tab.qmodel.index_for_path, folders[1:]) if index.isValid()]
    index = random.choice(known)
    tab.view.setExpanded(index, not tab.view.isExpanded(index))
    spin(timeout=0.03)
    if step % 8 == 7:
        tab.refresh()
        spin(lambda: not tab._loading)
        spin(timeout=0.05)
    as_qt, own = chosen(lambda: QTreeView.selectAll(tab.view)), chosen(tab.view.select_all)
    if own != as_qt or len(own[1]) != len(set(own[1])):
        check(False, f"tree, step {step}: {len(own[0])} selected, by Qt {len(as_qt[0])}: {sorted(own[0] ^ as_qt[0])[:5]}")
    counts.add(len(own[1]))
check(len(counts) > 5, f"tree with folders open in folders: what is to be seen, as Qt does it ({min(counts)} to {max(counts)} items)")
tab.view.clearSelection()

print("the window comes first")
steps = []


def reads():
    for i in range(3):
        pace.give_way()
        steps.append(i)
        time.sleep(0.005)


with pace.window_first():
    worker = threading.Thread(target=reads)
    worker.start()
    time.sleep(0.05)
    check(not steps, "a thread that reads folders waits while the window has much to ask")
worker.join(2)
check(steps == [0, 1, 2], "...and goes on right after")
with pace.window_first():
    began = time.monotonic()
    pace.give_way()
    check(time.monotonic() - began < 0.5, "the window itself doesn't")
    worker = threading.Thread(target=pace.give_way)
    worker.start()
    worker.join(5)
    check(0.9 < time.monotonic() - began < 3.0, "...and a thread never waits longer than a second")

print("\nLARGE FOLDERS TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
