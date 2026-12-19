"""
Tests for copying many small files quickly without losing any (services/group_copy.py, disk_io.py,
disk_kind.py, unfinished.py, and the routes in services/transfer_engine.py).

    python tests/test_many_files.py

1. What arrives is what was sent, whichever way it goes: in groups (an SSD, spinning disks, with
   threads as on Windows), side by side (a network drive), one at a time.
2. It is quick for the right reason: the files share their flushes - and are still flushed, read back
   FROM THE DISK, and only then named; a move deletes an original last of all.
3. Faults: a bad drive, an unreadable file, a full drive, a disk that fails to write, an original that
   changes while it is moved, a name that is taken meanwhile, two files of one name.
4. Cancelled, or killed, at any moment: a file with its real name is always a whole one, nothing is
   lost, and nothing half-copied stays behind.
5. The window: however many files there are, counting them takes next to no time.

Windows itself isn't tested here. Its own calls are played by stand-ins, which refuse what Windows'
documentation says it refuses.
"""
import atexit
import errno
import os
import random
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-many-")

from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.events import EventBus  # noqa: E402
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher  # noqa: E402
from explorer.services import disk_io, disk_kind, group_copy, safe_replace, transfer_engine, unfinished  # noqa: E402
from explorer.services.disk_kind import MEMORY, NETWORK, SPINNING, SSD, STICK, UNKNOWN, Disk  # noqa: E402
from explorer.services.fileops import FileOperations  # noqa: E402
from explorer.vfs.local import LocalFileSystem as LocalFS  # noqa: E402

LINUX = sys.platform.startswith("linux")
POSIX = os.name == "posix"
NOTES = os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "unfinished")


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class Vfs:
    def __init__(self):
        self.local, self.others = LocalFS(), {}

    def resolve(self, path):
        return next((fs for prefix, fs in self.others.items() if path.startswith(prefix)), self.local)


disp = UIDispatcher(lambda ms, fn: None)
runner = TaskRunner(disp)
jobs = JobManager(disp, EventBus())
vfs = Vfs()
options = {"verify": True, "algorithm": "blake2b", "verify_from_disk": True, "small_files": "auto"}
asked, history, answer = [], [], {"choice": "overwrite"}


def ask(src, dst):
    asked.append(dst.name)
    return answer["choice"], False


engine = transfer_engine.TransferEngine(vfs, runner, jobs, tm.TransferLog(None), lambda: dict(options), ask,
                                        lambda folders: None, lambda kind, items: history.append((kind, items)),
                                        lambda event, t: None, notes=NOTES)
simple_errors = []
simple = FileOperations(vfs, runner, jobs, ask, lambda title, errors: simple_errors.extend(errors), lambda folders: None)


def wait(t, timeout=60):
    end = time.time() + timeout
    while t.active and time.time() < end:
        disp.pump_once()
        time.sleep(0.001)
    for _ in range(10):
        disp.pump_once()
    assert not t.active, f"still {t.state}: {t.current}"
    return t


def copy(sources, dest, move=False):
    asked.clear()
    return wait(engine.start(sources if isinstance(sources, list) else [sources], dest, move))


def write(path, data=b"x", when=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    if when:
        os.utime(path, ns=(when, when))
    return path


def tree(folder):
    """{path below it: content} - anything left behind would show."""
    out = {}
    for r, _ds, fs in os.walk(folder):
        for n in fs:
            p = os.path.join(r, n)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, folder).replace(os.sep, "/")] = fh.read()
    return out


EVERYTHING = tempfile.mkdtemp(prefix="pyx-many-data-")                 # (hundreds of thousands of files: removed at the end)
atexit.register(shutil.rmtree, EVERYTHING, ignore_errors=True)
atexit.register(shutil.rmtree, os.environ["PYEXPLORER_CONFIG_DIR"], ignore_errors=True)


def fresh():
    root = tempfile.mkdtemp(dir=EVERYTHING)
    return lambda *a: os.path.join(root, *a)


def make_files(folder, count, rnd, per_folder=40, biggest=20_000):
    made = {}
    for i in range(count):
        rel = f"part {i // per_folder}/{'deep/' if i % 7 == 0 else ''}file {i}.dat"
        size = 0 if i % 23 == 0 else rnd.randrange(1, biggest)
        made[rel] = rnd.randbytes(size) if hasattr(rnd, "randbytes") else os.urandom(size)
        write(os.path.join(folder, *rel.split("/")), made[rel], 1_500_000_000_123_456_700 + i * 1_000_000_000)
    return made


