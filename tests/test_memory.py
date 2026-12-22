"""
Tests for what stays in memory: Python frees an object when the last one that used it goes - unless they point at each
other. Those only its garbage collection finds, and that stops the window while it looks, so it looks seldom
(core/pace.py). Hence:

1. What a user does all day leaves nothing of the kind: another folder, read again, a menu, a filter, a file copied...
2. A view that was swapped for another, a closed tab and a closed tool go from memory a moment later, with their files.
3. A closing app doesn't wait for threads that take their time.

    python tests/test_memory.py
"""
from __future__ import annotations

import collections
import gc
import os
import sys
import tempfile
import time
import traceback
import weakref
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = CFG = tempfile.mkdtemp(prefix="pyx-memory-")
os.environ["XDG_DATA_HOME"] = os.path.join(CFG, "data")       # (a trash of its own)
TOP = os.path.realpath(tempfile.mkdtemp(prefix="pyx-memory-"))

from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import pace  # noqa: E402
from explorer.ui import context_menu  # noqa: E402
from explorer.services.plan import PlanMaker  # noqa: E402
from explorer.ui.duplicates.changes import ChangesDialog  # noqa: E402
from explorer.ui.extract_dialog import ExtractDialog  # noqa: E402
from explorer.ui.panel_area import LAYOUTS  # noqa: E402
from explorer.ui.utility import kinds  # noqa: E402

sys.excepthook = lambda *what: (traceback.print_exception(*what), sys.stderr.flush(), os._exit(1))


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


FOLDERS, FILES = 5, 40
for n in range(FOLDERS):
    os.makedirs(os.path.join(TOP, f"folder {n}", "inside"))
    for k in range(FILES):
        with open(os.path.join(TOP, f"folder {n}", f"file {k:02}.{'txt' if k % 2 else 'dat'}"), "w") as fh:
            fh.write("x" * k)

pace.begin()                                             # (as in app.run; nothing is looked for in between)
app = QApplication([])
ctx = build_context(app)
main, c, s = ctx.main, ctx.commands, ctx.settings
main.restore(None)
main.resize(1200, 800)
main.show()
ctx.dispatcher.start()


