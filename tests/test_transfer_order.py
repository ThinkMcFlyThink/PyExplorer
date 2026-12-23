"""
Tests for the order files are copied in: core/transfer_order.py, the engine, core/forecast.py, and the three places
it is chosen in.

    python tests/test_transfer_order.py

1. The orders themselves, on lists: each of them, one folder at a time, small files together, strictly by size;
   a folder right before its first file, or all of them first; nothing lost, whatever comes in.
2. The engine: what really arrives when, for copies, moves and syncs; another order while it runs, or is paused;
   cancelled: no folder without files stays; a folder that can't be made.
3. The time left, by bytes and by files.
4. Settings, the Sync view with its saved syncs, and the transfer window.
"""
from __future__ import annotations

import ntpath
import os
import random
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-order-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-order-share-")       # (a trash of its own)

from PySide6.QtWidgets import QApplication  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.forecast import Forecast  # noqa: E402
from explorer.core.paths import folder_of  # noqa: E402
from explorer.core.transfer_model import FileItem  # noqa: E402
from explorer.core.transfer_order import (AUTO, LARGEST, MB, NAME, NEWEST, OLDEST, ORDERS, SMALLEST, How,  # noqa: E402
                                          how_from, in_order)
from explorer.services.sync.model import SyncSetup  # noqa: E402

KB = 1024
app = QApplication([])
ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()
engine, settings = ctx.transfers, ctx.settings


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


# ----------------------------------------------------------------------------------------------------
print("the orders")


def item(rel, size=0, when=0.0, action="file", top=0, **more):
    return FileItem(f"/from/{rel}", f"/to/{rel}", rel, size, action == "mkdir", action, top, mtime=when, **more)


def folder(rel, **more):
    return item(rel, action="mkdir", **more)


def names(files):
    return [f.rel + ("/" if f.action == "mkdir" else "") for f in files]


# As the engine finds them: each folder before what is in it, names in no order.
FOUND = [folder("P"), item("P/f10", 5 * MB, 50), item("P/f9", 300, 20), folder("P/b"), item("P/b/x", 9 * MB, 10), item("P/b/w", 20, 60),
         folder("P/empty"), folder("P/a"), folder("P/a/deep"), item("P/a/deep/z", 2 * MB, 30), item("P/a/y", 700 * KB, 40), item("P/f1", MB, 70)]


def ordered(files=FOUND, **how):
    return names(in_order(files, How(**how)))


check(ordered() == names(FOUND), "automatic: just as they are found")
check(ordered(by=NAME) == ["P/", "P/empty/", "P/f1", "P/f9", "P/f10", "P/a/", "P/a/y", "P/a/deep/", "P/a/deep/z", "P/b/", "P/b/w", "P/b/x"],
      "by name: folder by folder, 9 before 10, what is in a folder itself before its sub-folders")
check(ordered(by=SMALLEST) == ["P/", "P/empty/", "P/b/", "P/b/w", "P/f9", "P/a/", "P/a/y", "P/f1", "P/a/deep/", "P/a/deep/z", "P/f10", "P/b/x"],
      "the smallest first, strictly, whatever folder they are in; each folder right before its first file")
check(ordered(by=SMALLEST, together=MB) == ["P/", "P/f9", "P/b/", "P/b/w", "P/empty/", "P/a/", "P/a/y", "P/f1", "P/a/deep/", "P/a/deep/z", "P/f10",
                                            "P/b/x"], "those below 1 MB together: folder by folder, as they were found; one of exactly 1 MB is not below it")
check(ordered(by=LARGEST) == ["P/", "P/b/", "P/b/x", "P/f10", "P/a/", "P/a/deep/", "P/a/deep/z", "P/f1", "P/a/y", "P/f9", "P/b/w", "P/empty/"],
      "the largest first")
check(ordered(by=LARGEST, together=MB)[-5:] == ["P/f1", "P/f9", "P/b/w", "P/empty/", "P/a/y"], "...the small ones together at the end")
check([n for n in ordered(by=NEWEST) if n[-1] != "/"] == ["P/f1", "P/b/w", "P/f10", "P/a/y", "P/a/deep/z", "P/f9", "P/b/x"], "the newest first")
check([n for n in ordered(by=OLDEST) if n[-1] != "/"] == ["P/b/x", "P/f9", "P/a/deep/z", "P/a/y", "P/f10", "P/b/w", "P/f1"], "the oldest first")
check([n for n in ordered(by=LARGEST, each_folder=True) if n[-1] != "/"] == ["P/f10", "P/f1", "P/f9", "P/a/y", "P/a/deep/z", "P/b/x", "P/b/w"],
      "one folder at a time: the largest first in each")
