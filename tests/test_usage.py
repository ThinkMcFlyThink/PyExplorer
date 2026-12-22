"""
Tests for Disk usage (services/disk_usage.py, ui/utility/usage_tab.py).

    python tests/test_usage.py

1. The scan: every folder's total = its files + its folders' totals; links are
   not followed (no double counting, no loops); types and largest files.
2. After a delete, a rescan fixes the totals of every folder above.
3. The treemap's layout: blocks fill the space exactly, in proportion.
4. In the interface: it opens (a window by default), lists biggest first, the
   treemap follows the selection, a type lights up its files, the Largest list
   selects in the tree, and deleting from it updates the totals.
5. Shared with Search: a search index gives exactly the tree a scan gives
   (folders the index left out are read then); two reads of one folder at once
   become one; Disk usage of a searched folder doesn't read the disk, a folder
   Disk usage read is searched without reading it again, an old index is shown
   and read again behind it; Rescan, Cancel, and sharing turned off.
6. Windows (simulated): os.scandir gives no drive number there - sub-folders
   are still read.
"""
from __future__ import annotations

import atexit
import os
import random
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-usage-")

from explorer.services.disk_usage import Scan  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


root = tempfile.mkdtemp(prefix="pyx-usage-data-")
LAYOUT = {"big/video.mkv": 600_000, "big/clip.mkv": 200_000, "docs/a.pdf": 50_000, "docs/b.pdf": 30_000,
          "docs/deep/c.txt": 1_000, "top.jpg": 70_000, "empty_dir/": 0}
for rel, size in LAYOUT.items():
    path = os.path.join(root, *rel.rstrip("/").split("/"))
    if rel.endswith("/"):
        os.makedirs(path, exist_ok=True)
        continue
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
os.symlink(os.path.join(root, "big"), os.path.join(root, "link_to_big"))     # must not count twice
os.symlink(root, os.path.join(root, "docs", "loop"))                           # must not loop
total = sum(LAYOUT.values())

print("the scan")
seen = []
scan = Scan(root).run(progress=lambda files, *_rest: seen.append(files))
check(scan.root.size == total and scan.root.files == 6, f"total {scan.root.size:,} bytes in 6 files")
check(scan.root.folders == 4, "folders: big, docs, docs/deep, empty_dir (links are not followed)")
big = scan.root.find(os.path.join(root, "big"))
check(big.size == 800_000 and big.files == 2 and big.parent is scan.root, "a folder's total")
check([d.name for d in scan.root.dirs] == ["big", "docs", "empty_dir"], "folders biggest first")
check(scan.root.find(os.path.join(root, "docs", "deep")).size == 1_000, "...at every depth")
types = {ext: (size, count) for ext, size, count in scan.types()}
check(types["mkv"] == (800_000, 2) and types["pdf"] == (80_000, 2), "types: size and count per extension")
check([f.name for f in scan.largest[:3]] == ["video.mkv", "clip.mkv", "top.jpg"], "the largest files, biggest first")
check(seen and seen[-1] == 6, "progress is reported, ending with the totals")

print("after a change")
os.remove(os.path.join(root, "big", "clip.mkv"))
change = scan.read_again(big)
check(big.size == 800_000 and scan.root.files == 6, "a folder read again: nothing is different yet...")
scan.put_in(change)
check(big.size == 600_000 and scan.root.size == total - 200_000 and scan.root.files == 5,
      "...and then the totals of every folder above are right")
check("clip.mkv" not in [f.name for f in scan.largest] and scan.types()[0] == ("mkv", 600_000, 1),
      "...and the largest files, and the types")
listed = []
real_list = Scan._list_local
Scan._list_local = lambda self, folder: (listed.append(folder), real_list(self, folder))[1]
scan.put_in(scan.read_again(scan.root))
check(listed == [root], "only that folder is read, not all that is in it")
listed.clear()
scan.put_in(scan.read_again(scan.root, below=True))
Scan._list_local = real_list
check(len(listed) == 5 and scan.root.files == 5, "...unless that is asked for (Rescan this folder)")

