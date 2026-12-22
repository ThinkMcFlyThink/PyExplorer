"""
Tests for dragging files, Duplicate, and what happens to selection and focus afterwards
(services/drop_rules.py, ui/drag.py, ui/views/base.py, ui/transfers/controller.py).

    python tests/test_dragging.py

1. The rules on their own: what a drop does, by place and keys, with made-up drives.
2. Real drags through the window - press, move, release - on Qt's "minimal" platform, the one
   without a screen that runs a true drag. (Regressions: a drag of a few pixels with several folders
   selected moved the others into the first; the right button moved files.)
3. What the cursor, highlight and hint say, and that the drop does just that; other programs' files.
4. The selection and the keyboard's place stay; the Transfers window doesn't take the focus, and
   opens by itself only when a transfer takes a while or fails.
5. Duplicate (Ctrl+D), in folders, Tree views, Pods and archives.
"""
from __future__ import annotations

import faulthandler
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["QT_QPA_PLATFORM"] = "minimal"
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-dragging-")
faulthandler.dump_traceback_later(240, exit=True)            # (a drag that never ends would hang the test)

from explorer.core.platform_info import IS_LINUX  # noqa: E402
from explorer.services import drop_rules  # noqa: E402
from explorer.services.drop_rules import DropRules  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


# ======================================================================
if IS_LINUX:
    print("the rules")

    class Server:
        is_local, read_only = False, False

        def __init__(self, prefix):
            self.prefix = prefix

        def parent(self, path):
            rest = path[len(self.prefix):].strip("/")
            return None if not rest else self.prefix + "/" + rest.rpartition("/")[0]

        def same_volume(self, a, b):
            return a.startswith(self.prefix) and b.startswith(self.prefix)

        def why_closed(self, path):
            return "Nothing in here can be changed" if self.read_only else ""

    class Archive(Server):
        read_only = True

    class Places:
        local = LocalFileSystem()
        others = {"sftp://one": Server("sftp://one"), "sftp://two": Server("sftp://two"), "archive://z": Archive("archive://z")}

        def resolve(self, path):
            return next((fs for p, fs in self.others.items() if path.startswith(p)), self.local)

    gvfs = "/run/user/1/gvfs"
    drop_rules.gvfs_root = lambda: gvfs
    mounts = [("/dev/a", "/", "ext4"), ("//nas/media", "/mnt/nas", "cifs"), ("//nas/other", "/mnt/nas2", "cifs"),
              ("gvfsd-fuse", gvfs, "fuse.gvfsd-fuse"), ("/dev/b", "/media/usb", "exfat")]
    touched = []
    real_stat = os.stat

    def spying_stat(path, *a, **k):
        touched.append(str(path))
        return real_stat("/" if str(path).startswith(("/home/x", "/media/usb")) else path, *a, **k)

    drop_rules.os.stat = spying_stat
    real_device = DropRules._find_volume
    DropRules._find_volume = lambda self, path: ("usb",) if path.startswith("/media/usb") else real_device(self, path)

    def says(paths, dest, op="auto", pod=None):
        return DropRules(Places(), paths, lambda p: p == pod, mounts).plan(dest, op)

    home = ["/home/x/a.txt", "/home/x/b.txt"]
    check(says(home, "/home/x/sub").op == "move" and says(home, "/media/usb").op == "copy", "one drive: move; another: copy")
    check(says(home, "/home/x/sub", "copy").op == "copy" and says(home, "/media/usb", "move").op == "move",
          "Ctrl copies and Shift moves, wherever")
    check(says(home, "/home/x").op is None and says(home, "/home/x", "move").op is None and
          says(home, "/home/x", "copy").op == "copy", "where they already are: nothing - with Ctrl a second copy")
    folders = ["/home/x/one", "/home/x/two", "/home/x/three"]
    check(all(says(folders, "/home/x/one", op).op is None for op in ("auto", "copy", "move")),
          "several folders onto one of themselves: nothing (the others went into it)")
    inside = says(folders, "/home/x/two/deep/er")
    check(inside.op is None and "inside itself" in inside.why, "a folder into itself: nothing, and it says why")
    check(says(["/home/x/one"], "/home/x/one more").op == "move", "...but a name that only begins the same is another folder")
    check(says(["/home/x/a", "/media/usb/b"], "/home/x/sub").op == "copy", "from several drives: copy")
    check(says(["/mnt/nas/f"], "/mnt/nas/sub").op == "move" and says(["/mnt/nas/f"], "/mnt/nas2/sub").op == "copy" and
          says([gvfs + "/share-a/f"], gvfs + "/share-a/sub").op == "move" and
          says([gvfs + "/share-a/f"], gvfs + "/share-b/sub").op == "copy", "network shares: one share moves, two copy")
    check(not any(t.startswith(("/mnt/nas", gvfs)) for t in touched), "...without touching them: a server that is off can't hang a drag")
    check(not LocalFileSystem().same_volume(gvfs + "/share-a/f", "/home/x"), "(the copy engines tell shares apart too)")
    check(says(["/media/usb"], "/home/x").op == "copy" and says(["/media/usb"], "/home/x", "move").op is None and
          says([gvfs + "/share-a"], gvfs + "/share-a2", "move").op is None, "a whole drive or share is never moved")
    check(says(["sftp://one/a"], "sftp://one/d").op == "move" and says(["sftp://one/a"], "sftp://two/d").op == "copy" and
          says(home, "sftp://one/d").op == "copy", "servers: within one, move; else copy")
    check(says(["archive://z/a"], "/home/x").op == "copy" and says(["archive://z/a"], "/home/x", "move").op == "copy" and
          says(home, "archive://z/d").op is None, "out of an archive: copied, even with Shift; into one: nothing")
    check(says(home, "computer://").op is None and says(home, "device:///dev/x").op is None and says(home, None).op is None,
          "Computer, or a drive that isn't mounted: nothing")
    check(all(says(home, "/pods/p", op, "/pods/p").op == "link" for op in ("auto", "copy", "move")), "into a Pod: links")
    mixed = DropRules(Places(), ["/home/x/a", "/media/usb/b"], mounts=mounts)
    check(mixed.to_transfer("/media/usb", "auto") == ["/home/x/a"] and len(mixed.to_transfer("/media/usb", "copy")) == 2,
          "some already there: only the others go, unless a copy was asked for")
    many = [f"/home/x/{i // 50}/img{i}.jpg" for i in range(50_000)]
    began = time.perf_counter()
    big = DropRules(Places(), many, mounts=mounts)
    big.plan("/home/x/sub", "auto")
    took, began = time.perf_counter() - began, time.perf_counter()
    for _ in range(1000):
        big.plan("/home/x/sub", "auto")
    check(took < 1.5 and time.perf_counter() - began < 0.05,
          f"50,000 files: {took * 1000:.0f} ms once, then no time at all while the mouse moves")
    drop_rules.os.stat, DropRules._find_volume = real_stat, real_device
    import importlib
    importlib.reload(drop_rules)

