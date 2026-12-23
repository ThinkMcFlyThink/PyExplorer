"""
Tests for copying many small files quickly without losing any (services/group_copy.py, disk_io.py,
disk_kind.py, and the routes in services/transfer_engine.py).

    python tests/test_many_files.py

1. What arrives is what was sent, whichever way it goes: in groups (an SSD, spinning disks, with
   threads as on Windows), side by side (a network drive), one at a time.
2. It is quick for the right reason: the files share their flushes - and are still flushed, read back
   FROM THE DISK, and only then named; a move deletes an original last of all.
3. The window: however many files there are, counting them takes next to no time.

And: which disk is it, Windows' own calls, and a network or a server is asked as little as needed.

(What goes wrong: test_many_files_faults.py. Cancelled or killed: test_many_files_cancelled.py.)

Windows itself isn't tested here. Its own calls are played by stand-ins, which refuse what Windows'
documentation says it refuses.
"""
import errno
import os
import shutil
import stat
import sys
import threading
import time

from many_files import (LINUX, NOTES, POSIX, REAL, SYSTEM, WAYS, WHOLE, answer, apart, asked, check, copy, disp,
                        engine, finish, fresh, here, make_files, normal, options, pretend, rnd, tree, vfs,
                        while_others_write, write)

from explorer.core import transfer_model as tm
from explorer.services import disk_io, disk_kind, group_copy, safe_replace, transfer_engine
from explorer.services.disk_kind import MEMORY, NETWORK, SPINNING, SSD, STICK, UNKNOWN, Disk
from explorer.vfs.local import LocalFileSystem as LocalFS

# ======================================================================
print("1. what arrives is what was sent")
for way, set_up in WAYS.items():
    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "photos"), 260, rnd)
        long = "a very long name that is the same for far more than forty letters, number "
        for i in range(5):
            sent[f"{long}{i}.txt"] = f"long {i}".encode()
            write(P("src", "photos", f"{long}{i}.txt"), sent[f"{long}{i}.txt"])
        sent["größe ✓ .hidden"] = b"a name"
        write(P("src", "photos", "größe ✓ .hidden"), b"a name")
        if POSIX:
            os.chmod(P("src", "photos", "part 0", "file 1.dat"), 0o640)
            os.chmod(P("src", "photos", "part 0", "file 2.dat"), 0o400)
        dates = {rel: os.stat(P("src", "photos", *rel.split("/"))).st_mtime_ns for rel in sent}
        os.makedirs(P("dst"))
        set_up()
        LocalFS.same_volume = apart
        t = copy(P("src", "photos"), P("dst"), move)
        normal()
        got = tree(P("dst", "photos"))
        assert t.ok and got == sent, (way, move, t.state, t.message, set(sent) ^ set(got),
                                      [(f.rel, f.state, f.error) for f in t.files if f.state not in tm.GOOD][:5])
        assert {f.state for f in t.files} == {tm.VERIFIED}
        assert t.done_bytes == t.total_bytes == sum(map(len, sent.values()))
        assert (tree(P("src")) == {}) == move and os.path.isdir(P("src", "photos")) != move
        late = [rel for rel in sent if abs(os.stat(P("dst", "photos", *rel.split("/"))).st_mtime_ns - dates[rel]) > 1000]
        assert not late, (way, "dates", late[:3])
        if POSIX:
            modes = [stat.S_IMODE(os.stat(P("dst", "photos", "part 0", f"file {n}.dat")).st_mode) for n in (1, 2)]
            assert modes == [0o640, 0o400], (way, modes)
        assert not os.listdir(NOTES), "its note is gone"
        shutil.rmtree(P())
    check(True, f"{way}: copied and moved, with their names, dates and permissions, all verified")

P = fresh()
os.makedirs(P("dst"))
write(P("src", "grows.log"), b"")
real_read = LocalFS.open_read


def grown(self, path):
    if path.endswith("grows.log") and os.path.getsize(path) == 0:
        write(path, b"n" * 3_000_000)
    return real_read(self, path)


LocalFS.open_read = grown
began = time.time()
t = copy(P("src", "grows.log"), P("dst"))
normal()
check(t.ok and len(tree(P("dst"))["grows.log"]) == 3_000_000 == t.total_bytes and time.time() - began < 3,
      "a file that has grown since it was listed arrives whole (and isn't read letter by letter)")