folders = [n for n in names(FOUND) if n[-1] == "/"]
check(all(ordered(by=by, folders_first=True)[:5] == folders for by in ORDERS), "all folders first, in every order")
check(ordered(folders_first=True)[5:] == [n for n in names(FOUND) if n[-1] != "/"], "...then automatic: the files as they were found")

sync = [folder("new"), folder("new/in"), item("new/r", action="rename"), item("r", action="rename"), item("new/in/a", 5), item("b", 9)]
check(ordered(sync) == ["new/", "new/r", "r", "new/in/", "new/in/a", "b"], "a sync: folders come when they are needed there, too")
check(ordered(sync, by=LARGEST) == ["new/", "new/r", "r", "b", "new/in/", "new/in/a"], "what is renamed comes before what is copied")
twice = [folder("P"), item("P/a", 1), folder("P", top=1), item("P/b", 2, top=1)]
check(in_order(twice, How(LARGEST)) == [twice[2], twice[3], twice[0], twice[1]], "two folders of one name, merged: each before its own files")
check(how_from({}) == How(AUTO, False, 0, False) and how_from({"order": "?", "order_scope": "folder", "order_group_mb": 2, "folders_first": 1}) ==
      How(AUTO, True, 2 * MB, True), "from the settings; an order nobody knows is the automatic one")

backslashes = [FileItem(f"D:\\{rel}", f"E:\\to\\{rel}", rel.replace("\\", "/"), size, size < 0, "mkdir" if size < 0 else "file")
               for rel, size in (("P", -1), ("P\\f10", 9), ("P\\b", -1), ("P\\b\\x", 5), ("P\\f9", 7))]
check(all([f.rel for f in in_order(backslashes, how, parent)] == wanted for parent in (folder_of, ntpath.dirname) for how, wanted in
          ((How(SMALLEST), ["P", "P/b", "P/b/x", "P/f9", "P/f10"]), (How(NAME), ["P", "P/f9", "P/f10", "P/b", "P/b/x"]))), "Windows' paths, the same")

rng = random.Random(4)


def found(n):
    """A tree as deep as it comes, in the order it would be found in."""
    out, open_ = [], [""]
    while len(out) < n:
        while len(open_) > 1 and rng.random() < 0.3:
            open_.pop()
        rel = f"{open_[-1]}{'/' if open_[-1] else ''}{rng.choice('abcXYZ')}{len(out)}"
        kind = rng.choices(("file", "mkdir", "rename", "link"), (10, 4, 1, 1))[0]
        out.append(item(rel, rng.choice((0, 10, 10, 500, MB, 3 * MB)) if kind == "file" else 0, rng.randrange(50), kind))
        if kind == "mkdir":
            open_.append(rel)
    return out


def right(files, out, how):
    """The three things that hold in every order; and each folder no earlier than it has to be."""
    place = {f.dst: n for n, f in enumerate(out)}
    if sorted(map(id, files)) != sorted(map(id, out)) or any(f.dst and place.get(folder_of(f.dst), -1) >= place[f.dst] for f in out):
        return False
    if how.folders_first:
        return all(f.action == "mkdir" for f in out[:sum(f.action == "mkdir" for f in out)])
    holds = {folder_of(f.dst) for f in files if f.action != "mkdir"}
    while more := {folder_of(d) for d in holds} - holds:
        holds |= more
    return all(f.dst not in holds or folder_of(after.dst) == f.dst for f, after in zip(out, out[1:]) if f.action == "mkdir")


tried = 0
for _ in range(60):
    files = found(rng.randrange(1, 120))
    check_auto = in_order(files, How()) == files
    for by in ORDERS:
        for how in (How(by), How(by, True), How(by, False, MB), How(by, True, MB), How(by, False, 0, True)):
            out = in_order(files, how)
            assert right(files, out, how) and check_auto, (how, names(files), names(out))
            tried += 1