def left_behind(folder):
    return [n for r, ds, fs in os.walk(folder) for n in fs + ds if n.endswith((".part", ".old"))]


# ---------------------------------------------------------------------- the ways a copy can go
REAL = {"disk_of": disk_kind.disk_of, "tell": group_copy.CAN_TELL, "at_once": dict(disk_kind.AT_ONCE),
        "same_volume": LocalFS.same_volume, "open_new": LocalFS.open_new, "open_read": LocalFS.open_read,
        "remove_file": LocalFS.remove_file, "volume": disk_io._flush_volume, "others": disk_io._others_wait,
        "tells": disk_io._syncfs_tells}


def pretend(source, dest):
    """Every path with /dst below it is on ``dest``, the others on ``source``."""
    def disk_of(path):
        return dest if f"{os.sep}dst" in path else source
    disk_io.disk_of = transfer_engine.disk_of = disk_of


def normal():
    disk_io.disk_of = transfer_engine.disk_of = REAL["disk_of"]
    disk_io.CAN_TELL = group_copy.CAN_TELL = REAL["tell"]
    disk_kind.AT_ONCE.update(REAL["at_once"])
    LocalFS.open_new, LocalFS.open_read, LocalFS.remove_file = REAL["open_new"], REAL["open_read"], REAL["remove_file"]
    LocalFS.same_volume = REAL["same_volume"]
    disk_io._flush_volume, disk_io._others_wait, disk_io._syncfs_tells = REAL["volume"], REAL["others"], REAL["tells"]
    options.update(verify=True, verify_from_disk=True, small_files="auto")
    answer["choice"] = "overwrite"


here = REAL["disk_of"](tempfile.gettempdir())
SYSTEM = here.system if LINUX else ""
WHOLE = "btrfs" if LINUX else ""                                      # (stands for every one that is flushed as a whole)


def threads_like_windows():
    pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", SYSTEM))
    disk_io.CAN_TELL = group_copy.CAN_TELL = False


def while_others_write():
    pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", SYSTEM))
    disk_io._others_wait = lambda size: True


def one_at_a_time():
    options["small_files"] = "one"


WAYS = {
    "as this computer does it": lambda: None,
    "an SSD to another": lambda: pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", SYSTEM)),
    "within one spinning disk": lambda: pretend(Disk(SPINNING, "a", SYSTEM), Disk(SPINNING, "a", SYSTEM)),
    "a spinning disk to a USB stick": lambda: pretend(Disk(SPINNING, "a", SYSTEM), Disk(STICK, "b", SYSTEM)),
    "with threads, as on Windows": threads_like_windows,
    "while other programs write a lot": while_others_write,
    "to a disk that is flushed as a whole": lambda: pretend(Disk(SSD, "a", SYSTEM), Disk(SSD, "b", WHOLE)),
    "from a disk with a driver of its own": lambda: pretend(Disk(SPINNING, "a", "fuseblk"), Disk(SPINNING, "b", SYSTEM)),
    "to a network drive": lambda: pretend(Disk(SSD, "a", SYSTEM), Disk(NETWORK, "//nas/share", "cifs")),
    "a spinning disk to a network drive": lambda: pretend(Disk(SPINNING, "a", SYSTEM), Disk(NETWORK, "//nas/s", "cifs")),
    "from a network drive": lambda: pretend(Disk(NETWORK, "//nas/share", "cifs"), Disk(SSD, "b", SYSTEM)),
    "a disk that can't be flushed as a whole": lambda: pretend(Disk(SSD, "a", SYSTEM), Disk(UNKNOWN, "", "fuse.other")),
    "one at a time": one_at_a_time,
}
GROUPED = [w for w in WAYS if "network drive" not in w and "one at a time" not in w and "as a whole" not in w] + ["from a network drive"]
apart = lambda self, a, b: False                                      # noqa: E731  (a move between two drives)
rnd = random.Random(7)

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
engine._clock["x"] = transfer_engine.deque([(0.0, 0)], 5)                # (paused and resumed while others look at the clock)
x = tm.Transfer("copy", ["/a"], "/b")
x.id, stop, trouble = "x", threading.Event(), []
engine._running["x"] = threading.Event()