# ======================================================================
print("2. flushed, read back from the disk, and only then named")
events, lock = [], threading.Lock()


def note_down(kind, what):
    with lock:
        events.append((kind, what))


def spied(fn, kind, pick):
    def wrapper(*a, **k):
        note_down(kind, pick(*a))
        return fn(*a, **k)
    return wrapper


spies = [(disk_io.Flusher, "flush", "flush", lambda self, paths, size=0: tuple(paths)),
         (disk_io.Flusher, "flush_names", "flush names", lambda self, paths: tuple(paths)),
         (group_copy, "open_from_disk", "read back", lambda fs, path: path),
         (safe_replace, "rename_new", "name", lambda old, new: (old, new)),
         (group_copy, "remove_original", "remove", lambda fs, path, *a: path)]
P = fresh()
sent = make_files(P("src", "many"), 2500, rnd, per_folder=500, biggest=900)
os.makedirs(P("dst"))
real = [(where, name, getattr(where, name)) for where, name, _k, _p in spies]
for where, name, kind, pick in spies:
    setattr(where, name, spied(getattr(where, name), kind, pick))
flushes, volumes, order = [], [], []
real_one, real_out = disk_io._flush_one, disk_io._write_out
disk_io._flush_one = lambda path: (order.append(("flush", path)), real_one(path))[1]
disk_io._write_out = lambda path: (order.append(("write out", path)), real_out(path))[1]
while_others_write()
LocalFS.same_volume = apart
t = copy(P("src", "many"), P("dst"), move=True)
disk_io._flush_one, disk_io._write_out = real_one, real_out
for where, name, fn in real:
    setattr(where, name, fn)
normal()
check(t.ok and tree(P("dst", "many")) == sent, "2,500 files moved to another drive")
if LINUX and SYSTEM in disk_io.EACH_LINUX:
    turns = [kind for i, (kind, _p) in enumerate(order) if i == 0 or order[i - 1][0] != kind]
    parts = [p for kind, p in order if kind == "flush" and p.endswith(".part")]
    check(len(parts) == len(set(parts)) == 2500 and len(turns) < 40,
          f"on a busy disk each is flushed, but they wait together: all of a group begin to be written first ({len(turns) // 2} groups)")
P2 = fresh()
os.makedirs(P2("dst")), write(P2("src", "x"), b"x")
for i in range(1200):
    write(P2("src", "many", f"{i}.txt"), b"%d" % i)
pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", WHOLE))
disk_io._flush_volume = lambda paths: (volumes.append(len(paths)), REAL["volume"](paths))[1]
t = copy(P2("src", "many"), P2("dst"))
normal()
if LINUX:
    check(t.ok and sum(volumes) == 1200 and len(volumes) < 30, f"a disk that is flushed as a whole: {len(volumes)} flushes for 1,200 files")
    disk_io._syncfs_tells = lambda: False
    check(not disk_io.can_flush_together(Disk(SSD, "b", WHOLE)) and disk_io.can_flush_together(Disk(SSD, "b", "ext4")),
          "...but not where the system wouldn't tell that something went wrong (Linux before 5.8)")
    normal()
    check(isinstance(disk_io._syncfs_tells(), bool) and disk_io._others_wait(1 << 50) is False, "both are asked from the system")
at = {}
for i, (kind, what) in enumerate(events):
    for path in (what if isinstance(what, tuple) else (what,)):
        at.setdefault((kind, path), i)
for i, (kind, what) in enumerate(events):
    if kind == "name":
        part, name = what
        original = P("src", "many", os.path.relpath(name, P("dst", "many")))
        assert at["flush", part] < at["read back", part] < i < at["flush names", name] < at["remove", original], part
check(sum(kind == "name" for kind, _ in events) == 2500,
      "every one: flushed, then read back, then named, the names flushed, and only then its original deleted")

if LINUX and here.kind not in (MEMORY, UNKNOWN) and os.access("/proc/self/io", os.R_OK):
    def from_the_disk():
        with open("/proc/self/io") as fh:
            return next(int(line.split()[1]) for line in fh if line.startswith("read_bytes"))
    P = fresh()
    sent = make_files(P("src", "data"), 150, rnd, biggest=120_000)
    size = sum(map(len, sent.values()))
    tree(P("src"))                                                     # (the originals are in memory)
    for way in ("as this computer does it", "with threads, as on Windows", "one at a time"):
        os.makedirs(P("dst"))
        WAYS[way]()
        before = from_the_disk()
        t = copy(P("src", "data"), P("dst"))
        read = from_the_disk() - before
        normal()
        shutil.rmtree(P("dst"))
        check(t.ok and read >= size, f"{way}: the copies were really read from the disk ({read:,} bytes, for {size:,})")
