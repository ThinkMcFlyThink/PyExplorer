"""
What the tests of copying many small files share: an engine, folders full of files, and the ways a copy
can go (WAYS: which disk is it from, and to which?). Used by test_many_files.py, test_many_files_faults.py
and test_many_files_cancelled.py, which can run side by side.
"""
import atexit
import os
import random
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-many-")

from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.events import EventBus  # noqa: E402
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher  # noqa: E402
from explorer.services import disk_io, disk_kind, group_copy, transfer_engine  # noqa: E402
from explorer.services.disk_kind import NETWORK, SPINNING, SSD, STICK, UNKNOWN, Disk  # noqa: E402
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
                                        lambda folders: None, lambda kind, items, *more: history.append((kind, items)),
                                        lambda event, t: None, notes=NOTES)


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


def finish():
    runner.shutdown()
    check(threading.active_count() < 25, "no threads are left running")
    print("\nMANY FILES TESTS PASSED")