# ======================================================================
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

qt = QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.ui.system_clipboard import paths_to_mime  # noqa: E402

qt.styleHints().setContextMenuTrigger(Qt.ContextMenuTrigger.Release)        # as Windows does
ctx = build_context(qt)
main, cmds = ctx.main, ctx.commands
main.restore(None)
ctx.dispatcher.start()
main.resize(1300, 800)
main.show()
main.activateWindow()


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        qt.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    return cond()


main.panel_area.split()
left, right = [p.active_tab for p in main.panel_area.panels]
L, R, MID = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton
NO, CTRL, SHIFT = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier


def fresh(mode="details"):
    """Two panels: left with sub1..3 and f0..5.txt, right empty but for a folder "inbox"."""
    cmds.set_view_mode(mode)
    root = tempfile.mkdtemp(prefix="pyx-drag-")
    for d in ("left/sub1", "left/sub2", "left/sub3", "right/inbox"):
        os.makedirs(os.path.join(root, *d.split("/")))
    for i in range(6):
        with open(os.path.join(root, "left", f"f{i}.txt"), "w") as fh:
            fh.write("x")
    left.navigate(os.path.join(root, "left"))
    right.navigate(os.path.join(root, "right"))
    spin(lambda: not left._loading and not right._loading and left.qmodel.rowCount() == 9 and right.qmodel.rowCount() == 1)
    spin(timeout=0.05)
    return lambda *a: os.path.join(root, *a)