else:
    print("  (skipped: the temporary folder isn't on a disk)")

P = fresh()
for i in range(6000):
    write(P("src", "many", f"{i}.txt"), b"%d" % i)
for slow, how in (("check", "reading back is slow: the copying waits for it"), ("flush", "a flush takes long: more files share the next one")):
    shutil.rmtree(P("dst"), ignore_errors=True), os.makedirs(P("dst"))
    pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", WHOLE))
    real_check, real_flush, sizes = group_copy.GroupCopier._check_some, disk_io.Flusher.flush, []
    group_copy.SLOW_FLUSH = 0.3 if slow == "flush" else 5.0
    if slow == "check":
        group_copy.GroupCopier._check_some = lambda self, some: (time.sleep(0.02), real_check(self, some))[1]
    disk_io.Flusher.flush = lambda self, paths, size=0: (sizes.append(len(paths)), time.sleep(0.4 if slow == "flush" else 0),
                                                         real_flush(self, paths, size))[2]
    t, ahead = engine.start([P("src", "many")], P("dst"), False), 0
    while t.active:
        disp.pump_once()
        states = [f.state for f in t.files]
        ahead = max(ahead, states.count(tm.VERIFYING))
        time.sleep(0.004)
    group_copy.GroupCopier._check_some, disk_io.Flusher.flush, group_copy.SLOW_FLUSH = real_check, real_flush, 1.0
    normal()
    if slow == "check":
        check(t.ok and ahead <= 2100 and max(sizes) <= 1001, f"{how} (never more than {ahead:,} copied but not checked)")
    elif LINUX:
        check(t.ok and max(sizes) > 1500, f"{how} {sizes}")

options["verify"] = False
for way in ("as this computer does it", "with threads, as on Windows", "one at a time", "to a network drive"):
    P = fresh()
    sent = make_files(P("src", "data"), 40, rnd)
    os.makedirs(P("dst"))
    WAYS[way]()
    LocalFS.same_volume = apart
    done, real_fsync, real_volume = [], os.fsync, disk_io._flush_volume
    os.fsync = lambda fd: (done.append("flush"), real_fsync(fd))[1]
    LocalFS.remove_file = lambda self, p: (done.append("remove") if f"{os.sep}src" in p else None, REAL["remove_file"](self, p))[1]
    t = copy(P("src", "data"), P("dst"), move=True)
    os.fsync = real_fsync
    normal()
    options["verify"] = False
    assert t.ok and tree(P("dst", "data")) == sent and {f.state for f in t.files} == {tm.COPIED}, way
    assert done.count("remove") == 40 and "flush" in done[:done.index("remove")], (way, done[:5])
    if way in ("one at a time", "to a network drive"):
        assert done.count("flush") >= 40, way
normal()
check(True, "a move without verification: still no original goes before its copy is on the disk")
engine._clock["x"] = transfer_engine.deque([(0.0, 0, 0, 0)], 5)               # (paused and resumed while others look at the clock)
x = tm.Transfer("copy", ["/a"], "/b")
x.id, stop, trouble = "x", threading.Event(), []
engine._running["x"] = threading.Event()


def look():
    try:
        while not stop.is_set():
            engine._tick(x)
    except Exception as exc:  # noqa: BLE001
        trouble.append(exc)


often = sys.getswitchinterval()
sys.setswitchinterval(1e-5)                                            # (they take turns as often as they can)
lookers = [threading.Thread(target=look) for _ in range(3)]
[th.start() for th in lookers]
for _ in range(3000):
    engine._running["x"].clear()
    threading.Thread(target=engine._running["x"].set).start()
    engine.checkpoint(x)
stop.set(), [th.join() for th in lookers]
sys.setswitchinterval(often)
del engine._clock["x"], engine._running["x"]
check(not trouble, "pausing and resuming never upsets the speed clock")

