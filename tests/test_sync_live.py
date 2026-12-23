"""
Tests for a sync while it runs, and for what is on show when it has ended (ui/sync/live.py, foot.py, tab.py).

    python tests/test_sync_live.py

1. The numbers of a Run, which only ever adds what is new, against the same counted from nothing each time.
2. What a row says of a file that waits, is copied, checked, done, failed, or wasn't deleted this time.
3. The real thing, the copying held at places: the bar in the row, "To go" getting shorter, pause, a window
   that is closed and opened again, Transfers only when it has to, cancel and continue, undo.
"""
from __future__ import annotations

import os
import random
import shutil
import sys
import tempfile
import threading
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = cfg = tempfile.mkdtemp(prefix="pyx-live-")
os.environ["XDG_DATA_HOME"] = os.path.join(cfg, "data")       # (a trash of its own)

from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.changes import DELETE, NEW  # noqa: E402
from explorer.core.connections import Connections  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.services import old_versions  # noqa: E402
from explorer.services.lineup import Side  # noqa: E402
from explorer.services.old_versions import OldVersions  # noqa: E402
from explorer.services.sync.compare import read  # noqa: E402
from explorer.services.sync.memory import Memories  # noqa: E402
from explorer.services.sync.model import SyncSetup  # noqa: E402
from explorer.services.sync.work import Work  # noqa: E402
from explorer.ui.sync import live, look  # noqa: E402
from explorer.ui.sync.live import DONE, EVERYTHING, FAILED, LEVEL, TO_GO, Run  # noqa: E402
from explorer.vfs.registry import VfsRegistry  # noqa: E402
from explorer.vfs.sftp import CredentialsProvider  # noqa: E402

vfs = VfsRegistry(Connections(JsonStore(os.path.join(cfg, "c.json"))), CredentialsProvider())
memories = Memories(os.path.join(cfg, "sync"))
T0 = 1_750_000_000
rng = random.Random(7)


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def stop(*what):
    """A check failed: the end, also of a copy that is held just now."""
    traceback.print_exception(*what)
    sys.stderr.flush()
    os._exit(1)


sys.excepthook = stop


class Folders:
    """Folders of its own to synchronise: A, B (and C)."""

    def __init__(self, n=2, **setup):
        self.top = tempfile.mkdtemp(prefix="pyx-live-")
        self.roots = [os.path.join(self.top, letter, "Work") for letter in "ABC"[:n]]
        for root in self.roots:
            os.makedirs(root)
        self.setup = SyncSetup(list(self.roots), **setup)

    def path(self, where):                                   # "A/docs/x.txt"
        return os.path.join(self.roots["ABC".index(where[0])], *where.split("/")[1:])

    def put(self, where, data=b"x", when=T0):
        path = self.path(where)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
        os.utime(path, (when, when))
        return path

    def everywhere(self, rel, data=b"x", when=T0):
        for letter in "ABC"[:len(self.roots)]:
            self.put(f"{letter}/{rel}", data, when)

    def has(self, where):
        return os.path.lexists(self.path(where))

    def work(self, old=old_versions.NOWHERE):
        found = read(self.setup, [Side(vfs.resolve(r), r) for r in self.roots], memories)
        return Work(found, OldVersions(vfs, old, "", None), memories)


def started(work, verify=True):
    """A Run of ``work`` whose files are moved along by hand."""
    run = Run(work)
    t = run.transfer = tm.Transfer("sync", ["A", "B"], "", verify=verify, title="A ⇄ B")
    t.state = tm.RUNNING
    plan = run.make(t)
    t.files = plan.files()
    plan.listed(t.files)
    t.total_bytes = sum(f.size for f in t.files if f.action == "file")
    return run


NUMBERS = ("change", "gone", "done", "failed", "held", "busy", "bytes", "copied", "checked")