print("shared with Search: the same tree from an index")
from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services import disk_usage, index_manager  # noqa: E402
from explorer.services.disk_usage import from_index  # noqa: E402
from explorer.services.file_index import DIR, LINK, MOUNT  # noqa: E402
from explorer.services.index_build import build_local, list_local, patched  # noqa: E402

shared = tempfile.mkdtemp(prefix="pyx-usage-shared-")
SHARED = {"a/one.bin": 5_000, "a/b/two.bin": 7_000, "a/b/c/three.txt": 300, ".hidden/h.dat": 900, "top.iso": 40_000,
          "skipme/s1.bin": 11_000, "skipme/deep/s2.bin": 13_000, "locked/x.bin": 100}
for rel, size in SHARED.items():
    path = os.path.join(shared, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
os.symlink(os.path.join(shared, "a"), os.path.join(shared, "link_to_a"))
os.symlink(os.path.join(shared, "top.iso"), os.path.join(shared, "link_to_iso"))
os.mkfifo(os.path.join(shared, "a", "pipe"))
locked = os.path.join(shared, "locked")
os.chmod(locked, 0)
atexit.register(os.chmod, locked, 0o700)                  # (else nobody can delete it afterwards)
can_lock = not os.access(locked, os.R_OK)                 # (root can read anything)


def tree(node):
    """Every folder below ``node``: its totals, its files (name, size, on disk) and whether it had an error."""
    out, stack = {}, [node]
    while stack:
        n = stack.pop()
        stack.extend(n.dirs)
        out[n.path] = (n.size, n.alloc, n.files, n.folders, sorted(zip(n.fnames, n.fsizes, n.fallocs)), bool(n.error))
    return out


def same(a, b):
    """Two scans say the same - and each file among the largest is where it says."""
    return tree(a.root) == tree(b.root) and set(a.types()) == set(b.types()) and a.errors == b.errors and \
        [f.size for f in a.largest] == [f.size for f in b.largest] and \
        all(f.node.size_of(f.name) == f.size and f.node.chain()[0] is a.root for f in a.largest)


print("many changes, one after the other")
rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
busy = tempfile.mkdtemp(prefix="pyx-usage-busy-")


def fill(folder, depth):
    for _ in range(rnd.randrange(4)):
        with open(os.path.join(folder, f"{rnd.choice('abc')}{rnd.choice(['', '.txt', '.jpg', '.iso'])}"), "wb") as fh:
            fh.write(b"x" * rnd.randrange(5000))
    for n in range(rnd.randrange(4) if depth else 0):
        below = os.path.join(folder, f"folder {n}")
        if not os.path.exists(below):
            os.makedirs(below)
            fill(below, depth - 1)


for _ in range(3):
    fill(busy, 4)
kept, wrong = Scan(busy).run(), 0
for _ in range(60):
    touched = set()
    for _ in range(rnd.randrange(1, 5)):
        folder = rnd.choice([n.path for n in disk_usage._all_in([kept.root])])
        if not os.path.isdir(folder):
            continue                                      # (deleted a moment ago)
        inside = os.listdir(folder)
        victim = os.path.join(folder, rnd.choice(sorted(inside))) if inside and rnd.random() < 0.5 else ""
        if not victim:
            fill(folder, 2)
        elif os.path.isdir(victim):
            shutil.rmtree(victim)
        else:
            os.remove(victim)
        touched.add(folder)
    changes = [kept.read_again(node) for node in {kept.root.find(folder) for folder in touched if os.path.isdir(folder)}]
    rnd.shuffle(changes)
    for change in changes:
        kept.put_in(change)
    wrong += not same(kept, Scan(busy).run())
check(not wrong, f"60 times files and folders come and go: the folders read again say the same as a scan of all {kept.root.folders}")
disk_usage.LARGEST, was = 5, disk_usage.LARGEST
few = Scan(busy).run()
disk_usage.LARGEST = was
check([f.size for f in few.largest] == [f.size for f in kept.largest[:5]], "only so many of the largest files are kept")

scanned = Scan(shared).run()
idx = build_local(shared)
made = from_index(idx, shared)
check(tree(made.root) == tree(scanned.root),
      "an index gives exactly the tree a scan gives (links, a pipe, hidden files, sizes on disk)")
check(made.root.size == sum(SHARED.values()) - (100 if can_lock else 0), f"...{made.root.size:,} bytes, as on the disk")
check({e: (s, n) for e, s, n in made.types()} == {e: (s, n) for e, s, n in scanned.types()}
      and [s for s, *_ in made.largest] == [s for s, *_ in scanned.largest], "...the same types and largest files")
if can_lock:
    check(made.errors == scanned.errors == 1 and made.root.find(locked).error, "...and the folder it couldn't read")
check(made.source == "index" and made.as_of == idx.built_at and scanned.source == "disk",
      "it says where it came from, and how old it is")
inner = os.path.join(shared, "a")
check(tree(from_index(idx, inner).root) == tree(Scan(inner).run().root), "a folder inside an indexed folder: the same")
check(from_index(idx, os.path.join(shared, "nowhere")) is None and from_index(idx, os.path.join(shared, "link_to_a"))
      is None, "a folder the index doesn't hold (or a link): None - the disk is read instead")
partial = build_local(shared, skip=[os.path.join(shared, "skipme")])
check(partial.folder_id(os.path.join(shared, "skipme")) is None, "(an index that left a folder out - Never index)")
check(tree(from_index(partial, shared).root) == tree(scanned.root),
      "a folder the index left out is read then: the totals are complete")
again = os.path.join(shared, "again")
os.makedirs(os.path.join(again, "inner"))
now_there = build_local(shared)
shutil.rmtree(again)
now_there = patched(now_there, [shared])                  # (kept current, as the app does after a delete...)
os.makedirs(os.path.join(again, "inner"))
with open(os.path.join(again, "inner", "new.bin"), "wb") as fh:
    fh.write(b"x" * 2_000)
now_there = patched(now_there, [shared])                  # (...and after the folder is made again)
check(from_index(now_there, os.path.join(again, "inner")).root.size == 2_000,
      "a folder deleted and made again (the index patched in between): as it is now")
shutil.rmtree(again)
rows = list_local(shared, dev=os.stat(shared).st_dev + 1)   # as if the folder were on another drive than its sub-folders
check(all(f & MOUNT for _n, f, *_ in rows if f & DIR and not f & LINK) and
      not any(f & MOUNT for _n, f, *_ in list_local(shared)), "a sub-folder on another drive is marked as one")
mounted = patched(build_local(shared), [shared], lister=lambda folder, _dev=None: [
    (name, f | MOUNT if name == "a" else f, *rest) for name, f, *rest in list_local(folder)])
check(from_index(mounted, shared).root.find(inner) is None and
      from_index(mounted, shared, same_drive=False).root.find(inner) is not None,
      "...and left out, as a scan leaves out drives mounted inside")

print("one reading for two at once")
calls = []
real_build_local = index_manager.build_local


def slow_build_local(*args, **kwargs):
    calls.append(args[0])
    time.sleep(0.3)
    return real_build_local(*args, **kwargs)


class _LocalVfs:
    @staticmethod
    def resolve(_path):
        return type("Local", (), {"is_local": True})()


index_manager.build_local = slow_build_local
manager = index_manager.IndexManager(_LocalVfs(), {}, tempfile.mkdtemp(prefix="pyx-usage-idx-"))
built = []
readers = [threading.Thread(target=lambda: built.append(manager.build(shared, CancelToken()))) for _ in range(2)]
for t in readers:
    t.start()
for t in readers:
    t.join()
index_manager.build_local = real_build_local
check(len(calls) == 1 and len(built) == 2 and built[0] is built[1],
      "Search and Disk usage reading the same folder at once: read once, shared")

print("Windows (simulated): sub-folders are read, junctions are links")
real_scandir = os.scandir


class _WindowsEntry:
    """os.scandir on Windows: DirEntry.stat() gives st_dev 0 (and no st_blocks)."""

    def __init__(self, de):
        self._de, self.name, self.path = de, de.name, de.path

    def is_symlink(self):
        return self._de.is_symlink()

    def stat(self, follow_symlinks=True):
        st = self._de.stat(follow_symlinks=follow_symlinks)
        return os.stat_result((st.st_mode, st.st_ino, 0, st.st_nlink, st.st_uid, st.st_gid, st.st_size,
                               int(st.st_atime), int(st.st_mtime), int(st.st_ctime)))


class _WindowsListing:
    def __init__(self, path):
        self._it = real_scandir(path)

    def __enter__(self):
        return (_WindowsEntry(de) for de in self._it)

    def __exit__(self, *exc):
        self._it.close()


disk_usage.os.scandir, disk_usage.IS_WINDOWS = _WindowsListing, True
try:
    windows = Scan(shared).run()
finally:
    disk_usage.os.scandir, disk_usage.IS_WINDOWS = real_scandir, False
check((windows.root.files, windows.root.folders, windows.root.size) ==
      (scanned.root.files, scanned.root.folders, scanned.root.size),
      "with no drive number from os.scandir, every sub-folder is still read")


class _WinStat:
    def __init__(self, mode, tag=0, attributes=0, size=0):
        self.st_mode, self.st_reparse_tag, self.st_file_attributes = mode, tag, attributes
        self.st_size, self.st_mtime, self.st_dev = size, 1_700_000_000, 0


class _WinEntry:
    def __init__(self, name, st):
        self.name, self._st = name, st

    def stat(self, follow_symlinks=True):
        return self._st

    def is_dir(self):
        return self._st.st_mode & 0o170000 == 0o040000


class _WinFolder:
    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc):
        pass


