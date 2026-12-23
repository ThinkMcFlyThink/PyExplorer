"""
Tests for the optional gestures (core/gestures.py, Settings -> Keyboard and mouse -> Gestures).

    python tests/test_gestures.py

1. The catalogue: every gesture has a switch on the Settings page, and every
   switch is OFF by default.
2. In the real interface, with each gesture off and then on:
   * double-click on empty space in a folder goes up (in every view mode),
     but not a double-click on an item;
   * typing "cmd" / "terminal" in the address bar opens a terminal in the
     current folder instead of navigating;
   * double-clicking a tab closes it.
3. A gesture that raises does not break the click.
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-gestures-")

from explorer.core import gestures, settings_schema as schema  # noqa: E402
from explorer.core.settings import DEFAULTS  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


print("catalogue")
cat = gestures.catalogue()
ids = [g.id for g in cat]
check(len(cat) >= 3 and len(ids) == len(set(ids)), f"{len(cat)} gestures, each with its own id")
check(DEFAULTS["gestures"] == {i: False for i in ids}, "every gesture is off by default")
page = schema.page("gestures")
on_page = [s.key for g in page.groups for s in g.settings]
check(on_page == [g.key for g in cat], "the Gestures page has one switch per gesture, in order")
check(all(s.kind == "bool" and s.label and s.help for g in page.groups for s in g.settings),
      "each switch has a label and an explanation")


class FakeSettings:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeCtx:
    def __init__(self, values):
        self.settings = FakeSettings(values)


calls = []
logging.getLogger("explorer.core.gestures").disabled = True     # the failing gesture below is expected
gestures.gesture("test_boom", "test.trigger", "Test", "Boom")(lambda ctx, **_: 1 / 0)
gestures.gesture("test_ok", "test.trigger", "Test", "OK")(lambda ctx, **info: calls.append(info) or True)
check(not gestures.run(FakeCtx({}), "test.trigger", x=1) and not calls, "switched-off gestures do nothing")
check(gestures.run(FakeCtx({"gestures.test_boom": True, "gestures.test_ok": True}), "test.trigger", x=1)
      and calls == [{"x": 1}], "a gesture that fails is skipped, and the next one still runs")
for test_id in ("test_boom", "test_ok"):
    gestures._GESTURES.pop(test_id)
logging.getLogger("explorer.core.gestures").disabled = False

# ---------------------------------------------------------------------------
print("in the interface")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1100, 700)
main.show()


def spin(cond=lambda: False, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


root = tempfile.mkdtemp(prefix="pyx-g-")
inner = os.path.join(root, "inner")
os.mkdir(inner)
os.mkdir(os.path.join(inner, "deeper"))
open(os.path.join(inner, "a.txt"), "w").close()

tab = ctx.commands.active_tab()


def go(path):
    tab.navigate(path)
    return spin(lambda: tab.path == path and not tab._loading)


def empty_spot():
    """A point in the view's viewport that is not on any item."""
    vp = tab.view.viewport()
    pos = QPoint(vp.width() - 5, vp.height() - 5)
    assert not tab.view.indexAt(pos).isValid(), "test needs empty space at the bottom right"
    return pos


def double_click(widget, pos):
    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
    spin(timeout=0.2)


# -- double-click empty space ------------------------------------------------------
check(go(inner), "opened a folder")
double_click(tab.view.viewport(), empty_spot())
check(tab.path == inner, "off: double-clicking empty space does nothing")
ctx.settings.set("gestures.up_on_double_click", True)
for mode in ("details", "list", "icons", "tree"):
    ctx.commands.set_view_mode(mode)
    go(inner)
    double_click(tab.view.viewport(), empty_spot())
    check(spin(lambda: tab.path == root), f"on: double-click on empty space goes up ({mode} view)")
ctx.commands.set_view_mode("details")
go(inner)
deeper = next(i for i in range(tab.qmodel.rowCount()) if tab.qmodel.entry(tab.qmodel.index(i, 0)).name == "deeper")
item_pos = tab.view.visualRect(tab.qmodel.index(deeper, 0)).center()
double_click(tab.view.viewport(), item_pos)
check(tab.path != root, "on: double-clicking an item is not “empty space” (no going up)")
ctx.commands.go_computer()
spin(lambda: tab.path == "computer://" and not tab._loading)
double_click(tab.view.viewport(), empty_spot())
check(tab.path == "computer://", "on: nothing happens at the top (Computer)")

# -- "cmd" in the address bar -------------------------------------------------------
opened = []
ctx.commands.open_external_terminal = lambda path=None, program="": opened.append((path, program))
go(inner)


def type_in_address(text):
    bar = tab.breadcrumb
    bar.start_edit()
    bar.edit.setText(text)
    bar._commit()
    spin(timeout=0.2)


type_in_address("cmd")
check(not opened, "off: typing cmd does not open a terminal")
ctx.settings.set("gestures.terminal_from_address", True)
go(inner)
type_in_address("cmd")
check(opened and opened[-1][0] == inner, "on: typing cmd opens a terminal in the current folder")
type_in_address("  Terminal ")
check(len(opened) == 2 and opened[-1][0] == inner, "on: so does “terminal” (any case, spaces ignored)")
type_in_address(root)
check(len(opened) == 2 and spin(lambda: tab.path == root), "on: a typed path still navigates")

# -- double-click a tab -------------------------------------------------------------
panel = tab.panel
bar = panel.tab_widget.tabBar()
panel.open_tab(root, activate=False)
spin(timeout=0.3)
count = bar.count()
double_click(bar, bar.tabRect(count - 1).center())
check(bar.count() == count, "off: double-clicking a tab keeps it")
ctx.settings.set("gestures.close_tab_double_click", True)
double_click(bar, bar.tabRect(count - 1).center())
check(bar.count() == count - 1, "on: double-clicking a tab closes it")
empty = QPoint(bar.width() - 5, bar.height() // 2)
if bar.tabAt(empty) < 0:
    double_click(bar, empty)
    check(bar.count() == count, "double-clicking the empty tab strip still opens a new tab")

print("\nGESTURE TESTS PASSED")