def counted_anew(run):
    """{folder: what its Sums and its counts should be}, from the states of the files alone."""
    n, verify, out = run.found.count, run.transfer.verify, {}
    count = done = failed = 0
    for line in [run.top, *run.order]:
        if line.is_dir:
            out[line.rel] = [[dict.fromkeys(NUMBERS, 0) for _ in range(n)], 0, 0, 0]
    for line in run.order:
        if not line.counted:
            continue
        count += 1
        levels = [None if f is None else LEVEL[f.state] for f in line.files]
        there = [level for level in levels if level is not None]
        over = all(level >= live.ARRIVED for level in there)
        outcome = "" if not over else FAILED if live.LOST in there else "" if live.HELD in there else DONE
        done += outcome == DONE
        failed += outcome == FAILED
        up = line.up
        while up is not None:
            sums, *_rest = mine = out[up.rel]
            mine[1] += not outcome
            mine[2] += outcome == DONE
            mine[3] += outcome == FAILED
            for i, (f, level) in enumerate(zip(line.files, levels)):
                if f is None:
                    continue
                total, size = sums[i], f.size if f.action == "file" else 0
                total["gone" if line.acts[i] == DELETE else "change"] += 1
                total["done"] += level == live.ARRIVED
                total["failed"] += level == live.LOST
                total["held"] += level == live.HELD
                total["busy"] += level in (live.COPYING, live.CHECKING)
                total["bytes"] += size
                total["copied"] += size if level in (live.CHECKING, live.ARRIVED) else 0
                total["checked"] += size if level == live.ARRIVED and verify else 0
            up = up.up
    return out, (count, done, failed)


def as_counted(run):
    return {line.rel: [[{k: getattr(s, k) for k in NUMBERS} for s in line.sums], line.todo, line.done, line.failed]
            for line in [run.top, *run.order] if line.is_dir}, (run.count, run.done, run.failed)


# ======================================================================
print("the numbers")
p = Folders(3)
for n in range(12):
    p.everywhere(f"kept/{n}.txt", str(n))
p.everywhere("gone/one/a.txt")
p.everywhere("gone/one/b.txt")
p.everywhere("gone/two/c.txt")
p.everywhere("old name.txt", "renamed, not copied")
p.work().plan()
first = p.work()
first._note_down({})                                         # (all is the same: that is remembered)
first._remember()
shutil.rmtree(p.path("A/gone"))
os.rename(p.path("B/old name.txt"), p.path("B/new name.txt"))
for n in range(30):
    p.put(f"{'ABC'[n % 3]}/{'kept/' if n % 2 else 'new/deep/'}n{n}.bin", b"y" * (n * 10), T0 + 100)
os.makedirs(p.path("C/empty"))
os.remove(p.path("C/kept/3.txt"))
p.put("B/kept/4.txt", "newer", T0 + 500)
work = p.work()
run = started(work)
everything = run.rows(EVERYTHING, ())
listed = look.Compared(work.found).rows(look.CHANGES, ())
check([line.rel for line in everything] == [item.rel for item in listed] and run.count == sum(1 for i in listed if i.counted),
      f"the rows of a sync are those of the comparison: {len(everything)}, {run.count} of them count")
check(as_counted(run) == counted_anew(run), "before it starts: what is to be done in each folder")
NEXT = {"file": {tm.PENDING: [tm.COPYING], tm.COPYING: [tm.VERIFYING, tm.VERIFYING, tm.FAILED], tm.VERIFYING: [tm.VERIFIED, tm.VERIFIED, tm.VERIFY_FAILED]},
        "rename": {tm.PENDING: [tm.COPYING], tm.COPYING: [tm.MOVED, tm.FAILED]}, "mkdir": {tm.PENDING: [tm.VERIFIED]},
        "remove": {tm.PENDING: [tm.REMOVED, tm.REMOVED, tm.SKIPPED, tm.FAILED]}}
wrong, steps = [], 0
files = run.transfer.files
going = list(files)
while going:
    for f in rng.sample(going, min(len(going), rng.randint(1, 4))):
        f.state = rng.choice(NEXT[f.action][f.state])
        if f.state in tm.FINAL:
            going.remove(f)
    run.look()
    steps += 1
    if as_counted(run) != counted_anew(run):
        wrong.append(steps)
check(not wrong and steps > 30, f"after each of {steps} steps they are the same as counted from nothing {wrong[:5]}")
left = {line.rel for line in run.rows(TO_GO, ()) if line.counted}
time.sleep(live.LINGER + 0.05)
parts = [{line.rel for line in run.rows(show, ()) if line.counted} for show in (TO_GO, DONE, FAILED)]
check(sorted(rel for part in parts for rel in part) == sorted(line.rel for line in run.order if line.counted) and
      [len(part) for part in parts] == [run.to_go, run.done, run.failed] and all(parts),
      f"every file is on one of the lists: to go, done, failed {[len(part) for part in parts]}")
