"""
How fast does PyExplorer copy many small files between two disks of this computer?

    python tests/bench_transfers.py <folder to copy from> <folder to copy to> [how many files]

It makes a folder of test files (1 to 64 KB each) in the first folder, copies it into the second one with the
transfer window's engine - in groups, then one file at a time - and once as Python's own copy does it, which
neither flushes nor checks anything. Then it removes all it made. Nothing else in the two folders is touched.

The files are read from the disk where the system lets go of them (Linux). Windows has just written them and
still has them in memory, so there the reading costs less than in real life; the comparison holds.
"""
import os
import random
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-bench-")

from explorer.core.events import EventBus  # noqa: E402
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher  # noqa: E402
from explorer.core.transfer_model import TransferLog  # noqa: E402
from explorer.services import disk_io, disk_kind  # noqa: E402
from explorer.services.transfer_engine import TransferEngine  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


class Vfs:
    local = LocalFileSystem()

    def resolve(self, _path):
        return self.local


def make(folder, count):
    rnd, blob, size = random.Random(1), os.urandom(1 << 20), 0
    for i in range(count):
        where = os.path.join(folder, f"folder {i // 100:04d}")
        os.makedirs(where, exist_ok=True)
        n, at = rnd.randint(1024, 64 * 1024), rnd.randrange(0, 1 << 19)
        with open(os.path.join(where, f"file {i:06d}.dat"), "wb") as fh:
            fh.write(blob[at:at + n])
            size += n
    return size


def forget(folder):
    """The test files are on the disk, and (Linux) no longer in memory."""
    paths = [os.path.join(r, n) for r, _d, names in os.walk(folder) for n in names]
    disk_io.Flusher().flush(paths)
    if disk_io.CAN_TELL:
        for path in paths:
            fd = os.open(path, os.O_RDONLY)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            os.close(fd)


def main():
    if len(sys.argv) < 3 or not all(os.path.isdir(p) for p in sys.argv[1:3]):
        raise SystemExit(__doc__)
    a, b = map(os.path.abspath, sys.argv[1:3])
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 2000
    for what, folder in (("from", a), ("to", b)):
        disk = disk_kind.disk_of(folder)
        print(f"{what:5} {folder}: {disk.kind}, {disk.system or 'unknown file system'} ({disk.id or 'which disk is not known'}), "
              f"{'flushed together' if disk_io.can_flush_together(disk) else 'flushed file by file'}")
    disp = UIDispatcher(lambda ms, fn: None)
    runner, options = TaskRunner(disp), {"verify": True, "algorithm": "blake2b", "verify_from_disk": True}
    engine = TransferEngine(Vfs(), runner, JobManager(disp, EventBus()), TransferLog(None), lambda: dict(options),
                            lambda s, d: ("skip", True), lambda f: None, lambda *what: None, lambda e, t: None)
    src, dst = tempfile.mkdtemp(prefix="pyexplorer-bench-", dir=a), tempfile.mkdtemp(prefix="pyexplorer-bench-", dir=b)
    try:
        size = make(src, count)
        print(f"{count:,} files, {size / 1e6:,.0f} MB")

        def report(name, seconds):
            print(f"  {name:44} {seconds:7.1f} s  {count / seconds:8,.0f} files/s  {size / 1e6 / seconds:7.1f} MB/s", flush=True)
        for name, way in (("in groups, every copy checked", "auto"), ("one at a time, every copy checked", "one")):
            forget(src)
            options["small_files"] = way
            began = time.perf_counter()
            t = engine.start([src], os.path.join(dst), False)
            while t.active:
                disp.pump_once()
                time.sleep(0.005)
            report(name, time.perf_counter() - began)
            if not t.ok:
                print("   ", t.message or "", next((f.error for f in t.files if f.error), ""))
            shutil.rmtree(os.path.join(dst, os.path.basename(src)), ignore_errors=True)
        forget(src)
        began = time.perf_counter()
        shutil.copytree(src, os.path.join(dst, "plain"))
        report("a plain copy: not flushed, nothing checked", time.perf_counter() - began)
    finally:
        runner.shutdown()
        shutil.rmtree(src, ignore_errors=True)
        shutil.rmtree(dst, ignore_errors=True)


if __name__ == "__main__":
    main()