# ======================================================================
print("asking a network or a server as little as needed")
P = fresh()
sent = make_files(P("src", "data"), 80, rnd, per_folder=80)
write(P("dst", "data", "part 0", "FILE 5.DAT"), b"theirs"), write(P("dst", "data", "part 0", "file 6.dat"), b"theirs")
pretend(Disk(SSD, "a", SYSTEM), Disk(NETWORK, "//nas/share", "cifs"))
real_stat, stats = LocalFS.stat, []
LocalFS.stat = lambda self, path: (stats.append(path), real_stat(self, path))[1]
answer["choice"] = "skip"
t = copy(P("src", "data"), P("dst"))
LocalFS.stat = real_stat
normal()
planned = [p for p in stats if f"{os.sep}dst" in p]
check(asked == ["file 6.dat"] and len(planned) < 15 and tree(P("dst", "data"))["part 0/file 6.dat"] == b"theirs",
      f"merging into a folder there: listed once ({len(planned)} questions for 80 files), and a file in both is still asked about")


class Server(LocalFS):
    """A folder that behaves like a server's, and counts what it is asked."""
    is_local = False
    asked_about = []

    def stat(self, path):
        self.asked_about.append(path)
        return super().stat(path)


server = Server()
P = fresh()
write(P("src", "data", "Same.txt"), b"one"), write(P("src", "data", "same.txt"), b"two")
sent = {**make_files(P("src", "data"), 60, rnd), **({"Same.txt": b"one", "same.txt": b"two"}
                                                  if len(os.listdir(P("src", "data"))) > 2 else {})}
sent = tree(P("src", "data"))
os.makedirs(P("srv"))
vfs.others = {P("srv"): server}
t = copy(P("src", "data"), P("srv"))
up = len(server.asked_about)
check(t.ok and tree(P("srv", "data")) == sent and up < 40, f"to a server: {up} questions for {len(sent)} files in new folders")
server.asked_about.clear()
os.makedirs(P("back"))
t = copy(P("srv", "data"), P("back"))
check(t.ok and tree(P("back", "data")) == sent and len(server.asked_about) < 5 and
      all(abs(os.stat(P("back", "data", r)).st_mtime - os.stat(P("src", "data", r)).st_mtime) < 1 for r in sent),
      f"from a server: {len(server.asked_about)}, the dates come from its listing")
vfs.others = {}

# ======================================================================
print("which disk is it?")
P = fresh()


def device(where, **files):
    for name, text in files.items():
        write(P("sys", where, *name.split("__")), text.encode())
    return P("sys", where)


device("sdb", queue__rotational="1\n", removable="0\n"), device("sdb/sdb1", partition="1\n")
device("sdc", queue__rotational="0\n", removable="0\n"), device("sdc/sdc2", partition="2\n")
device("sdd", queue__rotational="1\n", removable="1\n"), device("mmcblk0", queue__rotational="0\n", removable="0\n")
device("dm-0", queue__rotational="0\n"), os.makedirs(P("sys", "dm-0", "slaves"))
if POSIX:
    os.symlink(P("sys", "sdc", "sdc2"), P("sys", "dm-0", "slaves", "sdc2"))
    os.symlink(P("sys", "sdb", "sdb1"), P("sys", "dm-0", "slaves", "sdb1"))
    found = {n: disk_kind.block_device(P("sys", *n.split("/"))) for n in ("sdb/sdb1", "sdc/sdc2", "sdd", "mmcblk0", "dm-0")}
    check(found == {"sdb/sdb1": (SPINNING, "sdb"), "sdc/sdc2": (SSD, "sdc"), "sdd": (STICK, "sdd"),
                    "mmcblk0": (STICK, "mmcblk0"), "dm-0": (SPINNING, "sdb+sdc")}, "spinning, SSD, stick, card; joined ones as their slowest")
    with open(P("mounts"), "w") as fh:
        fh.write("22 1 8:2 / / rw shared:1 - ext4 /dev/sda2 rw\n"
                 "90 22 8:49 / /media/me/My\\040Disk rw shared:2 - fuseblk /dev/sdd1 rw\n"
                 "91 22 0:60 / /mnt/nas rw - cifs //nas/share rw\n")
    check([disk_kind._mounted(p, k, P("mounts")) for p, k in (("/media/me/My Disk/x", "8:49"), ("/media/me/My Disk/x", "0:99"),
                                                             ("/mnt/nas", "0:60"), ("/mnt/nasty", "0:1"))]
          == [("fuseblk", "/dev/sdd1"), ("fuseblk", "/dev/sdd1"), ("cifs", "//nas/share"), ("ext4", "/dev/sda2")], "by device number, or by its mount point")