check(len(left) > len(parts[0]) and run.has_gone() and not run.lingering, "what is finished stays in \"To go\" for a moment, and is gone then")
closed = run.rows(EVERYTHING, {"kept"})
check([line.rel for line in closed if line.rel.startswith("kept")] == ["kept"] and len(closed) < len(everything), "a folder can be closed")

run = started(p.work())
for f in run.transfer.files[:7]:
    f.state = tm.COPYING
run.look()
run.transfer.finish(tm.CANCELLED)
run.look()
check(as_counted(run) == counted_anew(run) and run.top.sums[0].busy == 0 and run.to_go == run.count, "cancelled in the middle: none of it is done")

# ======================================================================
print("what the rows say")
p = Folders()
p.everywhere("docs/gone.txt")
p.everywhere("docs/old.txt", "old", T0)
work = p.work()
work._note_down({})
work._remember()
p.remove = os.remove
os.remove(p.path("A/docs/gone.txt"))
p.put("A/docs/old.txt", "newer", T0 + 1000)
p.put("A/docs/film.mov", b"f" * 1000, T0 + 1000)
run = started(p.work(old=old_versions.TRASH))
line = {each.rel: each for each in run.order}
film, old, gone, docs = (line[rel] for rel in ("docs/film.mov", "docs/old.txt", "docs/gone.txt", "docs"))
f = film.files[1]
check(film.files[0] is None and run.cell(film, 1).fill == NEW and run.cell(film, 1).italic and run.cell(film, 0).mark == look.USED and
      run.between(film, 0).sign == "→", "a file that waits looks as it was compared")
check(run.cell(docs, 1).about == "2 to change, 1 to delete" and run.cell(docs, 0).about == "", "the folder says what is to be done in it")
f.state, f.done = tm.COPYING, 430
run.look()
cell, between = run.cell(film, 1), run.between(film, 0)
check(cell.when == "Copying 43 %" and cell.says and cell.done == (0.43, 0.0) and between.sign == "›››" and between.moving and between.ink == "accent",
      f"copied: how far, and the arrow moves {cell.when}")
check(run.cell(docs, 1).busy == (430 / 1005, 0.0) and run.front is film, "...its folder has a line that long at the bottom")
f.done = 1000
check(run.cell(film, 1).when == "Writing…", "all of it is read: it is written to the disk")
f.state, f.done = tm.VERIFYING, 610
run.look()
cell, between = run.cell(film, 1), run.between(film, 0)
check(cell.when == "Checking 61 %" and cell.done == (1.0, 0.61) and between.ink == "ok" and between.moving, "checked: green over it")
check(run.cell(docs, 1).busy == (1000 / 1005, 610 / 1005), "...the folder's line too")
f.state = tm.VERIFIED
run.look()
cell = run.cell(film, 1)
check(cell.mark == "✓" and cell.mark_ink == "ok" and not cell.fill and not cell.says and not cell.italic and run.cell(film, 0).mark == "" and
      not run.cell(film, 0).bold and run.between(film, 0).sign == "=", "done: a tick, no tint, and \"=\" between them")
check(run.cell(docs, 1).about == "1 of 3 done" and run.count == 3 and run.done == 1, "the folder counts it")
f = old.files[1]
f.state, f.error = tm.FAILED, "No permission"
run.look()
cell = run.cell(old, 1)
check(cell.mark == "✗" and cell.fill == "bad" and cell.when == "No permission" and run.between(old, 0).ink == "bad_line", "failed: red, and why")
check("No permission" in run.tip(old, 1), "...the whole of it in the tooltip")
f = gone.files[1]
n = run.transfer.files.index(f)
run.transfer.at = n
run.look()
check(run.cell(gone, 1).when.endswith("…") and run.between(gone, 0).moving, f"what is deleted just now says so: {run.cell(gone, 1).when}")
f.state = tm.SKIPPED
run.look()
cell = run.cell(gone, 1)
check(cell.mark == "↷" and cell.when == "Not deleted this time" and cell.ink == "held" and not cell.struck and run.to_go == 1, "a deletion that was held back: still to go")
check(run.cell(docs, 1).about == "1 done, 1 failed" and run.cell(docs, 1).about_ink == "bad_line", "the folder says that something failed")
run.transfer.finish(tm.DONE)
run.over = True
check(run.headline() == ("✗ 1 file failed", "bad_line") and run.now() == "1 copied (0 B). “old.txt” failed, so nothing was deleted.",
      f"how it went: {run.headline()[0]} {run.now()}")