from explorer.services import index_build  # noqa: E402
from explorer.services.file_index import HIDDEN  # noqa: E402
listing = [_WinEntry("Documents", _WinStat(0o040777)), _WinEntry("Pod link", _WinStat(0o040777, tag=0xA0000003)),
           _WinEntry("desktop.ini", _WinStat(0o100666, attributes=0x2, size=282)),
           _WinEntry("notes.txt", _WinStat(0o100666, size=10))]
saved = (index_build.os.scandir, index_build.IS_WINDOWS, index_build.HAS_ALLOC)
index_build.os.scandir, index_build.IS_WINDOWS, index_build.HAS_ALLOC = (lambda _p: _WinFolder(listing)), True, False
try:
    flags_of = {name: f for name, f, *_ in index_build.list_local("C:\\Users\\me")}
finally:
    index_build.os.scandir, index_build.IS_WINDOWS, index_build.HAS_ALLOC = saved
check(flags_of == {"Documents": DIR, "Pod link": DIR | LINK, "desktop.ini": HIDDEN, "notes.txt": 0},
      "in the index a junction (e.g. a Pod's folder link) is a link - never entered, nothing counted twice")

print("the treemap's layout")
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.ui.treemap import squarify  # noqa: E402
rect = QRectF(0, 0, 400, 300)
areas = [v * 120.0 for v in (500, 300, 120, 50, 20, 10)]          # (they add up to 400 x 300)
blocks = [QRectF(*box) for box in squarify(areas, 0.0, 0.0, 400.0, 300.0)]
check(abs(sum(b.width() * b.height() for b in blocks) - rect.width() * rect.height()) < 1, "blocks fill it exactly")
check(all(abs(b.width() * b.height() - a) < 0.5 for b, a in zip(blocks, areas)), "each in proportion to its size")
check(all(rect.adjusted(-0.01, -0.01, 0.01, 0.01).contains(b) for b in blocks), "...inside the space")
worst = max(max(b.width() / b.height(), b.height() / b.width()) for b in blocks)
check(worst < 4, f"and fairly square (worst side ratio {worst:.1f})")

