"""
Tests for tags: core/tags.py, the tags in the files themselves (services/file_tags.py), keeping up with files that
are renamed, moved, copied and deleted, finding by tag, and all of it in the interface.

    python tests/test_tags.py
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CFG = tempfile.mkdtemp(prefix="pyx-tags-cfg-")
os.environ["PYEXPLORER_CONFIG_DIR"] = CFG
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-tags-", dir=os.environ.get("PYX_TAGS_DIR")))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "share")

from explorer.core import query  # noqa: E402
from explorer.core.events import EventBus, Topics  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.core.tags import Tags, problem_with  # noqa: E402
from explorer.services import file_tags  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def write(path: str, text: str = "x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    return path


def refused(fn, *args) -> bool:
    try:
        fn(*args)
    except ValueError:
        return True
    return False


print("the list of tags")
bus, heard = EventBus(), []
bus.subscribe(Topics.TAGS_CHANGED, lambda paths=None: heard.append(paths))
store = JsonStore(os.path.join(CFG, "t.json"))
t = Tags(store, bus)
check([x.name for x in t.all()][:2] == ["Important", "To do"] and not t.has_any() and t.of("/a") == (), "a few to start with; nothing has one")
check(t.put(["/a", "/b/c"], "Work") == ["/a", "/b/c"] and t.put(["/a"], "Work") == [] and heard == [["/a", "/b/c"]],
      "given: once, and said once")
t.put(["/a"], "holiday 2026")
check(t.of("/a") == ("Work", "holiday 2026") and t.real_name("HOLIDAY 2026") == "holiday 2026" and t.colour("holiday 2026"),
      "a new name becomes a tag, with a colour of its own")
check(sorted(t.paths("work")) == ["/a", "/b/c"] and t.count("Work") == 2, "everything that has it, however it is written")
t.take(["/b/c"], "Work")
check(t.paths("Work") == ["/a"] and t.of("/b/c") == (), "taken away")
check(t.rename_tag("Work", "Job") == ["/a"] and t.of("/a") == ("Job", "holiday 2026") and t.paths("Work") == [], "renamed: for all that have it")
check(refused(t.rename_tag, "Job", "holiday 2026") and refused(t.define, "a,b") and refused(t.define, "  ") and not problem_with("ok"),
      "names that are taken, or can't be")
again = Tags(store, EventBus())
check(again.of("/a") == ("Job", "holiday 2026") and [x.name for x in again.all()] == [x.name for x in t.all()], "kept between sessions")
t.arrange(["holiday 2026"])
check(t.all()[0].name == "holiday 2026", "in the order you put them")
t.delete_tag("Job")
check(t.of("/a") == ("holiday 2026",), "a tag deleted: off everything")

print("files that go elsewhere")
t = Tags(JsonStore(os.path.join(CFG, "t2.json")), bus)
t.put(["/x/one.txt", "/x/sub/two.txt", "/xy/three.txt"], "Work")
t.moved_many([("/x", "/new/x")])
check(t.paths("Work") and sorted(t.paths("Work")) == ["/new/x/one.txt", "/new/x/sub/two.txt", "/xy/three.txt"],
      "a folder moved: what is in it keeps its tags; one whose name only begins the same isn't touched")
t.moved_many([("/new/x/sub", "/copy")], keep=True)
check(t.of("/copy/two.txt") == ("Work",) and t.of("/new/x/sub/two.txt") == ("Work",), "copied: both have them")
t.moved_many([("sftp://h/a", "/z")])
t.put(["sftp://ann@h:22/dir/f"], "Work")
t.moved_many([("sftp://ann@h:22/dir", "sftp://ann@h:22/other")])
check(t.of("sftp://ann@h:22/other/f") == ("Work",), "on a server, too")
t.forget(t.below("/new/x"))
check(sorted(t.paths("Work")) == ["/copy/two.txt", "/xy/three.txt", "sftp://ann@h:22/other/f"], "deleted: forgotten")
many = Tags(JsonStore(os.path.join(CFG, "t3.json")), EventBus())
many.put([f"/big/{n % 100}/f{n}" for n in range(20_000)], "Work")
began = time.perf_counter()
many.moved_many([(f"/big/{n}", f"/moved/{n}") for n in range(50)])
check(time.perf_counter() - began < 2 and many.of("/moved/7/f107") == ("Work",) and many.of("/big/57/f57") == ("Work",),
      f"20,000 tagged files: quick ({(time.perf_counter() - began) * 1000:.0f} ms)")

print("tags in the files")
f = write(os.path.join(BASE, "a.txt"))
works = file_tags.write(f, ["probe"])
if not works:
    print("  --  this drive can't keep tags in files: that part isn't tested (PYX_TAGS_DIR=<folder> for another)")
else:
    check(file_tags.read(f) == ("probe",) and os.getxattr(f, "user.xdg.tags") == b"probe", "as Dolphin keeps them")
    file_tags.write(f, ["Work", "To do", "ü €"])
    if shutil.which("getfattr"):
        out = subprocess.run(["getfattr", "--only-values", "-n", "user.xdg.tags", f], capture_output=True).stdout.decode()
        check(out == "Work,To do,ü €", "another program reads the same")
    file_tags.write(f, [])
    check(file_tags.read(f) == () and "user.xdg.tags" not in os.listxattr(f), "none left: nothing left behind")
    os.symlink(f, os.path.join(BASE, "link"))
    check(not file_tags.write(os.path.join(BASE, "link"), ["x"]) and file_tags.read(f) == (), "a link's tag isn't put on what it leads to")
    os.chmod(f, 0o444)
    check(file_tags.read(f) == (), "a file that can't be written can be asked")
    os.chmod(f, 0o644)
check(file_tags.read_many(["/proc/self/stat"] * 3) in ([], [("/proc/self/stat", ())] * 3), "a drive that can't keep any: no trouble")
raw = file_tags.pack(["Work", "Urgent"], lambda n: "#e5534b" if n == "Urgent" else "", mac=True)
check(plistlib.loads(raw) == ["Work\n0", "Urgent\n6"] and file_tags.unpack(raw, mac=True) == ("Work", "Urgent"), "as Finder keeps them, with its colours")
check(file_tags.unpack(b"rubbish", mac=True) == () and file_tags.unpack(b"a,,b , a", mac=False) == ("a", "b"), "odd things in there do no harm")
t = Tags(JsonStore(os.path.join(CFG, "t4.json")), bus)
t.notice([("/p", ("work", "From Dolphin")), ("/q", ())])
check(t.of("/p") == ("Work", "From Dolphin") and t.real_name("from dolphin"), "tags found in files: known ones are ours, new ones become so")
t.put(["/q"], "Work")
t.notice([("/q", ())])
check(t.of("/q") == ("Work",), "a tag the file couldn't take (a write-protected drive) isn't lost because the file knows nothing")
t.written(["/q"])
t.notice([("/q", ())])
check(t.of("/q") == (), "...but one it had, and another program took away, is gone")

print("finding")
t.put(["/m/a.txt", "/m/b.txt"], "Work")
t.put(["/m/b.txt"], "To do")
query.set_tag_source(t.of)
E = lambda p: FileEntry(os.path.basename(p), p, os.path.dirname(p), False)   # noqa: E731
found = lambda text: [p for p in ("/m/a.txt", "/m/b.txt", "/m/c.txt") if query.compile_query(text).match(E(p))]   # noqa: E731
check(found("tag:work") == ["/m/a.txt", "/m/b.txt"] and found('tag:"to do"') == ["/m/b.txt"], "tag:work, tag:\"to do\"")
check(found("tag:work !tag:\"to do\"") == ["/m/a.txt"] and found("tag:later|todo|work b") == ["/m/b.txt"] and found("!tag:") == ["/m/c.txt"],
      "not that one; one of several; none at all")
check(query.scan_terms("tag:work x")[1] is False and query.wanted_tags('x tag:work|"to do"') == ["work", "to do"], "the index isn't asked about tags")

# ======================================================================
print("the app")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import badges, dialogs  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402
from explorer.ui.drag import DropSession  # noqa: E402
from explorer.ui.system_clipboard import paths_to_mime  # noqa: E402


def spin(cond=lambda: False, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    app.processEvents()
    return cond()


D = os.path.join(BASE, "docs")
for name in ("plan.txt", "notes.txt", "photo.jpg", "sub/deep.txt"):
    write(os.path.join(D, name))
P = lambda *n: os.path.join(D, *n)      # noqa: E731
if works:
    file_tags.write(P("photo.jpg"), ["Dolphin's"])
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
c, tags = ctx.commands, ctx.tags
tab = c.active_tab()
idle = lambda: not tab._loading and not ctx.jobs.running()      # noqa: E731
shown = lambda: sorted(e.name for e in tab.listing.visible)      # noqa: E731
tab.navigate(D)
spin(lambda: tab.path == D and idle())
if works:
    check(spin(lambda: tags.of(P("photo.jpg")) == ("Dolphin's",)), "a folder is opened: tags another program gave its files are seen")
menu = build_item_menu(ctx, tab, [e for e in tab.listing.visible if e.name in ("plan.txt", "notes.txt")])
sub = next(a.menu() for a in menu.actions() if a.text() == "Tags")
check([a.text() for a in sub.actions()][:3] == ["Important", "To do", "Work"] and "New tag…" in [a.text() for a in sub.actions()],
      "right-click → Tags: all of them")
next(a for a in sub.actions() if a.text() == "Work").trigger()
check(tags.of(P("plan.txt")) == ("Work",) and tags.of(P("notes.txt")) == ("Work",), "one click tags all that is selected")
if works:
    check(spin(lambda: file_tags.read(P("plan.txt")) == ("Work",)), "...and the files say so themselves")
c.set_tag([P("plan.txt")], "Important")
menu = build_item_menu(ctx, tab, [e for e in tab.listing.visible if e.name in ("plan.txt", "notes.txt")])
sub = next(a.menu() for a in menu.actions() if a.text() == "Tags")
acts = {a.text(): a.isChecked() for a in sub.actions() if a.isCheckable()}
check(acts["Work"] and not acts["Important   –"], "ticked when all have it, a dash when some do")
plan = next(e for e in tab.listing.visible if e.name == "plan.txt")
marks = badges.badges_for(ctx, tab.qmodel, plan)
check([b.tip for b in marks if b.kind == "tag"] == ["Tag: Work", "Tag: Important"], "a dot for each in the Badges column")
ctx.settings.set("view.visible_columns", ["name", "tags", "size"])
spin(timeout=0.1)
index = tab.qmodel.index_for_path(P("plan.txt"), 1)
check(tab.qmodel.columns[1] == "tags" and tab.qmodel.data(index) == "Work, Important", "a Tags column, for those who want it")
before = tab.qmodel.data(tab.qmodel.index_for_path(P("sub")), Qt.ItemDataRole.DecorationRole).cacheKey()
c.set_tag([P("sub")], "Work")
after = tab.qmodel.data(tab.qmodel.index_for_path(P("sub")), Qt.ItemDataRole.DecorationRole).cacheKey()
check(before != after, "without the Badges column: dots on the icon")
ctx.settings.set("view.visible_columns", ["name", "badges", "size", "type", "modified"])
tab.show_filter()
tab.filter_edit.setText("tag:important")
check(shown() == ["plan.txt"], "the filter: tag:important")
c.set_tag([P("notes.txt")], "Important")
check(shown() == ["notes.txt", "plan.txt"], "...which follows when a tag is given")
tab.hide_filter()

row = lambda name: next((main.sidebar.topLevelItem(i).child(j) for i in range(main.sidebar.topLevelItemCount())   # noqa: E731
                         for j in range(main.sidebar.topLevelItem(i).childCount())
                         if main.sidebar.topLevelItem(i).text(0) == "TAGS" and main.sidebar.topLevelItem(i).child(j).text(0) == name), None)
check(row("Work") is not None and row("Later") is None, "the sidebar lists the tags that something has")
main.sidebar._on_clicked(row("Work"), 0)
check(spin(lambda: tab.path == "tag:///Work" and idle() and shown() == ["notes.txt", "plan.txt", "sub"]), "a click on one: everything that has it")
check(tab.title == "Work" and "location" in tab.qmodel.columns and tab.current_folder is None and tab.place_bar.isVisible(),
      "...with the folder each is in, and a bar for the tag")
check(tab.listing.visible[0].path.startswith(D), "they are the real files, in their real places")
tab.view.select_paths([P("notes.txt")])
spin(lambda: tab.place_bar.button("Take the tag off").isEnabled(), 2)
tab.place_bar.button("Take the tag off").click()
check(spin(lambda: shown() == ["plan.txt", "sub"]), "“Take the tag off”: it leaves the list, the file stays")
check(os.path.exists(P("notes.txt")), "...really")
other = write(os.path.join(BASE, "other", "dropped.txt"))


class Event:
    def buttons(self): return Qt.MouseButton.LeftButton                         # noqa: E704
    def modifiers(self): return Qt.KeyboardModifier.NoModifier                  # noqa: E704
    def possibleActions(self): return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction   # noqa: E704, N802
    def setDropAction(self, action): pass                                       # noqa: E704, N802
    def accept(self): pass                                                      # noqa: E704
    def ignore(self): pass                                                      # noqa: E704


session = DropSession(ctx, paths_to_mime([other]))
plan_ = session.aim(Event(), "tag:///Work")
check(plan_.op == "tag" and session.describe("tag:///Work", plan_) == "Tag “dropped.txt” “Work”", "a file dragged onto a tag: it says so")
session.drop(Event(), "tag:///Work")
check(spin(lambda: shown() == ["dropped.txt", "plan.txt", "sub"]) and os.path.exists(other), "...and gets the tag, staying where it is")

print("...as files are renamed, moved, copied, deleted")
tab.navigate(D)
spin(lambda: tab.path == D and idle())
c.rename_to(tab, P("plan.txt"), "plan 2.txt")
check(spin(lambda: tags.of(P("plan 2.txt")) == ("Work", "Important") and not tags.of(P("plan.txt"))), "renamed: the tags go along")
os.makedirs(os.path.join(BASE, "elsewhere"))
c.set_tag([P("sub", "deep.txt")], "Later")
c.start_transfer([P("sub")], os.path.join(BASE, "elsewhere"), move=True)
E2 = lambda *n: os.path.join(BASE, "elsewhere", *n)      # noqa: E731
check(spin(lambda: tags.of(E2("sub")) == ("Work",) and tags.of(E2("sub", "deep.txt")) == ("Later",)), "a folder moved: its tag, and those of what is in it")
c.start_transfer([P("plan 2.txt")], os.path.join(BASE, "elsewhere"), move=False)
check(spin(lambda: tags.of(E2("plan 2.txt")) == ("Work", "Important")) and tags.of(P("plan 2.txt")), "copied: the copy has them too")
if works:
    check(spin(lambda: file_tags.read(E2("plan 2.txt")) == ("Work", "Important")), "...in the file as well")
spin(idle)
rec = next(r for r in ctx.history.records() if r.kind == "move")
c.undo_history([rec.id])
check(spin(lambda: tags.of(P("sub", "deep.txt")) == ("Later",) and not tags.of(E2("sub"))), "the move undone: back they go")
dialogs.confirm = lambda *a, **k: True
c.delete([P("plan 2.txt")])
check(spin(lambda: not os.path.exists(P("plan 2.txt")) and idle()) and tags.of(P("plan 2.txt")), "in the trash it keeps them...")
spin(lambda: ctx.history.records()[0].kind == "trash")
c.undo_history([ctx.history.records()[0].id])
check(spin(lambda: os.path.exists(P("plan 2.txt"))) and tags.of(P("plan 2.txt")) == ("Work", "Important"), "...so restoring brings them back")
c.delete([P("plan 2.txt")], permanent=True)
check(spin(lambda: not os.path.exists(P("plan 2.txt")) and not tags.of(P("plan 2.txt"))), "deleted for good: forgotten")

print("...and in Search")
c.open_search([BASE], name="tag:work")
search = ctx.utilities.windows[-1].tab
names = lambda: sorted(e.name for e in search.listing.visible)      # noqa: E731
check(spin(lambda: search._stats is not None and not search._running and names() == ["dropped.txt", "plan 2.txt", "sub"]),
      "tag:work finds them all under the folder")
check(not search._stats.built_now, "...without reading the disk for an index")
search.name_edit.setText("")
search._set_tags(["Later", "Important"])
check(spin(lambda: not search._running and names() == ["deep.txt", "notes.txt", "plan 2.txt"]), "the Tags filter: one of several")
search.kind_combo.setCurrentIndex(search.kind_combo.findData("files"))
search.ext_edit.setText("jpg")
check(spin(lambda: not search._running and names() == []), "...together with the other filters")
state = search.get_state()
check(state["spec"]["tags"] == ["Later", "Important"] and search.tags_btn.text() == "Later or Important", "it is remembered with the session")
ctx.utilities.close_all()

print("the tags themselves")
answers = iter(["Job", "New one"])
dialogs.ask_string = lambda *a, **k: next(answers)
c.open_tag("Work")
spin(lambda: tab.path == "tag:///Work" and idle())
c.rename_tag("Work")
check(spin(lambda: tab.path == "tag:///Job" and idle() and "dropped.txt" in shown()) and not tags.real_name("Work"), "renamed: everywhere, also in the open tab")
if works:
    check(spin(lambda: file_tags.read(other) == ("Job",)), "...and in the files")
c.new_tag([P("photo.jpg")])
check("New one" in tags.of(P("photo.jpg")), "a new one, given at once")
c.open_settings("tags")
page = next(w.tab for w in ctx.utilities.windows if w.tab.KIND == "settings").pages["tags"].custom
check(any("Job" in page.list.item(i).text() for i in range(page.list.count())), "Settings → Files → Tags lists them")
ctx.utilities.close_all()
c.delete_tag("Job")
check(not tags.paths("Job") and spin(lambda: tab.path != "tag:///Job") and os.path.exists(other), "deleted: off everything; the files stay")
if works:
    check(spin(lambda: file_tags.read(other) == ()), "...and out of the files")
    file_tags.write(P("sub", "deep.txt"), ["Hidden away"])
    write(P("a", "b", "c", "x.txt"))
    file_tags.write(P("a", "b", "c", "x.txt"), ["Hidden away"])
    c.find_tags_in(D)
    check(spin(lambda: sorted(tags.paths("Hidden away")) == [P("a", "b", "c", "x.txt"), P("sub", "deep.txt")]), "a whole tree looked through for tags")
    ctx.settings.set("tags.in_files", False)
    c.set_tag([P("notes.txt")], "Secret")
    spin(timeout=0.3)
    check("Secret" not in file_tags.read(P("notes.txt")), "switched off in Settings: the files aren't touched")

print("\nTAGS TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