def at(tab, path, dx=40, column=0):
    rect = tab.view.visualRect(tab.qmodel.index_for_path(path).siblingAtColumn(column))
    return QPoint(rect.left() + dx, rect.center().y())


def empty(tab):
    return QPoint(60, tab.view.viewport().height() - 60)


def drag(tab, start, to, end, button=L, mods=NO):
    """With the mouse: press, move there in steps, release."""
    window = main.windowHandle()
    a, b = tab.view.viewport().mapTo(main, start), to.view.viewport().mapTo(main, end)
    steps = [a + (b - a) * k / 6 for k in range(1, 7)]
    done = []

    def step(k=0):
        if k < len(steps):
            QTimer.singleShot(8, lambda: step(k + 1))        # (first: the move that starts the drag returns when it ends)
            QTest.mouseMove(window, steps[k])
        else:
            QTest.mouseRelease(window, button, mods, b)
            done.append(1)
    QTest.mousePress(window, button, mods, a)
    step()
    spin(lambda: done)
    spin(timeout=0.15)


def selected(tab):
    return [e.name for e in tab.view.selected_entries()]


def here(*parts):
    return sorted(os.listdir(os.path.join(*parts)))


menus = []
cmds.show_context_menu = lambda tab, pos, entries: menus.append([e.name for e in entries])

from explorer.ui.views.registry import VIEW_TYPES  # noqa: E402

for mode in VIEW_TYPES:
    cmds.set_view_mode(mode)
    check(left.view.dragEnabled() and left.view.viewport().acceptDrops(), f"{mode}: files can be dragged out and dropped in")
for mode in ("details", "tree", "icons", "list", "columns"):
    print(f"with the mouse ({mode})")
    P = fresh(mode)
    left.view.select_paths([P("left", "f0.txt"), P("left", "f1.txt")])
    drag(left, at(left, P("left", "f0.txt")), right, empty(right), mods=CTRL)
    check(spin(lambda: here(P("right")) == ["f0.txt", "f1.txt", "inbox"]) and "f0.txt" in here(P("left")),
          "Ctrl+drag copies the selected files to the other panel")
    check(selected(left) == ["f0.txt", "f1.txt"], "...they stay selected where they came from")
    check(spin(lambda: selected(right) == ["f0.txt", "f1.txt"]) and main.panel_area.active_panel is right.panel and
          main.focusWidget() is right.view, "...and the copies are selected where they went, with the keyboard there")
    left.view.select_paths([P("left", "f2.txt"), P("left", "f3.txt")])
    drag(left, at(left, P("left", "f2.txt")), left, empty(left))
    check(selected(left) == ["f2.txt", "f3.txt"] and len(here(P("left"))) == 9,
          "dropped on empty space where they already are: nothing happens, and they stay selected")
    subs = [P("left", s) for s in ("sub1", "sub2", "sub3")]
    left.view.select_paths(subs)
    start = at(left, subs[0])
    drag(left, start, left, start + QPoint(14, 2))
    check(here(P("left"))[-3:] == ["sub1", "sub2", "sub3"] and here(subs[0]) == [] and
          selected(left) == ["sub1", "sub2", "sub3"], "a slip of 14 pixels with three folders selected moves nothing")
    menus.clear()
    for button, name in ((R, "right"), (MID, "middle")):
        drag(left, at(left, P("left", "f5.txt")), right, empty(right), button=button)
        check("f5.txt" in here(P("left")) and "f5.txt" not in here(P("right")), f"the {name} button never drags files")
    check(menus == [], "...nor opens the other folder's menu when it comes up there")
    over = at(left, P("left", "f4.txt"))
    drag(left, at(left, P("left", "f5.txt")), left, over, button=R)
    check(menus == [["f5.txt"]] and len(here(P("left"))) == 9, f"within a folder: the menu of the file it went down on {menus}")
    drag(left, at(left, P("left", "f5.txt")), left, at(left, P("left", "sub2")))
    check(spin(lambda: here(P("left", "sub2")) == ["f5.txt"]), "dragged onto a folder: moved into it")
    check(spin(lambda: left.qmodel.rowCount() == 8 and not left._loading) and left.view.currentIndex().isValid() and
          main.focusWidget() is left.view, "...the keyboard stays in the list, at the place it was")

