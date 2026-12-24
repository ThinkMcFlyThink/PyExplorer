"""
Nothing in the window may move because a path or a name is long: it is trimmed (at its start), and the
whole of it is in the tooltip.

Every utility and dialog is opened twice, with short names and with very long ones. Each time the place
and size of everything in it is written down; both must be the same. Then the texts that change while
something runs are changed many times, and again nothing may move.

    python tests/test_fixed_layout.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-fixed-")

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QScrollBar,  # noqa: E402
                               QTabBar, QWidget)

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.core import transfer_model as tm  # noqa: E402
from explorer.ui.elided_label import ElidedLabel, PathLabel, WrapLabel, breakable, fit, split_paths  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.003)
    app.processEvents()
    return cond()


ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1280, 800)
main.show()
spin(timeout=0.3)

root = tempfile.mkdtemp(prefix="pyx-")
WORD = "A folder with quite a long name of its own "
LONG = os.path.join(root, *(f"{WORD}{n}" for n in range(1, 9)))          # about 400 characters
SHORT = os.path.join(root, "s")
ONE_WORD = "x" * 200                                                      # one name nothing can be broken at
for folder in (SHORT, LONG, os.path.join(root, ONE_WORD)):
    os.makedirs(os.path.join(folder, "inside"))
    for name in ("a.txt", "b.txt"):
        with open(os.path.join(folder, name), "w") as fh:
            fh.write("hello" * 10)


def places(window: QWidget) -> dict:
    """Where everything in ``window`` is: {which widget: its rectangle in the window}. Not what lists and
    scrolled pages hold - only the parts the window is laid out from."""
    out = {"": QRect(0, 0, window.width(), window.height())}
    names: dict = {}

    def walk(w: QWidget, path: str) -> None:
        for child in w.children():
            if not isinstance(child, QWidget) or child.isWindow() or not child.isVisible() or \
                    isinstance(child, QScrollBar):
                continue
            kind = child.objectName() or type(child).__name__
            if kind.startswith("qt_"):
                continue
            key = f"{path}/{kind}"
            names[key] = names.get(key, 0) + 1
            key += f"#{names[key]}"
            out[key] = QRect(child.mapTo(window, QPoint(0, 0)), child.size())
            if not isinstance(child, (QAbstractItemView, QTabBar)):        # (a tab is as wide as its name, up to a point)
                walk(child, key)
    walk(window, "")
    return out


def same(a: dict, b: dict) -> list:
    return [f"{key}: {a.get(key)} -> {b.get(key)}" for key in {**a, **b} if a.get(key) != b.get(key)]


def steady(window: QWidget, what: str, show, values, settle=lambda: True) -> None:
    """``show(value)`` for each of ``values``: the window must stay as it was after the first."""
    first, least = None, None
    for value in values:
        show(value)
        spin(settle, 5)
        spin(timeout=0.06)
        now, smallest = places(window), window.minimumSizeHint().width()
        if first is None:
            first, least = now, smallest
            continue
        moved = same(first, now)
        check(not moved and smallest == least, f"{what}: nothing moves" if not moved and smallest == least else
              f"{what}: the smallest width was {least}, is {smallest}; moved:\n      " + "\n      ".join(moved[:12]))


print("the label")
check(split_paths("in /a b/c · 4 items") == [("in ", False), ("/a b/c", True), (" · 4 items", False)],
      "a path inside a sentence is found, with its spaces")
check([p for p, is_path in split_paths(r"C:\Users\me\x → \\nas\share\y (2 files)") if is_path][0] == r"C:\Users\me\x",
      "Windows paths too, and two in one line")
check(split_paths("1 / 2 files, and/or more") == [("1 / 2 files, and/or more", False)], "a slash alone is no path")
host = QWidget()
host.resize(300, 60)
label = ElidedLabel("", host)
label.resize(300, 20)
host.show()
label.setText(f"12 files · {LONG}/IMG_0042.JPG · 4 MB")
shown = label.shown_text()
check(shown.startswith("12 files · …") and shown.endswith("/IMG_0042.JPG · 4 MB"), f"only the path's start goes: {shown!r}")
check(label.toolTip() == label.text(), "...and the tooltip has all of it")
label.setText("short")
check(label.shown_text() == "short" and not label.toolTip(), "no tooltip when all of it shows")
label.set_path("Now: ", "2024/" + "long folder/" * 20 + "IMG.JPG")
check(label.shown_text().startswith("Now: …") and label.shown_text().endswith("IMG.JPG"), "a relative path, the same")
path = PathLabel("y" * 300 + ".txt", host)
path.resize(200, 20)
check(path.shown_text().endswith("y.txt") and path.shown_text().startswith("…"), "a long name keeps its end")
wrap = WrapLabel(f"Saved as /home/{ONE_WORD}/file.txt", host)
wrap.setFixedWidth(200)
check(wrap.minimumSizeHint().width() < 250 and wrap.text() == f"Saved as /home/{ONE_WORD}/file.txt",
      "a text over several lines breaks a long name instead of getting as wide, and reads back as it was")
wrap.setSelection(0, 10_000)
wrap._copy()
check(QApplication.clipboard().text() == wrap.text(), "...copied, too, without anything invisible in it")
check(breakable("short words only") == "short words only", "ordinary text is left alone")
two = fit(label.fontMetrics(), f"{LONG} → /short · 3", 300)
check("→" in two and two.endswith("/short · 3"), f"of two paths, the long one gives way: {two!r}")
host.close()


print("the transfer window")
ctx.commands.open_transfers()
window = ctx.transfer_ui.window
panel = ctx.transfer_ui.panel
window.resize(900, 640)
fake = tm.Transfer("copy", [SHORT], os.path.join(root, "to"))
fake.state, fake.total_bytes, fake.verify, fake.algorithm = tm.RUNNING, 10_000_000_000, True, "blake2b"
fake.files = [tm.FileItem("/a", "/b", f"f{n}", 10) for n in range(40)]
ctx.transfer_log.add(fake)
panel.select(fake)


def step(value) -> None:
    current, done, speed = value
    fake.current, fake.done_bytes = current, done
    fake.samples = [(1.0, speed, 0.0), (2.0, speed, speed / 2)]
    fake.forecast.add(1.0, speed * 1.5, 1)
    fake._tally = None
    panel.refresh()


running = [("a", 0, 0.0), (f"{LONG}/IMG.JPG", 5_000_000, 123_456_789.0), (ONE_WORD, 9_999_000_000, 12.0), ("b", 10**9, 1e9),
           ("2024/" + "x/" * 150 + "c.txt", 2 * 10**9, 55.5e6)]
steady(window, "while files go by", step, running)
check(panel.stats["now"].shown_text().endswith("c.txt") and panel.stats["now"].shown_text().startswith("…"),
      "the file being copied is trimmed at its start")
check(all(k in panel.stats for k in ("elapsed", "remaining")) and panel.stats["elapsed"].text() and
      panel.stats["remaining"].text().startswith("about"), "how long it has taken and how long it will take are two things: "
      f"{panel.stats['elapsed'].text()!r}, {panel.stats['remaining'].text()!r}")
before = places(window)
fake.finish(tm.DONE)
panel.refresh()
spin(timeout=0.1)
check(not same(before, places(window)), "...nor when it ends")
fake.message, fake.state = f"Not enough space on {LONG}: needs 12 GB, 3 GB free. Nothing was copied.", tm.NO_SPACE
panel.refresh()
spin(timeout=0.1)
check(not same(before, places(window)), "...nor when it ends badly, with a lot to say")
fake.state = tm.DONE
window.close()


print("the status bar")
bar = main.statusBar()
job = ctx.jobs.start("Copying 3 items")
spin(timeout=0.1)


def report(detail) -> None:
    ctx.jobs.update(job, 0.5, detail)
    bar._on_job(job)


steady(bar, "a job's details", report, ["a", f"{LONG}/b.txt", ONE_WORD, ""])
ctx.jobs.finish(job)
spin(timeout=0.1)
space = []
for text in ("9 B free of 9 B", "88.8 GB free of 88.8 GB"):
    bar.space.setText(text)
    spin(timeout=0.05)
    space.append(bar.space.geometry())
check(space[0] == space[1], "the free space has the same room whatever it says")


print("the main window")
tab = ctx.commands.active_tab()


def go(folder) -> None:
    tab.navigate(folder)


steady(main, "opening folders with long names", go, [SHORT, LONG, os.path.join(root, ONE_WORD), SHORT],
       lambda: not tab._loading)
check(max(tab.panel.tab_bar.tabRect(i).width() for i in range(tab.panel.tab_bar.count())) < 420,
      "a tab isn't as wide as the window either")
main.terminal.cwd = SHORT
main.terminal._set_title()
least = main.terminal.bar.minimumSizeHint().width()
main.terminal.cwd = LONG
main.terminal._set_title()
check(main.terminal.bar.minimumSizeHint().width() == least, "the terminal's title doesn't ask for more room")


print("the utilities")


def utility(opened, kind):
    opened()
    check(spin(lambda: any(w.tab.KIND == kind for w in ctx.utilities.windows), 5), f"{kind} opens")
    window = next(w for w in ctx.utilities.windows if w.tab.KIND == kind)
    window.resize(1250, 760)
    spin(timeout=0.1)
    return window, window.tab


window, t = utility(lambda: ctx.commands.open_disk_usage(SHORT), "usage")
spin(lambda: not t._scanning and t.has_result(), 10)
steady(window, "Disk usage of another folder", lambda p: ctx.commands.open_disk_usage(p), [SHORT, LONG],
       lambda: not t._scanning and t.has_result())
token = t.begin("Reading…")
steady(window, "...while it reads", lambda text: t._progress(token, text), ["Reading…", f"12 files · {LONG}", f"9 · {ONE_WORD}"])
t.cancel()
window.close()

from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services import pod_info  # noqa: E402
from explorer.ui.pods.lost import LostDialog  # noqa: E402
window, t = utility(lambda: ctx.commands.open_pods(), "pods")


def pod_at(p, state="missing") -> None:
    """The Pod on show is at ``p``, and so are its originals."""
    from explorer.ui.pods.cards import Card
    card = Card(p, {"links": 3, "size": 5000, "at": 1})
    card.info = pod_info.PodInfo(p, items=[pod_info.PodItem(FileEntry("a.txt", f"{p}/a.txt", p, False, 9, 9.0), s, f"{p}/x/a.txt", ONE_WORD)
                                           for s in ("found", state)], made=5.0, changed=6.0)
    t._cards = {p: card}
    t._arrange()
    t.show_contents(card)


pod_at(SHORT)
spin(timeout=0.2)
steady(window, "Pods, with what is in one at the side", pod_at, [SHORT, LONG, f"/x/{ONE_WORD}"])
steady(window, "...on a drive that isn't connected", lambda p: pod_at(p, "away"), [SHORT, LONG])
token = t._looking = CancelToken()
t.progress_row.show()
steady(window, "...while it looks for more of them", lambda p: t._say_looking(token, p, 12), [SHORT, LONG, ONE_WORD])
dialog = LostDialog(t, ctx, [f"{SHORT}/a.txt", f"{LONG}/a.txt"])
dialog.show()
dialog.model.looking = True


def lost_at(p) -> None:
    dialog._progress(dialog.token, p, 12)
    dialog._chose(f"{p}/a.txt")


lost_at(SHORT)
steady(dialog, "looking for lost originals", lost_at, [SHORT, LONG, f"/x/{ONE_WORD}"])
dialog.close()
t._cards = {}
window.close()

window, t = utility(lambda: ctx.commands.open_history(), "history")


def record(p) -> None:
    ctx.history.clear()
    ctx.history.record("move", [{"src": f"{p}/a.txt", "dst": f"{p}/inside/a.txt", "dir": False}], source="Drag and drop")


steady(window, "History", record, [SHORT, LONG, ONE_WORD])
window.close()

window, t = utility(lambda: ctx.commands.open_activity(), "activity")
job = ctx.jobs.start("Copying")
steady(window, "Activity", lambda d: ctx.jobs.update(job, 0.5, d), ["a", f"{LONG}/b", ONE_WORD])
ctx.jobs.finish(job)
window.close()

window, t = utility(lambda: ctx.commands.open_search([SHORT]), "search")


def look_in(p) -> None:
    for old in list(t.spec.locations):
        t.spec.locations.remove(old)
    t.add_location(p)


look_in(SHORT)
spin(timeout=0.1)
wide, name_at = window.minimumSizeHint().width(), t.name_edit.geometry()
look_in(os.path.join(root, ONE_WORD))
spin(timeout=0.1)
check(window.minimumSizeHint().width() == wide and t.name_edit.geometry() == name_at,
      "Search in a folder with a long name: the fields stay put")
for p in (LONG, SHORT, os.path.dirname(LONG)):
    t.add_location(p)
spin(timeout=0.1)
check(window.minimumSizeHint().width() == wide and t.name_edit.width() == name_at.width(),
      "...and several of them don't make the window wider")
window.close()

window, t = utility(lambda: ctx.commands.open_rename([os.path.join(SHORT, "a.txt")]), "rename")
steady(window, "Rename", lambda text: t.bar.say(text), ["2 items", f"Could not read: {LONG}", ONE_WORD])
window.close()

ctx.commands.open_duplicates([SHORT])
check(spin(lambda: any(w.tab.KIND == "duplicates" for w in ctx.utilities.windows), 5), "duplicates opens")
window = next(w for w in ctx.utilities.windows if w.tab.KIND == "duplicates")
window.resize(1250, 760)
t = window.tab
token = t.begin("Reading…")
steady(window, "Duplicates while it reads", lambda text: t._progress(token, text), ["Reading…", f"{LONG} · 4 files", ONE_WORD])
t.cancel()
from explorer.services import duplicates as dup  # noqa: E402
from explorer.ui.duplicates.files_page import FilesPage  # noqa: E402
page = FilesPage(t)
page.resize(1250, 700)
page.show()


def three_passes(value) -> None:
    p = dup.FilesProgress()
    p.stage, p.files, p.candidates, p.after_part, p.full_read, p.full_total, p.current = value
    page.show_progress(p)
    ctx.settings.set("duplicates.keep_in", [os.path.dirname(p.current)] if p.current else [])
    page._show_keep_in()


page.set_running(True)
steady(page, "Duplicate files while they are compared", three_passes,
       [(1, 0, 0, 0, 0, 0, ""), (2, 1_234_567, 98_765, 0, 0, 0, f"{LONG}/a.jpg"),
        (3, 1_234_567, 98_765, 4_321, 10**9, 10**11, f"/{ONE_WORD}/{ONE_WORD}.jpg"), (4, 9, 8, 7, 6, 6, "")])
page.close()
window.close()

ctx.commands.compress_selected([os.path.join(SHORT, "a.txt")])
window, panel = ctx.compress_ui.window, ctx.compress_ui.panel
check(spin(lambda: window.isVisible(), 3), "compress opens")
from explorer.services import archives  # noqa: E402
from explorer.ui.compress.controller import CompressRecord  # noqa: E402
rec = CompressRecord([SHORT], os.path.join(root, "x.zip"), archives.CreateOptions())
rec.total_bytes, rec.started = 10**10, time.time() - 5
ctx.compress_ui.records.append(rec)


def pack(value) -> None:
    rec.current, rec.done_bytes = value
    panel.refresh()


steady(window, "Compress while files go by", pack, [("a", 10), (f"{LONG}/b", 10**9), (ONE_WORD, 9 * 10**9), ("2024/" + "z/" * 200, 5 * 10**9)])
check(panel.now.shown_text().startswith("Now: …") and "so far, about" in panel.detail.text(), f"...{panel.detail.text()!r}")
rec.state = "done"
ctx.compress_ui.clear_finished()
window.close()

from explorer.core.changes import NEW  # noqa: E402
from explorer.services.old_versions import OldVersions  # noqa: E402
from explorer.services.sync.work import Work  # noqa: E402
from explorer.ui.sync.live import Run  # noqa: E402
a, b = os.path.join(root, "sync", "A"), os.path.join(root, "sync", "B")
os.makedirs(a), os.makedirs(b)
for name in ("a.txt", ONE_WORD, f"{WORD}{WORD}{WORD}.txt"):
    with open(os.path.join(a, name), "w") as fh:
        fh.write("hello" * 1000)
ctx.commands.open_sync([a, b])
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab.KIND == "sync", 5), "sync opens")
window = ctx.utilities.windows[-1]
t = window.tab
spin(lambda: t.found is not None)


def two_folders(value) -> None:
    for i, pane in enumerate(t.sides.panes):
        pane.set_folder(value)
        pane.about.setText(f"{value} · 4 items")
    t.header.set_subtitle(f"{value} ⇄ {value}")
    t.hint.setText(value)
    t.leaves_out.setText(value)


steady(window, "Sync with long folders", two_folders, ["/a/b", LONG, ONE_WORD])
run = Run(Work(t.found, OldVersions(ctx.vfs, "none"), ctx.sync_memories))
fake = run.transfer = tm.Transfer("sync", [a, b], b, title="A ⇄ B")
plan = run.make(fake)
fake.files = plan.files()
plan.listed(fake.files)
fake.total_bytes = sum(f.size for f in fake.files)
check(run.count == 3 and all(line.acts[1] == NEW for line in run.order), "three files to copy")
t._follow(run)


def how_far(value) -> None:
    n, state, done, fake.state = value
    f = fake.files[n]
    f.state, f.done = state, done
    fake.done_bytes, fake.samples = 1000 * done, [(1.0, 5.0 * done, 0.0), (2.0, 10.0 ** (n + 5), 10.0 ** (n + 8))]
    t._texts_at = 0
    t._tick()


steady(window, "Sync while it runs", how_far,
       [(0, tm.PENDING, 0, tm.RUNNING), (0, tm.COPYING, 10, tm.RUNNING), (0, tm.VERIFYING, 4000, tm.RUNNING), (0, tm.VERIFIED, 5000, tm.RUNNING),
        (1, tm.COPYING, 3000, tm.RUNNING), (1, tm.COPYING, 3000, tm.PAUSED), (1, tm.VERIFIED, 5000, tm.RUNNING), (2, tm.COPYING, 5000, tm.RUNNING)])
fake.files[2].state, fake.files[2].error = tm.FAILED, LONG
fake.finish(tm.DONE)
at = [w.geometry() for w in (t.sides, t.bottom, t.foot.bar, t.foot.plot, t.foot.details_btn, t.foot.last_btn)]
run.over = True
t._update()
t._tick()
spin(timeout=0.1)
check(at == [w.geometry() for w in (t.sides, t.bottom, t.foot.bar, t.foot.plot, t.foot.details_btn, t.foot.last_btn)] and t.foot.headline.text() == "✗ 1 file failed",
      "...and when it has ended")
heights = {}
for width in (1300, 900, 750, 700, 610, 500):
    window.resize(width, 700)
    spin(timeout=0.03)
    heights[t.width()] = (t.bottom.height(), t.foot.plot.isVisible(), t.foot.details_btn.isVisible())
check(len({h for h, _plot, _details in heights.values()}) == 1 and {plot for _h, plot, _d in heights.values()} == {True, False},
      f"in a narrow window the plot goes, then Details, and the row stays as high as it was {heights}")
window.close()


print("menus and dialogs")
import zipfile  # noqa: E402
from explorer.ui.extract_dialog import ExtractDialog  # noqa: E402
packed = os.path.join(root, "a.zip")
with zipfile.ZipFile(packed, "w") as z:
    z.writestr("docs/a.txt", "a")
dialog = ExtractDialog(ctx, packed, None, "", SHORT)
dialog.show()
spin(lambda: dialog.what is not None, 5)
steady(dialog, "Extract to another folder", dialog.dest_edit.setText, [SHORT, LONG, os.path.join(root, ONE_WORD)],
       lambda: dialog.what is not None)
dialog.close()
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402
tab = next(x for x in ctx.commands.all_tabs() if not getattr(x, "is_utility", False))
menu = build_item_menu(ctx, tab, [FileEntry("Tom & " + ONE_WORD + ".zip", f"{SHORT}/Tom & {ONE_WORD}.zip", SHORT, False, 5)])
texts = [a.text() for a in menu.actions()]
check(menu.sizeHint().width() < 700, f"a long name doesn't make the menu as wide as the screen ({menu.sizeHint().width()} px)")
check(any("Tom && x" in text for text in texts), "...and an & in a name is shown, not taken for a shortcut")
widths = []


def measure(self) -> int:
    self.show()
    spin(timeout=0.05)
    widths.append(self.width())
    self.close()
    return 0


real_exec = dialogs.QMessageBox.exec
dialogs.QMessageBox.exec = measure
for name in ("a.txt", ONE_WORD, f"{LONG}/{ONE_WORD}"):
    dialogs.confirm(main, "Delete", f"Permanently delete “{name}”?")
    dialogs.show_errors(main, "Some items could not be copied", [f"{name}: Permission denied"])
dialogs.QMessageBox.exec = real_exec
check(max(widths) < 1000, f"a long name doesn't make a question as wide as the screen either ({max(widths)} px)")

print("\nFIXED LAYOUT TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
