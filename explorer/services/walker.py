"""
Reading a whole tree of folders, with as many threads as help.

    walk_folders(start, read, workers, token)     the loop itself: search, the search index, Disk
                                                  usage, merges and Sync all read through it
    parallel_walk(fs, root, token, emit)          every item below a folder, in batches
    folder_size(fs, root, token)                  what they add up to

How it works: a shared queue of folders still to read. Each thread takes a folder, reads it, and adds the sub-folders
found to the queue. When the queue is empty AND nobody is reading, we are done. One thread begins; others join in where
that helps (crew.py).
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable, Iterable, List, Optional

from ..core.fileinfo import FileEntry
from ..core.pace import give_way
from ..core.platform_info import IS_LINUX
from ..core.tasks import CancelToken
from .crew import LOOK_EVERY, more_threads

# Virtual Linux file systems that are huge, infinite or pointless to search.
DEFAULT_SKIP = {"/proc", "/sys", "/dev", "/run", "/snap"} if IS_LINUX else set()

STUCK = 0.25                                    # seconds in which not one folder was read


def auto_workers(fs=None, setting: int = 0) -> int:
    """How many threads may read at once, where that helps. (No ``fs``: this computer's disks.)"""
    if setting and setting > 0:
        return setting
    return 4 if fs is None or fs.is_local else 8


def walk_folders(start: Iterable[Any], read: Callable[[Any, Any], Iterable[Any]], workers: int = 1,
                 token: Optional[CancelToken] = None, own: Callable[[], Any] = lambda: None,
                 name: str = "px-walk") -> list:
    """``read(folder, own)`` is called for each folder in ``start``, and for each one it returns, by one thread or
    more, at most ``workers``. ``own()`` makes something for each thread alone (its own counts, so that they
    don't wait for one another); the list of those is returned. Ends early when ``token`` is
    cancelled. An exception from ``read`` stops them all, and is raised here."""
    return _Walk(start, read, max(1, workers), token, own, name).run()


class _Walk:
    _computed = 0.0                             # seconds, by all walks: Python lets one thread compute, whoever's it is
    _counting = threading.Lock()

    def __init__(self, start, read, workers: int, token, own, name: str) -> None:
        self.pending = deque(start)
        self.read, self.workers, self.token, self.own, self.name = read, workers, token, own, name
        self.owned: list = []
        self.threads: List[threading.Thread] = []
        self.stopped: List[BaseException] = []
        self.cond = threading.Condition()       # (for what follows)
        self.at_work = 0                        # threads
        self.reading = self.been_read = 0       # folders
        self.done = threading.Event()
        self._looked, self._sum_then = time.monotonic(), _Walk._computed     # when it was last seen how busy they are

    def run(self) -> list:
        self.at_work = 1
        self._join_in()
        been_read = 0
        while not self.done.wait(STUCK):
            with self.cond:                     # one that hangs (a server that is gone) doesn't hold up the rest
                stuck = self.been_read == been_read and self.pending and self.at_work < self.workers and not self._over()
                been_read = self.been_read
                self.at_work += bool(stuck)
            if stuck:
                self._join_in()
        for t in self.threads:
            t.join()
        if self.stopped:
            raise self.stopped[0]
        return self.owned

    def _join_in(self) -> None:
        own = self.own()
        self.owned.append(own)
        t = threading.Thread(target=self._work, args=(own,), name=self.name, daemon=True)
        t.start()
        self.threads.append(t)

    def _over(self) -> bool:
        return bool(self.stopped) or (self.token is not None and self.token.cancelled)

    def _work(self, own) -> None:
        cond, pending = self.cond, self.pending
        computed, more = time.thread_time(), 0
        while more >= 0:
            with cond:
                while not pending and self.reading and not self._over():
                    cond.wait(0.05)
                if self._over() or not pending:
                    cond.notify_all()
                    break
                folder = pending.popleft()
                self.reading += 1
            found: Iterable[Any] = ()
            give_way()
            try:
                found = self.read(folder, own)
            except BaseException as exc:  # noqa: BLE001  (raised in run, where somebody hears of it)
                self.stopped.append(exc)
            before, computed = computed, time.thread_time()
            with self._counting:
                _Walk._computed += computed - before
            with cond:
                pending.extend(found)
                self.reading -= 1
                self.been_read += 1
                cond.notify_all()
                more = self._how_many_more()
                self.at_work += max(0, more)
            for _ in range(more):
                self._join_in()
        with cond:
            self.at_work -= 1
            if not self.at_work:
                self.done.set()

    def _how_many_more(self) -> int:
        """(Now and then.)"""
        now, computed = time.monotonic(), _Walk._computed
        if now - self._looked < LOOK_EVERY:
            return 0
        part = (computed - self._sum_then) / (now - self._looked)
        self._looked, self._sum_then = now, computed
        return more_threads(part, self.at_work, self.workers, len(self.pending))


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