again = started(p.work())
for f in again.transfer.files:
    f.state = tm.REMOVED if f.action == "remove" else tm.VERIFIED
again.look()
cell = again.cell({each.rel: each for each in again.order}["docs/gone.txt"], 1)
check(cell.struck and cell.when == "Deleted" and cell.mark == "✓" and cell.name_ink == "dim", "deleted: struck through, and where it is now")

# ======================================================================
print("in the interface")
from PySide6.QtCore import QEvent, QObject, QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QAbstractSlider, QApplication, QDialog, QWidget  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.services import transfer_engine as te  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.sync import tab as sync_tab  # noqa: E402
from explorer.ui.sync.review import ReviewDialog  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1400, 860)
main.show()
ctx.settings.set("transfers.verify", True)
ctx.settings.set("transfers.popup", "always")                # (the strictest: Transfers shows itself for every copy)
bin_dir = tempfile.mkdtemp(prefix="pyx-live-bin-")
trashed = {}


def to_bin(path):
    trashed[path] = os.path.join(bin_dir, f"{len(trashed)}-{os.path.basename(path)}")
    shutil.move(path, trashed[path])


te.SMALL, te.CHUNK = 200_000, 100_000                        # (a file of 1 MB is a big one here, copied in ten steps)


class Gate:
    """Holds the copying where a big file is as far as asked for."""

    def __init__(self):
        self.at, self.reached, self.go = None, threading.Event(), threading.Event()

    def hold(self, state, part, name=""):
        self.at = (state, part, name)
        self.reached.clear()
        before, self.go = self.go, threading.Event()
        before.set()

    def open(self):
        self.at = None
        self.go.set()

    def pass_through(self, t):
        f = next((f for f in t.files if f.state in (tm.COPYING, tm.VERIFYING) and f.done), None)
        if f is not None and self.at is not None and f.state == self.at[0] and f.part >= self.at[1] and f.rel.endswith(self.at[2]):
            self.at, go = None, self.go
            self.reached.set()
            go.wait(20)


gate = Gate()
count = te.TransferEngine.count


def counted(self, t, done, total=0, checked=0):
    count(self, t, done, total, checked)
    gate.pass_through(t)


te.TransferEngine.count = counted


def spin(cond=lambda: False, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.003)
    app.processEvents()
    return cond()


def settle(seconds=0.3):
    spin(timeout=seconds)


def the_tab():
    return next((t for t in ctx.commands.all_tabs() if getattr(t, "KIND", "") == "sync"), None)


def compared(folders):
    ctx.commands.open_sync(list(folders.roots))
    tab = the_tab()
    spin(lambda: tab.found is not None and not tab._scanning)
    return tab


def places(tab, whole=True):
    """Where everything outside the lists is. (Not ``whole``: without what is in the two places that show something else
    while a sync runs, the filter and the foot.)"""
    out = {}

    def walk(w, path):
        for n, child in enumerate(w.children()):
            if isinstance(child, QWidget) and child.isVisible() and child is not tab.idle:
                key = f"{path}/{n}:{child.objectName() or type(child).__name__}"
                out[key] = QRect(child.mapTo(tab, QPoint(0, 0)), child.size())
                if whole or child not in (tab.filters, tab.bottom):
                    walk(child, key)
    for part in (tab.header, tab.filters.parentWidget(), tab.sides.splitter, tab.bottom):
        if whole or part is not tab.bottom:
            walk(part, type(part).__name__)
        out[type(part).__name__] = QRect(part.mapTo(tab, QPoint(0, 0)), part.size())
    return out