# ---------------------------------------------------------------------------
print("in the interface")
from PySide6.QtCore import Qt  # noqa: E402
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1100, 700)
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


def titles_over_numbers(view):
    """Is each column's title at the edge its text is at?"""
    model, role = view.model(), Qt.ItemDataRole.TextAlignmentRole
    at_right = [[bool(int(getattr(value, "value", value) or 0) & Qt.AlignmentFlag.AlignRight.value) for value in values] for values in
                ([model.headerData(c, Qt.Orientation.Horizontal, role) for c in range(model.columnCount())],
                 [model.index(0, c).data(role) for c in range(model.columnCount())])]
    return at_right[0] == at_right[1] and any(at_right[0])


ctx.commands.open_disk_usage(root)
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab is not None),
      "Disk usage opens in a window of its own (the default)")
window = ctx.utilities.windows[-1]
tab = window.tab
check(spin(lambda: tab.scan is not None, 10), "it scans the folder")
window.resize(1100, 700)
spin(timeout=0.3)
check(all(map(titles_over_numbers, (tab.tree, tab.types, tab.largest))), "the titles of its three lists are above their numbers, at the right")
model = tab.model
top = model.index(0, 0)
check(model.data(top) == os.path.basename(root) and tab.tree.isExpanded(top), "the folder is the first row, open")
names = [model.data(model.index(r, 0, top)) for r in range(model.rowCount(top))]
check(names[:3] == ["big", "docs", "top.jpg"], f"biggest first, folders and files mixed: {names}")
check(abs(model.data(model.index(0, 1, top), Qt.ItemDataRole.UserRole + 11) - 600_000 / scan.root.size) < 0.01
      or model.data(model.index(0, 1, top), Qt.ItemDataRole.UserRole + 11) > 0.5, "each row knows its share")
