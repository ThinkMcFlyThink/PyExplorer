"""
Tests of reading whole trees of folders (services/walker.py) and of how many threads do it (services/crew.py). No window.

    python tests/test_walker.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services import crew  # noqa: E402
from explorer.services.crew import Crew, more_threads  # noqa: E402
from explorer.services.walker import auto_workers, folder_size, parallel_walk, walk_folders  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402

fs = LocalFileSystem()


def check(ok, message):
    if not ok:
        raise AssertionError(message)
    print("  ok -", message)


TOP = tempfile.mkdtemp(prefix="pyx-walk-")
for a in range(6):
    for b in range(5):
        here = os.path.join(TOP, f"a{a}", f"b{b}")
        os.makedirs(here)
        for n in range(4):
            with open(os.path.join(here, f"{n}.txt"), "w") as fh:
                fh.write("x" * n)
os.symlink(TOP, os.path.join(TOP, "a0", "round and round"))

print("The rule")
check(more_threads(0.9, 1, 4, 100) == 0, "one that computes nearly all the time stays alone")
check([more_threads(0.1, n, 8, 100) for n in (1, 2, 4, 6, 8)] == [1, 2, 4, 2, 0], "while they wait their number doubles, up to the most")
check(more_threads(0.1, 1, 4, 0) == 0 and more_threads(0.1, 3, 8, 3) == 1, "...but none comes for whom there is nothing to do")
check(more_threads(1.6, 3, 4, 100) == -1 and more_threads(1.6, 1, 4, 100) == 0, "where they get in each other's way one leaves, never the last")
check((auto_workers(fs), auto_workers(), auto_workers(fs, 7)) == (4, 4, 7), "the most: four on this computer, or what the settings say")

print("Reading a tree")
want = sorted(os.path.join(r, n) for r, ds, ns in os.walk(TOP) for n in ds + ns)
for most in (1, 4):
    found = []
    parallel_walk(fs, TOP, CancelToken(), found.extend, most)
    check(sorted(e.path for e in found) == want, f"everything is found once, with up to {most} at work; links aren't entered")
os.remove(os.path.join(TOP, "a0", "round and round"))
check(folder_size(fs, TOP, CancelToken()) == (6 * 5 * (0 + 1 + 2 + 3), 120, 36), "sizes, files and folders added up")


def tree(wait, most, depth=3, wide=5, together=None, token=None):
    """A made-up one, where each folder takes ``wait`` seconds. -> (how many were read, how many at once)"""
    lock, at_once, seen = threading.Lock(), [0, 0], []

    def read(job, own):
        with lock:
            at_once[0] += 1
            at_once[1] = max(at_once)
            seen.append(job)
        own.append(job)
        if wait:
            time.sleep(wait(job) if callable(wait) else wait)
        with lock:
            at_once[0] -= 1
        return [job + (n,) for n in range(wide)] if len(job) < depth else []
    parts = walk_folders([()], read, most, token, list)
    check(sorted(j for part in parts for j in part) == sorted(seen), "each folder was read by one thread, with a list of its own")
    return len(seen), at_once[1]


print("How many threads")
count, most = tree(0.004, 6)
check(count == 156 and most == 6, f"folders that are waited for: six at once ({most})")
count, most = tree(0, 6)
check(count == 156 and most == 1, "folders that are there at once: one thread reads them all")
began = time.monotonic()
count, _most = tree(lambda job: 1.5 if job == (0,) else 0.0, 4)
check(count == 156 and time.monotonic() - began < 2.5, "a folder that hangs doesn't hold up the others: somebody else goes on")
order, hung = [], threading.Event()


def one_hangs(job, _own):
    if job == "hangs":
        hung.wait(5)
    order.append(job)
    if job == "last":
        hung.set()
    return []


walk_folders(["hangs", "a", "b", "last"], one_hangs, 2)
check(order == ["a", "b", "last", "hangs"], "...while it hangs")

print("What can go wrong")


def broken(job, _own):
    if job == 5:
        raise PermissionError("not yours")
    return [job + 1]


try:
    walk_folders([0], broken, 4)
    check(False, "an error stops it")
except PermissionError as exc:
    check(str(exc) == "not yours", "an error stops it, and is raised where somebody hears of it")
token = CancelToken()
threading.Timer(0.1, token.cancel).start()
began = time.monotonic()
walk_folders([0], lambda job, _own: time.sleep(0.002) or [job + 1, job + 2], 4, token)
check(time.monotonic() - began < 1.0, "cancelled: it ends")

print("A crew")
working = Crew(4)
check(working.map(str, range(500)) == [str(n) for n in range(500)] and working.at_work == 1, "the answers come in order")
for _ in range(6):
    out = working.map(lambda n: (time.sleep(0.003), n * n)[1], range(40))
check(out == [n * n for n in range(40)] and working.at_work == 4, "jobs that wait: up to four at once, and still in order")
saved = crew.LOOK_EVERY
crew.LOOK_EVERY = 0.0
working._computed, working._took = 100.0, 1.0            # (as if they had been in each other's way)
working.map(str, range(10))
check(working.at_work == 3, "...and fewer again")
crew.LOOK_EVERY = saved
try:
    working.map(lambda n: 1 // (n - 5), range(40))
    check(False, "an error comes out")
except ZeroDivisionError:
    check(True, "an error comes out")
working.close()
check(Crew(4).map(str, []) == [], "nothing to do")

shutil.rmtree(TOP)
print("\nWALKER TESTS PASSED")