def moved(a, b):
    return [f"{key}: {a[key]} -> {b[key]}" for key in a if key in b and a[key] != b[key]]


def row(tab, rel):
    return next((n for n, line in enumerate(tab.sides.rows.items) if line.rel == rel), -1)


def cell(tab, rel, i):
    return tab.sides.rows.list.cell(tab.sides.rows.items[row(tab, rel)], i)


MB = b"0123456789abcdef" * 62_500
p = Folders()
p.everywhere("docs/a.txt", "a")
p.everywhere("docs/b.txt", "b")
p.everywhere("docs/gone.txt", "gone")
tab = compared(p)
tab.synchronise()
check(spin(lambda: not tab._running) and tab.foot.headline.text() == "✓ The folders are the same" and tab.sides.rows.items == [] and
      tab.idle.isVisible() and tab.idle_label.text() == "Nothing had to be done: the folders are the same",
      f"nothing to do: it says so {tab.foot.headline.text()} {tab.idle_label.text()}")
p.put("A/docs/a.txt", "changed", T0 + 100)
os.remove(p.path("B/docs/gone.txt"))
p.put("A/films/one.mov", MB, T0 + 100)
p.put("B/films/two.mov", MB + b"2", T0 + 100)
for n in range(20):
    p.put(f"A/many/{n:02}.txt", str(n), T0 + 100)
tab.start()
check(tab.run is None and spin(lambda: tab.found is not None and not tab._scanning) and tab.bottom.currentIndex() == 0, "compared again: the figures are back")
settle()
before = places(tab, whole=False)
gate.hold(tm.COPYING, 0.5)
t = tab.synchronise()
check(gate.reached.wait(15) and spin(lambda: tab.sides.rows.list is tab.run and tab.run.front is not None), "it runs, and is held in the middle of a big file")
settle()
big = tab.run.front.rel
to = 1 if big == "films/one.mov" else 0
shown = cell(tab, big, to)
check(shown.when.startswith("Copying 5") and 0.5 <= shown.done[0] < 0.7 and tab.sides.panes[to].view.model().index(row(tab, big), 2).data() == shown.when,
      f"its row says how far it is: {shown.when}")
check(tab.run_filter.current == EVERYTHING and [b.text() for b in tab.run_filter.buttons.values()][:1] == ["Everything 24"] and
      len([1 for line in tab.sides.rows.items if line.counted]) == 24 and tab.run_filter.buttons[FAILED].isHidden(),
      f"everything is on show {[b.text() for b in tab.run_filter.buttons.values()]}")
check(tab.title.endswith("Work (A) ⇄ Work (B)") and "%" in tab.title and 0 < tab.progress < 1 and "%" in tab.window().windowTitle(), f"the title says how far it is: {tab.title}")
check(tab.foot.headline.text() == "Synchronising" and "of 24 files" in tab.foot.figures.text() and big.split("/")[1] in tab.foot.now.text(),
      f"the foot: {tab.foot.figures.text()} · {tab.foot.now.text()}")
check(ctx.transfer_ui.window is None or not ctx.transfer_ui.window.isVisible(), "Transfers doesn't show itself: it is all here")
check(not moved(before, places(tab, whole=False)), f"nothing has moved {moved(before, places(tab, whole=False))[:3]}")
before = places(tab)
said = []
ctx.commands.status = lambda text, level="info": said.append(text)
tab.set_folder(0, cfg)
check(tab.setup.folders == p.roots and "being synchronised" in said[-1], "the folders stay what they are while it runs")
check(not any(w.isEnabled() for w in (tab.modes, tab.rule, tab.compare_by, tab.leave_out_btn, tab.rescan_btn)), "...and how it is done")
gate.hold(tm.VERIFYING, 0.3)
check(gate.reached.wait(15) and spin(lambda: tab.sides.rows.list.cell(tab.run.front, to).when.startswith("Checking") if tab.run.front else False),
      "then it is checked")
settle()
check(cell(tab, big, to).done[0] == 1.0 and cell(tab, big, to).done[1] >= 0.3 and tab.foot.bar.copied > tab.foot.bar.checked > 0, "...both layers of the bar show it")
tab.foot.step_btn.click()
gate.open()
settle()
check(t.state == tm.PAUSED and tab.foot.headline.text() == "Paused" and tab.foot.step_btn.text() == "Resume" and tab.foot.time.text() == "", "paused")