check([disk_kind.windows_kind(*a) for a in ((False, True, False), (False, None, True), (True, None, True), (False, False, False),
                                            (False, False, True), (True, True, True), (False, None, False), (False, None, None))]
      == [SPINNING, SPINNING, STICK, SSD, SSD, SPINNING, UNKNOWN, UNKNOWN], "Windows: a USB disk that doesn't say is taken for a spinning one")
check(disk_kind.disk_of(P("no", "such", "folder")) == Disk(), "asking about nothing is no error")
check(disk_kind.at_once([Disk(SSD), Disk(SPINNING)]) == 1 and disk_kind.at_once([Disk(SSD)]) > 1, "the slowest decides")
check(disk_io.long_path("C:\\short") == "C:\\short" and disk_io.long_path("\\\\?\\C:\\" + "x" * 300) == "\\\\?\\C:\\" + "x" * 300,
      "Windows paths are only lengthened when needed")

# ======================================================================
if POSIX:
    print("Windows: its own calls, played by stand-ins that are as strict as the real ones")
    import ctypes
    import types
    from ctypes import wintypes

    class Kernel:
        """What services/disk_io.py calls, done with this system's means - and refused where Windows refuses."""
        error, locked, log = 0, {}, []

        def __init__(self):
            self.handles, self.lock = {}, threading.Lock()

        def fail(self, number):
            ctypes_w.mine.error = number
            return 0

        def CreateFileW(self, path, access, share, _security, how, flags, _template):
            assert how == 3 and share == 7 and access in (0x80000000, 0x40000000)
            if self.locked.get(os.path.basename(path), 0) > 0:
                self.locked[os.path.basename(path)] -= 1
                self.fail(32)
                return wintypes.HANDLE(-1).value
            try:
                fd = os.open(path, os.O_RDONLY if access == 0x80000000 else os.O_RDWR)
            except OSError:
                self.fail(2)
                return wintypes.HANDLE(-1).value
            with self.lock:
                self.handles[fd] = (path, access, bool(flags & 0x20000000))
            return fd

        def ReadFile(self, handle, address, room, got, _overlapped):
            path, access, direct = self.handles[handle]
            at = os.lseek(handle, 0, os.SEEK_CUR)
            if not access & 0x80000000:
                return self.fail(5)
            if direct and (address % 4096 or room % 512 or at % 512):
                return self.fail(87)                                   # ERROR_INVALID_PARAMETER
            data = os.read(handle, room)
            ctypes.memmove(address, data, len(data))
            got._obj.value = len(data)
            self.log.append(("read", path))
            return 1

        def FlushFileBuffers(self, handle):
            if self.handles[handle][1] != 0x40000000:
                return self.fail(5)
            self.log.append(("flush", self.handles[handle][0]))
            return 1

        def data_out(self, handle, flags, parameters, size, answer):
            assert flags == 1 and parameters is None and size == 0 and len(answer) == 16
            if self.handles[handle][1] != 0x40000000:
                return ctypes.c_long(0xC0000022 - (1 << 32)).value       # STATUS_ACCESS_DENIED
            self.log.append(("data out", self.handles[handle][0]))
            return 0

        def SetFileTime(self, handle, created, read, written):
            assert created is None
            ticks = (written._obj.dwHighDateTime << 32) + written._obj.dwLowDateTime
            if self.forget_dates:
                return 1
            os.utime(handle.value, ns=((ticks - 116444736000000000) * 100,) * 2)
            return 1

        def CloseHandle(self, handle):
            with self.lock:
                del self.handles[handle]
            os.close(handle)
            return 1
        forget_dates = False

    ctypes_w = types.SimpleNamespace(
        mine=threading.local(), get_last_error=lambda: ctypes_w.mine.error, FormatError=lambda n: f"Windows error {n}. ",
        create_string_buffer=ctypes.create_string_buffer, sizeof=ctypes.sizeof, c_void_p=ctypes.c_void_p,
        byref=ctypes.byref, addressof=ctypes.addressof, c_char=ctypes.c_char)

    def as_windows():
        calls = disk_io._WindowsCalls.__new__(disk_io._WindowsCalls)
        calls.ctypes, calls.w, calls.kernel32 = ctypes_w, wintypes, Kernel()
        calls.flush_ex = calls.kernel32.data_out
        calls.error = lambda path: OSError({2: errno.ENOENT, 5: errno.EACCES, 32: errno.EACCES}.get(
            ctypes_w.mine.error, errno.EINVAL), f"Windows error {ctypes_w.mine.error}", path)
        disk_io._windows_loaded = calls
        disk_io.IS_WINDOWS = group_copy.IS_WINDOWS = True
        disk_io.IS_LINUX = disk_io.CAN_TELL = group_copy.CAN_TELL = False
        sys.modules["msvcrt"] = types.SimpleNamespace(get_osfhandle=lambda fd: fd)
        real_rename = disk_io.rename_new

        def windows_rename(old, new):
            if os.path.lexists(new):
                raise FileExistsError(errno.EEXIST, "It exists", new)
            os.rename(old, new)
        safe_replace.rename_new = windows_rename
        pretend(Disk(SSD, "disk0", "NTFS"), Disk(SSD, "disk1", "NTFS"))
        Kernel.log.clear(), Kernel.locked.clear()

        def back():
            normal()
            disk_io.IS_WINDOWS = group_copy.IS_WINDOWS = False
            disk_io.IS_LINUX = LINUX
            safe_replace.rename_new = real_rename
            Kernel.forget_dates = False
            del sys.modules["msvcrt"]
        return calls.kernel32, back

    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "data"), 200, rnd)
        for size in (1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1, 2 * 1024 * 1024, 2_500_000):      # (around its piece)
            sent[f"size {size}"] = os.urandom(size)
            write(P("src", "data", f"size {size}"), sent[f"size {size}"], 1_600_000_000_000_000_000)
        dates = {rel: os.stat(P("src", "data", *rel.split("/"))).st_mtime_ns for rel in sent}
        os.makedirs(P("dst"))
        kernel, back = as_windows()
        LocalFS.same_volume = apart
        t = copy(P("src", "data"), P("dst"), move)
        log = list(Kernel.log)
        back()
        assert t.ok and tree(P("dst", "data")) == sent, (t.state, t.message, [f.error for f in t.files if f.error][:3])
        assert all(abs(os.stat(P("dst", "data", *r.split("/"))).st_mtime_ns - d) < 100 for r, d in dates.items())
        assert not kernel.handles, "every handle is closed"
        flushed = [k for k, _ in log if k == "flush"]
        out = {p: i for i, (k, p) in reversed(list(enumerate(log))) if k == "data out"}
        read = {p: i for i, (k, p) in reversed(list(enumerate(log))) if k == "read"}
        assert len(out) == len(sent) and set(read) <= set(out) and len(flushed) <= 8, (len(out), len(sent), len(flushed))
        full = [i for i, (k, _) in enumerate(log) if k == "flush"]
        assert all(any(out[p] < f < read[p] for f in full) for p in read), "written out, then a full flush, then read"
    check(True, f"copied and moved: whole files around every piece size, dates exact, {len(flushed)} full flushes for {len(sent)} files")
    P = fresh()
    sent = make_files(P("src", "data"), 40, rnd)
    os.makedirs(P("dst"))
    kernel, back = as_windows()
    Kernel.forget_dates = True
    real_opening = Kernel.CreateFileW

    def scanner(self, path, *a):                                       # (a virus scanner has each 5th file open for a moment)
        name = os.path.basename(path)
        if name not in self.locked:
            self.locked[name] = 3 if len(self.locked) % 5 == 0 else 0
        return real_opening(self, path, *a)
    Kernel.CreateFileW = scanner
    t = copy(P("src", "data"), P("dst"))
    Kernel.CreateFileW = real_opening
    back()
    check(t.ok and tree(P("dst", "data")) == sent, "a virus scanner that has files open for a moment: waited for")
    check(all(abs(os.stat(P("dst", "data", r)).st_mtime - os.stat(P("src", "data", r)).st_mtime) < 1 for r in sent),
          "if the date doesn't hold through the open file, it is set by name")
    P = fresh()
    sent = make_files(P("src", "data"), 30, rnd)
    os.makedirs(P("dst"))
    kernel, back = as_windows()
    kernel.data_out = None
    disk_io._windows_loaded.flush_ex = lambda *a: -1073741811               # STATUS_INVALID_PARAMETER: can't do that here
    t = copy(P("src", "data"), P("dst"))
    each = sum(k == "flush" for k, _ in Kernel.log)
    back()
    check(t.ok and tree(P("dst", "data")) == sent and each == 30, "a disk that doesn't know the quick flush: each file gets a full one")

    def drive(kind, seeks, bus, number=3, system="NTFS"):
        """A kernel32 that describes one drive."""
        def volume_path(path, buffer, room):
            buffer.value = "\\\\nas\\share\\" if path.value.startswith("\\\\") else "D:\\"
            return 1

        def about(root, _n, _s, _a, _b, _c, name, room):
            name.value = system
            return 1

        def volume_name(root, buffer, room):
            buffer.value = "\\\\?\\Volume{1234}\\"
            return 1

        def create(path, access, *_a):
            assert path == "\\\\?\\Volume{1234}" and access == 0
            return 77

        def ask(handle, code, question, size, answer, room, got, _o):
            assert handle == 77
            if code == 0x2D1080:
                data = b"".join(n.to_bytes(4, "little") for n in (7, number, 1))
            else:
                which = int.from_bytes(question.raw[:4], "little")
                assert code == 0x2D1400 and size == 12 and which in (0, 7)
                if which == 7:
                    if seeks is None:
                        return 0
                    data = (12).to_bytes(4, "little") * 2 + bytes([seeks, 0, 0, 0])
                else:
                    data = bytes(28) + bus.to_bytes(4, "little") + bytes(8)
            ctypes.memmove(answer, data, len(data))
            got._obj.value = len(data)
            return 1
        fake = types.SimpleNamespace(GetVolumePathNameW=volume_path, GetDriveTypeW=lambda root: kind, CloseHandle=lambda h: 1,
                                     GetVolumeInformationW=about, GetVolumeNameForVolumeMountPointW=volume_name,
                                     CreateFileW=create, DeviceIoControl=ask)
        return fake
    real_dll = getattr(ctypes, "WinDLL", None)
    said = {}
    for name, fake, path in (("hard disk", drive(3, True, 11), "D:\\x"), ("SSD", drive(3, False, 17), "D:\\x"),
                             ("USB disk", drive(3, None, 7), "D:\\x"), ("stick", drive(2, None, 7, system="exFAT"), "D:\\x"),
                             ("mapped drive", drive(4, None, 0), "Z:\\x"), ("share", drive(3, None, 0), "\\\\nas\\share\\x")):
        ctypes.WinDLL = lambda dll, use_last_error=False, fake=fake: fake
        said[name] = disk_kind._windows(path)
    if real_dll is None:
        del ctypes.WinDLL
    check(said == {"hard disk": Disk(SPINNING, "disk3", "NTFS"), "SSD": Disk(SSD, "disk3", "NTFS"),
                   "USB disk": Disk(SPINNING, "disk3", "NTFS"), "stick": Disk(STICK, "disk3", "exFAT"),
                   "mapped drive": Disk(NETWORK, "d:\\"), "share": Disk(NETWORK, "\\\\nas\\share\\")}, "what kind of disk: from its answers")

