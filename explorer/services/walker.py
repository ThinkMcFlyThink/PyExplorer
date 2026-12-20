"""
Reading a whole tree of folders with several threads at once.

``os.walk`` reads one folder at a time. Disks (especially SSDs and network
shares) are much faster when several folders are read in parallel, and
Python releases the GIL while waiting for the OS, so threads give a real
speed-up here.

    walk_folders(start, read, workers, token)     the loop itself: search, the search index, Disk
                                                  usage, merges and Sync all read through it
    parallel_walk(fs, root, token, emit)          every item below a folder, in batches
    folder_size(fs, root, token)                  what they add up to

How it works: a shared queue of folders still to read. Each worker takes a
folder, reads it, and adds the sub-folders found to the queue. When the queue
is empty AND no worker is busy, we are done.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable, Iterable, List, Optional

from ..core.fileinfo import FileEntry
from ..core.platform_info import IS_LINUX
from ..core.tasks import CancelToken

# Virtual Linux file systems that are huge, infinite or pointless to search.
DEFAULT_SKIP = {"/proc", "/sys", "/dev", "/run", "/snap"} if IS_LINUX else set()


def auto_workers(fs, setting: int = 0) -> int:
    """How many parallel readers to use. On a fast local disk Python is the
    bottleneck, so a few threads is best; network locations wait on the
    network, so more threads help a lot."""
    if setting and setting > 0:
        return setting
    return 3 if fs.is_local else 8


def walk_folders(start: Iterable[Any], read: Callable[[Any, Any], Iterable[Any]], workers: int = 1,
                 token: Optional[CancelToken] = None, own: Callable[[], Any] = lambda: None,
                 name: str = "px-walk") -> list:
    """``read(folder, own)`` is called for each folder in ``start``, and for each one it returns, by
    ``workers`` threads. ``own()`` makes something for each thread alone (its own counts, so that they
    don't wait for one another); the list of those is returned. Ends early when ``token`` is
    cancelled. An exception from ``read`` stops them all, and is raised here."""
    pending = deque(start)
    reading = 0                                 # folders being read right now
    cond = threading.Condition()
    stopped: List[BaseException] = []
    owned: list = []

    def over() -> bool:
        return bool(stopped) or (token is not None and token.cancelled)

    def work(mine) -> None:
        nonlocal reading
        while True:
            with cond:
                while not pending and reading and not over():
                    cond.wait(0.05)
                if over() or not pending:
                    cond.notify_all()
                    return
                folder = pending.popleft()
                reading += 1
            found: Iterable[Any] = ()
            try:
                found = read(folder, mine)
            except BaseException as exc:  # noqa: BLE001  (raised below, where somebody hears of it)
                stopped.append(exc)
            with cond:
                pending.extend(found)
                reading -= 1
                cond.notify_all()

    threads = []
    for i in range(max(1, workers)):
        owned.append(own())
        threads.append(threading.Thread(target=work, args=(owned[-1],), name=f"{name}-{i}", daemon=True))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if stopped:
        raise stopped[0]
    return owned


def parallel_walk(fs, root: str, token: CancelToken, emit: Callable[[List[FileEntry]], None],
                  workers: int = 8, batch_size: int = 2000, flush_interval: float = 0.1,
                  skip: Optional[Iterable[str]] = None) -> int:
    """Blocking call (run it in a worker thread). Returns number of entries seen."""
    skip_set = set(DEFAULT_SKIP if skip is None else skip)
    skip_set.discard(root)                      # searching *inside* /proc on purpose is fine
    out_lock = threading.Lock()
    out: List[FileEntry] = []
    state = {"total": 0, "last": time.monotonic()}

    def flush(force: bool = False) -> None:
        with out_lock:
            if not out:
                return
            now = time.monotonic()
            if force or len(out) >= batch_size or now - state["last"] >= flush_interval:
                batch = out[:]
                out.clear()
                state["last"] = now
                state["total"] += len(batch)
            else:
                return
        emit(batch)

    def read(folder: str, _own) -> List[str]:
        try:
            entries = list(fs.list_dir(folder))
        except OSError:
            return []                            # no permission etc. - just skip it
        if entries:
            with out_lock:
                out.extend(entries)
            flush()
        return [e.path for e in entries if e.is_dir and not e.is_link and e.path not in skip_set]

    walk_folders([root], read, workers, token)
    if not token.cancelled:
        flush(force=True)
    return state["total"]


def folder_size(fs, root: str, token: CancelToken, progress: Optional[Callable] = None):
    """(total_bytes, files, folders) of a tree. ``progress(bytes, files, folders)``
    is called now and then from the worker thread."""
    totals = [0, 0, 0]

    def emit(batch: List[FileEntry]) -> None:
        for e in batch:
            if e.is_dir:
                totals[2] += 1
            else:
                totals[0] += e.size
                totals[1] += 1
        if progress:
            progress(*totals)

    parallel_walk(fs, root, token, emit, workers=auto_workers(fs), skip=())
    return tuple(totals)
