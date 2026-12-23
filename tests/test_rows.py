"""
Tests for rows in the file views: how tall they are at any font and size (the icon never touches a row's edge, and
Tree's rows are Details' rows), the line under pinned items reaching under Tree's arrows, and List view filling
across or down (Settings → Views → List view).

    python tests/test_rows.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-rows-cfg-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-rows-share-")
F = os.path.realpath(tempfile.mkdtemp(prefix="pyx-rows-"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontMetrics, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QListView  # noqa: E402

from explorer.app import build_context  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


for name in ("Alpha", "Beta", "Gamma", "Delta"):
    os.makedirs(os.path.join(F, name, "inner"))
for i in range(60):
    with open(os.path.join(F, f"file {i:02}.txt"), "w") as fh:
        fh.write("x")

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
        time.sleep(0.005)
    return cond is None


tab = c.active_tab()
tab.navigate(F)
spin(lambda: not tab._loading)

print("rows")


def row_of(view, path):
    return view.visualRect(tab.qmodel.index_for_path(path))


for size in (8, 10, 14, 20):
    s.set("appearance.font_size", size)
    c.apply_theme()
    spin(timeout=0.2)
    heights = {}
    for mode in ("details", "tree", "list", "columns"):
        c.set_view_mode(mode)
        spin(timeout=0.2)
        view = tab.view
        line = QFontMetrics(view.font()).height()
        rect = row_of(view, os.path.join(F, "file 00.txt"))
        heights[mode] = rect.height() + (view.GAP // 2 if mode == "list" else 0)
        check(heights[mode] >= max(view.icon_px, line) + 6, f"{size} pt, {mode}: a row of {heights[mode]} px has room around "
              f"its icon ({view.icon_px} px) and text ({line} px)")
    check(heights["tree"] == heights["details"], "...Tree's rows are as tall as Details'")
    previous = locals().get("before")
    if previous is not None:
        check(heights["details"] >= previous, "...and grow with the font")
    before = heights["details"]
s.set("appearance.font_size", 0)
c.apply_theme()

print("the line under pinned items")
c.set_view_mode("tree")
c.set_pinned([os.path.join(F, "Beta"), os.path.join(F, "Delta")], True)
spin(timeout=0.4)
view = tab.view
view.scrollToTop()
spin(timeout=0.2)
rect = row_of(view, os.path.join(F, "Delta"))
check(rect.left() >= view.indentation(), "Name's cell starts right of the arrow")
image = view.viewport().grab().toImage()
ratio = image.width() / view.viewport().width()


def pixel(x, y):
    return image.pixelColor(int(x * ratio), int(y * ratio))


accent = QColor(ctx.theme.palette["accent"])


def nearer_accent(colour, other):
    def distance(a):
        return abs(a.red() - accent.red()) + abs(a.green() - accent.green()) + abs(a.blue() - accent.blue())
    return distance(colour) + 40 < distance(other)              # (clearly: a row's edge may be a shade off)


for x in (2, view.indentation() // 2, rect.left() + 30):
    check(nearer_accent(pixel(x, rect.bottom()), pixel(x, rect.bottom() - 3)), f"the line is there at x = {x}")
check(not nearer_accent(pixel(4, row_of(view, os.path.join(F, "Beta")).bottom()), pixel(4, row_of(view, os.path.join(F, "Beta")).bottom() - 3)),
      "...only under the last pinned one")
view.expand(tab.qmodel.index_for_path(os.path.join(F, "Delta")))
spin(lambda: tab.qmodel.index_for_path(os.path.join(F, "Delta", "inner")).isValid())
c.set_pinned([os.path.join(F, "Delta", "inner")], True)
spin(timeout=0.3)
c.set_pinned([os.path.join(F, "Delta", "inner")], False)
c.set_pinned([], True)

print("List view: across or down")
c.set_view_mode("list")
spin(timeout=0.3)
view = tab.view


def second_is(direction):
    a, b = row_of(view, os.path.join(F, "file 00.txt")), row_of(view, os.path.join(F, "file 01.txt"))
    return (b.left() > a.left() and b.top() == a.top()) if direction == "across" else (b.top() > a.top() and b.left() == a.left())


check(view.flow() == QListView.Flow.LeftToRight and second_is("across"), "across, then down, to start with")
s.set("view.list_flow", "down")
spin(timeout=0.3)
check(view.flow() == QListView.Flow.TopToBottom and second_is("down"), "Settings: down, then across - at once")
check(view.horizontalScrollBar().maximum() > 0 and view.verticalScrollBar().maximum() == 0, "...it scrolls sideways")
bar = view.horizontalScrollBar()
was = bar.value()
centre = view.viewport().rect().center()
app.sendEvent(view.viewport(), QWheelEvent(centre, view.viewport().mapToGlobal(centre), QPoint(), QPoint(0, -120),
                                           Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
check(bar.value() > was, "...also with the mouse wheel")
paths = [os.path.join(F, f"file {i:02}.txt") for i in (3, 4)]
view.select_paths(paths)
check([e.path for e in tab.selected_entries()] == paths, "selecting works as before")
c.set_group("name")
spin(timeout=0.3)
check(view.flow() == QListView.Flow.LeftToRight, "in groups they go across")
c.set_group("none")
spin(timeout=0.3)
check(view.flow() == QListView.Flow.TopToBottom and second_is("down"), "...and down again without them")
s.set("view.list_flow", "across")
spin(timeout=0.3)
check(second_is("across"), "and back across")

print("\nROWS TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