class Paints(QObject):
    """How often the lists are painted."""

    def eventFilter(self, _w, event):
        self.n += event.type() == QEvent.Type.Paint
        return False


paints = Paints()
paints.n = 0
for pane in tab.sides.panes:
    pane.view.viewport().installEventFilter(paints)
at = t.checked_bytes
settle(0.5)
check(t.checked_bytes == at and not moved(before, places(tab)), f"...nothing goes on, and nothing has moved {moved(before, places(tab))[:3]}")
check(paints.n == 0, f"...and nothing is painted for nothing {paints.n}")
tab.run_filter.buttons[TO_GO].click()
settle(live.LINGER + 0.2)
rels = [line.rel for line in tab.sides.rows.items if line.counted]
check(big in rels and len(rels) == tab.run.to_go == 24, f"To go: {len(rels)}")
window = ctx.utilities.windows[-1]
runs = list(ctx.sync_runs)
window.close()
check(the_tab() is None and t.active and runs and not runs[0].shown and "open Sync again" in said[-1], "the window is closed: it goes on")
gate.hold(tm.COPYING, 0.2)
ctx.transfers.resume(t)
check(gate.reached.wait(15), "...")
main.panel_area.active_panel.active_tab.navigate(cfg)
ctx.commands.open_sync()
tab = the_tab()
check(tab is not None and tab.run is runs[0] and tab.setup.folders == p.roots and tab._running and spin(lambda: tab.sides.rows.list is tab.run, 3),
      "Sync opened again shows it, wherever you are")
settle()
check(tab.foot.headline.text() == "Synchronising" and tab.bottom.currentWidget() is tab.foot and tab.sides.locked, "...as it is by now")
tab.run_filter.buttons[TO_GO].click()
settle(live.LINGER + 0.1)
rels = [line.rel for line in tab.sides.rows.items if line.counted]
check(big not in rels and tab.run.front.rel in rels and len(rels) == tab.run.to_go < 24, f"To go is shorter by what is done: {len(rels)}")
gate.open()
check(spin(lambda: not tab._running) and spin(lambda: not tab.sides.rows.items, 5) and tab.idle.isVisible() and
      tab.idle_label.text() == "✓ Nothing left to do: the folders are the same", f"the list has got shorter until nothing is left: {tab.idle_label.text()}")
settle()
check(t.ok and not ctx.sync_runs and tab.run is runs[0], "it has ended, and stays on show")
check(tab.foot.headline.text() == "✓ The folders are the same" and tab.foot.now.text() == "23 copied (1.9 MB), 1 deleted. Every copy was checked." and
      tab.foot.last_btn.text() == "Compare again" and tab.foot.step_btn.text() == "Undo…", f"how it went: {tab.foot.now.text()}")
check(tab.header.subtitle_label.text().startswith("24 files, the same in both · synchronised: Today") and "%" not in tab.title, tab.header.subtitle_label.text())
tab.run_filter.buttons[DONE].click()
check([line.rel for line in tab.sides.rows.items if line.counted][:1] == ["docs/a.txt"] and cell(tab, "docs/gone.txt", 0).struck, "Done: all of it")
check(ctx.transfer_ui.window is None or not ctx.transfer_ui.window.isVisible(), "Transfers has never shown itself")

print("  ...undone")
asked = []
dialogs.confirm = lambda parent, title, text, *more, **k: asked.append(text) or True
tab.foot.step_btn.click()
check(asked and asked[0].startswith("Put 25 items back as they were?"), f"it asks first: {asked[0].splitlines()[0]}")
check(spin(lambda: tab.found is None), "...and what was compared doesn't hold any more")
check(open(p.path("B/docs/a.txt")).read() == "a" and not p.has("B/many/00.txt") and not p.has("A/films/two.mov") and p.has("A/docs/gone.txt"),
      "the folders are as they were before")
