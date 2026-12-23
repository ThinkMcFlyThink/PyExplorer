"""
Tests for the plan every tool shares: core/changes.py, services/plan.py and plan_undo.py, ui/plan/.

    python tests/test_plans.py

1. One set of words for what happens to a file; the colours can be read in every theme.
2. A plan is in the order it can be done in, says what it expects to find, and which folders will look different.
3. The list: in folders or not, what each folder comes to, only one kind of change, sorted, thousands of rows (a thread
   puts them in order, the list stays as it is until then), ticks, what is selected.
4. The dialog: the last thing asked for is what is shown, and Run is on only when there is something to run.
5. Undone from History: a merge and an extraction are as if they hadn't been; what was changed since is left alone.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import zipfile
from collections import Counter
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-plans-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-plans-share-")       # (a trash of its own)

from PySide6.QtCore import QEvent, QModelIndex, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.changes import DECIDE, DELETE, KINDS, NEW, OVERWRITE, RENAME, SKIP, in_words, kind_of  # noqa: E402
from explorer.services import archives, trash  # noqa: E402
from explorer.services import duplicates as dup  # noqa: E402
from explorer.services import extracting as ex  # noqa: E402
from explorer.services.merging import MergePlan  # noqa: E402
from explorer.services.old_versions import OldVersions  # noqa: E402
from explorer.services.plan import OwnToken, PlanMaker  # noqa: E402
from explorer.ui.plan.dialog import PlanDialog  # noqa: E402
from explorer.ui.plan.look import kind_colours  # noqa: E402
from explorer.ui.plan.view import NAME, SIZE, WHAT, WHERE, Line, PlanView  # noqa: E402
from explorer.ui.themes import PALETTES, contrast  # noqa: E402

app = QApplication([])
ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()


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


def write(path, text, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    if mtime:
        os.utime(path, (mtime, mtime))


def tree(top):
    """{the way to it: what is in it, and its date}; folders end with a stroke."""
    out = {}
    for folder, folders, files in os.walk(top):
        for name in folders:
            out[os.path.relpath(os.path.join(folder, name), top) + "/"] = None
        for name in files:
            path = os.path.join(folder, name)
            with open(path) as fh:
                out[os.path.relpath(path, top)] = (fh.read(), round(os.stat(path).st_mtime))
    return out


print("the words, and their colours")
check(list(KINDS) == [NEW, OVERWRITE, RENAME, DELETE, DECIDE, SKIP] and len({k.word for k in KINDS.values()}) ==
      len({k.mark for k in KINDS.values()}) == len({k.colour for k in KINDS.values()}) == 6, "six kinds, each with its own word, mark and colour")
F = tm.FileItem
half = F("a", "b", "b", 9, state=tm.FAILED)
half.done = 4
said = [kind_of(f) for f in (F("a", "b", "b", 1), F("a", "b", "b", 1, replace=True), F("a", "b", "b", 1, action="rename"),
                             F("a", "", "a", 1, action="remove"), F("", "d", "d", 0, True, "mkdir"), F("d", "", "d", 0, True, "mkdir"),
                             F("a", "b", "b", 1, state=tm.SKIPPED), half)]
check(said == [NEW, OVERWRITE, RENAME, DELETE, NEW, DELETE, SKIP, NEW], f"what a file of a transfer is called {said}")
check(in_words({NEW: 1234, DELETE: 2, SKIP: 1}) == "1,234 new, 2 delete" and in_words(Counter()) == "nothing to change" and
      in_words({SKIP: 1}, (NEW, SKIP)) == "1 skip", "in words")
faint = [(theme, kind) for theme, pal in PALETTES.items() for kind in KINDS
         if contrast(kind_colours(pal)[kind + "_ink"], kind_colours(pal)[kind]) < 4.5 or
         contrast(kind_colours(pal)[kind + "_line"], pal["bg"]) < 3.0]
check(not faint, f"in all {len(PALETTES)} themes the words can be read on the colour of their row {faint[:4]}")
pal = dict(PALETTES["dracula"])
check(kind_colours(pal) is kind_colours(pal) and kind_colours(pal, "#ffffff") is not kind_colours(pal) and
      kind_colours(dict(pal, accent="#ff0000"))[NEW] != kind_colours(pal)[NEW], "worked out once for a theme, anew for another")

print("the order of a plan")
at = SimpleNamespace(path="/a/x", size=5, mtime=50.0)
other = SimpleNamespace(path="/b/x", size=6, mtime=60.0)
maker = PlanMaker("old")
maker.remove("/b", "/b/late", "late", other)
maker.copy("/b", "/a", at, "/b/sub/x", "sub/x")
maker.copy("/b", "/a", at, "/b/x", "x", other)
maker.copy("/a", "/c", other, "/a/y", "y")
maker.rename("/b", SimpleNamespace(path="/b/m/one", size=1, mtime=10.0), "/b/n/one", "n/one")
maker.make_folder("/b", "/b/sub", "sub")
maker.remove_emptied("/b", "/b/m", "m")
maker.remove("/", "/z", "z", is_dir=True)
plan = maker.plan(about={"by": "a test"})
check([(kind_of(f), f.rel) for f in plan.files()] ==
      [(NEW, "sub"), (RENAME, "n/one"), (NEW, "sub/x"), (OVERWRITE, "x"), (NEW, "y"), (DELETE, "late"), (DELETE, "m"), (DELETE, "z")],
      f"folders, what is renamed, what is copied - and all that goes comes last {[f.rel for f in plan.files()]}")
check([(leg.dest, leg.sources) for leg in plan.legs] == [("/b", ["/a"]), ("/a", ["/c"])] and plan.old == "old" and plan.about == {"by": "a test"},
      "one part for each folder it goes to, each source named once")
expects = {f.rel: (f.expect, f.replace, f.exact) for f in plan.files()}
check(expects["x"] == ((6, 60.0), True, True) and expects["sub/x"] == (None, False, True) and expects["n/one"][0] == (1, 10.0) and
      expects["late"][0] == (6, 60.0) and expects["z"][0] is None, "each says what it expects to find where it goes")
check(plan.changed == ["/", "/a", "/b", "/b/m", "/b/n", "/b/sub"], f"the folders that will look different {plan.changed}")
asked = []
token = OwnToken(SimpleNamespace(checkpoint=asked.append), "the transfer")
token.check()
check(token.cancelled is False and asked == ["the transfer"] * 2, "work of a tool's own waits and stops where the engine says so")

print("the list")
KIND_AT = (NEW, OVERWRITE, RENAME, DELETE, SKIP)


class Row(SimpleNamespace):
    """What a tool may have for a row: anything."""


def line_of(row) -> Line:
    return Line(row.kind, row.name, row.folder, size=row.size, is_dir=row.is_dir, to=getattr(row, "to", ""), why=getattr(row, "why", ""),
                bad=getattr(row, "bad", False), count=getattr(row, "count", 1))


def r(kind, way, size=None, is_dir=False, **more):
    folder, _, name = way.rpartition("/")
    return Row(kind=kind, name=name, folder=folder, size=size, is_dir=is_dir, **more)


def cells(view, column=NAME, parent=QModelIndex()):
    model = view.model
    return [model.index(n, column, parent).data() for n in range(model.rowCount(parent))]


def at_way(view, *names):
    index = QModelIndex()
    for name in names:
        index = view.model.index(cells(view, NAME, index).index(name), 0, index)
    return index


view = PlanView(ctx, "test", KIND_AT, line_of, tree=True)
view.resize(900, 500)
view.show()
rows = [r(NEW, "b/file10.txt", 100), r(NEW, "b/file9.txt", 50), r(OVERWRITE, "b/deep/er/x.txt", 7), r("", "same.txt", 5), r(SKIP, "a.txt", 5, why="It is there"),
        r(DELETE, "gone", is_dir=True, count=4), r(NEW, "c", is_dir=True), r(NEW, "c/in.txt", 1), r(DELETE, "b/deep/old.txt", 1000)]
view.show_plan(view.arranged([("", rows)]))
check(cells(view) == ["b", "c", "gone", "a.txt", "same.txt"] and cells(view, NAME, at_way(view, "b")) == ["deep", "file9.txt", "file10.txt"],
      f"in their folders, folders first, by name {cells(view)}")
check(cells(view, WHAT) == ["2 new, 1 overwrite, 1 delete", "+ New · 1 new", "✕ Delete", "↷ Skip: it is there", ""],
      f"what happens to each, and what a folder comes to {cells(view, WHAT)}")
check(view.counts == {NEW: 3, OVERWRITE: 1, DELETE: 5, SKIP: 1} and view.to_copy == 158 and view.model.plan.many == 12,
      f"a folder that goes counts for what is in it; what is deleted isn't copied {dict(view.counts)}, {view.to_copy}")
check(view.filter.buttons["all"].text() == "All 10" and view.filter.buttons[DELETE].text() == "✕ Delete 5" and
      not view.filter.buttons[RENAME].isEnabled(), "counted on the buttons, a kind there is none of can't be chosen")
check(view.list.isExpanded(at_way(view, "b", "deep", "er")), "a folder with something in it that is overwritten is open")
view.filter.buttons[DELETE].click()
check(cells(view) == ["b", "gone"] and cells(view, NAME, at_way(view, "b", "deep")) == ["old.txt"] and view.filter.current == DELETE,
      "only what is deleted, in its folders")
view.show_plan(view.arranged([("", rows[:2])]))
check(cells(view) == ["b"] and view.filter.current == "all" and view.model.how.only == "all", "none of them left in the next plan: all are shown again")
view.show_plan(view.arranged([("First", rows[:2]), ("Then", rows[5:6])]))
check(cells(view) == ["First", "Then"] and cells(view, NAME, at_way(view, "First")) == ["b"] and view.list.isExpanded(at_way(view, "First")),
      "in parts with titles, in the order they are given")
view.show_plan(view.arranged([("", rows)]))
view.list.setCurrentIndex(at_way(view, "gone"))
check([row.name for row in view.selected()] == ["gone"], "a folder something happens to is a row like any other")
view.list.setCurrentIndex(at_way(view, "b"))
check(view.selected() == [], "...one that only holds others isn't")

print("  ...thousands")
many = [r(KIND_AT[n % 5], f"file{n}.txt", (n * 7919) % 10_007) for n in range(9000)]
flat = PlanView(ctx, "test-flat", KIND_AT, line_of, ticks=(lambda row: getattr(row, "on", False), lambda row, on: setattr(row, "on", on)))
flat.resize(900, 500)
flat.show()
check(not flat.list.isColumnHidden(WHERE) and view.list.isColumnHidden(WHERE), "without folders: a column says where each of them is")
flat.show_plan(flat.arranged([("", many)]))
check(cells(flat)[:3] == ["file0.txt", "file1.txt", "file2.txt"] and len(cells(flat)) == 9000, "in the order they were given")
flat.list.sortByColumn(SIZE, Qt.SortOrder.DescendingOrder)
check(cells(flat)[0] == "file0.txt", "sorted by size: a thread does it, the list stays as it is until then")
check(spin(lambda: cells(flat)[0] != "file0.txt") and [row.size for row in flat.model.top.shown] == sorted((row.size for row in many), reverse=True),
      "...the largest first")
flat.filter.buttons[RENAME].click()
flat.filter.buttons[DELETE].click()
check(spin(lambda: len(flat.model.top.shown) == 1800) and {row.kind for row in flat.model.top.shown} == {DELETE}, "one kind, then another: the last one counts")
settled = [row.size for row in flat.model.top.shown]
spin(timeout=0.2)
check({row.kind for row in flat.model.top.shown} == {DELETE} and settled == sorted(settled, reverse=True), "...and stays, sorted as before")
check(len(flat.model.plan.inside) == 9000 and flat.model.plan.inside == many, "the plan itself keeps its order")
flat.filter.buttons["all"].click()
flat.list.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
spin(lambda: len(flat.model.top.shown) == 9000 and flat.model._picking is None)
flat.list.selectRow(4)
heard = []
flat.ticked.connect(lambda: heard.append(1))
check(flat.model.setData(flat.model.index(4, 0), Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole) and many[4].on and
      flat.model.index(4, 0).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked and heard, "a row is ticked")
now = flat.model.top
flat.show_plan(flat.arranged([("", [r(row.kind, f"new-{row.name}", row.size) for row in many])]))
check(cells(flat)[4] == "new-file4.txt" and [i.row() for i in flat.list.selectionModel().selectedRows()] == [4] and flat.model.top is now,
      "as many rows with other names: what is selected stays selected")
flat.show_plan(flat.arranged([("", many[:4000])]))
check(len(cells(flat)) == 4000 and flat.model.top is not now, "fewer: another list")


print("the dialog")


class Dialog(PlanDialog):
    reasons = ""

    def why_not(self):
        return self.reasons


dlg = Dialog(None, ctx, "A test", "test", KIND_AT, line_of)
dlg.show()
dlg.activateWindow()
check(spin(lambda: dlg.view.list.hasFocus()), "it opens with the list ready for the arrow keys")
gates = [threading.Event(), threading.Event()]
then = []


def slow(n):
    gates[n].wait(10)
    return [("", [r(NEW, f"made-{n}.txt", 5)] * (n + 1))]


def answered():
    """No worker is busy with it any more, and what it said has arrived."""
    done = []
    ctx.runner.submit(lambda: None, pool="misc", on_done=lambda _r: done.append(1))
    return spin(lambda: bool(done))


dlg.work_out(lambda: slow(0), lambda: then.append(0))
dlg.work_out(lambda: slow(1), lambda: then.append(1))
check(dlg.bar.summary.text() == "Working it out…" and not dlg.bar.button.isEnabled(), "while it is worked out, Run is off")
gates[1].set()
check(spin(lambda: dlg.bar.button.isEnabled()) and dlg.view.counts[NEW] == 2 and then == [1], "the second one is there first")
gates[0].set()
spin(timeout=0.15)
check(answered() and dlg.view.counts[NEW] == 2 and then == [1] and cells(dlg.view) == ["made-1.txt"] * 2, "the first one, late: for nobody")
check(dlg.bar.button.text() == "Run 2 changes" and dlg.bar.summary.text() == "2 new · 10 B to copy", f"what it comes to: {dlg.bar.summary.text()}")
dlg.ask_to_be_sure("I mean it")
check(not dlg.sure.isHidden() and not dlg.bar.button.isEnabled(), "something to be sure about: Run waits for the tick")


def enter():
    app.sendEvent(dlg, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))


enter()
check(dlg.isVisible(), "Return does nothing then")
dlg.sure.setChecked(True)
check(dlg.bar.button.isEnabled(), "...ticked")
dlg.reasons = "Not today"
dlg.update_run()
check(not dlg.bar.button.isEnabled() and dlg.bar.summary.text().startswith("Not today · 2 new"), "a reason against it: said, and Run is off")
dlg.reasons = ""


def broken():
    raise OSError("The disk is gone")


dlg.work_out(broken)
check(spin(lambda: dlg.bar.summary.text() == "The disk is gone") and not dlg.bar.button.isEnabled(), "it can't be worked out: why")
dlg.update_run()
check(not dlg.bar.button.isEnabled(), "...and an old plan can't be run by a tick set now")
dlg.work_out(lambda: [("", [])])
check(spin(lambda: dlg.bar.summary.text() == "nothing to change") and not dlg.bar.button.isEnabled() and dlg.bar.button.text() == "Run", "nothing to change: nothing to run")
dlg.work_out(lambda: [("", rows)])
check(spin(lambda: dlg.bar.button.isEnabled()), "...")
QTest.mouseClick(dlg.view.filter.buttons[NEW], Qt.MouseButton.LeftButton)
check(cells(dlg.view) == ["b", "c"] and dlg.view.list.hasFocus() is False, "a filter is clicked")
enter()
check(not dlg.isVisible() and dlg.result() == dlg.DialogCode.Accepted, "Return still runs the plan")
late = threading.Event()
dlg = Dialog(None, ctx, "A test", "test", KIND_AT, line_of)
dlg.show()
dlg.work_out(lambda: (late.wait(10), [("", rows)])[1], lambda: then.append("late"))
dlg.reject()
late.set()
check(answered() and "late" not in then, "closed while it was worked out: nobody is told")


print("undone from History: a merge")
BASE = tempfile.mkdtemp(prefix="pyx-plans-files-")


def copies(top):
    """Two copies of a folder. The first is the older one, with files of its own; the third is a copy inside another folder."""
    a, b = os.path.join(top, "A", "Work"), os.path.join(top, "B", "Work")
    for i in range(12):
        write(os.path.join(a, f"same{i}.txt"), f"same {i}", 1_000_000 + i)
        write(os.path.join(b, f"same{i}.txt"), f"same {i}", 1_000_000 + i)
    write(os.path.join(a, "letter.txt"), "the old one", 1_000_000)
    write(os.path.join(b, "letter.txt"), "the newer letter", 2_000_000)
    write(os.path.join(b, "only", "here", "one.txt"), "one", 1_500_000)
    write(os.path.join(b, "only", "here", "two.txt"), "two", 1_500_001)
    write(os.path.join(a, "mine.txt"), "mine", 1_600_000)
    return a, b


def merged(top):
    a, b = copies(top)
    before = tree(top)
    mp = MergePlan.read([a, b])
    mp.check_contents()
    t = dup.carry_out(ctx.transfers, "merge", "a test", [a], mp.plan(0, "newest", old=OldVersions(ctx.vfs, copy=ctx.transfers.copy_to)), force=True)
    spin(lambda: not t.active, 15)
    spin(lambda: bool(ctx.history.records()) and ctx.history.records()[0].about.get("transfer") == t.id, 5)      # (not the one before)
    return a, b, before, t, ctx.history.records()[0]


def undo(record, indexes=None):
    done = []
    ctx.commands.undo_history([record.id], indexes, on_done=lambda: done.append(1))
    check(spin(lambda: bool(done), 15), "...")
    return {it.get("dst") or it.get("src"): it.get("undone", False) for it in record.items}


said = []
ctx.commands.status = lambda text, *more: said.append(text)
top = os.path.join(BASE, "one")
a, b, before, t, record = merged(top)
after = tree(top)
check(t.ok and not os.path.exists(b) and after["A/Work/letter.txt"][0] == "the newer letter" and "A/Work/only/here/two.txt" in after and
      after["A/Work/mine.txt"][0] == "mine", f"merged: one copy with everything in it {t.message}")
check(record.kind == "merge" and [it["act"] for it in record.items].count(NEW) == 4 and record.items[-1]["act"] == DELETE,
      f"History has each thing that was done {Counter(it['act'] for it in record.items)}")
undo(record)
now = tree(top)
check(now == before and record.undone, f"undone: both copies are as they were {sorted(set(now.items()) ^ set(before.items()))[:4]}")

print("  ...with changes made since")
top = os.path.join(BASE, "two")
a, b, before, t, record = merged(top)
write(os.path.join(a, "letter.txt"), "written on since", 3_000_000)
write(os.path.join(a, "only", "here", "three.txt"), "three")
said.clear()
state = undo(record)
now = tree(top)
check(now["A/Work/letter.txt"][0] == "written on since" and not state[os.path.join(a, "letter.txt")], "a file that was changed since is left as it is")
check(now["A/Work/only/here/three.txt"][0] == "three" and "A/Work/only/here/one.txt" not in now and not state[os.path.join(a, "only")],
      "a folder with something new in it stays, what was put there goes")
check({k: v for k, v in now.items() if k.startswith("B/")} == {k: v for k, v in before.items() if k.startswith("B/")},
      "the other copy is back all the same")
check(not record.undone and record.partly_undone and "could not be" in said[-1] and "changed since" in said[-1], f"it says so: {said[-1]}")
os.remove(os.path.join(a, "only", "here", "three.txt"))
state = undo(record)
check(not os.path.exists(os.path.join(a, "only")) and [k for k, done in state.items() if not done] == [os.path.join(a, "letter.txt")],
      "that is gone: asked again, only the letter is left")

print("  ...a part of it")
top = os.path.join(BASE, "three")
a, b, before, t, record = merged(top)
which = next(n for n, it in enumerate(record.items) if it["act"] == OVERWRITE)
undo(record, {record.id: [which]})
now = tree(top)
check(now["A/Work/letter.txt"] == before["A/Work/letter.txt"] and "A/Work/only/here/one.txt" in now and not os.path.exists(b),
      "one file: its old version is back, the rest stays merged")
check(any(item.origin == os.path.join(a, "letter.txt") for item in trash.items()), "...and the newer one is in the trash now, not lost")

print("an extraction")
here = os.path.join(BASE, "four")
write(os.path.join(here, "readme.txt"), "mine", 1_000_000)
pack = os.path.join(here, "pack.zip")
with zipfile.ZipFile(pack, "w") as z:
    for name, text in {"readme.txt": "theirs", "docs/a.txt": "a", "docs/deep/b.txt": "b", "docs/deep/c.txt": "c", "other/d.txt": "d"}.items():
        z.writestr(name, text)


def extracted():
    what = ex.plan_extract(archives.read_index(pack), here, policy=ex.REPLACE)
    t = ctx.archive_ops.run_extract(what)
    count = len(ctx.history.records())
    spin(lambda: not t.active, 15)
    spin(lambda: len(ctx.history.records()) > count or ctx.history.records()[0].kind == "extract", 5)
    spin(timeout=0.1)
    return t, ctx.history.records()[0]


write(os.path.join(here, "pack-list.txt"), "x")
puts = []
really_put, trash.put = trash.put, lambda path: (puts.append(path), really_put(path))[1]


def look():
    out = {}
    for folder, folders, names in os.walk(here):
        for name in names:
            if name != "pack.zip":
                with open(os.path.join(folder, name)) as fh:
                    out[os.path.relpath(os.path.join(folder, name), here)] = fh.read()
        for name in folders:
            out[os.path.relpath(os.path.join(folder, name), here) + "/"] = None
    return out


was = look()
t, record = extracted()
check(t.ok and record.kind == "extract" and look()["readme.txt"] == "theirs" and look()["docs/deep/c.txt"] == "c", f"extracted over what was there {t.message}")
puts.clear()
undo(record)
check(look() == {**was, "readme.txt": "theirs"} and record.undone, f"undone: what is new is gone again {look()}")
check([it["blocked"] for it in record.items if it.get("blocked")] == ["The old version wasn't kept"] and not record.pending(),
      "...the file it replaced wasn't kept, and History says so")
write(os.path.join(here, "readme.txt"), "mine", 1_000_000)
check(sorted(p for p in puts if "readme" not in p) == [os.path.join(here, "docs"), os.path.join(here, "other")], f"new folders went to the trash in one piece {puts}")
t, record = extracted()
write(os.path.join(here, "docs", "deep", "mine.txt"), "mine too")
write(os.path.join(here, "other", "d.txt"), "d, and more")
puts.clear()
state = undo(record)
check(look() == {**was, "readme.txt": "theirs", "docs/": None, "docs/deep/": None, "docs/deep/mine.txt": "mine too", "other/": None, "other/d.txt": "d, and more"},
      f"with something added and something changed: only those stay, with their folders {look()}")
check(sorted(os.path.relpath(k, here) for k, done in state.items() if not done) == ["docs", "docs/deep", "other", "other/d.txt", "readme.txt"],
      "...and can still be undone later")
trash.put = really_put

print("\nAll plan tests passed.")
sys.stdout.flush()
os._exit(0)