print("selected rows in Details")
P = fresh()
size = left.qmodel.columns.index("size")
left.view.select_paths([P("left", "f2.txt"), P("left", "f3.txt")])
drag(left, at(left, P("left", "f2.txt"), 10, size), right, empty(right))
check(spin(lambda: here(P("right")) == ["f2.txt", "f3.txt", "inbox"]), "are dragged by any column (it drew a selection box instead)")
left.view.clearSelection()
drag(left, at(left, P("left", "f0.txt"), 10, size), left, at(left, P("left", "f4.txt"), 10, size))
check(selected(left) == ["f0.txt", "f1.txt", "f4.txt"] and len(here(P("right"))) == 3,
      f"a row that isn't selected still starts a selection box there {selected(left)}")

print("the mouse release Qt makes up after a drag (Windows)")


def send(view, kind, pos, button=L, held=L):
    QApplication.sendEvent(view.viewport(), QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                                                        button, held, NO))


P = fresh()
left.view.select_paths([P("left", "f0.txt"), P("left", "f1.txt")])
send(left.view, QEvent.Type.MouseButtonPress, at(left, P("left", "f0.txt")))
left.view._dragged = True                                   # (a drag took place)
send(left.view, QEvent.Type.MouseButtonRelease, empty(left), held=Qt.MouseButton.NoButton)
check(selected(left) == ["f0.txt", "f1.txt"], "over empty space: doesn't clear the selection")
send(left.view, QEvent.Type.MouseButtonPress, at(left, P("left", "f0.txt")))
send(left.view, QEvent.Type.MouseButtonRelease, at(left, P("left", "f0.txt")), held=Qt.MouseButton.NoButton)
check(selected(left) == ["f0.txt"], "a plain click on one of several still selects just that one")
menus.clear()
send(left.view, QEvent.Type.MouseButtonPress, at(left, P("left", "f1.txt")), R, R)
over = at(left, P("left", "f4.txt"))
QApplication.sendEvent(left.view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, over,
                                                               left.view.viewport().mapToGlobal(over)))
check(menus == [["f1.txt"]], f"right button down on one file, up over another: the menu is the first one's {menus}")

# ======================================================================
print("the cursor and the hint say what will happen")
ALL = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction


def hover(tab, pos, paths, mods=NO, actions=ALL, buttons=L):
    mime = paths_to_mime(paths)
    enter = QDragEnterEvent(QPointF(pos), actions, mime, buttons, mods)
    tab.view.dragEnterEvent(enter)
    move = QDragMoveEvent(QPointF(pos), actions, mime, buttons, mods)
    tab.view.dragMoveEvent(move)
    hint = tab.view._drop_hint
    said = hint.text() if hint is not None and hint.isVisible() else ""
    return (move.dropAction() if move.isAccepted() else None), said, tab.view._drop_on, mime


def let_go(tab, pos, mime, mods=NO, actions=ALL, buttons=Qt.MouseButton.NoButton):
    drop = QDropEvent(QPointF(pos), actions, mime, buttons, mods)
    tab.view.dropEvent(drop)
    return drop


COPY, MOVE = Qt.DropAction.CopyAction, Qt.DropAction.MoveAction
P = fresh()
f0 = [P("left", "f0.txt")]
main.resize(2400, 800)                                       # (this platform's only font is very wide)
spin(timeout=0.1)
action, said, lit, mime = hover(right, empty(right), f0)
check(action == MOVE and said == "Move “f0.txt” to “right”  ·  Ctrl: copy" and lit == "",
      f"the folder on show: outlined, the move cursor, “{said}”")
action, said, lit, mime = hover(right, at(right, P("right", "inbox")), f0, CTRL)
check(action == COPY and said == "Copy “f0.txt” to “inbox”" and lit == P("right", "inbox"), f"a folder in it: its row lights up, “{said}”")
drop = let_go(right, at(right, P("right", "inbox")), mime, CTRL)
check(drop.dropAction() == COPY and right.view._drop_on is None and not right.view._drop_hint.isVisible() and
      spin(lambda: here(P("right", "inbox")) == ["f0.txt"]), "the drop does just that, and the marks go")
