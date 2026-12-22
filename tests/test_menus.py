"""
Tests for the right-click menu that every list of files shares (ui/context_menu.py), for handing files on to another
tool (ui/send_to.py), and for tools noticing that files were changed since they read them (ui/utility/reading.py).

    python tests/test_menus.py

1. Every tool opens the same menu, with the files of its rows and its own lines at the top.
2. What a menu leaves out: for a whole group of duplicates, for a drive, for something that isn't there any more.
3. Send to, from a folder, from a tool and from the File menu: Rename, Compress, a folder, a Pod.
4. The keys of a tool in a window of its own.
5. Files deleted or renamed since: Disk usage, Checksums, Duplicates, Rename, Compress.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = CFG = tempfile.mkdtemp(prefix="pyx-menus-")
os.environ["XDG_DATA_HOME"] = os.path.join(CFG, "data")       # (a trash of its own)
TOP = os.path.realpath(tempfile.mkdtemp(prefix="pyx-menus-"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.services import duplicates as dup  # noqa: E402
from explorer.ui import context_menu, dialogs  # noqa: E402
from explorer.ui.duplicates.folders_page import MATCH_ROLE  # noqa: E402
from explorer.ui.extract_dialog import ExtractDialog  # noqa: E402
from explorer.ui.file_rows import file_row  # noqa: E402
from explorer.ui.send_to import Picked  # noqa: E402

sys.excepthook = lambda *what: (traceback.print_exception(*what), sys.stderr.flush(), os._exit(1))


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def put(where, data="x"):
    path = os.path.join(TOP, *where.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data.encode() if isinstance(data, str) else data)
    os.utime(path, (1_750_000_000, 1_750_000_000))
    return path


def at(where):
    return os.path.join(TOP, *where.split("/"))


app = QApplication([])
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.show()
cmds = ctx.commands
settings = ctx.settings
settings.set("transfers.popup", "never")
dialogs.confirm = lambda *_a, **_k: True


def spin(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.003)
    return cond()


def settle(seconds=0.05):
    spin(lambda: False, seconds)


class Shown:
    """The menu that was opened last: its lines, and those of its submenus ("Send to/Rename…")."""
    lines: list = []
    entries: list = []


def lines_of(menu, before=""):
    out = []
    for a in menu.actions():
        if a.menu() is not None:
            out += lines_of(a.menu(), f"{before}{a.text()}/")
        elif a.text():
            out.append((before + a.text(), a))
    return out


class Menu(context_menu.QMenu):
    def exec(self, _pos):
        found = lines_of(self)
        Shown.lines = [text for text, _a in found]
        if Shown.pick:
            action = next((a for text, a in found if text.startswith(Shown.pick)), None)
            check(action is not None and action.isEnabled(), f"(“{Shown.pick}” is there) {'' if action else Shown.lines}")
            action.trigger()


def look(open_it, pick=""):
    """The lines of the menu that ``open_it()`` opens; ``pick``: the line that is chosen in it."""
    Shown.lines, Shown.entries, Shown.pick = [], [], pick
    open_it()
    settle()
    return Shown.lines


context_menu.QMenu = Menu
make = context_menu.build_item_menu


def remember(ctx, tab, entries, *rest, **more):
    Shown.entries = [e.path for e in entries]
    return make(ctx, tab, entries, *rest, **more)


import explorer.commands as commands_module  # noqa: E402

commands_module.build_item_menu = remember
TAKING = ("Cut", "Move to trash", "Delete permanently", "Move to other panel", "Send to/Move to a folder…")


def has(lines, *texts):
    return all(any(line.startswith(text) for line in lines) for text in texts)


def lacks(lines, *texts):
    return not any(line.startswith(text) for line in lines for text in texts)


def click_right(view, index):
    view.scrollTo(index)
    view.customContextMenuRequested.emit(view.visualRect(index).center())


def tool():
    """The tool whose window was opened last."""
    return ctx.utilities.windows[-1].tab


print("one menu for every list of files")
for n in range(4):
    put(f"Photos/{n}.jpg", os.urandom(3000 + n))
put("Photos/2024/Rome.jpg", os.urandom(90_000))
put("Notes/plan.txt", "the plan")
put("Notes/list.txt", "a list")
panel = main.panel_area.active_panel
tab = panel.open_tab(at("Notes"))
check(spin(lambda: tab.listing.total == 2), "(a folder)")
plan_txt, list_txt = at("Notes/plan.txt"), at("Notes/list.txt")
folder_menu = look(lambda: cmds.show_context_menu(tab, QPoint(), [file_row(plan_txt)]))
check(has(folder_menu, "Open", "Cut", "Copy", "Send to/Rename…", "Send to/Compress…", "Rename", "Move to trash", "Delete permanently",
          "Properties") and lacks(folder_menu, "Open containing folder"), f"a file in its folder {folder_menu}")

cmds.open_disk_usage(at("Photos"))
usage = tool()
check(spin(lambda: usage.scan is not None and not usage._scanning), "(Disk usage)")
usage.tree.expandAll()
root = usage.model.index(0, 0)
rows = {usage.model.index(n, 0, root).data(): usage.model.index(n, 0, root) for n in range(usage.model.rowCount(root))}
lines = look(lambda: click_right(usage.tree, rows["0.jpg"]))
other = {t for t in set(folder_menu) - set(lines) if not t.startswith("Open With/")}
check(Shown.entries == [at("Photos/0.jpg")] and other == {"Compress to “plan.zip”"} and has(lines, "Open containing folder"),
      f"Disk usage: a file has the lines it has in its folder {other}")
lines = look(lambda: click_right(usage.tree, rows["2024"]))
check(lines[0] == "Rescan this folder" and has(lines, "Synchronise this folder…", "Find duplicates"), "...a folder: Rescan as well")
usage.tree.setCurrentIndex(rows["0.jpg"])
usage.tree.selectionModel().select(rows["2.jpg"], usage.tree.selectionModel().SelectionFlag.Select |
                                   usage.tree.selectionModel().SelectionFlag.Rows)
lines = look(lambda: click_right(usage.tree, rows["2.jpg"]))
check(sorted(Shown.entries) == [at("Photos/0.jpg"), at("Photos/2.jpg")] and has(lines, "Bulk rename 2 items…"), "...all that is selected")
look(lambda: click_right(usage.tree, rows["1.jpg"]))
check(Shown.entries == [at("Photos/1.jpg")], "...but not if another row is right-clicked")
item = usage.largest.topLevelItem(0)
look(lambda: usage.largest.customContextMenuRequested.emit(usage.largest.visualItemRect(item).center()))
check(Shown.entries == [at("Photos/2024/Rome.jpg")], "...the largest files")
block = next(b for b in usage.treemap._blocks if b.name == "Rome.jpg") if usage.treemap._blocks else None
if block is None:
    usage.treemap.resize(600, 300)
    usage.treemap.grab()
    block = next(b for b in usage.treemap._blocks if b.name == "Rome.jpg")
press = QMouseEvent(QEvent.Type.MouseButtonPress, block.rect.center(), QPointF(5, 5), Qt.MouseButton.RightButton,
                    Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier)
look(lambda: usage.treemap.mousePressEvent(press))
check(Shown.entries == [at("Photos/2024/Rome.jpg")], "...a block of the treemap")

cmds.open_checksums([at("Notes")])
sums = tool()
check(spin(lambda: sums.files is not None and not sums._scanning and all(r.digest for r in sums.files.rows)), "(Checksums)")
lines = look(lambda: click_right(sums.table, sums.model.index(0, 0)))
check(lines[0] == "Copy checksum" and has(lines, "Open", "Send to/Rename…", "Move to trash"), f"Checksums {lines[:3]}")
sums.table.selectAll()
look(lambda: click_right(sums.table, sums.model.index(0, 0)), "Copy 2 lines")
check(app.clipboard().text().count("\n") >= 1 and "plan.txt" in app.clipboard().text(), "...several lines at once")

cmds.open_search([TOP], "*.txt")
search = tool()
search.run()
check(spin(lambda: not search._running and search.listing.total == 2), "(Search)")
lines = look(lambda: cmds.show_context_menu(search, QPoint(), search.listing.all_entries[:1]))
check(has(lines, "Open containing folder", "Send to/New Pod…", "Cut"), "Search")

cmds.rename_to(tab, plan_txt, "plans.txt")
check(spin(lambda: os.path.exists(at("Notes/plans.txt"))), "(a file renamed)")
cmds.open_history()
history = tool()
check(spin(lambda: history.model.rowCount() == 1), "(History)")
lines = look(lambda: click_right(history.tree, history.model.index(0, 0)))
check(lines[0].startswith("Rename back") and Shown.entries == [at("Notes/plans.txt")] and has(lines, "Open", "Send to/Compress…") and
      lacks(lines, *TAKING), f"History: the file under the name it has now; nothing that could be taken to mean the row {lines[:3]}")
look(lambda: click_right(history.tree, history.model.index(0, 0)), "Rename back")
check(spin(lambda: os.path.exists(plan_txt)), "...undone from there")
lines = look(lambda: click_right(history.tree, history.model.index(0, 0)))
check(Shown.entries == [plan_txt], "...it is back where it was")

print("what a menu leaves out")
same = os.urandom(60_000)
for name in ("A/cv.pdf", "B/cv.pdf", "Old/copy of cv.pdf"):
    put(f"Twice/{name}", same)
put("Twice/A/more.bin", b"m" * 30_000)
put("Twice/B/more.bin", b"m" * 30_000)
put("Twice/B/only here.bin", b"o" * 15_000)
for letter in "ABC":
    for n in range(4):
        put(f"Three/{letter}/film {n}.mkv", bytes([n]) * 70_000)
settings.set("duplicates.files_min_mb", 0)
settings.set("duplicates.min_folder_mb", 0)
settings.set("duplicates.group_parents", False)
settings.set("duplicates.files_skip_folders", False)
cmds.open_duplicates([at("Three"), at("Twice")])
twice = tool()
check(spin(lambda: twice.folder_result is not None and not twice._scanning), "(Duplicates)")
folders = twice.folders.tree
three, two = sorted(map(folders.topLevelItem, range(folders.topLevelItemCount())), key=lambda item: -item.childCount())
lines = look(lambda: folders.customContextMenuRequested.emit(folders.visualItemRect(three).center()))
check(sorted(Shown.entries) == [at("Three/A"), at("Three/B"), at("Three/C")] and lines[0] == "Compare and merge…" and
      has(lines, "Copy", "Send to/Copy to a folder…", "Synchronise these folders") and lacks(lines, *TAKING),
      f"copies of a folder: all of them - nothing takes them away {lines}")
three.setExpanded(True)
settle()
lines = look(lambda: folders.customContextMenuRequested.emit(folders.visualItemRect(three.child(1)).center()))
check(Shown.entries == [three.data(0, MATCH_ROLE).paths[1]] and has(lines, *TAKING[:3]), "...one of them has the whole menu")

twice.tabs.setCurrentIndex(1)
twice.start_files()
check(spin(lambda: twice.files_result is not None and twice._files_token is None), "(the files that are there more than once)")
files = twice.files.tree


def group(size):
    return next(item for item in map(files.topLevelItem, range(files.topLevelItemCount())) if item.found.size == size)


head = group(60_000)
lines = look(lambda: click_right(files, files.indexFromItem(head)))
check(len(Shown.entries) == 3 and lacks(lines, *TAKING) and has(lines, "Untick", "Send to/New Pod…"), "copies of a file: the same")
files.clearSelection()
head.child(1).setSelected(True)
lines = look(lambda: click_right(files, files.indexFromItem(head.child(1))))
check(len(Shown.entries) == 1 and has(lines, *TAKING[:3], "Keep this one, tick the others"), "...one of them")
for n in range(3):
    head.child(n).setSelected(True)
lines = look(lambda: click_right(files, files.indexFromItem(head.child(1))))
check(len(Shown.entries) == 3 and lacks(lines, *TAKING), "...every one, selected one by one")
head.child(0).setSelected(False)
lines = look(lambda: click_right(files, files.indexFromItem(head.child(1))), "Tick")
check(len(Shown.entries) == 2 and has(lines, *TAKING[:3]) and
      sorted(head.ticked) == sorted(Shown.entries), "...all but one, ticked from the menu")
sending = twice.files.send_btn.menu()
sending.aboutToShow.emit()
check(has([t for t, _a in lines_of(sending)], "Rename…", "New Pod…") and lacks([t for t, _a in lines_of(sending)], "Move to a folder…"),
      "Send ticked to: the same tools, and nothing is moved")

twice.open_match(two.data(0, MATCH_ROLE))
merge = twice.merge
check(spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None), "(Compare and merge)")
merge._filter("all")
merge.table.expandAll()


def cell(name, column):
    for n in range(merge.model.rowCount()):
        index = merge.model.index(n, 0)
        if merge.model.entry(index).name == name:
            return index.siblingAtColumn(column)
    raise AssertionError(name)


lines = look(lambda: click_right(merge.table, cell("cv.pdf", 0)))
check(sorted(Shown.entries) == [at("Twice/A/cv.pdf"), at("Twice/B/cv.pdf")] and lines[0] == "Details…" and lacks(lines, *TAKING),
      "the merge page: a file's row is about all versions")
lines = look(lambda: click_right(merge.table, cell("cv.pdf", 2)))
check(Shown.entries == [at("Twice/B/cv.pdf")] and has(lines, *TAKING[:3]), "...a copy's cell about that one")
look(lambda: click_right(merge.table, cell("only here.bin", 1)))
check(Shown.entries == [at("Twice/B/only here.bin")] and lacks(Shown.lines, *TAKING), "...where a copy doesn't have it: about those that do")
merge.pick(merge.model.entry(cell("only here.bin", 0)), [])
look(lambda: click_right(merge.table, cell("only here.bin", 0)), "Use the rule again")
check(not merge.picks, "...Use the rule again")

p = Picked(ctx, [FileEntry("Backup", "/mnt/backup", "", True)])
check(p.drives and p.fixed and not p.may_go, "a whole drive stays")
lines = look(lambda: cmds.show_context_menu(tab, QPoint(), [FileEntry("Backup", "/mnt/backup", "computer://", True,
                                                                     extra={"kind": "drive", "mounted": True})]))
check(lacks(lines, *TAKING, "Rename", "Send to", "Duplicate") and has(lines, "Open", "Properties"), f"...in its menu {lines}")

print("the plans")
cmds.open_rename([plan_txt, list_txt])
rename = tool()
check(spin(lambda: len(rename.rows) == 2), "(Rename)")
index = rename.table.model().index(0, 0)
lines = look(lambda: click_right(rename.table, index), "Untick")
check(len(Shown.entries) == 1 and has(lines, "Tick", "Take off the list", "Open containing folder") and
      sum(r.item.checked for r in rename.rows) == 1, f"Rename: a row can be unticked {lines[:4]}")
dialogs.ask_string = lambda *a, **k: "schedule.txt"
look(lambda: click_right(rename.table, index), "Rename")
check(spin(lambda: "schedule.txt" in [r.item.name for r in rename.rows]) and len(rename.rows) == 2,
      f"...renamed by hand: still on the list {[r.item.name for r in rename.rows]}")
first = rename.table.model().index(0, 0).data()
look(lambda: click_right(rename.table, rename.table.model().index(0, 0)), "Take off the list")
check(len(rename.files) == 1 == len(rename.rows) and first not in [r.item.name for r in rename.rows] and
      len(os.listdir(at("Notes"))) == 2, "...taken off the list, not off the disk")

with zipfile.ZipFile(at("Notes/some.zip"), "w") as z:
    z.writestr("new.txt", "new")
extract = ExtractDialog(ctx, at("Notes/some.zip"), None, "", at("Notes"), main)
extract.show()
check(spin(lambda: extract._ready and extract.what is not None), "(Extract)")
model = extract.view.list.model()
there = next(model.index(n, 0) for n in range(model.rowCount()) if model.index(n, 0).data().endswith(".txt") and
             model.index(n, 0).data() != "new.txt")
lines = look(lambda: click_right(extract.view.list, there))
check(len(Shown.entries) == 1 and has(lines, "Open", "Copy path") and lacks(lines, "Rename", "Send to", *TAKING),
      f"a dialog that shows a plan: the files can be looked at, and that is all {lines}")
extract.reject()

cmds.open_sync([at("Twice/A"), at("Twice/B")])
sync = tool()
check(spin(lambda: sync.found is not None and not sync.sides.locked), "(Sync)")
only = next(i for i in sync.found.top.walk() if i.rel == "only here.bin")
lines = look(lambda: sync._menu(1, only, QPoint()))
check(Shown.entries == [at("Twice/B/only here.bin")] and lines[0].startswith("Use B's version") and lines[2].startswith("Delete this file everywhere: A doesn't have it") and
      has(lines, "Open", "Send to/Compress…"), f"Sync: what is to happen, and the file of the folder clicked {lines[:3]}")
lines = look(lambda: sync._menu(0, only, QPoint()))
check(not Shown.entries and has(lines, "Use B's version") and lacks(lines, "Open containing folder"), "...where it isn't: only what is to happen")
sync.window().close()

print("transfers and archives")
os.makedirs(at("Target"))
cmds.start_transfer([at("Photos/0.jpg"), at("Photos/2024")], at("Target"), move=False)
check(spin(lambda: ctx.transfer_log.transfers and not ctx.transfer_log.active() and os.path.exists(at("Target/2024/Rome.jpg"))), "(a copy)")
ctx.transfer_ui.show()
panel_t = ctx.transfer_ui.panel
panel_t.refresh()
row = panel_t.list.topLevelItem(0)
lines = look(lambda: panel_t.list.customContextMenuRequested.emit(panel_t.list.visualItemRect(row).center()))
check(sorted(Shown.entries) == [at("Target/0.jpg"), at("Target/2024")] and lines[0] == "Open destination" and lacks(lines, *TAKING),
      f"Transfers: what was copied, where it is now {Shown.entries} {lines[:2]}")
panel_t.table.selectAll()
lines = look(lambda: click_right(panel_t.table, panel_t.files.index(0, 1)))
check(at("Target/2024/Rome.jpg") in Shown.entries and has(lines, "Send to/Rename…", "Move to trash"), "...and file by file")

ctx.compress_ui.show([at("Photos/0.jpg"), at("Photos/1.jpg")])
pack = ctx.compress_ui.panel
lines = look(lambda: click_right(pack.items, pack.items.model().index(0, 0)))
check(Shown.entries == [at("Photos/0.jpg")] and lines[0] == "Take off the list" and lacks(lines, *TAKING), "Compress: what goes into an archive")
dialogs.ask_string = lambda *a, **k: "first.jpg"
look(lambda: click_right(pack.items, pack.items.model().index(0, 0)), "Rename")
check(spin(lambda: pack.sources == [at("Photos/first.jpg"), at("Photos/1.jpg")]) and pack.items.item(0).text() == "first.jpg",
      "...renamed there: it is the one that is packed")
look(lambda: click_right(pack.items, pack.items.model().index(0, 0)), "Take off the list")
check(pack.sources == [at("Photos/1.jpg")] and pack.items.count() == 1, "...taken off the list")
pack._go()
check(spin(lambda: ctx.compress_ui.records and not ctx.compress_ui.records[-1].running), "(an archive is made)")
pack.refresh()
lines = look(lambda: click_right(pack.list, pack.list.model().index(0, 0)))
check(len(Shown.entries) == 1 and Shown.entries[0].endswith(".zip") and has(lines, "Extract here", "Send to/Checksums…"), "...and the archive itself")

print("sending on")
sent = []
real = {name: getattr(cmds, name) for name in ("open_rename", "compress_selected", "open_checksums")}
for name in real:
    setattr(cmds, name, lambda paths, n=name: sent.append((n, sorted(paths))))
both = [file_row(at("Photos/1.jpg")), file_row(at("Notes/list.txt"))]
for label, name in (("Rename…", "open_rename"), ("Compress…", "compress_selected"), ("Checksums…", "open_checksums")):
    look(lambda: cmds.show_context_menu(usage, QPoint(), both), f"Send to/{label}")
check(sent == [(name, sorted(e.path for e in both)) for name in ("open_rename", "compress_selected", "open_checksums")],
      "Rename, Compress and Checksums get the list")
for name, fn in real.items():
    setattr(cmds, name, fn)

asked = []


def answer(_parent, _title, message, name, folder):
    asked.append(message)
    return "From everywhere", TOP


dialogs.ask_name_and_folder = answer
look(lambda: cmds.show_context_menu(usage, QPoint(), both), "Send to/New Pod…")
pod = at("From everywhere")
check(spin(lambda: os.path.isdir(pod) and len([n for n in os.listdir(pod) if not n.startswith(".")]) == 2) and
      all(os.path.exists(e.path) for e in both) and ctx.pods.is_pod(pod), f"a new Pod has links to files from two folders: {asked}")
check(spin(lambda: cmds.active_tab().path == pod), "...and is opened")
lines = look(lambda: cmds.show_context_menu(usage, QPoint(), [file_row(at("Photos/2.jpg"))]), "Send to/Pod “From everywhere”")
check(spin(lambda: len([n for n in os.listdir(pod) if not n.startswith(".")]) == 3), "...which can be sent more later")

QFileDialog.getExistingDirectory = staticmethod(lambda *_a, **_k: at("Target"))
look(lambda: cmds.show_context_menu(usage, QPoint(), [file_row(at("Photos/3.jpg"))]), "Send to/Copy to a folder…")
check(spin(lambda: os.path.exists(at("Target/3.jpg"))) and os.path.exists(at("Photos/3.jpg")), "copied to a folder")
look(lambda: cmds.show_context_menu(usage, QPoint(), [file_row(at("Notes/list.txt"))]), "Send to/Move to a folder…")
check(spin(lambda: os.path.exists(at("Target/list.txt")) and not os.path.exists(at("Notes/list.txt"))), "...or moved to one")

main.activateWindow()
tab = panel.open_tab(at("Photos"))
check(spin(lambda: tab.listing.total == 6), "(a folder again)")
tab.view.select_paths([at("Photos/1.jpg"), at("Photos/2.jpg")])
settle()
top = next(a.menu() for a in main.menuBar().actions() if a.text().replace("&", "") == "File")
sub = next(a.menu() for a in top.actions() if a.text() == "Send to")
sub.aboutToShow.emit()
check(has([t for t, _a in lines_of(sub)], "Rename…", "Compress…", "New Pod…", "Pod “From everywhere”"), "File → Send to: what is selected")
tab.view.select_paths([])
settle()
sub.aboutToShow.emit()
check([t for t, _a in lines_of(sub)] == ["Nothing is selected"], "...or nothing")

print("the keys of a tool in its own window")
done = []
for name in ("copy", "delete", "rename", "copy_path"):
    setattr(cmds, name, lambda *a, _n=name, **k: done.append((_n, sorted(e.name for e in cmds._selection()))))
win = search.window()
win.show()
win.activateWindow()
check(spin(lambda: app.activeWindow() is win, 3), "(Search is in front)")
search.view.setFocus()
search.run()
found = at("Target/list.txt")
check(spin(lambda: not search._running and any(e.path == found for e in search.listing.all_entries)), "(it has found something)")
search.view.select_paths([found])
check(spin(lambda: [e.path for e in search.selected_entries()] == [found], 2), "(one is selected)")
for key, mods, name in ((Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier, "copy"), (Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier, "delete"),
                        (Qt.Key.Key_F2, Qt.KeyboardModifier.NoModifier, "rename")):
    done.clear()
    QTest.keyClick(app.focusWidget() or search.view, key, mods)
    settle()
    check(done == [(name, [os.path.basename(found)])], f"{key.name}: {name}, of what is selected there {done}")
for name in ("copy", "delete", "rename", "copy_path"):
    delattr(cmds, name)

print("changed since")
before = usage.scan.root.size
cmds.delete([at("Photos/2024/Rome.jpg")])
check(spin(lambda: usage.scan.root.size < before - 80_000), "Disk usage: the totals follow")
cmds.open_checksums([at("Twice")])
sums = tool()
check(spin(lambda: sums.files is not None and not sums._scanning and all(r.digest for r in sums.files.rows)), "(Checksums)")
count = len(sums.files.rows)
cmds.delete([at("Twice/Old/copy of cv.pdf")])
check(spin(lambda: len(sums.files.rows) == count - 1) and "changed since" in sums.header.subtitle_label.text(),
      f"Checksums: it isn't on the list any more: {sums.header.subtitle_label.text()}")
check(spin(lambda: all(c.name != "copy of cv.pdf" for g in twice.files_result.groups for c in g.copies)),
      "Duplicates: nor among the copies")
left = group(60_000)
check([left.child(n).checkState(0) == Qt.CheckState.Checked for n in range(left.childCount())].count(True) == 1 and left.childCount() == 2,
      "...the other two are, and one of them is ticked")



def copies(text):
    """"a b c=b": three copies, of which c is a hard link to b."""
    return [dup.FileCopy(f"/x/{name}", "/x", name, 10, 0.0, f"/x/{of}" if of else "") for name, _, of in (t.partition("=") for t in text.split())]


def left_of(text, *gone):
    found = dup.FilesResult([dup.FileGroup(10, b"", copies(text))], dup.FilesProgress())
    found.forget({f"/x/{name}" for name in gone})
    return " ".join(c.name + (f"={c.link_of[3:]}" if c.link_of else "") for g in found.groups for c in g.copies)


check(left_of("a b c", "b") == "a c" and left_of("a b", "b") == "", "Duplicates: a group ends when there is only one left")
check(left_of("a b=a c=a d", "a") == "b c=b d" and left_of("a b=a c=a", "a") == "" and left_of("a b=a c d=c", "a", "c") == "b d",
      "...a hard link takes the place of the file it was of")

print("many files")
many = [file_row(f"/somewhere/{n % 50}/file {n}.txt", n % 50 == 0) for n in range(50_000)]
start = time.perf_counter()
menu = make(ctx, tab, many)
took = time.perf_counter() - start
check(took < 2.0, f"the menu of 50,000 files opens in {took * 1000:.0f} ms")

main.close()
settle(0.1)
print("\nMENU TESTS PASSED")
sys.stdout.flush()
os._exit(0)
