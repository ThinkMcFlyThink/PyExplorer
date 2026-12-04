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
"""
from __future__ import annotations

import os
import sys
import tempfile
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
scan = Scan(root).run(progress=lambda s: seen.append(s.files))
check(scan.root.size == total and scan.root.files == 6, f"total {scan.root.size:,} bytes in 6 files")
check(scan.root.folders == 4, "folders: big, docs, docs/deep, empty_dir (links are not followed)")
big = scan.root.find(os.path.join(root, "big"))
check(big.size == 800_000 and big.files == 2 and big.parent is scan.root, "a folder's total")
check([d.name for d in scan.root.dirs] == ["big", "docs", "empty_dir"], "folders biggest first")
check(scan.root.find(os.path.join(root, "docs", "deep")).size == 1_000, "...at every depth")
types = {ext: (size, count) for ext, size, count in scan.types()}
check(types["mkv"] == (800_000, 2) and types["pdf"] == (80_000, 2), "types: size and count per extension")
check([n.fnames[i] for _s, _id, i, n in scan.largest[:3]] == ["video.mkv", "clip.mkv", "top.jpg"],
      "the largest files, biggest first")
check(seen and seen[-1] == 6, "progress is reported, ending with the totals")

print("after a change")
os.remove(os.path.join(root, "big", "clip.mkv"))
scan.rescan(big)
check(big.size == 600_000 and scan.root.size == total - 200_000 and scan.root.files == 5,
      "a rescan of one folder fixes the totals of every folder above")
check(all(n.fnames[i] != "clip.mkv" for _s, _id, i, n in scan.largest if i < len(n.fnames)),
      "...and the largest files")
docs = scan.root.find(os.path.join(root, "docs"))
index = docs.fnames.index("a.pdf")
scan.remove(docs, index)
check(docs.size == 31_000 and scan.root.size == total - 250_000, "removing a deleted file from the totals")

print("the treemap's layout")
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.ui.utility.usage_tab import squarify  # noqa: E402
rect = QRectF(0, 0, 400, 300)
areas = [v * 120.0 for v in (500, 300, 120, 50, 20, 10)]          # (they add up to 400 x 300)
blocks = squarify(areas, rect)
check(abs(sum(b.width() * b.height() for b in blocks) - rect.width() * rect.height()) < 1, "blocks fill it exactly")
check(all(abs(b.width() * b.height() - a) < 0.5 for b, a in zip(blocks, areas)), "each in proportion to its size")
check(all(rect.adjusted(-0.01, -0.01, 0.01, 0.01).contains(b) for b in blocks), "...inside the space")
worst = max(max(b.width() / b.height(), b.height() / b.width()) for b in blocks)
check(worst < 4, f"and fairly square (worst side ratio {worst:.1f})")

# ---------------------------------------------------------------------------
print("in the interface")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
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


ctx.commands.open_disk_usage(root)
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab is not None),
      "Disk usage opens in a window of its own (the default)")
window = ctx.utilities.windows[-1]
tab = window.tab
check(spin(lambda: tab.scan is not None, 10), "it scans the folder")
window.resize(1100, 700)
spin(timeout=0.3)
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
block = next(b for b in tab.treemap._blocks if b.name == "video.mkv")
tab.treemap.picked.emit(block.node, block.index)
spin(timeout=0.2)
row = model.row_of(tab.tree.currentIndex())
check(row is not None and row.name == "video.mkv", "a click on a block selects it in the tree")
pdf = next(i for i in range(tab.types.topLevelItemCount()) if tab.types.topLevelItem(i).text(0) == ".pdf")
tab.types.setCurrentItem(tab.types.topLevelItem(pdf))
check(tab.treemap.highlight_ext == "pdf", "choosing a type lights up its files")
first = tab.largest.topLevelItem(0)
tab._on_largest(first)
check(model.row_of(tab.tree.currentIndex()).name == first.text(0), "the Largest list selects in the tree")
dialogs.confirm = lambda *a, **k: True
before = tab.scan.root.size
ctx.commands.delete([os.path.join(root, "top.jpg")], permanent=True)
check(spin(lambda: tab.scan.root.size == before - 70_000, 10), "deleting a file: the totals follow")
tab.mode_btn.click()
check(spin(lambda: getattr(ctx.commands.active_tab(), "KIND", "") == "usage") and not ctx.utilities.windows,
      "'Open as tab' moves it into the main window")
print("\nDISK USAGE TESTS PASSED")