check(tried == 1800, "1,800 trees and orders: nothing lost, folders before what is in them and right before their first file")
deep = [folder("/".join("d" * n)) for n in range(1, 3001)]
deep.append(item(deep[-1].rel + "/f", 1))
check(all(in_order(deep, How(by)) == deep for by in (AUTO, NAME, SMALLEST)), "3,000 folders inside each other")
many = found(100_000)
took = {}
for by in ORDERS:
    began = time.monotonic()
    in_order(many, How(by, by == OLDEST, MB))
    took[by] = round(time.monotonic() - began, 2)
check(max(took.values()) < 5, f"100,000 of them are put in order in no time {took}")


# ----------------------------------------------------------------------------------------------------
print("what is really copied when")
root = tempfile.mkdtemp(prefix="pyx-order-files-")
settings.set("transfers.popup", "problems")
settings.set("transfers.conflicts", "skip")                      # (no question may wait for an answer here)


def path(*parts):
    return os.path.join(root, *parts)


def write(where, size, when=None):
    os.makedirs(os.path.dirname(where), exist_ok=True)
    with open(where, "wb") as fh:
        fh.write(os.urandom(size))
    if when:
        os.utime(where, (when, when))


SIZES = {"one/a.bin": 3 * MB, "one/b.txt": 10, "one/in/c.txt": 200 * KB, "two/d.bin": 2 * MB, "two/e.txt": 5, "f.txt": 4 * MB}
for n, (rel, size) in enumerate(SIZES.items()):
    write(path("src", rel), size, 1_700_000_000 + n * 1000)
os.makedirs(path("src", "nothing in it"))


class Chosen:
    """Some settings, for a while."""
    def __init__(self, **values):
        self.values = {f"transfers.{key}": value for key, value in values.items()}

    def __enter__(self):
        self.before = {key: settings.get(key) for key in self.values}
        for key, value in self.values.items():
            settings.set(key, value)

    def __exit__(self, *_exc):
        for key, value in self.before.items():
            settings.set(key, value)


def done(t):
    assert spin(lambda: not t.active, 30), t.state
    spin(timeout=0.02)
    return t


class Watched:
    """What the engine makes, in the order it does: folders, and files when they are opened to be written."""
    def __enter__(self):
        self.did, self.fs, self.real = [], type(ctx.vfs.local), {}
        self.real_target = engine_module._Way.target
        self.fs_mkdir = self.fs.mkdir
        watched = self

        def mkdir(fs, where):
            watched.did.append(os.path.basename(where) + "/")
            return watched.fs_mkdir(fs, where)

        def target(way, f, *rest, **more):
            watched.did.append(f.rel.rpartition("/")[2])
            return watched.real_target(way, f, *rest, **more)
        self.fs.mkdir, engine_module._Way.target = mkdir, target
        return self

    def __exit__(self, *_exc):
        self.fs.mkdir, engine_module._Way.target = self.fs_mkdir, self.real_target


from explorer.services import group_copy  # noqa: E402
from explorer.services import transfer_engine as engine_module  # noqa: E402

number = 0


def copied(move=False, order="", **chosen):
    """(what was made, in that order; the transfer)"""
    global number
    number += 1
    dest = path(f"to{number}")
    os.makedirs(dest)
    source = path("src")
    if move:                                                 # (from another drive, as far as the engine is told)
        import shutil
        source = path(f"src{number}", "src")
        shutil.copytree(path("src"), source)
    with Chosen(**chosen), Watched() as watched:
        same, type(ctx.vfs.local).same_volume = type(ctx.vfs.local).same_volume, lambda *_a: False
        try:
            t = done(engine.start([source], dest, move, order))
        finally:
            type(ctx.vfs.local).same_volume = same
    assert t.ok, (t.message, [(f.rel, f.error) for f in t.files if f.error])
    for rel, size in SIZES.items():
        assert os.path.getsize(os.path.join(dest, "src", rel)) == size, rel
    assert os.path.isdir(os.path.join(dest, "src", "nothing in it"))
    assert not move or not os.path.exists(source), "a move leaves nothing behind"
    return watched.did, t