action, said, lit, mime = hover(right, at(right, P("right", "inbox"), 10, size), f0)
check(lit == "" and "“right”" in said, "beside a folder's name (its Size): the folder on show, so a full list has room for a drop")
action, said, lit, mime = hover(left, at(left, P("left", "sub1"), 10, size), f0)
check(lit == P("left", "sub1"), "...unless the files are there already: then the whole row is the folder")
action, said, lit, mime = hover(left, at(left, P("left", "f3.txt")), f0)
check(action is None and lit is None and said == "", "where they already are: the “no” cursor, no marks")
action, said, lit, mime = hover(left, at(left, P("left", "f3.txt")), f0, CTRL)
check(action == COPY and said == "Duplicate “f0.txt” here", f"...with Ctrl: “{said}”")
action, said, lit, mime = hover(left, at(left, P("left", "sub1")), [P("left", "sub1"), P("left", "sub2")])
check(action is None and not let_go(left, at(left, P("left", "sub1")), mime).isAccepted(), "onto itself: “no”")
os.makedirs(P("left", "sub1", "deep"))
left.navigate(P("left", "sub1"))
spin(lambda: left.qmodel.rowCount() == 1 and not left._loading)
action, said, lit, mime = hover(left, at(left, P("left", "sub1", "deep")), [P("left", "sub1")])
check(action is None and said == "A folder can't go inside itself", f"a folder into itself: “no”, “{said}”")
left.view.dragLeaveEvent(QDragLeaveEvent())
check(left.view._drop is None and not left.view._drop_hint.isVisible(), "leaving the view: the marks go")

print("files from other programs")
P = fresh()
action, said, lit, mime = hover(right, empty(right), f0 := [P("left", "f1.txt")], SHIFT, actions=COPY)
check(action == COPY and said.startswith("Copy"), "one that only lets its files be copied: copied, even with Shift")
check(let_go(right, empty(right), mime, NO).dropAction() == COPY and spin(lambda: "f1.txt" in here(P("right"))) and
      spin(lambda: "f1.txt" not in here(P("left"))), "moved by us, but reported as a copy: the other program must not delete anything")
action, said, lit, mime = hover(right, empty(right), [P("left", "f2.txt")], buttons=R)
check(action is None, "dragged with the right button: “no”")
check(not let_go(right, empty(right), mime, buttons=L | R).isAccepted() and "f2.txt" in here(P("left")),
      "the right button pressed during a drag (Windows ends it there): nothing is dropped")

print("held near an edge")
for i in range(200):
    open(P("right", f"many{i:03}.txt"), "w").close()
right.refresh()
check(spin(lambda: right.qmodel.rowCount() > 200 and not right._loading), "(a long folder)")
right.view.scrollToTop()
low = QPoint(60, right.view.viewport().height() - 4)
hover(right, low, [P("left", "f2.txt")])
check(right.view.verticalScrollBar().value() == 0, "passing the edge doesn't scroll")
check(spin(lambda: right.view.verticalScrollBar().value() > 10, 4), "holding the files there does, steadily")
right.view.dragLeaveEvent(QDragLeaveEvent())
stopped = right.view.verticalScrollBar().value()
spin(timeout=0.3)
check(right.view.verticalScrollBar().value() == stopped, "...until they leave")

print("over the tabs")
bar = right.panel.tab_bar
other = right.panel.open_tab(P("left"), activate=False)
spin(lambda: not other._loading)
mime = paths_to_mime([P("left", "f2.txt")])
spot = bar.tabRect(right.panel.tab_widget.indexOf(other)).center()
bar.dragEnterEvent(QDragEnterEvent(QPointF(spot), ALL, mime, L, NO))
bar.dragMoveEvent(QDragMoveEvent(QPointF(spot), ALL, mime, L, NO))
check(right.panel.active_tab is right, "passing over a tab doesn't open it")
bar.dragLeaveEvent(QDragLeaveEvent())
spin(timeout=0.7)
check(right.panel.active_tab is right, "...nor does it open later")
bar.dragMoveEvent(QDragMoveEvent(QPointF(spot), ALL, mime, L, NO))
check(spin(lambda: right.panel.active_tab is other, 2), "holding files over it for half a second does")
bar.dragLeaveEvent(QDragLeaveEvent())
right.panel.close_tab(other)

