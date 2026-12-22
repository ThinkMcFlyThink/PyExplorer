"""
Tests for going from folder to folder and for the Search view (ui/tab.py, ui/views/host.py, ui/utility/search_tab.py),
and for files with awkward names.

    python tests/test_browsing.py

1. Another folder: drawn once, from the top, nothing selected, no scroll bar that comes and goes, no column that moves;
   up again: the folder it came from is selected. The same in Details, Tree, Icons and List.
2. What was just made or renamed is selected, whether the folder was read again before that was known or not.
3. Names with a line break, with tags in them, or that aren't valid text: copied, cut, pasted, dragged, written down.
4. Search: the column for text found in the files stays when the view changes; hidden files are as in the last search;
   what is deleted goes from the results; the button that says Search, then Stop, moves nothing.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-browse-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-browse-share-")

from PySide6.QtCore import QEvent, QObject, QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core.events import Topics  # noqa: E402
from explorer.ui import dialogs, system_clipboard  # noqa: E402
from explorer.ui.views.delegate import MatchLineDelegate  # noqa: E402

app = QApplication([])
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
commands = ctx.commands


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


def write(*way, text="x"):
    path = os.path.join(*way)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    return path


class Paints(QObject):
    """How often a list is drawn, how often its scroll bar comes or goes, and where its columns were each time."""

    def __init__(self, view):
        super().__init__()
        self.view, self.drawn, self.bars, self.columns = view, 0, 0, set()
        view.viewport().installEventFilter(self)
        view.verticalScrollBar().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint and obj is self.view.viewport():
            if event.rect().height() > self.view.viewport().height() // 2:
                self.drawn += 1
            if self.view.shows_columns:
                self.columns.add(self.view.columnWidth(0))
        elif event.type() in (QEvent.Type.Show, QEvent.Type.Hide) and obj is not self.view.viewport():
            self.bars += 1
        return False


BASE = tempfile.mkdtemp(prefix="pyx-browse-files-")
one, two, small = (os.path.join(BASE, name) for name in ("one", "two", "small"))
for n in range(300):
    write(one, f"first {n:03}.txt")
    write(two, f"second {n:03}.txt")
write(small, "alone.txt")
tab = commands.active_tab()


def goes_to(path, count):
    tab.navigate(path)
    check(spin(lambda: tab.path == path and not tab._loading and tab.qmodel.rowCount() == count), f"  in {os.path.basename(path)}")
    spin(timeout=0.06)                                       # (scroll bars come and go a turn later)


print("another folder")
for mode in ("details", "tree", "icons", "list"):
    commands.set_view_mode(mode)
    goes_to(one, 300)
    view = tab.view
    view.select_paths([os.path.join(one, "first 290.txt")])
    spin(timeout=0.03)
    was_at = view.verticalScrollBar().value() + view.horizontalScrollBar().value()
    check(was_at > 0 and len(tab.selected_entries()) == 1, f"{mode}: down in the first folder, with a file selected")
    paints = Paints(view)
    goes_to(two, 300)
    check(tab.selected_entries() == [] and view.verticalScrollBar().value() == view.horizontalScrollBar().value() == 0 and
          view.top_path() == os.path.join(two, "second 000.txt"), "the next one starts at the top, with nothing selected")
    check(paints.drawn == 1 and paints.bars == 0 and len(paints.columns) <= 1,
          f"...drawn once, and nothing moves meanwhile ({paints.drawn} times, bars {paints.bars}, columns {paints.columns})")
    paints.drawn = paints.bars = 0
    commands.go_up()
    check(spin(lambda: tab.path == BASE and not tab._loading) and spin(lambda: [e.name for e in tab.selected_entries()] == ["two"], 1),
          "up: the folder it came from is selected")
    commands.go_back()
    check(spin(lambda: tab.path == two and not tab._loading and view.top_path() == os.path.join(two, "second 000.txt")) and tab.selected_entries() == [],
          "back: at the top again")
    view.viewport().removeEventFilter(paints)
    view.verticalScrollBar().removeEventFilter(paints)
commands.set_view_mode("details")
goes_to(small, 1)
goes_to(one, 300)

print("what was just made")
new = write(one, "made.txt")
tab.refresh()
check(spin(lambda: not tab._loading and tab.qmodel.index_for_path(new).isValid()), "the folder is read again before anybody says so...")
reads = []
scan, ctx.scanner.scan = ctx.scanner.scan, lambda *what, **more: (reads.append(what[0]), scan(*what, **more))[1]
commands._select_in(tab, [new])
check([e.path for e in tab.selected_entries()] == [new] and not reads, "...it is selected at once, nothing is read again")
later = write(one, "later.txt")
commands._select_in(tab, [later])
check(spin(lambda: [e.path for e in tab.selected_entries()] == [later], 3) and len(reads) == 1, "not listed yet: read again, once, and then it is")
dialogs_ask, dialogs.ask_string = dialogs.ask_string, lambda *_a, **_k: "Holidays"
commands.new_folder()
check(spin(lambda: [e.name for e in tab.selected_entries()] == ["Holidays"], 3), "New folder: it is selected")
reads.clear()
commands.rename_to(tab, later, "sooner.txt")
check(spin(lambda: [e.name for e in tab.selected_entries()] == ["sooner.txt"], 3), "renamed: selected under its new name")
spin(timeout=0.5)
check(len(reads) <= 1, f"...and the folder isn't read twice ({len(reads)})")
dialogs.ask_string = dialogs_ask
ctx.scanner.scan = scan

print("awkward names")
odd = os.path.join(BASE, "odd")
os.mkdir(odd)
raw = [b"two\nlines.txt", b"<b>bold<i> & more.txt", "über %20 #1?.txt".encode()]
if sys.platform.startswith("linux"):
    raw.append(b"not text \xff\xfe.txt")
for name in raw:
    with open(os.path.join(os.fsencode(odd), name), "w") as fh:
        fh.write("x")
names = sorted(os.fsdecode(name) for name in raw)
goes_to(odd, len(raw))
view = tab.view
check(sorted(e.name for e in tab.listing.all_entries) == names, "all of them are listed")
commands.select_all()
paths = sorted(os.path.join(odd, name) for name in names)
for what, cut in ((commands.copy, False), (commands.cut, True)):
    what()
    got, was_cut = system_clipboard.get_files()
    check(sorted(got) == paths and was_cut is cut, f"{what.__name__}: every one of them can be pasted")
mime = system_clipboard.paths_to_mime(paths)
check(system_clipboard.paths_from_mime(mime) == paths, "dragged: they arrive as they are")
plain = system_clipboard.QMimeData()
plain.setUrls(mime.urls())
check(system_clipboard.paths_from_mime(plain) == paths, "...also at a program that knows only addresses")
commands.copy_path()
written = app.clipboard().text()
check(all(path in written for path in paths if path.isprintable() or "\n" in path) and written.count(odd) == len(raw),
      f"their paths can be copied as text {written!r}")
commands.copy()
goes_to(small, 1)
commands.paste()
check(spin(lambda: tab.qmodel.rowCount() == 1 + len(raw), 8) and sorted(os.listdir(small)) == sorted(["alone.txt", *names]), "pasted: all of them, by these names")
check(spin(lambda: sorted(e.name for e in tab.selected_entries()) == names, 3), "...and selected there")
grab = tab.view.viewport().grab()
check(not grab.isNull(), "they can be drawn")

print("search")
where = os.path.join(BASE, "where")
for n in range(6):
    write(where, "notes", f"note {n}.txt", text=f"line one\nthe needle number {n} is here\n")
write(where, "notes", ".hidden.txt", text="a needle, hidden\n")
write(where, "notes", "sub", "deep.txt", text="needle\n")
write(where, "notes", "sub", ".deep hidden.txt", text="needle\n")
commands.open_search([where])
search = ctx.utilities.windows[-1].tab
window = ctx.utilities.windows[-1]
window.resize(1000, 700)
spin(timeout=0.1)


def places_of():
    """Where everything of the tool's own is."""
    return {id(w): (w.mapTo(search, QPoint(0, 0)).toTuple(), w.size().toTuple()) for w in search.findChildren(QWidget)
            if w.isVisible() and search.view is not None and not search.view.isAncestorOf(w) and w is not search.view}