tab.tree.setCurrentIndex(model.index(0, 0, top))
check(spin(lambda: tab.treemap.root is not None and tab.treemap.root.name == "big"), "the treemap shows the selection")
tab.treemap.repaint()
check(any(b.name == "video.mkv" for b in tab.treemap._blocks), "...with a block for each file")
# Regression: drawn at 1 pixel per logical pixel, then stretched on 2x / 150% screens: blurry text.
# (Run this file with QT_SCALE_FACTOR=2 to test a high-density screen.)
picture = tab.treemap._pixmap
check(picture.devicePixelRatio() == tab.treemap.devicePixelRatioF() and
      picture.width() == round(tab.treemap.width() * tab.treemap.devicePixelRatioF()),
      f"the treemap is drawn at the screen's pixel density ({tab.treemap.devicePixelRatioF()}x)")
block = next(b for b in tab.treemap._blocks if b.name == "video.mkv")
tab.treemap.picked.emit(*block.item)
spin(timeout=0.2)
row = model.row_of(tab.tree.currentIndex())
check(row is not None and row.name == "video.mkv", "a click on a block selects it in the tree")
pdf = next(i for i in range(tab.types.topLevelItemCount()) if tab.types.topLevelItem(i).text(0) == ".pdf")
tab.types.setCurrentItem(tab.types.topLevelItem(pdf))
check(tab.treemap.highlight_ext == "pdf", "choosing a type lights up its files")
first = tab.largest.topLevelItem(0)
tab._on_largest(first)
check(model.row_of(tab.tree.currentIndex()).name == first.text(0), "the Largest list selects in the tree")
# Regression: a long path in the progress line, the treemap's path or the Scan page asked for its
# whole width - the window grew, and the row jumped with every path read.
from PySide6.QtCore import QRect  # noqa: E402
long_path = "/" + "/".join(f"a-very-long-folder-name-{i:02}" for i in range(40))
token = tab._token = CancelToken()
tab._scanning = True
tab.progress_row.show()
spin(timeout=0.1)
size, smallest = window.size(), window.minimumSizeHint().width()
places = {}
for n, text in enumerate(("Starting…", f"12 files in 3 folders (1 MB) · {long_path}", "13 files · /short",
                          f"14 files · {long_path}/more/{'x' * 300}")):
    tab._progress(token, text)
    spin(timeout=0.05)
    places[n] = (QRect(tab.bar.geometry()), QRect(tab.cancel_btn.geometry()), QRect(tab.progress_label.geometry()))