check(tab.start_btn.isVisible() and "was undone" in tab.idle_label.text() and tab.bottom.currentIndex() == 0, "it says so, and offers to compare")
tab.start_btn.click()
spin(lambda: tab.found is not None and not tab._scanning)
acts = {i.rel: list(i.acts) for i in tab.found.changes() if i.counted}
check(acts.get("many/00.txt") == ["", "new"] and acts.get("films/two.mov") == ["new", ""] and acts.get("docs/a.txt") == ["", "overwrite"],
      "compared again: what was copied is to be copied, not taken for deleted")
check(acts.get("docs/gone.txt") in (["", "new"], ["delete", ""]), f"...what was deleted is there again {acts.get('docs/gone.txt')}")

print("  ...cancelled")


class Accept(ReviewDialog):
    def exec(self):
        spin(lambda: self._ready)
        looked_at.append(sorted(f.rel for f in self.work.files))
        return QDialog.DialogCode.Accepted


looked_at = []
sync_tab.ReviewDialog = Accept
gate.hold(tm.COPYING, 0.3)
t = tab.synchronise()
gate.reached.wait(15)
settle()
tab.foot.last_btn.click()
check(tab.foot.headline.text() == "Cancelling…" and not tab.foot.last_btn.isEnabled(), "cancelled: it says so at once")
gate.open()
check(spin(lambda: not tab._running) and t.state == tm.CANCELLED, "...and stops")
settle()
check(tab.foot.headline.text() == "Cancelled" and tab.foot.step_btn.text() == "Continue…" and tab.run.to_go > 0 and "no half-written files" in tab.foot.now.text().lower(),
      f"{tab.foot.headline.text()}: {tab.foot.now.text()}")
tab.foot.step_btn.click()
check(len(looked_at) == 1 and tab._running, "Continue: what is left is looked through, and goes on")
check(spin(lambda: not tab._running) and tab.foot.headline.text() == "✓ The folders are the same", "...to the end")

print("  ...something fails")
p.put("A/docs/a.txt", "changed once more", T0 + 5000)
p.put("A/films/three.mov", MB + b"333", T0 + 5000)
os.remove(p.path("A/docs/b.txt"))
tab.start()
spin(lambda: tab.found is not None and not tab._scanning)
gate.hold(tm.COPYING, 0.5)
t = tab.synchronise()
gate.reached.wait(15)
real_verify = te.TransferEngine._verify
te.TransferEngine._verify = lambda self, way, f, path, hasher: False if f.rel.endswith("three.mov") else real_verify(self, way, f, path, hasher)
gate.open()
check(spin(lambda: not tab._running), "it has ended")
settle()
te.TransferEngine._verify = real_verify
check(tab.run_filter.buttons[FAILED].isVisible() and tab.run_filter.buttons[FAILED].text() == "Failed 1" and tab.foot.headline.text() == "✗ 1 file failed",
      f"one failed: {tab.foot.now.text()}")
check(t.done_bytes == len("changed once more") and tab.foot.bar.copied < 0.01, "what failed doesn't count as copied")
check(cell(tab, "films/three.mov", 1).fill == "bad" and cell(tab, "docs/b.txt", 1).when == "Not deleted this time" and p.has("B/docs/b.txt"),
      "its row is red; what was to be deleted wasn't")
check(tab.title == tab.name and "but 1 file failed" in tab.header.subtitle_label.text(), tab.header.subtitle_label.text())
check(ctx.transfer_ui.window is None or not ctx.transfer_ui.window.isVisible(), "Transfers stays closed: it is all here")
tab.run_filter.buttons[FAILED].click()
check([line.rel for line in tab.sides.rows.items] == ["films", "films/three.mov"], "Failed: only that")
check(tab.foot.step_btn.text() == "Try again…", "Try again…")
looked_at.clear()
gate.hold(tm.COPYING, 0.5)
tab.foot.step_btn.click()
check(len(looked_at) == 1 and len(looked_at[0]) == 2 and tab._running, f"...only what is left {looked_at}")
gate.reached.wait(15)
te.TransferEngine._verify = lambda *a: False
tab.window().close()
gate.open()
check(spin(lambda: ctx.transfer_ui.window is not None and ctx.transfer_ui.window.isVisible()) and not ctx.sync_runs,
      "failed again, with Sync closed: now Transfers shows itself")
te.TransferEngine._verify = real_verify
ctx.transfer_ui.window.hide()

