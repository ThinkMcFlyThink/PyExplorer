"""
Tests for copying many small files when something goes wrong: a bad drive, an unreadable file, a full
drive, a disk that fails to write, an original that changes while it is moved, a name that is taken
meanwhile, two files of one name.

    python tests/test_many_files_faults.py
"""
import errno
import os
import shutil
import threading

from many_files import (GROUPED, LINUX, POSIX, REAL, SYSTEM, WAYS, WHOLE, apart, asked, check, copy, finish, fresh,
                        history, left_behind, make_files, normal, pretend, rnd, tree, write)

from explorer.core import transfer_model as tm
from explorer.services import disk_io, safe_replace
from explorer.services.disk_kind import SPINNING, SSD, Disk
from explorer.vfs.local import LocalFileSystem as LocalFS

# ======================================================================
print("faults")


class BadDrive:
    """It writes something else than it is given."""

    def __init__(self, fh):
        self.fh, self.first = fh, True

    def write(self, data):
        if self.first and data:
            data, self.first = bytes([data[0] ^ 1]) + bytes(data[1:]), False
        return self.fh.write(data)

    def __getattr__(self, name):
        return getattr(self.fh, name)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.fh.close()


for way, set_up in WAYS.items():
    P = fresh()
    sent = make_files(P("src", "data"), 120, rnd)
    write(P("dst", "data", "part 0", "file 1.dat"), b"what was there")
    os.makedirs(P("dst"), exist_ok=True)
    set_up()
    LocalFS.same_volume = apart

    def open_new(self, path, private=False):
        name = os.path.basename(path)
        if "file 11.dat" in name:
            raise PermissionError(errno.EACCES, "Permission denied", path)
        fh = REAL["open_new"](self, path, private)
        return BadDrive(fh) if "file 1.dat" in name or "file 5.dat" in name else fh

    def open_read(self, path):
        if path.endswith("file 17.dat"):
            raise OSError(errno.EIO, "Input/output error", path)
        return REAL["open_read"](self, path)
    LocalFS.open_new, LocalFS.open_read = open_new, open_read
    t = copy(P("src", "data"), P("dst"), move=True)
    normal()
    bad = {f"part 0/{n}": None for n in ("file 1.dat", "file 5.dat", "file 11.dat", "file 17.dat")}
    states = {f.rel[5:]: f.state for f in t.files if not f.is_dir}
    good = {rel: data for rel, data in sent.items() if rel not in bad}
    assert t.state == tm.DONE and {r: s for r, s in states.items() if s != tm.VERIFIED} == \
        {"part 0/file 1.dat": tm.VERIFY_FAILED, "part 0/file 5.dat": tm.VERIFY_FAILED,
         "part 0/file 11.dat": tm.FAILED, "part 0/file 17.dat": tm.FAILED}, (way, states)
    assert tree(P("dst", "data")) == {**good, "part 0/file 1.dat": b"what was there"}, way
    assert tree(P("src", "data")) == {rel: sent[rel] for rel in bad}, way
    shutil.rmtree(P())
check(True, f"a bad drive, and files that can't be written or read: the others all arrive, whichever way ({len(WAYS)})")
check(True, "...a bad copy isn't left under the file's name, the file that was there is, and so are the originals")

for way, set_up in WAYS.items():
    P = fresh()
    sent = make_files(P("src", "data"), 150, rnd)
    os.makedirs(P("dst"))
    set_up()
    room, lock = [60], threading.Lock()

    def until_full(self, path, private=False):
        with lock:
            room[0] -= 1
            if room[0] < 0:
                raise OSError(errno.ENOSPC, "No space left on device", path)
        return REAL["open_new"](self, path, private)
    LocalFS.open_new = until_full
    t = copy(P("src", "data"), P("dst"))
    normal()
    got = tree(P("dst", "data"))
    states = {f.rel[5:]: f.state for f in t.files if not f.is_dir}
    verified = {rel for rel, s in states.items() if s == tm.VERIFIED}
    assert t.state == tm.NO_SPACE and "full" in t.message and len(got) == 60, (way, t.state, len(got))
    assert got == {rel: sent[rel] for rel in verified} and tm.FAILED in states.values() and \
        set(states.values()) == {tm.VERIFIED, tm.FAILED, tm.NOT_COPIED}, way
    assert not left_behind(P("dst"))
    shutil.rmtree(P())
check(True, "the drive fills up: it stops there. What fitted is checked and stays, the rest is marked")

P = fresh()
sent = make_files(P("src", "data"), 90, rnd)
os.makedirs(P("dst"))


def fails(paths):
    raise OSError(errno.EIO, "Input/output error")


if LINUX:
    pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", WHOLE))
    disk_io._flush_volume = fails
    real_one = disk_io._flush_one

    def one(path):
        if "file 8.dat" in path:
            raise OSError(errno.EIO, "Input/output error", path)
        return real_one(path)
    disk_io._flush_one = one
    for system in (WHOLE, "ext4"):
        shutil.rmtree(P("dst")), os.makedirs(P("dst"))
        pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", system))
        disk_io._others_wait = lambda size: False
        t = copy(P("src", "data"), P("dst"))
    states = {f.rel[5:]: f.state for f in t.files if not f.is_dir}
    check([r for r, s in states.items() if s != tm.VERIFIED] == ["part 0/file 8.dat"] and
          tree(P("dst", "data")) == {r: d for r, d in sent.items() if r != "part 0/file 8.dat"},
          "the disk reports an error: file by file it turns out which one it was, and the others are fine")
    shutil.rmtree(P("dst")), os.makedirs(P("dst"))
    pretend(Disk(SSD, "a", SYSTEM), Disk(SPINNING, "b", "ext4"))
    disk_io._others_wait = lambda size: True
    t = copy(P("src", "data"), P("dst"))
    states = {f.rel[5:]: f.state for f in t.files if not f.is_dir}
    check([r for r, s in states.items() if s != tm.VERIFIED] == ["part 0/file 8.dat"] and not left_behind(P("dst")),
          "...the same where each has a flush of its own")
    disk_io._flush_one = real_one
    shutil.rmtree(P("dst")), os.makedirs(P("dst"))
    pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", "fuseblk"))
    LocalFS.same_volume = apart
    t = copy(P("src", "data"), P("dst"), move=True)
    normal()
    check(not t.ok and tree(P("dst")) == {} and tree(P("src", "data")) == sent,
          "a driver that can't say which: none of them counts as copied, and every original stays")

