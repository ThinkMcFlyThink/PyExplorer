"""
Tests for the search index itself (services/file_index.py, index_build.py, index_manager.py): what is in it, how it is
kept current, saved and put to rest. What searches find in it is in test_search.py. No Qt.

    python tests/test_index.py [seed]

1. Names of every kind: beyond "ÿ", with a line break in them, undecodable, more than a block holds.
2. An index is what is on the disk; folders have numbers, and paths are put together from names.
3. Changes: hundreds of random ones on a real tree. After each patch the index is what a new one would be, the one
   before is as it was, and the two share what hasn't changed.
4. Saved and loaded: as it was; a change is a note at its end; an old, damaged or planted file is no index.
5. The manager: what changes while no index is loaded isn't lost, and what nobody needs leaves memory.
"""
from __future__ import annotations

import io
import os
import pickle
import random
import shutil
import stat
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-index-cfg-")

from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services import index_manager  # noqa: E402
from explorer.services.file_index import (BLOCK, DIR, EMPTY, HIDDEN, LINK, MAGIC, SPECIAL, FileIndex, Names,  # noqa: E402
                                          pattern_for)
from explorer.services.index_build import build_from_entries, build_local, list_local, patched  # noqa: E402
from explorer.services.index_manager import IndexManager  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def write(path, size=1, when=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
    if when is not None:
        os.utime(path, (when, when))


def on_disk(root, skip=()):
    """{path: (flags, size, modified)} read with os.walk; of folders and links just the flags (whether a link leads to a
    folder depends on what is there: something else)."""
    out = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(folder, name)
            st = os.lstat(path)
            f = HIDDEN if name.startswith(".") else 0
            if stat.S_ISLNK(st.st_mode):
                f |= LINK
            elif stat.S_ISDIR(st.st_mode):
                f |= DIR
            elif not stat.S_ISREG(st.st_mode):
                f |= SPECIAL
            out[path] = (f,) if f & (DIR | LINK) else (f, st.st_size, int(st.st_mtime))
        dirs[:] = [d for d in dirs if os.path.join(folder, d) not in skip and not os.path.islink(os.path.join(folder, d))]
    return out


def held(idx):
    """The same from an index, folder by folder. On the way: every folder's number, path and place fit together."""
    out, todo = {}, [0]
    while todo:
        d = todo.pop()
        path = idx.folder(d)
        assert idx.folder_id(path) == d, (path, d, idx.folder_id(path))
        for name, f, size, mtime, _units in idx.rows(d):
            assert f < 128, f"{name} is gone"
            whole = os.path.join(path, name)
            assert whole not in out, f"{whole} is there twice"
            out[whole] = (f & ~DIR,) if f & LINK else (f,) if f & DIR else (f, size, mtime)
            if f & DIR and size:
                assert idx.folders.up[size] == d < size
                todo.append(size)
    return out


def shown(idx, *patterns, inside=None):
    """{path: FileEntry} as a search finds them."""
    return {e.path: e for block, places in idx.found(list(patterns), inside) for e in idx.entries(block, places)}


# ======================================================================================
print("1. names of every kind")
plain = [f"file {i}.txt" for i in range(BLOCK)]
odd = {5: "l’été.txt", 6: "日本語.png", 7: "İstanbul.TXT", 8: "two\nlines.txt", 9: "bad \udce9 byte", 10: "smile 😀.JPG",
       11: "É.Txt", 12: "a"}
some = [odd.get(i, name) for i, name in enumerate(plain)]
names = Names.of(some)
check(names.part(0, BLOCK) == some and [names.get(k) for k in range(BLOCK)] == some and
      names.part(4, 13) == some[4:13], "all as they were, one by one and together")
check([names.get(k, True) for k in range(BLOCK)] == [name.lower() for name in some], "...and in lower case")
check(sys.getsizeof(names.text) < 1.1 * len(names.text) and sorted(names.apart) == [5, 6, 7, 8, 9, 10],
      "the few with a character that would make the whole text wider, or a line break, are kept apart")
japanese = Names.of([f"写真 {i}.jpg" for i in range(BLOCK)])
check(japanese.apart is None and japanese.get(7) == "写真 7.jpg", "...not where many are like that")
turkish = Names.of(["İ" * (i % 3) + f"x{i}" for i in range(BLOCK)])
check(turkish.apart is None and [turkish.get(k, True) for k in (1, 2, 500)] == ["i̇x1", "i̇i̇x2", "i̇i̇x500"] and
      turkish.hits(pattern_for("literal", "x1999", False)) == [1999], "“İ” becomes two characters in lower case")

QUERIES = [("literal", "FILE 12", False), ("literal", "FILE", True), ("literal", "txt", False), ("literal", "é", False),
           ("literal", "😀", False), ("literal", "nothing like that", False), ("wildcard", "*.jpg", False),
           ("wildcard", "?", False), ("wildcard", "*9*.txt", True), ("ext", "txt", False), ("ext", "jpg;png", False),
           ("alternatives", "été|line|12*", False), ("regex", r"^\w+ \d5\.", False), ("regex", "", False),
           ("regex", "$", False), ("regex", "[A-Z]", True)]
for kind, value, case in QUERIES:
    p = pattern_for(kind, value, case)
    for group, kept in ((some, names), ([f"写真 {i}.jpg" for i in range(BLOCK)], japanese)):
        want = [k for k, name in enumerate(group) if p.test(name if case else name.lower())]
        assert sorted(kept.hits(p)) == want, (kind, value, case, set(kept.hits(p)) ^ set(want))
check(True, f"{len(QUERIES)} patterns find exactly those whose name matches")
names.rest()
check(names._lower is None and names.hits(pattern_for("literal", "FILE 12", False)), "at rest there is no lower-case copy; a search makes one")

# ======================================================================================
print("2. an index is what is on the disk")
now = int(time.time())


def tree():
    """A folder with 4,400 files in one folder and 40 in some others."""
    root = tempfile.mkdtemp(prefix="pyx-index-")
    for i in range(2 * BLOCK + 300):
        write(f"{root}/many/file {i:05}.txt", i % 7, now - i)
    for i in range(40):
        write(f"{root}/tree/{i % 5}/{i % 3}/leaf {i}.dat", 10 * i, now - 1000 * i)
    os.makedirs(f"{root}/empty")
    return root


root = tree()
for i, name in odd.items():
    write(os.path.join(os.fsencode(f"{root}/odd").decode("utf-8", "surrogateescape"), name), i)
write(f"{root}/.secret/deep/inside.txt", 3)
os.symlink(f"{root}/tree", f"{root}/link to tree")
os.symlink(f"{root}/nowhere", f"{root}/broken link")
os.mkfifo(f"{root}/pipe")
with open(f"{root}/huge.img", "wb") as fh:
    fh.truncate(5 * 1024 ** 3)                                   # (a hole: it takes nothing on the disk)
idx = build_local(root)
there = on_disk(root)
check(held(idx) == there and idx.count == len(there), f"all {idx.count:,} entries, in {len(idx.folders)} folders and {len(idx.blocks)} blocks")
check(there[f"{root}/huge.img"][1] == 5 * 1024 ** 3 and [b.size.typecode for b in idx.blocks].count("I") >= 2,
      "a file of 5 GB: only its block takes 8 bytes for each size")
found = shown(idx)
check(set(found) == set(there) and all(found[p].parent == os.path.dirname(p) and found[p].is_link == bool(v[0] & LINK) and
                                       (len(v) == 1 or not found[p].is_dir and (found[p].size, found[p].mtime) == v[1:])
                                       for p, v in there.items()), "a search for everything finds everything")
check(found[f"{root}/link to tree"].is_dir and not found[f"{root}/broken link"].is_dir, "a link to a folder is one, too")
with open(f"{root}/tree/0/on the disk", "wb") as fh:
    fh.write(b"x" * 100_000)
    fh.flush()
    os.fsync(fh.fileno())
units = next(row[4] for row in list_local(f"{root}/tree/0") if row[0] == "on the disk")
idx = patched(idx, [f"{root}/tree/0"], now=idx.built_at)
there = on_disk(root)
check(units == os.stat(f"{root}/tree/0/on the disk").st_blocks and
      units in [row[4] for row in idx.rows(idx.folder_id(f"{root}/tree/0"))], "what a file takes on the disk, too")
check({p for p, e in found.items() if e.hidden} == {p for p in there if "/." in p[len(root):]},
      "hidden: with a dot, or anywhere inside such a folder")
check(idx.folder_id(f"{root}/tree/3/") == idx.folder_id(f"{root}/tree/3") and idx.folder_id(root) == 0 and
      [idx.folder_id(p) for p in (f"{root}/nowhere", f"{root}/link to tree", f"{root}/huge.img", "/", root + "x")] == [None] * 5,
      "a folder is found by its path; what the index doesn't hold isn't")
inside = idx.within(f"{root}/tree")
check(set(shown(idx, inside=inside)) == {p for p in there if p.startswith(f"{root}/tree/")}, "everything in one folder")
check(set(shown(idx, inside=idx.within(root, ["2", "MANY"]))) ==
      {p for p in there if not p.startswith(f"{root}/many/") and "/2/" not in p[len(root):]},
      "...without what is in folders of some names (upper or lower case)")
check(idx.within(root) is None and not any(idx.within(f"{root}/nowhere")), "all of it: nothing to check; a folder it hasn't got: nothing")
skipped = build_local(root, skip=[f"{root}/tree"])
check(held(skipped) == on_disk(root, skip=[f"{root}/tree"]) and skipped.folder_id(f"{root}/tree") is None,
      "a folder to leave out is listed, but not entered")
token = CancelToken()
token.cancel()
try:
    build_local(root, token=token)
    raise AssertionError("not cancelled")
except Exception as exc:  # noqa: BLE001
    check(type(exc).__name__ == "Cancelled", "reading stops when it is cancelled")

# ======================================================================================
print("3. changes")
seed = int(sys.argv[1]) if len(sys.argv) > 1 else random.randrange(10 ** 6)
rng = random.Random(seed)


def dirs_of():
    out = [root]
    for folder, dirs, _files in os.walk(root):
        out += [os.path.join(folder, d) for d in dirs if not os.path.islink(os.path.join(folder, d))]
    return out


def files_of():
    return [os.path.join(f, n) for f, _d, names_ in os.walk(root) for n in names_ if n != "huge.img"]


serial = 0


def change():
    """One random change; the folders whose contents changed (as the app hears of them)."""
    global serial
    serial += 1
    kind = rng.choice(["file", "file", "folder", "tree", "delete", "delete", "drop", "rename", "move", "grow", "swap", "link", "many"])
    folder = rng.choice(dirs_of())
    path = os.path.join(folder, rng.choice(["new ", ".hid ", "Neu’", "x\n"]) + str(serial))
    files, dirs = files_of(), [d for d in dirs_of() if d != root]
    if kind == "file":
        write(path, rng.randrange(9000))
    elif kind == "folder":
        os.mkdir(path)
    elif kind == "tree":
        for i in range(rng.randrange(1, 30)):
            write(f"{path}/{i % 3}/{i % 2}/f{i}", i)
    elif kind == "many":
        for i in range(rng.randrange(1, 2500)):
            write(f"{path}/n{i}", 0)
    elif kind == "delete" and files:
        path = rng.choice(files)
        os.remove(path)
    elif kind == "drop" and dirs:
        path = rng.choice(dirs)
        shutil.rmtree(path)
    elif kind == "rename" and dirs:
        old = rng.choice(dirs)
        path = f"{old} r{serial}"
        os.rename(old, path)
    elif kind == "move" and files:
        old = rng.choice(files)
        os.rename(old, path)
        return [folder, os.path.dirname(old)]
    elif kind == "grow" and files:
        path = rng.choice([f for f in files if not os.path.islink(f) and stat.S_ISREG(os.lstat(f).st_mode)] or [path])
        write(path, rng.randrange(20_000), now - rng.randrange(10 ** 6))
    elif kind == "swap" and dirs:                                 # a file where a folder was
        path = rng.choice(dirs)
        shutil.rmtree(path)
        write(path, 5)
    elif kind == "link":
        os.symlink(rng.choice(dirs or [root]), path)
    return [os.path.dirname(path)]


steps = changes = 0
cur = idx
before = held(cur)
end = time.monotonic() + 5
while steps < 150 and time.monotonic() < end:
    told = [f for _ in range(rng.choice([1, 1, 1, 2, 3, 6])) for f in change()]
    changes += len(told)
    rng.shuffle(told)
    new = patched(cur, told, now=cur.built_at)
    there = on_disk(root)
    if held(new) != there or new.count != len(there) or set(shown(new)) != set(there):
        gone, extra = set(there) - set(held(new)), set(held(new)) - set(there)
        raise AssertionError(f"seed {seed}, step {steps}: told {told}; missing {sorted(gone)[:3]}, too many {sorted(extra)[:3]}")
    if steps % 10 == 0:
        assert held(cur) == before, "the index before has changed"
        p = pattern_for("literal", rng.choice(["f1", "new", ".txt", "2"]), False)
        assert set(shown(new, p)) == {path for path in there if p.literal in os.path.basename(path).lower()}
        before = there
    elif steps % 10 == 9:
        before = there
    cur, steps = new, steps + 1
check(True, f"{changes} random changes in {steps} steps: each time the index is what is on the disk (seed {seed})")

shutil.rmtree(root)
root = tree()
cur = build_local(root)
write(f"{root}/tree/1/2/new.txt")
new = patched(cur, [f"{root}/tree/1/2"])
check(held(new) == on_disk(root) and [a is b for a, b in zip(new.blocks, cur.blocks)] == [True, True, False],
      "a changed folder: the blocks without it are the ones there were")
check(patched(cur, ["/somewhere/else"]).count == cur.count, "a folder that isn't in it changes nothing")
cur, size = new, len(cur.blocks)
os.makedirs(f"{root}/busy", exist_ok=True)
for i in range(3 * BLOCK // 2):
    write(f"{root}/busy/{i}", 0)
cur = patched(cur, [root])
for i in range(20):
    cur = patched(cur, [f"{root}/busy"])
in_use = sum(block is not EMPTY for block in cur.blocks)
check(in_use <= size + 3 and held(cur) == on_disk(root) and not cur.worn,
      f"a large folder that changes again and again: what was there before leaves memory ({in_use} blocks)")
write(f"{root}/again/old.txt")
cur = patched(cur, [root])
shutil.rmtree(f"{root}/again")
write(f"{root}/again/new.txt")
os.utime(f"{root}/again", (now - 50, now - 50))
cur = patched(cur, [root])
check(f"{root}/again/new.txt" in held(cur) and f"{root}/again/old.txt" not in held(cur),
      "a folder deleted and made again, only the one it is in heard of: what is in it now")
write(f"{root}/late/a/b.txt")
cur = patched(cur, [root])
shutil.rmtree(f"{root}/late")
check(held(patched(cur, [f"{root}/late/a"])) == on_disk(root), "a change in a folder that is gone by now: so it is from the index")
write(f"{root}/net/here.txt")
cur = patched(cur, [root])
write(f"{root}/net/share/far.txt")
os.utime(f"{root}/net", (now - 99, now - 99))
cur = patched(cur, [root], skip=[f"{root}/net"])
check(held(cur) == on_disk(root, skip=[f"{root}/net"]), "a folder that is to be left out from now on isn't entered any more")
if os.geteuid():
    os.chmod(f"{root}/net", 0)
    locked = patched(build_local(root), [f"{root}/net", root])
    os.chmod(f"{root}/net", 0o700)
    d = locked.folder_id(f"{root}/net")
    check(d and not list(locked.rows(d)) and "denied" in locked.unreadable[d], "a folder that can't be read is there, with nothing in it, and why")
    again = patched(locked, [f"{root}/net"])
    check(held(again) == on_disk(root) and not again.unreadable, "...until it can be read again")

print("   through the app's file systems")
far = {"sftp://h/data": [("a", True), ("b.txt", False)], "sftp://h/data/a": [("c", True), ("d.txt", False)], "sftp://h/data/a/c": []}


def listing(folder):
    return [FileEntry(name, f"{folder}/{name}", folder, is_dir, 0 if is_dir else 7, now) for name, is_dir in far[folder]]


remote = build_from_entries("sftp://h/data", "/", lambda emit: [emit(listing(f)) for f in reversed(list(far))])
check(set(held(remote)) == {f"{f}/{n}" for f, items in far.items() for n, _ in items} and remote.folder_id("sftp://h/data/a/c"),
      "a network folder, listed in any order")
check(shown(remote, pattern_for("ext", "txt", False)).keys() == {"sftp://h/data/b.txt", "sftp://h/data/a/d.txt"}, "...is searched the same way")
far["sftp://h/data/a"].append(("new", True))
far["sftp://h/data/a/new"] = [("inside.txt", False)]


def far_lister(folder, _dev=None):
    return [index_manager.row_of(e) for e in listing(folder)]


remote = patched(remote, ["sftp://h/data/a"], lister=far_lister)
check("sftp://h/data/a/new/inside.txt" in shown(remote), "...and what is new there is read there, sub-folders too")

# ======================================================================================
print("4. saved and loaded")


def saved(index):
    fh = io.BytesIO()
    index.write(fh)
    return fh.getvalue()


cur = patched(build_local(root), [root, f"{root}/many"])
data = saved(cur)
back, changed = FileIndex.read(io.BytesIO(data))
check(held(back) == held(cur) and (back.count, back.built_at, back.root, back.sep) == (cur.count, cur.built_at, cur.root, cur.sep)
      and not changed and saved(back) == data, f"the same again ({len(data) // 1024:,} KB)")
check(held(patched(back, [f"{root}/many"])) == on_disk(root), "...and it can be brought up to date like the other")
fh = io.BytesIO(data)
fh.seek(0, 2)
FileIndex.write_changed(fh, ["/a", "/b"])
FileIndex.write_changed(fh, ["/c\nd"])
fh.seek(0)
check(FileIndex.read(fh)[1] == ["/a", "/b", "/c\nd"], "folders that have changed since are written behind it")
fh = io.BytesIO(fh.getvalue()[:-4])
check(FileIndex.read(fh)[1] == ["/a", "/b"], "...what a power failure cut short is left out")


class Evil:
    def __reduce__(self):
        return (print, ("CODE RAN",))


for label, bad in (("an index of an older version", pickle.dumps({"version": 6})), ("half of one", data[:len(data) // 2]),
                   ("nothing", b""), ("one that names a function to call", MAGIC + pickle.dumps(Evil()))):
    try:
        FileIndex.read(io.BytesIO(bad))
        raise AssertionError(label)
    except (ValueError, EOFError, pickle.UnpicklingError):
        check(True, f"{label} isn't loaded")

# ======================================================================================
print("5. the manager")


class Files:
    """The app's file systems, as far as the manager needs them."""
    is_local = True

    @staticmethod
    def resolve(_path):
        return Files


def wait(cond, seconds=10):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    assert cond(), "timed out"


index_manager.PATCH_DELAY = 0.1
index_manager.REST_AFTER = 0.4
cache = tempfile.mkdtemp(prefix="pyx-index-cache-")
settings, heard = {}, []
manager = IndexManager(Files, settings, cache, on_updated=heard.append)
manager.ensure_loaded()
path = manager._file_for(root)
with manager.searching():
    manager.build(root, CancelToken())
wait(lambda: root in manager._noted)
size = os.path.getsize(path)
check(size > 100_000 and stat.S_IMODE(os.stat(path).st_mode) == 0o600, "a new index is saved (readable by you alone)")
write(f"{root}/tree/noted.txt")
manager.folder_changed(f"{root}/tree")
wait(lambda: heard == [root] and manager._noted[root])
check(f"{root}/tree/noted.txt" in held(manager.index_for(root)) and size < os.path.getsize(path) < size + 200,
      f"a change: the index has it, and the saved one a note of {os.path.getsize(path) - size} bytes")
manager.folder_changed(f"{root}/tree")
wait(lambda: len(heard) == 2)
check(os.path.getsize(path) < size + 200, "...once for each folder")
write(f"{root}/tree/while closed.txt")
manager.close()
second = IndexManager(Files, settings, cache, on_updated=heard.append)
write(f"{root}/empty/before loading.txt")
second.folder_changed(f"{root}/empty")
heard.clear()
second.ensure_loaded()
wait(lambda: heard)
check({f"{root}/tree/while closed.txt", f"{root}/empty/before loading.txt"} <= set(held(second.index_for(root))) and
      held(second.index_for(root)) == on_disk(root),
      "loaded again: folders with a note are read again in a moment, and those that changed before it was loaded")
index_manager.NOTED = 5
for i in range(5):
    write(f"{root}/tree/{i}/x.txt")
    second.folder_changed(f"{root}/tree/{i}")
wait(lambda: not second._noted[root])
again = FileIndex.read(open(path, "rb"))
check(held(again[0]) == on_disk(root) and not again[1], "after many notes it is written anew")
index_manager.NOTED = 1000


def lowered():
    return any(block.names._lower for idx in second._indexes.values() for block in idx.blocks)


with second.searching():
    shown(second.index_for(root), pattern_for("literal", "x", False))
    time.sleep(0.6)
    check(lowered(), "while a search runs its lower-case copies stay")
wait(lambda: not lowered())
check(second.index_for(root) is not None and second.loaded, "a while after the last one they leave memory; the index stays")
settings["search.keep_minutes"] = 0.01
remote_root = "sftp://h/data"
second._indexes[remote_root] = remote
with second.searching():
    shown(second.index_for(root), pattern_for("literal", "x", False))
wait(lambda: not second.loaded)
check(second.index_for(root) is None and second.index_for(remote_root) is remote,
      "with a time set, the index goes too - not one of a network folder, which isn't saved")
write(f"{root}/tree/meanwhile.txt")
second.folder_changed(f"{root}/tree")
heard.clear()
with second.searching():
    second.ensure_loaded()
    check(second.index_for(root) is not None, "the next search loads it again")
    wait(lambda: heard)
    check(f"{root}/tree/meanwhile.txt" in held(second.index_for(root)), "...with what changed in between")
second.close()

for folder in (root, cache):
    shutil.rmtree(folder, ignore_errors=True)
print("\nINDEX TESTS PASSED")