def spin(cond=None, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if cond is not None and cond():
            return True
        time.sleep(0.002)
    return cond is None


def folder(n):
    return os.path.join(TOP, f"folder {n % FOLDERS}")


def show(n):
    tab.navigate(folder(n))
    assert spin(lambda: not tab._loading and tab.path == folder(n) and tab.qmodel.rowCount() == FILES + 1)
    spin(timeout=0.02)


def left_by(what, times, does):
    """Does something several times; nothing that points at itself may be left."""
    does(0)                                              # (the first time makes things that stay)
    spin(timeout=0.3)
    gc.collect()
    for n in range(1, times + 1):
        does(n)
    spin(timeout=0.3)
    spin(lambda: pace._gone == pace._closed)             # (what was closed goes a moment later: pace.tidy)
    gc.set_debug(gc.DEBUG_SAVEALL)
    gc.collect()
    gc.set_debug(0)
    kinds = collections.Counter(getattr(o, "__qualname__", type(o).__name__) for o in gc.garbage)
    left = len(gc.garbage)
    gc.garbage.clear()
    check(left < times, f"{what}: nothing is left lying about" + (f" ({left}: {kinds.most_common(6)})" if left else ""))


print("What is done all day:")
check(not gc.isenabled(), "Python doesn't look for garbage while the app starts")
tab = c.active_tab()
show(0)
left_by("another folder", 12, show)
left_by("the folder read again", 12, lambda n: (tab.refresh(), spin(lambda: not tab._loading)))
left_by("another file selected", 12, lambda n: (tab.view.select_paths([tab.listing.visible[n].path]), spin(timeout=0.01)))
left_by("another order, another filter", 12, lambda n: (
    c.set_sort(["size", "name", "modified"][n % 3]), tab._on_filter_typed("dat" if n % 2 else ""), spin(timeout=0.01)))
tab._on_filter_typed("")


class Menu(QMenu):
    def exec(self, pos):
        self.popup(pos)
        spin(timeout=0.01)
        self.close()


context_menu.QMenu = Menu
left_by("the right-click menu", 8, lambda n: (c.show_context_menu(tab, QPoint(5, 5), tab.view.selected_entries()), spin(timeout=0.01)))


def copy_one(n):
    into = os.path.join(TOP, f"copies {n}")
    os.makedirs(into)
    c.start_transfer([os.path.join(folder(n), "file 01.txt")], into, move=False)
    assert spin(lambda: os.path.exists(os.path.join(into, "file 01.txt")) and not ctx.jobs.jobs)
    spin(timeout=0.05)


left_by("a file copied", 8, copy_one)
left_by("the panels arranged another way", 12, lambda n: (c.set_panel_layout(list(LAYOUTS)[n % 2]), spin(timeout=0.02)))
c.set_panel_layout("single")
tab = c.active_tab()

print("What was closed:")
pace.settle()
check(gc.isenabled() and gc.get_freeze_count() > 10_000, "from then on it does, but not among the modules")
for mode in ("icons", "list", "tree", "columns", "details"):
    was = weakref.ref(tab.view)
    c.set_view_mode(mode)
    check(spin(lambda: was() is None), f"the view before “{mode}” has gone from memory")

for mode in ("details", "tree", "icons"):
    c.set_view_mode(mode)
    closed = [tab.panel.open_tab(folder(1)) for _ in range(2)]
    assert spin(lambda: all(not t._loading and t.qmodel.rowCount() == FILES + 1 for t in closed))
    files = [t.listing.visible[3] for t in closed]
    kept = [weakref.ref(x) for t in closed for x in (t, t.view, t.qmodel, t.listing)]
    held = [sys.getrefcount(files[i]) for i in range(2)]
    for t in closed:
        t.panel.close_tab(t)
    del t, closed
    check(spin(lambda: all(r() is None for r in kept)), f"two closed tabs ({mode}): the view, the rows and the lists have gone too")
    check(all(sys.getrefcount(files[i]) < held[i] for i in range(2)), "...and nothing holds their files any more")

for kind in kinds():
    tool = weakref.ref(ctx.utilities.open_window(kind))
    window = weakref.ref(ctx.utilities.windows[-1])
    spin(timeout=0.15)
    window().close()
    check(spin(lambda: tool() is None and window() is None), f"{kind}: the closed tool has gone from memory, and its window")

ctx.utilities.open_window("duplicates")
pack = os.path.join(TOP, "pack.zip")
with zipfile.ZipFile(pack, "w") as z:
    z.writestr("a/b.txt", "b")
for what, make in (("the plan of a merge", lambda: ChangesDialog(ctx.utilities.windows[-1].tab, "Merge", "merge", "two copies", [TOP],
                                                                 lambda old: PlanMaker(old).plan())),
                   ("Extract to another folder", lambda: ExtractDialog(ctx, pack, None, "", TOP))):
    asked = weakref.ref(make())
    asked().show()
    assert spin(lambda: "Working" not in asked().bar.summary.text())
    asked().reject()
    check(spin(lambda: asked() is None), f"{what}: closed, and gone from memory")
ctx.utilities.windows[-1].close()

print("What nobody needs any more:")
box = [[object() for _ in range(5000)]]
started = time.monotonic()
pace.let_go(box)
check(not box and time.monotonic() - started >= 0.012, "a long list is freed a little at a time")
pace.hurry()
started = time.monotonic()
for _ in range(100):
    pace.breathe()
check(time.monotonic() - started < 0.1, "once the window is closed no thread takes its time any more")
pace.give_back()

print("All memory tests passed.")
sys.stdout.flush()
os._exit(0)