check(len(set(places.values())) == 1 and window.size() == size and window.minimumSizeHint().width() == smallest,
      "a long path being read moves nothing (the bar, the line, Cancel stay put; the window keeps its size)")
check(tab.progress_label.text().endswith("x" * 300) and tab.progress_label.toolTip().endswith("x" * 300) and
      "…" in tab.progress_label.shown_text(), "...it is shortened in the middle, whole in the tooltip")
tab._token, tab._scanning = None, False
tab.progress_row.hide()
tab.map_label.setText(f"{long_path} · 1 MB")
tab.idle_label.setText(f"See what takes up the space in\n{long_path}")
spin(timeout=0.05)
check(window.size() == size and window.minimumSizeHint().width() == smallest and
      tab.idle_label.shown_text().startswith("See what takes up the space in\n"),
      "...nor does one above the treemap, or on the Scan page (each line shortened on its own)")
dialogs.confirm = lambda *a, **k: True
before = tab.scan.root.size
ctx.commands.delete([os.path.join(root, "top.jpg")], permanent=True)
check(spin(lambda: tab.scan.root.size == before - 70_000, 10), "deleting a file: the totals follow")


def row_named(name, parent):
    return next(i for i in (tab.model.index(n, 0, parent) for n in range(tab.model.rowCount(parent))) if i.data() == name)


# The tree is filled again after a change: what is open stays open, and it stays where it is.
for n in range(60):
    with open(os.path.join(root, "docs", "deep", f"{n:02}.txt"), "wb") as fh:
        fh.write(b"x" * (100 + n))
ctx.bus.publish("fs.changed", paths=[os.path.join(root, "docs", "deep")])
docs = tab.scan.root.find(os.path.join(root, "docs"))
check(spin(lambda: docs.files == 63), "new files, two folders down: they count")
tab.tree.collapse(row_named("big", tab.model.index(0, 0)))
tab.tree.expand(row_named("docs", tab.model.index(0, 0)))
tab.tree.expand(row_named("deep", row_named("docs", tab.model.index(0, 0))))
tab.tree.setCurrentIndex(row_named("30.txt", row_named("deep", row_named("docs", tab.model.index(0, 0)))))
tab.types.setCurrentItem(next(tab.types.topLevelItem(i) for i in range(tab.types.topLevelItemCount())
                              if tab.types.topLevelItem(i).text(0) == ".txt"))
bar = tab.tree.verticalScrollBar()
bar.setValue(bar.maximum() - 3)
spin(timeout=0.05)
at = bar.value()


def as_it_was():
    deep = row_named("deep", row_named("docs", tab.model.index(0, 0)))
    return tab.tree.isExpanded(deep) and tab.tree.isExpanded(deep.parent()) and bar.value() == at and \
        tab.tree.currentIndex().data() == "30.txt" and tab.treemap.highlight_ext == "txt" and \
        not tab.tree.isExpanded(row_named("big", tab.model.index(0, 0)))


check(at > 0 and as_it_was(), "(a folder in a folder is open, a file in it is chosen, a type too)")
with open(os.path.join(root, "big", "more.mkv"), "wb") as fh:
    fh.write(b"x" * 1000)
with open(os.path.join(root, "docs", "new.pdf"), "wb") as fh:
    fh.write(b"x")
before = tab.scan.root.files
ctx.bus.publish("fs.changed", paths=[os.path.join(root, "big"), os.path.join(root, "docs")])
check(spin(lambda: tab.scan.root.files == before + 2) and as_it_was(), "files changed in two folders: all of that stays as it is")
tab.start(fresh=True)
scan_before = tab.scan
check(spin(lambda: tab.scan is not scan_before) and as_it_was(), "...also when all of it is read again")
tab.model.sort(0)
check(tab.tree.isExpanded(row_named("deep", row_named("docs", tab.model.index(0, 0)))), "...and when it is sorted, what is open stays open")
tab.model.sort(2, Qt.SortOrder.DescendingOrder)
tab.types.setCurrentItem(None)
tab.mode_btn.click()
check(spin(lambda: getattr(ctx.commands.active_tab(), "KIND", "") == "usage") and not ctx.utilities.windows,
      "'Open as tab' moves it into the main window")