def look():
    try:
        while not stop.is_set():
            engine._tick(x)
    except Exception as exc:  # noqa: BLE001
        trouble.append(exc)


lookers = [threading.Thread(target=look) for _ in range(3)]
[th.start() for th in lookers]
for _ in range(3000):
    engine._running["x"].clear()
    threading.Thread(target=engine._running["x"].set).start()
    engine._checkpoint(x)
stop.set(), [th.join() for th in lookers]
del engine._clock["x"], engine._running["x"]
check(not trouble, "pausing and resuming never upsets the speed clock")

# ======================================================================
print("3. faults")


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
    room = [60]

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
for which in ("window", "simple"):
    for how in ("copied", "moved to another drive", "moved within a drive"):
        for way in (WAYS if which == "window" and how != "moved within a drive" else ["as this computer does it"]):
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
            if which == "window":
                t = copy(sources, P("dst"), move)
                assert t.ok and not asked, (way, [(f.rel, f.state, f.error) for f in t.files])
                recorded = [i["dst"] for i in history[-1][1]]
                assert all(os.path.exists(p) for p in recorded) and len(set(recorded[:3])) == 3, recorded
            else:
                done = []
                simple.transfer(sources, P("dst"), move, on_done=done.append)
                while not done:
                    disp.pump_once(), time.sleep(0.001)
                assert not simple_errors and all(os.path.exists(p) for p in done[0]), (simple_errors, done)
            normal()
            got = tree(P("dst"))
            assert sorted(got.values()) == [b"a", b"aa", b"b", b"bb", b"c", b"cc"], (which, how, way, got)
            assert {"report.txt", "report (2).txt", "report (3).txt"} <= set(got), got
            assert (tree(P("src")) == {}) == move, (which, how)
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

# ======================================================================
print("4. cancelled at any moment")


def whole(folder, sent, came_from=None):
    """Nothing half-copied, nothing lost. Returns how many arrived."""
    got = tree(folder)
    assert not left_behind(folder), left_behind(folder)[:3]
    wrong = [r for r, d in got.items() if sent.get(r) != d]
    assert not wrong, ("not whole:", wrong[:3])
    if came_from is not None:
        still = tree(came_from)
        assert all(r in still or r in got for r in sent), "lost"
        assert all(still[r] == sent[r] for r in still)
    return len(got)


moments = set()
for way, set_up in WAYS.items():
    counts = []
    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "data"), 900, rnd, biggest=3000)
        for attempt in range(5):
            if not os.path.exists(P("src", "data")):                  # (moved to the end before the cancel came)
                break
            os.makedirs(P("dst", "data"), exist_ok=True)
            set_up()
            group_copy.GROUP_FILES = 150
            LocalFS.same_volume = apart
            answer["choice"] = "skip"
            t = engine.start([P("src", "data")], P("dst"), move)
            end = time.time() + 20
            stop_at = rnd.randrange(5, 800)
            while t.active and t.at < stop_at and time.time() < end:
                time.sleep(0.0005)
            time.sleep(rnd.random() ** 2 * 0.15)
            if attempt == 2:                                           # (paused first)
                engine.pause(t)
                time.sleep(0.05)
                before = t.done_bytes
                time.sleep(0.05)
                assert t.state != tm.PAUSED or t.done_bytes - before <= 4 * 3000, "paused: it stands still"
            engine.cancel(t)
            wait(t)
            normal()
            group_copy.GROUP_FILES = 1000
            counts.append(whole(P("dst", "data"), sent, P("src", "data") if move else None))
            states = [f.state for f in t.files if not f.is_dir]
            assert set(states) <= {tm.VERIFIED, tm.NOT_COPIED, tm.SKIPPED}, (way, [f.error for f in t.files if f.error][:3])
            assert t.state in (tm.CANCELLED, tm.DONE)
            assert not os.listdir(NOTES)
        LocalFS.same_volume = apart
        answer["choice"] = "skip"
        if os.path.exists(P("src", "data")):
            t = copy(P("src", "data"), P("dst"), move)                 # ...and once more, to the end
        normal()
        assert whole(P("dst", "data"), sent) == 900 and t.state == tm.DONE, way
        shutil.rmtree(P())
    moments.update(counts)
    check(True, f"{way}: files there after each cancel {counts} - whole ones, and nothing else")