files_of = lambda did: [name for name in did if name[-1] != "/"]                    # noqa: E731
did, t = copied(order="smallest", order_group_mb=0)
check(files_of(did) == ["e.txt", "b.txt", "c.txt", "d.bin", "a.bin", "f.txt"], f"the smallest first, strictly {did}")
check([f.rel.rpartition("/")[2] for f in t.files if not f.is_dir] == files_of(did) and t.order == SMALLEST, "...and so says the transfer's list")
did, _t = copied(order="largest")
check(files_of(did)[:3] == ["f.txt", "a.bin", "d.bin"], f"the largest first {did}")
did, _t = copied(order="oldest", move=True)
check(files_of(did) == ["a.bin", "b.txt", "c.txt", "d.bin", "e.txt", "f.txt"], "the oldest first, moved to another drive: the old folders go")
did, t = copied(order="name")
check([f.rel for f in t.files] == ["src", "src/f.txt", "src/nothing in it", "src/one", "src/one/a.bin", "src/one/b.txt", "src/one/in", "src/one/in/c.txt",
                                   "src/two", "src/two/d.bin", "src/two/e.txt"], "by name")
did, _t = copied(folders_first=True)
check({name for name in did[:5]} == {"src/", "one/", "in/", "two/", "nothing in it/"}, f"all folders first {did}")
did, t = copied(move=True)
check(t.order == AUTO, "automatic, moved")
did, t = copied(order="smallest")
check(t.order == SMALLEST and copied()[1].order == AUTO, "an order for one transfer only")

# -- another order on the way --------------------------------------------------------------------------
for n in range(300):
    write(path("many", f"{n % 10}", f"{n:03}.bin"), 1000 + (n * 37 % 300) * 10, 1_700_000_000 + n)
gate, reached = threading.Event(), threading.Event()
begun = []
real_one = engine_module.TransferEngine._one_item


def slowly(self, way, f, *rest, **more):
    if f.action == "file":
        begun.append(f)
        if len(begun) == 20:
            reached.set()
            gate.wait(8)
    return real_one(self, way, f, *rest, **more)


engine_module.TransferEngine._one_item = slowly
os.makedirs(path("changed"))
with Chosen(small_files="one"):
    t = engine.start([path("many")], path("changed"), False)
    assert spin(reached.is_set, 8)
    before, first = t.files, [f for f in t.files if f in begun]
    engine.set_order(t, "largest")
    check(spin(lambda: t.files is not before, 5) and t.order == LARGEST, "another order while a file is copied: the list shows it at once")
    taken = engine._plans[t.id][0].legs[0].taken
    sizes = [f.size for f in t.files[taken:] if not f.is_dir]
    check(t.files[:taken] == before[:taken] and sorted(map(id, t.files)) == sorted(map(id, before)) and len(sizes) == 280,
          "...what was begun stays where it is, and nothing is lost")
    engine.set_order(t, "newest")
    engine.set_order(t, "auto")
    check(spin(lambda: t.files == before, 5), "...and automatic again: as it was")
    engine.set_order(t, "smallest")
    spin(lambda: t.files != before, 5)
    engine.pause(t)
    gate.set()
    listed = t.files
    engine.set_order(t, "largest")
    check(spin(lambda: t.files is not listed, 5) and t.state == tm.PAUSED, "...also while it is paused")
    engine.resume(t)
    done(t)
sizes = [f.size for f in begun[21:]]
check(t.ok and len(begun) == 300 and len(set(map(id, begun))) == 300, "every file once")
together = [f for f in begun[21:] if f.size < MB]
check(len(together) == 279 and [f.rel for f in begun] == [f.rel for f in t.files if not f.is_dir], "they were copied as the list says")
engine.set_order(t, "newest")
check(t.order == LARGEST, "one that has ended stays as it is")

begun.clear(), gate.clear(), reached.clear()
os.makedirs(path("strict"))
with Chosen(small_files="one", order_group_mb=0):
    t = engine.start([path("many")], path("strict"), False)
    assert spin(reached.is_set, 8)
    before = t.files
    engine.set_order(t, "largest")
    spin(lambda: t.files is not before, 5)
    gate.set()
    done(t)
sizes = [f.size for f in begun[20:]]
check(t.ok and len(sizes) == 280 and sizes == sorted(sizes, reverse=True), "the rest strictly by size, across the folders")