for way in ("as this computer does it", "with threads, as on Windows", "one at a time", "to a network drive"):
    P = fresh()
    sent = make_files(P("src", "data"), 60, rnd)
    os.makedirs(P("dst"))
    WAYS[way]()
    LocalFS.same_volume = apart
    changed = P("src", "data", "part 0", "file 9.dat")
    real_commit = safe_replace.SafeTarget.commit

    def commit(self):
        if "file 9.dat" in self.path:
            write(changed, b"saved by another program meanwhile")
        real_commit(self)
    safe_replace.SafeTarget.commit = commit
    t = copy(P("src", "data"), P("dst"), move=True)
    safe_replace.SafeTarget.commit = real_commit
    normal()
    item = next(f for f in t.files if f.rel.endswith("file 9.dat"))
    assert tree(P("src")) == {"data/part 0/file 9.dat": b"saved by another program meanwhile"} and \
        tree(P("dst", "data")) == sent and item.state == tm.FAILED and "was changed" in item.error, (way, item.error)
check(True, "an original that changes while it is being moved is not deleted")

if LINUX:
    P = fresh()
    sent = make_files(P("src", "data"), 30, rnd)
    os.makedirs(P("dst"))
    LocalFS.same_volume = apart
    real_names = disk_io.Flusher.flush_names
    disk_io.Flusher.flush_names = lambda self, paths: {p: OSError(errno.EIO, "Input/output error") for p in paths}
    t = copy(P("src", "data"), P("dst"), move=True)
    disk_io.Flusher.flush_names = real_names
    normal()
    check(tree(P("src", "data")) == sent and tree(P("dst", "data")) == sent and t.failed == 30,
          "the disk doesn't confirm the new names: the originals stay")

# ======================================================================
print("names")
for how in ("copied", "moved to another drive", "moved within a drive"):
    for way in (WAYS if how != "moved within a drive" else ["as this computer does it"]):
        P = fresh()
        for d in "abc":
            write(P("src", d, "report.txt"), d.encode()), write(P("src", d, "album", "x.jpg"), d.encode() * 2)
        os.makedirs(P("dst"))
        sources = [P("src", d, n) for n in ("report.txt", "album") for d in "abc"]
        WAYS[way]()
        move = how != "copied"
        if how == "moved to another drive":
            LocalFS.same_volume = apart
        history.clear()
        t = copy(sources, P("dst"), move)
        assert t.ok and not asked, (way, [(f.rel, f.state, f.error) for f in t.files])
        recorded = [i["dst"] for i in history[-1][1]]
        assert all(os.path.exists(p) for p in recorded) and len(set(recorded[:3])) == 3, recorded
        normal()
        got = tree(P("dst"))
        assert sorted(got.values()) == [b"a", b"aa", b"b", b"bb", b"c", b"cc"], (how, way, got)
        assert {"report.txt", "report (2).txt", "report (3).txt"} <= set(got), got
        assert (tree(P("src")) == {}) == move, how
check(True, "files and folders of one name, from three places: every one arrives, as “report (2).txt”. (Regression: "
            "only the last was left, and all were ticked off)")

for way in WAYS:
    P = fresh()
    sent = make_files(P("src", "data"), 50, rnd)
    os.makedirs(P("dst"))
    WAYS[way]()

    def taken(self, path, private=False, theirs=P("dst", "data", "part 0", "file 3.dat")):
        if "file 3.dat" in path and not os.path.exists(theirs):
            fh = REAL["open_new"](self, path, private)
            if path != theirs:
                write(theirs, b"another program's")
            return fh
        return REAL["open_new"](self, path, private)
    LocalFS.open_new = taken
    t = copy(P("src", "data"), P("dst"))
    normal()
    got = tree(P("dst", "data"))
    if "part 0/file 3 (2).dat" in got:
        assert got.pop("part 0/file 3 (2).dat") == sent["part 0/file 3.dat"] and \
            got.pop("part 0/file 3.dat") == b"another program's", way
        assert any(f.rel == "data/part 0/file 3 (2).dat" and f.state == tm.VERIFIED for f in t.files)
        assert got == {r: d for r, d in sent.items() if r != "part 0/file 3.dat"}
    else:
        assert got == sent and way not in GROUPED, way              # (it wrote under the name itself: nobody could take it)
check(True, "another program takes the name while the file is being copied: both are there")
if POSIX:
    P = fresh()
    write(P("dst", "precious.txt"), b"precious"), os.makedirs(P("src"))
    os.symlink(P("dst", "precious.txt"), P("src", "precious.txt"))
    for move in (False, True):
        t = copy(P("src", "precious.txt"), P("dst"), move)
        assert not t.ok and tree(P("dst")) == {"precious.txt": b"precious"} and os.path.islink(P("src", "precious.txt"))
    check("link" in t.files[0].error, "a link never takes the place of the very file it leads to, even if asked to")

finish()