print("  ...a long list")
ctx.settings.set("transfers.verify", True)
p.put("B/docs/b.txt", "b", T0 + 20_000)
for n in range(300):
    p.put(f"A/long/{n:03}.txt", str(n), T0 + 9000)
p.put("A/long/299 big.mov", MB, T0 + 9000)
tab = compared(p)
bar = tab.sides.panes[-1].view.verticalScrollBar()
check(bar.value() == 0 and bar.maximum() > 1000, "a list longer than the window")
view, big = tab.sides.panes[-1].view, "long/299 big.mov"
gate.hold(tm.COPYING, 0.5, big)
t = tab.synchronise()
gate.reached.wait(15)
settle()


def in_view():
    n = row(tab, big)
    return 0 <= view.rowViewportPosition(n) < view.viewport().height()


check(tab.run.front.rel == big and in_view() and tab.sides.panes[0].view.verticalScrollBar().value() == bar.value(), "it goes along with the file that is copied")
bar.triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)
settle()
check(bar.value() == 0 and not in_view(), "...until you scroll it yourself")
bar.setValue(view.verticalHeader().sectionPosition(row(tab, big)) - 100)
bar.triggerAction(QAbstractSlider.SliderAction.SliderSingleStepAdd)
settle()
gate.open()
check(tab.sides._following and spin(lambda: not tab._running) and t.ok, "...and again once the file is back in view")
settle()
check(tab.foot.headline.text() == "✓ Synchronised" and tab.foot.step_btn.text() == "1 to decide" and "still to decide" in tab.foot.now.text(),
      f"a file changed here and deleted there is left: {tab.foot.now.text()}")
tab.foot.step_btn.click()
check(tab.run is None and tab.filter.current == "decide" and [i.rel for i in tab.sides.rows.items if not i.is_dir] == ["docs/b.txt"], "...and shown, to be decided")
tab._choose_version([i for i in tab.sides.rows.items if not i.is_dir], 1)
check(tab.go_btn.isEnabled(), "...")
tab.synchronise()
check(spin(lambda: not tab._running) and p.has("A/docs/b.txt") and tab.foot.headline.text() == "✓ The folders are the same", "decided: that is done, too")
tab.window().close()

print("  ...without checking")
ctx.settings.set("transfers.verify", False)
p.put("A/films/four.mov", MB + b"4444", T0 + 9000)
tab = compared(p)
gate.hold(tm.COPYING, 0.5)
tab.synchronise()
gate.reached.wait(15)
settle()
check(tab.foot.bar.checked == 0 and tab.foot.bar.copied > 0, "without verification there is nothing green")
gate.open()
spin(lambda: not tab._running)
settle()
check("checked" not in tab.foot.now.text() and tab.foot.headline.text() == "✓ The folders are the same", f"...and nothing says so: {tab.foot.now.text()}")

print("  ...as a tab")
tab.mode_btn.click()
settle()
panel = tab.panel
for n in range(3):
    p.put(f"A/later/{n}.bin", MB + str(n).encode(), T0 + 9000)
tab.start()
spin(lambda: tab.found is not None and not tab._scanning)
gate.hold(tm.COPYING, 0.5)
t = tab.synchronise()
gate.reached.wait(15)
settle()
check("%" in panel.tab_widget.tabBar().tabText(panel.tab_widget.indexOf(tab)) and 0 < tab.progress < 1, "the tab says how far it is, and is shaded")
panel.open_tab(cfg)
settle()
gate.open()
check(spin(lambda: not tab._running) and tab.run.done == 3, "behind another tab: it knows how it went all the same")
panel.tab_widget.setCurrentIndex(panel.tab_widget.indexOf(tab))
settle()
check(tab.foot.headline.text() == "✓ The folders are the same" and cell(tab, "later/2.bin", 1).mark == "✓", "...and shows it when it is in front again")
tab.modes.buttons["mirror"].click()
check(tab.run is None and spin(lambda: not tab.sides.locked) and tab.bottom.currentIndex() == 0 and tab.found.setup.mode == "mirror",
      "another way to synchronise: back to the comparison")
main.close()
settle(0.1)
print("\nSYNC LIVE TESTS PASSED")
sys.stdout.flush()
os._exit(0)