print("shared with Search, in the interface")
from explorer.core.folder_model import Arrivals, How  # noqa: E402
from explorer.core.search_spec import SearchSpec  # noqa: E402

manager = ctx.search.indexes


def make_tree(prefix, files):
    folder = tempfile.mkdtemp(prefix=prefix)
    for rel, size in files.items():
        path = os.path.join(folder, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"x" * size)
    return folder


def search(spec):
    """Run a search; (stats, paths found)."""
    done = []
    ctx.search.search(spec, Arrivals(How, ctx.dispatcher.post), lambda _t: None, lambda *both: done.extend(both), done.append)
    spin(lambda: done, 10)
    return done[0], [e.path for e in done[1].entries]


reads = []
real_build, real_run = manager.build, Scan.run
manager.build = lambda *a, **k: reads.append("index") or real_build(*a, **k)
Scan.run = lambda self, *a, **k: reads.append("scan") or real_run(self, *a, **k)

first = make_tree("pyx-usage-first-", {"photos/a.jpg": 30_000, "photos/b.jpg": 20_000, "notes.txt": 500})
stats, _found = search(SearchSpec(name="", locations=[first]))
check(stats.built_now and reads == ["index"], "a search reads a new folder once (its index)")
reads.clear()
ctx.commands.open_disk_usage(first)
check(spin(lambda: ctx.utilities.windows and getattr(ctx.utilities.windows[-1].tab, "scan", None) is not None),
      "Disk usage of that folder opens")
window = ctx.utilities.windows[-1]
tab = window.tab
check(not reads and tab.scan.source == "index" and tab.scan.root.size == 50_500,
      "...from the search index: the disk is not read again")
check("shared with Search" in tab.header.subtitle_label.text(), "...and it says so: " +
      tab.header.subtitle_label.text().split(" · ", 1)[1])

second = make_tree("pyx-usage-second-", {"music/x.flac": 70_000, "music/y.flac": 60_000, "readme.md": 10})
tab.start(second)
check(spin(lambda: tab.scan.root_path == second and not tab._scanning) and reads == ["index"]
      and tab.scan.source == "disk", "Disk usage of a new folder reads it once, through the search index")
check(manager.index_for(second) is not None and manager.index_for(second).root == second,
      "...which Search then has")
reads.clear()
stats, found = search(SearchSpec(name="flac", locations=[second]))
check(not stats.built_now and not reads and sorted(os.path.basename(p) for p in found) == ["x.flac", "y.flac"],
      "...and searches without reading the disk again")

ctx.settings.set("search.refresh_minutes", 1)
manager.index_for(second).built_at -= 3600                   # an hour old: older than "Re-read the disk after"
with open(os.path.join(second, "added later.bin"), "wb") as fh:
    fh.write(b"x" * 5_000)                                   # (a change PyExplorer didn't see)
shown = []
real_fill = tab._fill
tab._fill = lambda again: (shown.append((tab.scan.source, tab.scan.root.size)), real_fill(again))[1]
reads.clear()
tab.start(second)
check(spin(lambda: len(shown) == 2 and not tab._scanning, 10) and shown == [("index", 130_010), ("disk", 135_010)],
      "an older index: shown at once, then read again behind it (with the new file)")
check(reads == ["index"] and time.time() - manager.index_for(second).built_at < 60, "...which brings Search's up to date")
tab._fill = real_fill
ctx.settings.set("search.refresh_minutes", 30)

reads.clear()
tab.rescan_btn.click()
check(spin(lambda: reads and not tab._scanning) and reads == ["index"] and tab.scan.source == "disk",
      "Rescan always reads the disk")
before = tab.scan
tab.start(second, fresh=True)
tab.cancel()
check(not tab._scanning and tab.progress_row.isHidden() and tab.rescan_btn.isEnabled()
      and "cancelled" in tab.header.subtitle_label.text(), "Cancel stops it straight away")