# ======================================================================
print("3. the window and half a million files")
t = tm.Transfer("copy", ["/a"], "/b")
t.state, t.total_bytes = tm.RUNNING, 1
t.files = [tm.FileItem("/a/x", "/b/x", "x", 1, is_dir=i % 100 == 0) for i in range(500_000)]
for f in t.files[:200_000]:
    f.state = tm.VERIFIED
began = time.perf_counter()
first = t.tally()
one_count = time.perf_counter() - began
began = time.perf_counter()
for _ in range(40):                                                    # (what the window asks in two refreshes)
    t.counts(), t.failed, t.file_count, t.folder_count, t.progress
check(time.perf_counter() - began < one_count * 3 + 0.05, "while it runs, they aren't counted again for every question")
check(t.file_count == 495_000 and t.folder_count == 5_000 and t.counts() == {tm.VERIFIED: 198_000, tm.PENDING: 297_000}, "the numbers are right")
t.files[-1].state = tm.FAILED
t.finish(tm.DONE)
check(t.failed == 1 and t.counts()[tm.NOT_COPIED] == 296_999, "exact as soon as it has ended")
small = tm.Transfer("copy", ["/a"], "/b")
small.files = [tm.FileItem("/a", "/b", "x", 1)]
check(small.failed == 0 and setattr(small.files[0], "state", tm.FAILED) is None and small.failed == 1, "a few files are always counted")

finish()