print("the address bar and the sidebar")
P = fresh()
crumbs = right.breadcrumb
painter_bar = next(w for w in crumbs.findChildren(object) if hasattr(w, "_hits"))
crumbs.grab()
which = next((x1 + x2) / 2 for kind, i, x1, x2 in painter_bar._hits if kind == "crumb" and crumbs.crumbs[i][1] == P("right"))
mime = paths_to_mime([P("left", "f0.txt")])
spot = QPoint(int(which), painter_bar.height() // 2)
painter_bar.dragEnterEvent(QDragEnterEvent(QPointF(spot), ALL, mime, L, NO))
move = QDragMoveEvent(QPointF(spot), ALL, mime, L, NO)
painter_bar.dragMoveEvent(move)
check(move.isAccepted() and move.dropAction() == MOVE, "a crumb: the cursor says move")
painter_bar.dropEvent(QDropEvent(QPointF(spot), ALL, mime, Qt.MouseButton.NoButton, NO))
check(spin(lambda: "f0.txt" in here(P("right"))), "...and the file moves there")
side = main.sidebar
cmds.add_paths_to_category([P("right", "inbox")], ctx.categories.all()[0]["id"])
row = next(side.topLevelItem(0).child(i) for i in range(side.topLevelItem(0).childCount())
           if side._item_path(side.topLevelItem(0).child(i)) == P("right", "inbox"))
side.scrollToItem(row)
mime = paths_to_mime([P("left", "f1.txt")])
for target, wanted, name in ((side.visualItemRect(row).center(), MOVE, "a place: move"),
                             (side.visualItemRect(side.topLevelItem(0)).center(), Qt.DropAction.LinkAction, "a heading: a shortcut")):
    side.dragEnterEvent(QDragEnterEvent(QPointF(target), ALL, mime, L, NO))
    move = QDragMoveEvent(QPointF(target), ALL, mime, L, NO)
    side.dragMoveEvent(move)
    check(move.isAccepted() and move.dropAction() == wanted, f"sidebar, {name}")
side.dropEvent(QDropEvent(QPointF(side.visualItemRect(row).center()), ALL, mime, Qt.MouseButton.NoButton, NO))
check(spin(lambda: here(P("right", "inbox")) == ["f1.txt"]), "...and it goes there")

# ======================================================================
print("the Transfers window")
ui = ctx.transfer_ui
check(ui.window is None and ui.panel is None, "none of the quick copies and moves above opened it")
ui.show(activate=True)                                       # (Ctrl+J)
spin(timeout=0.1)
handle = ui.window.windowHandle()
check(not handle.property("_q_showWithoutActivating"), "opened with Ctrl+J: takes the keyboard")
ui.window.hide()
ui.show(activate=False)
check(handle.property("_q_showWithoutActivating") is True,
      "opening by itself after that: told not to (Qt only passed that on the first time, so every drop lost the focus)")
ui.window.hide()
P = fresh()
real_read = LocalFileSystem.open_read


class Slow:
    def __init__(self, fh):
        self.fh = fh

    def read(self, _n):
        time.sleep(0.02)
        return self.fh.read(1000)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.fh.close()


with open(P("left", "big.bin"), "wb") as fh:
    fh.write(b"x" * 90_000)
LocalFileSystem.open_read = lambda self, p: Slow(real_read(self, p)) if p.startswith(P("left")) else real_read(self, p)
began = time.monotonic()
cmds.start_transfer([P("left", "big.bin")], P("right"), move=False)
spin(timeout=0.5)
check(not ui.window.isVisible(), "a copy has just started: not yet")
check(spin(lambda: ui.window.isVisible(), 3) and 0.9 < time.monotonic() - began < 1.9, "still copying after a second: it opens")
spin(lambda: not ctx.transfer_log.active(), 10)
LocalFileSystem.open_read = real_read
ui.window.hide()
ctx.settings.set("transfers.popup", "always")
cmds.start_transfer([P("left", "f0.txt")], P("right"), move=False)
check(spin(lambda: ui.window.isVisible(), 0.5), "“For every copy and move”: at once, as before")
spin(lambda: not ctx.transfer_log.active())
spin(timeout=0.2)
ui.window.hide()
ctx.settings.set("transfers.popup", "problems")
cmds.start_transfer([P("left", "f1.txt")], P("right"), move=False)
check(spin(lambda: os.path.exists(P("right", "f1.txt"))) and not ui.window.isVisible(), "“Only when something goes wrong”: not for this")
cmds.start_transfer([P("left", "gone.txt")], P("right"), move=False)
check(spin(lambda: ui.window.isVisible()), "...but it opens when a file fails")
ui.window.hide()
ctx.settings.set("transfers.popup", "long")

print("the keyboard's place")
P = fresh()
left.view.setFocus()
left.view.select_paths([P("left", "f2.txt")])
os.remove(P("left", "f2.txt"))
ctx.bus.publish("fs.changed", paths=[P("left")])
check(spin(lambda: left.qmodel.rowCount() == 8 and not left._loading) and left.view.current_path() == P("left", "f3.txt") and
      selected(left) == [], "a file that goes: the next one has it, not selected")
QTest.keyClick(left.view, Qt.Key.Key_Down)
check(left.view.current_path() == P("left", "f4.txt"), "...so the arrow keys go on from there, not from the top")

# ======================================================================
print("Duplicate")
P = fresh()
left.view.setFocus()
main.panel_area.set_active(left.panel)
left.view.select_paths([P("left", "f0.txt"), P("left", "sub1")])
with open(P("left", "sub1", "inner.txt"), "w") as fh:
    fh.write("inner")
check(ctx.actions.qaction("edit.duplicate").shortcut().toString() == "Ctrl+D", "Ctrl+D")
ctx.actions.trigger("edit.duplicate")
check(spin(lambda: {"f0 (2).txt", "sub1 (2)"} <= set(here(P("left"))) and here(P("left", "sub1 (2)")) == ["inner.txt"]),
      "a file and a folder: copied next to themselves, under a new name")
check(spin(lambda: sorted(selected(left)) == ["f0 (2).txt", "sub1 (2)"]), "...and the copies are selected")
cmds.duplicate([P("left", "f0.txt")])
check(spin(lambda: "f0 (3).txt" in here(P("left"))), "again: the next free name")
P = fresh("tree")
main.panel_area.set_active(left.panel)
for name in ("one.txt", "two.txt"):
    open(P("left", "sub1", name), "w").close()
left.view.expand(left.qmodel.index_for_path(P("left", "sub1")))
check(spin(lambda: left.qmodel.index_for_path(P("left", "sub1", "one.txt")).isValid()), "(Tree: an open folder)")
left.view.select_paths([P("left", "sub1", "one.txt")])
cmds.duplicate()
check(spin(lambda: here(P("left", "sub1")) == ["one (2).txt", "one.txt", "two.txt"]) and
      spin(lambda: selected(left) == ["one (2).txt"]), f"in an open folder of the Tree: copied there, and selected {selected(left)}")
left.view.select_paths([P("left", "sub1", "two.txt"), P("left", "f1.txt")])
cmds.duplicate()
check(spin(lambda: "two (2).txt" in here(P("left", "sub1")) and "f1 (2).txt" in here(P("left"))), "items from two folders: each in its own")
left.view.select_paths([P("left", "sub1"), P("left", "sub1", "one.txt")])
cmds.duplicate()
check(spin(lambda: "sub1 (2)" in here(P("left"))) and not spin(lambda: len(here(P("left", "sub1"))) != 4, 0.4),
      "a folder and a file in it: the folder only, once")
said_texts = []
ctx.bus.subscribe("status.message", lambda text="", **_: said_texts.append(text))
import zipfile  # noqa: E402

with zipfile.ZipFile(P("left", "z.zip"), "w") as z:
    z.writestr("a.txt", "a")
cmds.duplicate([ctx.vfs.archive.join(f"archive://{P('left', 'z.zip')}!/", "a.txt")])
check(spin(lambda: zipfile.ZipFile(P("left", "z.zip")).namelist() == ["a.txt", "a (2).txt"]), "inside an archive: there, too")

from explorer.ui.context_menu import build_item_menu  # noqa: E402

left.view.select_paths([P("left", "f1.txt")])
labels = [a.text() for a in build_item_menu(ctx, left, left.selected_entries()).actions()]
check("Duplicate" in labels, "it is in the right-click menu")
ctx.runner.shutdown()
print("\nDRAGGING TESTS PASSED")