check(len(moments) > 12, f"...at {len(moments)} different moments")

if POSIX:
    print("killed at any moment")
    child = """
import sys, os
sys.path.insert(0, sys.argv[1])
os.environ["PYEXPLORER_CONFIG_DIR"] = sys.argv[2]
from explorer.core import transfer_model as tm
from explorer.core.events import EventBus
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher
from explorer.services import transfer_engine, group_copy
from explorer.vfs.local import LocalFileSystem
group_copy.GROUP_FILES = 200
class Vfs:
    local = LocalFileSystem()
    def resolve(self, path): return self.local
LocalFileSystem.same_volume = lambda self, a, b: False
disp = UIDispatcher(lambda ms, fn: None)
e = transfer_engine.TransferEngine(Vfs(), TaskRunner(disp), JobManager(disp, EventBus()), tm.TransferLog(None),
    lambda: {"verify": True, "algorithm": "blake2b"}, lambda s, d: ("skip", True), lambda f: None, lambda k, i: None,
    lambda ev, t: None, notes=os.path.join(sys.argv[2], "unfinished"))
t = e.start([sys.argv[3]], sys.argv[4], sys.argv[5] == "move")
import time
print("started", flush=True)
while t.active: time.sleep(0.005)
os._exit(0)
"""
    repo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    tidied, arrived, untouched = [], [], 0
    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "data"), 3000, rnd, per_folder=300, biggest=1500)
        os.makedirs(P("dst", "data"))
        for attempt in range(5):
            proc = subprocess.Popen([sys.executable, "-c", child, repo, os.environ["PYEXPLORER_CONFIG_DIR"], P("src", "data"),
                                     P("dst"), "move" if move else "copy"], stdout=subprocess.PIPE)
            proc.stdout.readline()
            time.sleep(0.05 + rnd.random() * 0.35)
            if proc.poll() is None and os.listdir(NOTES):
                os.kill(proc.pid, signal.SIGSTOP)
                parts = left_behind(P("dst"))
                assert unfinished.tidy_up(NOTES) == 0 and left_behind(P("dst")) == parts
                untouched += bool(parts)
            proc.kill()
            proc.wait()
            got = tree(P("dst", "data"))
            real_names = {r: d for r, d in got.items() if not r.endswith(".part")}
            assert all(sent[r] == d for r, d in real_names.items()), "a file with its real name is a whole one"
            if move:
                still = tree(P("src", "data"))
                assert all(r in still or r in real_names for r in sent), "lost"
            tidied.append(unfinished.tidy_up(NOTES))
            arrived.append(whole(P("dst", "data"), sent))
            assert not os.listdir(NOTES)
        shutil.rmtree(P())
    check(True, f"files there after each kill {arrived} - whole ones; none lost")
    check(sum(tidied) > 0, f"the next start removes what was half-done {tidied}")
    check(untouched > 0, "...but never that of a transfer still running in another window")
    P = fresh()
    os.makedirs(NOTES, exist_ok=True)
    for name in (".a.txt.1234567890ab-1.part", ".a.txt.1234567890ab-1.partly", "a.txt.1234567890ab-1.part", ".a.txt.ffff67890abc-1.part"):
        write(P("dst", name), b"x")
    with open(os.path.join(NOTES, "1234567890ab.txt"), "w") as fh:
        fh.write(f'[1, "{P("dst")}"]\n[2, "{P("gone")}"]\n[3, "/hal')
    check(unfinished.tidy_up(NOTES) == 1 and len(os.listdir(P("dst"))) == 3 and os.listdir(NOTES),
          "only files with that transfer's own mark; a drive that isn't there now keeps the note")
    os.remove(os.path.join(NOTES, "1234567890ab.txt"))
    note = unfinished.Note(NOTES, "abcdefabcdef")
    unfinished.REWRITE_AFTER = 50
    for n in range(100):
        note.add(f"/somewhere/{n}", n), note.finished(n - 1)
    with open(note.path) as fh:
        lines = fh.readlines()
    with open(note.path) as fh:
        check(len(lines) < 60 and unfinished._folders_in(fh) == {"/somewhere/99"}, "a note stays short, and right")
    note.close()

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
print("5. the window and half a million files")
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

runner.shutdown()
check(threading.active_count() < 25, "no threads are left running")
print("\nMANY FILES TESTS PASSED")