# -- cancelled ---------------------------------------------------------------------------------------------
engine_module.TransferEngine._one_item = real_one
for n in range(400):
    write(path("spread", f"folder {n:03}", "small.txt"), 10 + n)
real_copy = engine_module.GroupCopier._copy


def cancelled_soon(self, job):
    real_copy(self, job)
    if len(stopped) < 30:
        stopped.append(job)
        if len(stopped) == 30:
            engine.cancel(t)


def stopped_copy(**chosen):
    global number, stopped
    number, stopped = number + 1, []
    os.makedirs(path(f"to{number}"))
    engine_module.GroupCopier._copy = cancelled_soon
    try:
        with Chosen(**chosen):
            done(starts(path(f"to{number}")))
    finally:
        engine_module.GroupCopier._copy = real_copy
    top = path(f"to{number}", "spread")
    inside = {d: os.listdir(os.path.join(top, d)) for d in os.listdir(top)} if os.path.isdir(top) else {}
    return len(inside), sum(not files for files in inside.values())


def starts(dest):
    global t
    t = engine.start([path("spread")], dest, False)
    return t


group_copy.GROUP_FILES, usual = 5, group_copy.GROUP_FILES
there, empty = stopped_copy(order="largest", order_group_mb=0)
group_copy.GROUP_FILES = usual
check(t.state == tm.CANCELLED and empty == 0 and 0 < there < 100, f"cancelled: no folder is left that nothing arrived in ({there} there, {empty} of them empty)")
check(all(f.state == tm.NOT_COPIED for f in t.files if f.is_dir and not os.path.isdir(f.dst)), "...and the list says so")
os.makedirs(path("spread", "nothing in it"))                      # (an empty one stays, if it was made)
there, empty = stopped_copy(order="smallest", order_group_mb=0)
check(empty == 1 and os.path.isdir(os.path.join(t.dest, "spread", "nothing in it")), "...but for one that is empty in the original, too")
os.rmdir(path("spread", "nothing in it"))
there, empty = stopped_copy(folders_first=True)
check(there == 400 and empty > 300, f"all folders first: they stay ({there})")

# -- to a server ---------------------------------------------------------------------------------------------
from local_sftp import LocalSftp, paramiko  # noqa: E402  (tests/local_sftp.py)
if paramiko is None:
    print("  (no server: paramiko isn't installed)")
else:
    server, resolve = LocalSftp(), ctx.vfs.resolve
    ctx.vfs.resolve = lambda where: server.fs if where.startswith(server.prefix) else resolve(where)
    os.makedirs(path("server"))
    with Chosen(order_group_mb=0):
        t = done(engine.start([path("src")], server.prefix + path("server"), False, "largest"))
    check(t.ok and [f.rel.rpartition("/")[2] for f in t.files if not f.is_dir][:3] == ["f.txt", "a.bin", "d.bin"] and
          all(os.path.getsize(path("server", "src", rel)) == size for rel, size in SIZES.items()), f"to a server: the largest first {t.message}")
    left, asked_for, real_remove = [], [], server.fs.remove_dir
    server.fs.remove_dir = lambda where: (asked_for.append(where), real_remove(where))
    os.makedirs(path("server2"))
    count, one = [], engine_module.TransferEngine._copy_file

    def stopped_at_ten(self, way, f, *rest, **more):
        count.append(f)
        if len(count) == 10:
            engine.cancel(t)
        return one(self, way, f, *rest, **more)
    engine_module.TransferEngine._copy_file = stopped_at_ten
    with Chosen(order_group_mb=0):
        t = engine.start([path("many")], server.prefix + path("server2"), False, "largest")
        done(t)
    engine_module.TransferEngine._copy_file = one
    there = [os.listdir(path("server2", "many", d)) for d in os.listdir(path("server2", "many"))]
    check(t.state == tm.CANCELLED and sum(map(len, there)) == 9 and all(there) and len(asked_for) <= 1,
          f"...cancelled: no empty folder there either, and it is only asked about those ({len(asked_for)})")
    ctx.vfs.resolve = resolve
    server.close()

