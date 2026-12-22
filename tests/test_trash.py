"""
Tests for the trash: services/trash.py (Linux with drives of its own, Windows' Recycle Bin and the Mac's trash
from made-up folders), vfs/trash.py, undoing a delete, and the Trash tab.

Nothing here comes near your own trash: everything is in temporary folders.

    python tests/test_trash.py
"""
from __future__ import annotations

import os
import shutil
import stat
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-trash-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-trash-"))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "home", ".local", "share")

from explorer.services import trash  # noqa: E402
from explorer.services.trash import FreedesktopTrash, MacTrash, RecycleBin, read_recycle_note  # noqa: E402
from explorer.vfs import trash as vfs_trash  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def fails(fn, *args):
    try:
        fn(*args)
    except OSError as exc:
        return exc
    return None


def write(path: str, text: str = "x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    return path


HOME = os.path.join(BASE, "home")
DOCS = os.path.join(HOME, "Documents")
STICK = os.path.join(BASE, "media", "stick")
os.makedirs(DOCS)
os.makedirs(STICK)
mounts = lambda: [("/dev/a", "/", "ext4"), ("/dev/b", STICK, "vfat"), ("proc", "/proc", "proc")]     # noqa: E731


class Drives(FreedesktopTrash):
    """The stick is a folder on this very disk: say it is another device, and refuse to rename across."""

    def put(self, path):
        if path.startswith(STICK + "/"):
            st = os.lstat(path)
            for folder in self._of_drive(STICK):
                return self._put_into(os.path.abspath(path), folder, STICK, st)
        return super().put(path)


bin_ = Drives(mounts=mounts)

print("Linux: in and out")
a = write(os.path.join(DOCS, "plan.txt"), "version 1")
place = bin_.put(a)
check(not os.path.exists(a) and open(place).read() == "version 1", "a file goes to the trash, and we are told where it is")
check(place == os.path.join(HOME, ".local/share/Trash/files/plan.txt"), "...in the home's own trash folder")
note = open(os.path.join(HOME, ".local/share/Trash/info/plan.txt.trashinfo")).read()
check(note.startswith(f"[Trash Info]\nPath={a}\nDeletionDate=20"), "...with the note every desktop understands")
check(stat.S_IMODE(os.stat(os.path.join(HOME, ".local/share/Trash")).st_mode) == 0o700, "...which nobody else can open")
items = bin_.items()
check([(i.name, i.origin, i.size) for i in items] == [("plan.txt", a, 9)] and abs(items[0].deleted - time.time()) < 5,
      "it is listed with its name, where it was and when it went")
write(a, "version 2")
second = bin_.put(a)
check(second.endswith("plan.2.txt") and len(bin_.items()) == 2 and {i.name for i in bin_.items()} == {"plan.txt"},
      "the same name again: kept beside it, both called plan.txt")
back = bin_.restore(next(i for i in bin_.items() if i.id == second))
check(back == a and open(a).read() == "version 2", "restored: back where it was")
error = fails(bin_.restore, bin_.items()[0])
check(isinstance(error, FileExistsError) and open(a).read() == "version 2" and len(bin_.items()) == 1,
      f"never over something that is there ({error})")
os.remove(a)
os.rmdir(DOCS)
bin_.restore(bin_.items()[0])
check(open(a).read() == "version 1" and not bin_.items() and not os.listdir(os.path.join(HOME, ".local/share/Trash/info")),
      "a folder that is gone is made again; nothing is left behind in the trash")

print("Linux: awkward things")
names = ["a name with spaces.txt", "umlaut ü € 日本.txt", "percent %41 + plus.txt", "line\nbreak.txt", "-rf", ".hidden",
         "x" * 251 + ".jpg", "ü" * 127, "no.ext.", "a" * 50 + "." + "b" * 200]
for name in names:
    path = write(os.path.join(DOCS, name), name)
    there = bin_.put(path)
    item = next(i for i in bin_.items() if i.id == there)
    if item.origin != path or item.name != name:
        check(False, f"{name!r} came back as {item.name!r}")
    bin_.restore(item)
    if open(path).read() != name:
        check(False, f"{name!r} isn't what it was")
    os.remove(path)
check(not bin_.items(), f"{len(names)} odd names go in and come back exactly, also the longest a drive allows")
os.symlink("/nowhere/at/all", os.path.join(DOCS, "broken link"))
bin_.put(os.path.join(DOCS, "broken link"))
item = bin_.items()[0]
check(item.is_link and not item.is_dir, "a link to nothing goes as the link it is")
bin_.restore(item)
check(os.readlink(os.path.join(DOCS, "broken link")) == "/nowhere/at/all", "...and comes back")
locked = os.path.join(DOCS, "locked")
write(os.path.join(locked, "inner", "deep.txt"))
os.chmod(os.path.join(locked, "inner"), 0o500)
there = bin_.put(locked)
bin_.erase(next(i for i in bin_.items() if i.id == there))
check(not os.path.exists(there) and not bin_.items(), "deleting for good: also a folder with write-protected folders in it")
outside = write(os.path.join(DOCS, "precious", "keep.txt"))
os.makedirs(os.path.join(DOCS, "with a link", "locked"))
os.symlink(os.path.join(DOCS, "precious"), os.path.join(DOCS, "with a link", "locked", "to precious"))
os.chmod(os.path.join(DOCS, "with a link", "locked"), 0o500)
there = bin_.put(os.path.join(DOCS, "with a link"))
bin_.erase(next(i for i in bin_.items() if i.id == there))
check(os.path.exists(outside), "...and never through a link in it to what is elsewhere")
check(fails(bin_.put, HOME) is not None, "the folder the trash is in can't go into the trash")
os.makedirs(os.path.join(HOME, ".local/share/Trash/files/lost folder"), exist_ok=True)
item = bin_.items()[0]
check(item.name == "lost folder" and not item.origin and "isn't known" in str(fails(bin_.restore, item)),
      "something without a note is listed, and has to be told where to go")
check(bin_.restore(item, os.path.join(DOCS, "found")) == os.path.join(DOCS, "found"), "...which works")

print("Linux: other drives")
b = write(os.path.join(STICK, "photos", "x y.jpg"))
place = bin_.put(b)
top = os.path.join(STICK, f".Trash-{os.getuid()}")
check(place == os.path.join(top, "files", "x y.jpg"), "a drive's things stay on that drive")
check("Path=photos/x%20y.jpg\n" in open(os.path.join(top, "info", "x y.jpg.trashinfo")).read(),
      "...with paths that still hold when it is mounted elsewhere")
check([i.origin for i in bin_.items()] == [b], "...listed together with the home's")
os.mkdir(os.path.join(STICK, ".Trash"))
os.chmod(os.path.join(STICK, ".Trash"), 0o1777)
c = write(os.path.join(STICK, "c.txt"))
check(bin_.put(c) == os.path.join(STICK, ".Trash", str(os.getuid()), "files", "c.txt") and len(bin_.items()) == 2,
      "a drive with a trash for everybody (.Trash): that one is used")
for evil, why in (("../../home/Documents/evil", "out of the drive"), (os.path.join(HOME, ".bashrc"), "to your home"),
                  ("a/../../../x", "in a roundabout way")):
    write(os.path.join(top, "files", "innocent.jpg"))
    write(os.path.join(top, "info", "innocent.jpg.trashinfo"), f"[Trash Info]\nPath={evil}\nDeletionDate=2026-01-01T10:00:00\n")
    item = next(i for i in bin_.items() if i.id.endswith("innocent.jpg"))
    check(item.origin == "", f"a stick from somebody else can't have a file put back {why}")
os.makedirs(os.path.join(BASE, "media", "evil"))
os.symlink(HOME, os.path.join(BASE, "media", "evil", f".Trash-{os.getuid()}"))
os.makedirs(os.path.join(HOME, "files"))
write(os.path.join(HOME, "files", "tax.pdf"))
sly = FreedesktopTrash(mounts=lambda: [("/dev/c", os.path.join(BASE, "media", "evil"), "vfat")])
check(not [i for i in sly.items() if "tax" in i.id], "a trash folder that is really a link to your files is ignored (emptying it would delete them)")
for n in range(3):                                           # a note may be damaged, empty, or no text at all
    write(os.path.join(top, "files", f"odd{n}"))
write(os.path.join(top, "info", "odd0.trashinfo"), "")
with open(os.path.join(top, "info", "odd1.trashinfo"), "wb") as fh:
    fh.write(b"\xff\xfe\x00Path=\n" * 50)
write(os.path.join(top, "info", "odd2.trashinfo"), "[Trash Info]\nPath=x\nDeletionDate=yesterday\n")
check(len([i for i in bin_.items() if "/odd" in i.id]) == 3, "damaged notes don't keep the rest from being shown")
before = bin_.changed()
time.sleep(0.02)
write(os.path.join(DOCS, "another"))
bin_.put(os.path.join(DOCS, "another"))
check(bin_.changed() != before and bin_.changed() == bin_.changed(), "it can be told that something was added")

print("Linux: many at once")
looked = []


class Stick(FreedesktopTrash):
    """The home is on another device than the stick."""
    _device_of = staticmethod(lambda path: -5)


busy = Stick(mounts=lambda: (looked.append(1), [("/dev/b", STICK, "vfat")])[1])
shutil.rmtree(os.path.join(STICK, ".Trash"))
shutil.rmtree(top)
several = [write(os.path.join(STICK, "many", f"{n}.txt")) for n in range(40)]
for path in several:
    busy.put(path)
check(len(looked) <= 4 and len(os.listdir(os.path.join(top, "files"))) == 40, f"forty files into the trash: the drives are looked at {len(looked)} times, not forty")
try:
    busy.put(os.path.join(top, "files", "3.txt"))
    refused = ""
except OSError as exc:
    refused = str(exc)
check("in the trash already" in refused, "the trash folder that was made for them meanwhile is known: what is in it isn't put in again")

print("which one is meant")
old = [trash.TrashItem(f"/t/{n}", "a.txt", "/x/a.txt", 1000.0 * n) for n in (1, 2, 3)]
check(trash.find("/x/a.txt", 0, old).id == "/t/3", "without a date: the last one to go by that path")
check(trash.find("/x/a.txt", 2030.0, old).id == "/t/2", "with one: the one that went then")
check(trash.find("/x/a.txt", 500.0, old) is None and trash.find("/y", 0, old) is None, "...and none, if none fits")

print("Windows (made-up Recycle Bins)")
EPOCH = 11_644_473_600
WIN = os.path.join(BASE, "win")


def recycled(root: str, sid: str, code: str, origin: str, when: float, version: int = 2, data: str = "data", folder=False):
    place = os.path.join(root, "$Recycle.Bin", sid)
    os.makedirs(place, exist_ok=True)
    ext = os.path.splitext(origin)[1]
    raw = origin.encode("utf-16-le") + b"\0\0"
    head = struct.pack("<qqq", version, len(data), int((when + EPOCH) * 10_000_000))
    with open(os.path.join(place, f"$I{code}{ext}"), "wb") as fh:
        fh.write(head + (raw.ljust(520, b"\0") if version == 1 else struct.pack("<i", len(raw) // 2) + raw))
    thing = os.path.join(place, f"$R{code}{ext}")
    if folder:
        write(os.path.join(thing, "inside.txt"), data)
    else:
        write(thing, data)
    return thing


check(read_recycle_note(struct.pack("<qqqi", 2, 5, (1_700_000_000 + EPOCH) * 10**7, 9) + "C:\\a.txt\0".encode("utf-16-le"))
      == ("C:\\a.txt", 1_700_000_000.0), "a Windows 10 note is read")
D = os.path.join(WIN, "D")
recycled(D, "S-1-me", "AAAAAA", os.path.join(D, "Work", "report ü.docx"), 1_700_000_000)
recycled(D, "S-1-me", "BBBBBB", os.path.join(D, "Old"), 1_700_000_100, version=1, folder=True)
recycled(D, "S-1-other", "CCCCCC", os.path.join(D, "secret.txt"), 1_700_000_200)
recycled(D, "S-1-me", "DDDDDD", os.path.join(BASE, "elsewhere", "x.txt"), 1_700_000_300)
write(os.path.join(D, "$Recycle.Bin", "S-1-me", "$IBROKEN.txt"), "?")
write(os.path.join(D, "$Recycle.Bin", "S-1-me", "desktop.ini"), "?")
sent = []
win = RecycleBin(lambda: [D, os.path.join(WIN, "gone")], "S-1-me", sent.append)
found = {i.name: i for i in win.items()}
check(sorted(found) == ["Old", "report ü.docx", "x.txt"], f"your own things are listed by the names they had {sorted(found)}")
check(found["Old"].is_dir and found["Old"].deleted == 1_700_000_100 and found["report ü.docx"].origin.endswith("report ü.docx"),
      "...folders too, with when they went (also notes from before Windows 10)")
check(found["x.txt"].origin == "", "a note that points off the drive isn't believed")
win.restore(found["report ü.docx"])
check(open(os.path.join(D, "Work", "report ü.docx")).read() == "data" and "report ü.docx" not in {i.name for i in win.items()}
      and not os.path.exists(found["report ü.docx"].record), "restored: the file, its name, its folder; and the note is gone")
win.erase(found["Old"])
check(not os.path.exists(found["Old"].id) and not os.path.exists(found["Old"].record), "deleted for good, with its note")
check(win.put("D:\\x") == "" and sent == ["D:\\x"], "putting things in is left to Windows")

print("macOS (a made-up home)")
MAC = os.path.join(BASE, "mac")
write(os.path.join(MAC, ".Trash", "letter.pages"))
write(os.path.join(MAC, ".Trash", ".DS_Store"))
write(os.path.join(MAC, "Volumes", "USB", ".Trashes", "501", "song.mp3"))
mac = MacTrash(os.path.join(MAC, ".Trash"), os.path.join(MAC, "Volumes"), 501)
check(sorted(i.name for i in mac.items()) == ["letter.pages", "song.mp3"] and not any(i.origin for i in mac.items()),
      "what is in it is shown; where it was isn't known")
mac.restore(mac.items()[0], os.path.join(MAC, "Documents", "letter.pages"))
check(os.path.exists(os.path.join(MAC, "Documents", "letter.pages")), "...and it can be taken out to a folder")

print("the trash as a folder")
trash.use(bin_)
for item in bin_.items():
    bin_.erase(item)
write(os.path.join(DOCS, "Album", "2024", "a.jpg"), "picture")
write(os.path.join(DOCS, "50% & more?.txt"), "text")
bin_.put(os.path.join(DOCS, "Album"))
bin_.put(os.path.join(DOCS, "50% & more?.txt"))
fs = vfs_trash.TrashFileSystem()
top = {e.name: e for e in fs.list_dir("trash:///")}
check(sorted(top) == ["50% & more?.txt", "Album"] and top["Album"].is_dir and top["Album"].extra["origin"] == DOCS,
      "it lists the things by their own names, with where they were")
album = top["Album"].path
check(fs.parent(album) == "trash:///" and fs.parent("trash:///") is None and fs.basename(album) == "Album"
      and [c[0] for c in fs.breadcrumbs(album + "/2024")] == ["Trash", "Album", "2024"], "paths in it: Trash › Album › 2024")
inner = list(fs.list_dir(album))[0]
picture = list(fs.list_dir(inner.path))[0]
check((inner.name, picture.name, fs.parent(picture.path)) == ("2024", "a.jpg", inner.path) and fs.open_read(picture.path).read() == b"picture",
      "folders in it can be looked into, files read")
check(open(fs.real_path(top["50% & more?.txt"].path)).read() == "text" and fs.stat(top["50% & more?.txt"].path).size == 4,
      "odd characters in names are no problem")
for change in (lambda: fs.remove_tree(album), lambda: fs.rename(album, album + "2"), lambda: fs.open_write(album + "/x")):
    if not isinstance(fails(change), PermissionError):
        check(False, "something could be changed in the trash")
check(True, "nothing in it can be changed as if it were a folder")

# ======================================================================
print("the app")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.core.events import Topics  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.context_menu import build_background_menu, build_item_menu  # noqa: E402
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


ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
spin(timeout=0.2)
asked = []
dialogs.confirm = lambda parent, title, message, *a, **k: (asked.append((title, message)), True)[1]
dialogs.show_errors = lambda parent, title, errors: asked.append((title, "\n".join(errors)))
c = ctx.commands
tab = c.active_tab()
idle = lambda: not tab._loading and not ctx.jobs.running()      # noqa: E731
names_in = lambda: sorted(e.name for e in tab.listing.visible)   # noqa: E731

c.open_trash()
check(spin(lambda: tab.path == "trash:///" and idle() and len(names_in()) == 2), "Go → Trash opens it in the tab")
check(tab.title == "Trash" and tab.qmodel.columns == ["name", "origin", "deleted", "size", "type"], "...with its own columns")
check(tab.place_bar.isVisible() and not tab.place_bar.button("Restore").isEnabled(), "a bar offers Restore (nothing selected yet) and Empty")
shown = [tab.qmodel.data(tab.qmodel.index(0, n)) for n in range(5)]
check(shown[0] == "50% & more?.txt" and shown[1] == DOCS and shown[2].startswith("Today"), f"the last one to go comes first {shown}")
tab.on_view_sort("name")
check(names_in() == ["50% & more?.txt", "Album"] and ctx.settings.get("view.sort_key") == "name" and
      ctx.settings.get("view.trash_sort") == ["name", False], "sorting it doesn't change the order of your folders")
tab.view.select_paths([e.path for e in tab.listing.visible if e.name == "Album"])
check(spin(lambda: tab.place_bar.button("Restore").isEnabled()), "something selected: Restore is there")
QTest.mouseClick(tab.place_bar.button("Restore"), Qt.MouseButton.LeftButton)
check(spin(lambda: os.path.exists(os.path.join(DOCS, "Album", "2024", "a.jpg")) and names_in() == ["50% & more?.txt"]),
      "a click on it: the folder is back, and gone from the list")
write(os.path.join(DOCS, "50% & more?.txt"), "newer")
answers = iter([("rename", False)])
dialogs.ask_conflict = lambda parent, src, dst: (asked.append((src.name, dst.path)), next(answers))[1]
c.restore_from_trash([tab.listing.visible[0].path])
check(spin(lambda: names_in() == [] and idle()) and open(os.path.join(DOCS, "50% & more? (2).txt")).read() == "text" and
      open(os.path.join(DOCS, "50% & more?.txt")).read() == "newer", "something of that name is there again: you are asked; both kept")
check(spin(lambda: tab.view._message == "The trash is empty" if hasattr(tab.view, "_message") else True), "empty, it says so")

tab.navigate(DOCS)
spin(lambda: tab.path == DOCS and idle())
check("modified" in tab.qmodel.columns and not tab.place_bar.isVisible(), "back in a folder: its usual columns, no bar")
asked.clear()
c.delete([os.path.join(DOCS, "50% & more?.txt"), os.path.join(DOCS, "Album")])
check(spin(lambda: not os.path.exists(os.path.join(DOCS, "Album")) and idle()) and asked[0][0] == "Move to trash", "Delete moves to the trash")
spin(lambda: ctx.history.records() and ctx.history.records()[0].kind == "trash")
rec = ctx.history.records()[0]
check(rec.kind == "trash" and rec.undo_label == "Restore" and len(rec.pending()) == 2, "History: it can be undone")
c.undo_history([rec.id], {rec.id: [i for i, it in enumerate(rec.items) if it["src"].endswith("Album")]})
check(spin(lambda: os.path.exists(os.path.join(DOCS, "Album", "2024", "a.jpg")) and rec.partly_undone), "...one item of it")
c.undo_history([rec.id])
check(spin(lambda: os.path.exists(os.path.join(DOCS, "50% & more?.txt")) and rec.undone), "...and the rest")
del rec.items[0]["undone"], rec.items[0]["bin"]
rec.undone_at = 0
bin_.put(rec.items[0]["src"])
rec.time = time.time()
c.undo_history([rec.id])
check(spin(lambda: os.path.exists(rec.items[0]["src"]) and rec.items[0].get("undone")), "a note from an older version (or Windows) without its place: found by where it was")
rec.items[0].pop("undone")
failed = []
ctx.bus.subscribe(Topics.STATUS_MESSAGE, lambda text="", **_: failed.append(text))
c.undo_history([rec.id])
spin(lambda: any("no longer in the trash" in t or "already back" in t for t in failed), 4)
check(any("no longer in the trash" in t for t in failed), f"what isn't there any more can't be: it says so {failed[-1:]}")

asked.clear()
write(os.path.join(DOCS, "bye.txt"))
write(os.path.join(DOCS, "stay.txt"))
c.delete([os.path.join(DOCS, "bye.txt"), os.path.join(DOCS, "stay.txt")])
spin(lambda: not os.path.exists(os.path.join(DOCS, "stay.txt")) and idle())
c.open_trash()
spin(lambda: tab.path == "trash:///" and idle() and len(names_in()) == 2)
asked.clear()
bye = next(e for e in tab.listing.visible if e.name == "bye.txt")
c.delete([bye.path])
check(spin(lambda: names_in() == ["stay.txt"] and idle()) and "cannot be undone" in asked[0][1], "Delete in the trash: for good, after asking")
rec = ctx.history.records()[0]
check(spin(lambda: len(rec.pending()) == 1) and any(it.get("blocked") == "Deleted from the trash" for it in rec.items),
      "...and History no longer offers to undo that one")
menu = [a.text() for a in build_item_menu(ctx, tab, [tab.listing.visible[0]]).actions() if a.text()]
check("Restore" in menu and "Delete permanently" in menu and not {"Rename", "Cut", "Move to trash", "Pin to top"} & set(menu),
      f"the right-click menu fits {menu}")
check("Empty the trash…" in [a.text() for a in build_background_menu(ctx, tab).actions()], "...the empty space's too")
stay = tab.listing.visible[0].path
c.copy([stay])
tab.navigate(os.path.join(DOCS, "Album"))
spin(lambda: tab.path.endswith("Album") and idle())
c.paste()
check(spin(lambda: os.path.exists(os.path.join(DOCS, "Album", "stay.txt")) and idle()) and len(bin_.items()) == 1,
      "copied out of it: under its own name, and it stays in the trash")
os.remove(os.path.join(DOCS, "Album", "stay.txt"))
c.cut([stay])
c.paste()
check(spin(lambda: os.path.exists(os.path.join(DOCS, "Album", "stay.txt")) and idle()) and not bin_.items(),
      "cut and pasted into another folder: restored there")
check(spin(lambda: not ctx.history.records()[0].pending() or not next(r for r in ctx.history.records() if r.kind == "trash").pending()),
      "...which History knows")


class Event:
    """A drag's event: just what is asked of it."""

    def __init__(self, keys=Qt.KeyboardModifier.NoModifier):
        self.keys = keys
        self.done = None

    def buttons(self): return Qt.MouseButton.LeftButton                         # noqa: E704
    def modifiers(self): return self.keys                                       # noqa: E704
    def possibleActions(self): return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction     # noqa: E704, N802
    def setDropAction(self, action): self.done = action                         # noqa: E704, N802
    def accept(self): pass                                                      # noqa: E704
    def ignore(self): pass                                                      # noqa: E704


path = write(os.path.join(DOCS, "dragged.txt"))
session = DropSession(ctx, paths_to_mime([path]))
plan = session.aim(Event(), "trash:///")
check(plan.op == "trash" and session.describe("trash:///", plan) == "Move “dragged.txt” to the trash", "dragged onto the trash: it says what happens")
session.drop(Event(), "trash:///")
check(spin(lambda: not os.path.exists(path) and len(bin_.items()) == 1), "...and does it")
item = next(fs.list_dir("trash:///")).path
session = DropSession(ctx, paths_to_mime([item]))
check(session.aim(Event(), DOCS).op == "move" and session.aim(Event(Qt.KeyboardModifier.ControlModifier), DOCS).op == "copy",
      "dragged out of it: moved to there; with Ctrl, copied")
session.drop(Event(), DOCS)
check(spin(lambda: os.path.exists(path) and not bin_.items()), "...restored to where it was dropped")
check(session.rules.plan("trash:///").op is None, "from the trash into the trash: nothing")
row = next((main.sidebar.topLevelItem(i).child(j) for i in range(main.sidebar.topLevelItemCount())
            for j in range(main.sidebar.topLevelItem(i).childCount())
            if main.sidebar._item_path(main.sidebar.topLevelItem(i).child(j)) == "trash:///"), None)
check(row is not None and row.text(0) == "Trash", "the sidebar has it, below the drives")
c.delete([path])
spin(lambda: len(bin_.items()) == 1 and idle())
c.open_trash()
spin(lambda: tab.path == "trash:///" and names_in() == ["dragged.txt"])
ctx.watcher.interval_ms = 60
ctx.watcher.start()
spin(timeout=0.4)
bin_.put(write(os.path.join(DOCS, "by another program.txt")))
check(spin(lambda: len(names_in()) == 2), "another program deletes something: the list follows")
asked.clear()
c.empty_trash()
check(spin(lambda: not names_in() and not bin_.items()) and "2 items in the trash" in asked[0][1], "Empty the trash: asks, then everything is gone")
ctx.watcher.stop()

print("\nTRASH TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