spin(timeout=0.5)
check(tab.scan is before and not tab._scanning and tab.progress_row.isHidden(),
      "...the figures on show stay, and the stopped reading changes nothing when it ends")

ctx.settings.set("usage.share_index", False)
third = make_tree("pyx-usage-third-", {"f.bin": 1_000})
reads.clear()
tab.start(third)
check(spin(lambda: tab.scan.root_path == third and not tab._scanning) and reads == ["scan"]
      and manager.index_for(third) is None and tab.scan.root.size == 1_000,
      "sharing turned off: Disk usage reads on its own and leaves the search indexes alone")
ctx.settings.set("usage.share_index", True)
manager.build, Scan.run = real_build, real_run

print("columns: as in the file views (ui/columns.py)")
columns = tab.tree_columns
header = tab.tree.header()
check(header.sectionsMovable() and header.isFirstSectionMovable()
      and header.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu,
      "headers can be dragged (Name too) and right-clicked")
header.moveSection(header.visualIndex(4), 1)                       # Files next to Name
spin(timeout=0.1)
check(ctx.settings.get("lists.usage.folders")["order"][:2] == ["name", "files"], "dragging a header moves the column (remembered)")
header.moveSection(header.visualIndex(0), 2)                       # Name, third
spin(timeout=0.6)
check(header.visualIndex(0) == 2 and ctx.settings.get("lists.usage.folders")["order"][2] == "name",
      "Name can be moved too (remembered)")
from explorer.ui.columns import ColumnsPopup  # noqa: E402
popup = ColumnsPopup(columns, tab.tree)
ids = popup.list.order()
check(ids[2] == "name" and ids == [columns.column_id(header.logicalIndex(v)) for v in range(header.count())],
      "right-click: the columns in their order")
check(not popup.list.item(2).flags() & Qt.ItemFlag.ItemIsUserCheckable, "...Name always shown")
shown = [c for c in popup.list.value() if c != "folders"]
columns.apply(shown, popup.list.order())                            # untick Folders
check(header.isSectionHidden(5) and "folders" in ctx.settings.get("lists.usage.folders")["hidden"],
      "unticked: the column is hidden (remembered)")
popup.close()
columns.set_available(3, False)
check(header.isSectionHidden(3) and "on disk" not in [c.id for c in columns.entries()],
      "a column with nothing to show (On disk, size on disk unknown) is hidden, and not offered")
columns.set_available(3, True)
check(not header.isSectionHidden(3), "...and back when there is")
header.resizeSection(0, 333)
spin(timeout=0.6)
check(ctx.settings.get("lists.usage.folders")["widths"]["name"] == 333, "widths are remembered")
ctx.commands.open_disk_usage(second)
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab is not None
           and ctx.utilities.windows[-1].tab is not tab), "another Disk usage")
other = ctx.utilities.windows[-1].tab.tree.header()
check([other.logicalIndex(v) for v in range(other.count())] == [header.logicalIndex(v) for v in range(header.count())]
      and other.isSectionHidden(5) and other.sectionSize(0) == 333,
      "...opens with the columns as you left them")
ctx.utilities.windows[-1].close()
ctx.settings.set("lists.usage.folders", {})
tab.tree.header().sectionClicked.emit(0)                            # Name
top = tab.model.index(0, 0)
names = [tab.model.data(tab.model.index(r, 0, top)) for r in range(tab.model.rowCount(top))]
check(tab.tree.isExpanded(top) and names == sorted(names, key=str.casefold),
      f"a click on a header sorts each folder's rows (Name) {names}")
tab.tree.header().sectionClicked.emit(2)                            # Size
tab.tree.header().sectionClicked.emit(2)                            # (big first, as it was)
ctx.settings.set("lists.usage.folders", {})
for name, widget in (("Types", tab.types), ("Largest files", tab.largest)):
    h = widget.header()
    check(h.sectionsMovable() and h.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu,
          f"{name}: its columns can be moved and chosen too")
window.close()
print("\nDISK USAGE TESTS PASSED")