# -- a folder that can't be made -------------------------------------------------------------------------------
os.makedirs(path("blocked", "src"))
write(path("blocked", "src", "one"), 3)                          # (a file has the name of a folder)
with Chosen(order="smallest", order_group_mb=0, conflicts="skip"):
    t = done(engine.start([path("src", "one"), path("src", "two")], path("blocked", "src"), False))
state = {f.rel: f.state for f in t.files}
check(state["two/d.bin"] == tm.VERIFIED and os.path.isfile(path("blocked", "src", "one")) and state["one"] != tm.VERIFIED, f"a folder that can't be made: the others arrive {state}")


# ----------------------------------------------------------------------------------------------------
print("the time that is left")


def rides(files, each, speed, step=0.5):
    """What the forecast says on the way, for (size) files that take ``each`` seconds and their bytes: [(left, it said, by the
    bytes alone)]"""
    forecast, out, clock, size, n = Forecast(), [], 0.0, 0, 0
    total, whole = sum(files), sum(each + f / speed for f in files)
    gone, since = 0.0, [0, 0]
    for f in files:
        gone += each + f / speed
        size += f
        n += 1
        if gone - clock >= step:
            forecast.add(gone - clock, size - since[0], n - since[1])
            clock, since = gone, [size, n]
            if clock > 5:
                out.append((whole - gone, forecast.seconds(total - size, len(files) - n), (total - size) * gone / size))
    return out


sizes = [int(min(400 * MB, max(100, rng.lognormvariate(10.5, 2.6)))) for _ in range(30_000)]


def off(said):
    """How many times too long or too short, at worst, from a fifth of the way on until nearly the end."""
    whole = said[0][0]
    return max(max(guess / left, left / guess) for left, guess, _b in said if whole * 0.05 < left < whole * 0.8)


for name_, each in (("a file costs 4 ms", 0.004), ("15 ms", 0.015), ("next to nothing", 0.0001)):
    for label, files in (("smallest first", sorted(sizes)), ("largest first", sorted(sizes, reverse=True)), ("mixed", sizes)):
        said = rides(files, each, 150 * MB)
        worst, by_bytes = off(said), off([(left, b, 0) for left, _g, b in said])
        assert worst < 3, (name_, label, worst, by_bytes)
        print(f"     {name_}, {label}: at most {worst:.1f} times off (by the bytes alone {by_bytes:.1f} times)")
check(True, "it is never far off, in every order")
asked, trouble, busy = 0, [], Forecast()


def ask():
    global asked
    while busy is not None and asked < 3000:
        try:
            busy.seconds(MB, 5)
        except Exception as exc:  # noqa: BLE001
            trouble.append(exc)
        asked += 1


asking = threading.Thread(target=ask)
asking.start()
while asking.is_alive():
    busy.add(0.5, MB, 3)
check(not trouble and asked == 3000, "asked by the window while the copying goes on")
quiet = Forecast()
check(quiet.seconds(10, 1) is None, "nothing seen yet: it doesn't say")
quiet.add(1, 0, 0)
check(quiet.seconds(10, 1) is None, "...nor when nothing happened")
quiet.add(1, 100 * MB, 0)
check(abs(quiet.seconds(200 * MB, 0) - 4) < 0.01, "bytes alone, where files aren't counted")


# ----------------------------------------------------------------------------------------------------
print("where it is chosen")
ctx.commands.open_transfers()
panel = ctx.transfer_ui.panel
combo = panel.order_combo
check([combo.itemData(n) for n in range(combo.count())] == list(ORDERS), "the transfer window has every order")
engine_module.TransferEngine._one_item = slowly
begun.clear(), gate.clear(), reached.clear()
os.makedirs(path("window"))
with Chosen(small_files="one", order="newest"):
    t = engine.start([path("many")], path("window"), False)
    panel.select(t)
    assert spin(reached.is_set, 8)
    panel.refresh()
    check(combo.isEnabled() and combo.currentData() == NEWEST, "it shows how the one that runs goes, and is on")
    shown = [panel.files.file_at(row).rel for row in range(40)]
    before = t.files
    combo.setCurrentIndex(combo.findData(SMALLEST))
    combo.activated.emit(combo.currentIndex())
    assert spin(lambda: t.files is not before, 5)
    panel.refresh()
    now = [panel.files.file_at(row).rel for row in range(40)]
    check(t.order == SMALLEST and now == [f.rel for f in t.files[:40]] and now != shown and now[:20] == shown[:20], "chosen there: the list below follows")
    panel.filter_combo.setCurrentIndex(panel.filter_combo.findData("waiting"))
    engine.set_order(t, "largest")
    spin(lambda: False, 0.2)
    panel.refresh()
    waiting = [panel.files.file_at(row) for row in range(panel.files.rowCount())]
    check(waiting == [f for f in t.files if f.state not in tm.FINAL], "...also when only some are shown")
    panel.filter_combo.setCurrentIndex(0)
    gate.set()
    done(t)