before = places_of()
search.search_btn.setText("Stop")
spin(timeout=0.05)
check(places_of() == before, "the button says Stop instead of Search: nothing moves")
search.search_btn.setText("Search")
search.content_edit.setText("needle")
search.run()
check(spin(lambda: not search._running and search.listing.total == 7, 8), f"found in the files ({search.listing.total})")
check(search.qmodel.columns[:3] == ["name", "location", "match"] or "match" in search.qmodel.columns, f"with a column for the line it is in {search.qmodel.columns}")
first = next(e for e in search.listing.all_entries if e.name == "note 0.txt")
for mode in ("icons", "details", "tree", "list", "details"):
    commands.set_view_mode(mode)
    spin(timeout=0.03)
    if search.view.shows_columns:
        at = list(search.qmodel.columns).index("match")
        cell = search.qmodel.index_for_path(first.path).siblingAtColumn(at)
        check("needle number 0" in cell.data() and not search.view.isColumnHidden(at), f"{mode}: that column is there: {cell.data()!r}")
        check(isinstance(search.view.itemDelegateForColumn(at), MatchLineDelegate), "...what was found is lit up in it")
search.content_edit.clear()
search.hidden_cb.setChecked(True)
search.name_edit.setText("sub")
search.run()
check(spin(lambda: not search._running and search.listing.total == 1, 8), "a folder is found, hidden files wanted")
commands.set_view_mode("tree")
spin(timeout=0.03)
sub = os.path.join(where, "notes", "sub")
search.view.expand(search.qmodel.index_for_path(sub))
hidden = os.path.join(sub, ".deep hidden.txt")
check(spin(lambda: search.qmodel.index_for_path(hidden).isValid(), 3), "...opened in the results: its hidden files are there too")
search.hidden_cb.setChecked(False)
search.run()
check(spin(lambda: not search._running and search._stats is not None, 8), "without hidden files")
search.view.collapseAll()
search.view.expand(search.qmodel.index_for_path(sub))
check(spin(lambda: search.qmodel.index_for_path(os.path.join(sub, "deep.txt")).isValid(), 3) and
      spin(lambda: not search.qmodel.index_for_path(hidden).isValid(), 3), "...and there without them")
commands.set_view_mode("details")
search.name_edit.setText("note")
search.run()
check(spin(lambda: not search._running and search.listing.total == 7, 8), f"seven by name (and the folder): {search.listing.total}")
gone = os.path.join(where, "notes", "note 3.txt")
os.remove(gone)
ctx.bus.publish(Topics.FS_CHANGED, paths=[os.path.dirname(gone)])
check(spin(lambda: not search.qmodel.index_for_path(gone).isValid(), 3) and search.listing.total == 6, "a file that is deleted goes from the results")
window.close()

print("\nAll browsing tests passed.")
sys.stdout.flush()
os._exit(0)