panel.refresh()
check(not combo.isEnabled() and combo.currentData() == LARGEST, "when it has ended, it says how it went")
check(tm.Transfer.from_dict(t.to_dict()).order == LARGEST, "...also in the next session")
engine_module.TransferEngine._one_item = real_one
ctx.transfer_ui.window.close()

for n, (rel, size) in enumerate(SIZES.items()):
    write(path("A", rel), size)
os.makedirs(path("B"))
ctx.commands.open_sync([path("A"), path("B")])
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab.KIND == "sync", 5), "Sync opens")
tab = ctx.utilities.windows[-1].tab
assert spin(lambda: tab.found is not None, 10)
check(tab.order.currentData() == "" and tab.order.currentText() == "As in Settings (automatic)", "in Sync: as in Settings, at first")
settings.set("transfers.order", NAME)
check(tab.order.currentText() == "As in Settings (by name)", "...and says what that is")
settings.set("transfers.order", AUTO)
tab.order.setCurrentIndex(tab.order.findData(LARGEST))
tab.order.activated.emit(tab.order.currentIndex())
check(tab.setup.order == LARGEST and tab.found is not None and tab.run is None, "another one: nothing has to be compared again")
tab.setup.name = "Backup"
ctx.syncs.put(tab.setup)
check(ctx.syncs.syncs[-1].order == LARGEST and SyncSetup.from_dict({"folders": ["a", "b"], "order": "?"}).order == "", "a saved sync keeps it")
from explorer.ui.sync.saved import how  # noqa: E402
check("largest first" in how(ctx.syncs.syncs[-1]) and "automatic" not in how(SyncSetup(["a", "b"])), "...and its line says so")
with Watched() as watched:
    t = done(tab.synchronise())
check(t.ok and t.order == LARGEST and files_of(watched.did)[:3] == ["B: f.txt", "a.bin", "d.bin"], f"it is synchronised in that order {watched.did}")
spin(lambda: tab.run is not None and tab.run.over, 5)
check(tab.run.done == tab.run.count == 6 and tab.run.failed == 0 and not any(line.left for line in tab.run.order if line.counted), "every row is ticked")

for n in range(300):
    write(path("A", "many", str(n % 10), f"{n:03}.bin"), 1000 + (n * 37 % 300) * 10)
tab.start()
assert spin(lambda: tab.found is not None and not tab._scanning, 10)
engine_module.TransferEngine._one_item = slowly
begun.clear(), gate.clear(), reached.clear()
with Chosen(small_files="one", order_group_mb=0):
    t = tab.synchronise()
    assert spin(reached.is_set, 8)
    run = tab.run
    spin(timeout=0.2)
    before = t.files
    engine.set_order(t, SMALLEST)
    assert spin(lambda: t.files is not before, 5)
    spin(timeout=0.3)
    ticked = {line.name for line in run.order if line.outcome == "done" and line.counted}
    check(run.ready and run.done == 19 and ticked == {f.rel.rpartition("/")[2] for f in begun[:19]},
          f"another order while it runs: the rows still say what is done ({run.done})")
    gate.set()
    done(t)
spin(lambda: run.over, 5)
sizes = [f.size for f in begun[20:]]
check(run.done == run.count == 300 and sizes == sorted(sizes) and len(sizes) == 280, "...and when it is done, all of them are ticked")
engine_module.TransferEngine._one_item = real_one
tab.start()
assert spin(lambda: tab.found is not None and not tab._scanning, 10)
check(not any(tab.found.totals), "compared again: the folders are the same")

print("\nTRANSFER ORDER TESTS PASSED")
os._exit(0)
