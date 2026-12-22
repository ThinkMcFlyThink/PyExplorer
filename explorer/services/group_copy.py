"""
GroupCopier - copies many small files quickly, keeping every promise of the transfer engine
(services/transfer_engine.py, which hands it the files that go to a local disk).

Small files were slow because each was copied, flushed to the disk, read back and compared before the
next one began, and a flush waits several turns of a spinning disk however small the file is. Here
files take the same steps in GROUPS of up to a thousand:

    copy      each is written beside its place, under a temporary name (".photo.jpg.….part"), and its
              checksum worked out on the way.
    flush     once, for all of them (services/disk_io.py).
    check     each is read back FROM THE DISK and compared with its checksum.
    name      only now it gets its name. So "photo.jpg" is always a whole, checked file: after a power
              cut there is nothing half-written that looks like a copy.
    remove    (moves) the names are flushed as well, and only then the originals are deleted - except
              one that changed since it was copied.

While one group is being flushed and checked the next one is copied already, unless both would pull
the head of the same spinning disk to and fro. Copying waits for checking, so that the progress shown
is never far ahead of what is done for good. Only if flushes take long (another program is writing a
lot to the same disk, say), a group goes on growing during one: then more files share the next.

    copier = GroupCopier(...)
    copier.add(item, src_fs, n)   # for each file (n: its place in the list); waits when two groups are on their way
    copier.finish()               # waits for the rest. Raises what stopped it: Cancelled, DiskFull...
    copier.abandon()              # instead: stop, and remove every file that isn't checked yet

A file that fails is marked, with the reason, and the others go on.

Reading several files at once
-----------------------------
A disk does more when it is asked for many files at a time: an SSD reads them side by side, a
spinning one puts them in a good order. On Linux we open the next AHEAD files and say that they will
be needed, and the system reads them while we work through them one by one - also while we have to
wait for the disk they go to. Threads would do it too, but Python runs only one at a time, and
passing the turn costs more than a small file does: with four, a fast disk gave little more than
half. So there are threads only where they help: on Windows, which can't be told, and for files that
come over a network, where opening one is a wait too. And one thread that reads for us if the disk
they come from has a driver outside the system (NTFS through ntfs-3g): that does one thing at a time,
and would keep us waiting. No Qt.
"""
from __future__ import annotations

import itertools
import logging
import os
import queue
import stat as stat_mod
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Callable, Deque, List, Optional, Sequence

from ..core.formatting import reason
from ..core.platform_info import IS_WINDOWS
from ..core.tasks import Cancelled
from ..core.transfer_model import COPIED, COPYING, FAILED, FINAL, PENDING, VERIFIED, VERIFY_FAILED, VERIFYING
from .disk_io import (CAN_TELL, Flusher, bytes_written, is_disk_full, open_from_disk, read_whole, set_date,
                      will_need)
from .disk_kind import NETWORK, SERVER, SPINNING, STICK, Disk, at_once
from .hashing import new_hasher
from .safe_replace import SafeTarget, look_at, remove_original

log = logging.getLogger(__name__)

# All transfers together keep at most so many files open ahead: a program may have about a thousand open.
_may_open = threading.BoundedSemaphore(400)

SMALL = 64 * 1024 * 1024                   # bigger files are copied one by one (they hardly notice a flush)
# A group is ready after this many files, or this long (so that the ✓ keep coming when the originals
# are slow to read), or about as many bytes as the disk writes in a second, within these limits.
GROUP_FILES, GROUP_SECONDS = 1000, 2.0
GROUP_BYTES = (16 * 1024 * 1024, 128 * 1024 * 1024)
SLOW_FLUSH = 1.0                           # seconds. If they take longer, a group may grow during the next one,
MOST_FILES, MOST_BYTES = 20_000, 2         # ...to so many files, and so many times the bytes
AHEAD, AHEAD_BYTES = 256, 64 * 1024 * 1024       # files the system is told about (and at most about so many bytes)
CHECK_AHEAD = 64                           # ...and when they are read back
PACK = 8                                   # files handed to a thread at a time, where there are threads
CHUNK = 4 * 1024 * 1024

FULL_TEXT = "The destination drive is full"


class DiskFull(Exception):
    """Nothing more fits on the destination drive: the transfer stops."""


class _Job:
    """One file on its way."""
    __slots__ = ("item", "src_fs", "at", "mark", "group", "reader", "coming", "target", "digest", "bytes", "checked",
                 "seen", "mode", "copied", "named")

    def __init__(self, item, src_fs, at: int, mark: str) -> None:
        self.item, self.src_fs, self.at, self.mark = item, src_fs, at, mark
        self.group = 0
        self.reader = None                             # open already (see _open_ahead)
        self.coming: Optional[Future] = None           # ...or being read into memory
        self.target: Optional[SafeTarget] = None
        self.digest = b""
        self.bytes = self.checked = 0                  # copied so far, and read back
        self.seen = None                               # what the original was like when it was copied
        self.mode: Optional[int] = None                # permissions to give it at the very end
        self.copied = self.named = False


class _Group:
    def __init__(self, number: int) -> None:
        self.number = number
        self.jobs: List[_Job] = []
        self.tasks: List[Future] = []
        self.pack: List[_Job] = []                     # not handed to a thread yet
        self.bytes = 0
        self.since = time.monotonic()


class GroupCopier:
    def __init__(self, t, dst_fs, target_for: Callable[..., SafeTarget], move: bool, verify_from_disk: bool,
                 sources: Sequence[Disk], dest: Disk,
                 checkpoint: Callable[[], None], count: Callable[..., None], flusher: Optional[Flusher] = None,
                 note=None, threads: int = 0) -> None:
        """``target_for(item, src_fs, mark)``: how a copy gets to its place (a SafeTarget). ``checkpoint()``
        waits while the transfer is paused and raises Cancelled; ``count(done, total=0, checked=0)`` adds to
        the bytes done (to do, read back). ``note``: where temporary files are, in case
        everything stops (services/unfinished.py). ``threads``: files at once, instead of what the
        disks like."""
        self._t, self._dst_fs, self._target_for, self._dest, self._move = t, dst_fs, target_for, dest, move
        self._checkpoint, self._count = checkpoint, count
        self._flusher, self._note = flusher or Flusher(), note
        self._marks = (f"{t.id}-{n:x}" for n in itertools.count(1))      # in the temporary names: this transfer's
        # A move flushes even unverified: an original must not go while its copy is only in memory.
        self._from_disk = t.verify and verify_from_disk
        self._flushes = self._from_disk or move
        shared = dest.kind in (SPINNING, STICK) and any(not s.id or not dest.id or s.id == dest.id for s in sources)
        # Writing goes to memory first, so the disk the files come from decides how many at once. On
        # Windows it may go straight to the disk, depending on its settings: then both do.
        told = CAN_TELL and not threads and all(s.kind not in (NETWORK, SERVER) for s in sources)
        copying = threads or (1 if told else at_once(list(sources) + ([dest] if IS_WINDOWS else [])))
        checking = threads or (1 if CAN_TELL else at_once([dest]))
        self._copiers = ThreadPoolExecutor(copying, thread_name_prefix="px-copy") if copying > 1 else None
        self._checkers = ThreadPoolExecutor(checking, thread_name_prefix="px-check") if checking > 1 else None
        self._room = threading.Semaphore(copying * 2)      # packs on their way to the threads
        self._ahead: Deque[_Job] = deque()                 # the system is reading them, or has
        self._ahead_bytes = 0
        self._ahead_most = AHEAD if told else 0
        self._read_for_us = ThreadPoolExecutor(1, thread_name_prefix="px-read") \
            if told and not shared and any(s.system.startswith("fuse") for s in sources) else None
        self._places = 1 if shared else 2                  # groups on their way at a time
        self._slots = threading.Semaphore(self._places)
        self._group: Optional[_Group] = None
        self._bytes_ready = GROUP_BYTES[0] * 2
        self._handed = 0                                   # groups given to the checker
        self._in_a_flush = False                           # it is waiting for the disk right now,
        self._slow_flushes = False                         # ...which took long the last time
        self._no_more = threading.Event()                  # start no new file (the drive is full, or given up)
        self._given_up = False                             # and remove what isn't finished
        self._full = ""
        self._broken: Optional[BaseException] = None
        self._groups: "queue.Queue[Optional[_Group]]" = queue.Queue()
        self._ended = False
        self._date_holds = not IS_WINDOWS                  # Windows: the first file is looked at, to be sure
        self._checker = threading.Thread(target=self._check_groups, name="px-check-groups")
        self._checker.start()

    # ==================================================================
    # For the transfer engine (its thread)
    # ==================================================================
    def add(self, item, src_fs, at: int = -1) -> None:
        self._raise_what_stopped_it()
        job = _Job(item, src_fs, at, next(self._marks))
        if self._read_for_us is not None and src_fs.is_local:
            job.coming = self._read_for_us.submit(read_whole, src_fs, item.src)
        elif self._ahead_most:
            _open_ahead(job)
        self._ahead.append(job)
        self._ahead_bytes += item.size
        while len(self._ahead) > self._ahead_most or self._ahead_bytes > AHEAD_BYTES:
            self._next()

    def drain(self) -> None:
        """Wait until every file added so far is finished."""
        self._finish_ahead()
        for _ in range(self._places):                      # (every place is free: no group is on its way)
            self._slots.acquire()
        self._slots.release(self._places)
        self._raise_what_stopped_it()

    def finish(self) -> None:
        """Also after DiskFull: what was copied before is still checked, and gets its name."""
        self._finish_ahead()
        self._shut()
        self._raise_what_stopped_it()

    def abandon(self) -> None:
        if self._ended:
            return
        self._given_up = True
        self._no_more.set()
        self._finish_ahead()
        self._shut()

    # -- inside --------------------------------------------------------------------------
    def _raise_what_stopped_it(self) -> None:
        if self._broken is not None:
            raise self._broken
        if self._full:
            raise DiskFull(self._full)
        if self._given_up:
            raise Cancelled()

    def _next(self) -> None:
        """Copy the file that has waited longest (or hand it to a thread)."""
        job = self._ahead.popleft()
        self._ahead_bytes -= job.item.size
        if self._no_more.is_set():                         # (it stays "not copied")
            _done_with(job)
            return
        if self._group is None:
            self._slots.acquire()
            self._group = _Group(self._handed + 1)
        group = self._group
        job.group = group.number
        group.jobs.append(job)
        group.bytes += job.item.size
        if self._copiers is None:
            self._copy_some([job])
        else:
            group.pack.append(job)
            if len(group.pack) >= PACK:
                self._send_pack(group)
        ready = (len(group.jobs) >= GROUP_FILES or group.bytes >= self._bytes_ready or
                 time.monotonic() - group.since >= GROUP_SECONDS)
        if ready and not (self._in_a_flush and self._slow_flushes and len(group.jobs) < MOST_FILES and
                          group.bytes < self._bytes_ready * MOST_BYTES):
            self._close_group()

    def _finish_ahead(self) -> None:
        while self._ahead:
            self._next()
        self._close_group()

    def _send_pack(self, group: _Group) -> None:
        pack, group.pack = group.pack, []
        if not pack:
            return
        self._room.acquire()                               # (so that a group's clock runs at the pace of the copying)
        try:
            group.tasks.append(self._copiers.submit(self._copy_pack, pack))
        except BaseException:
            self._room.release()
            raise

    def _copy_pack(self, pack: List[_Job]) -> None:
        try:
            self._copy_some(pack)
        finally:
            self._room.release()

    def _close_group(self) -> None:
        group, self._group = self._group, None
        if group is not None:
            try:
                self._send_pack(group)
            except RuntimeError as exc:                    # (the app is closing: no new threads)
                self._stop(exc)
            self._handed += 1
            self._groups.put(group)

    def _shut(self) -> None:
        if self._ended:
            return
        self._ended = True
        self._groups.put(None)
        self._checker.join()
        for pool in (self._read_for_us, self._copiers, self._checkers):
            if pool is not None:
                pool.shutdown(cancel_futures=True)

    def _stop(self, why: BaseException) -> None:
        if not isinstance(why, Cancelled):
            self._broken = self._broken or why
        self._given_up = True
        self._no_more.set()

    def _take_back(self, job: _Job) -> None:
        """Its bytes count as not copied after all."""
        self._count(-job.bytes, 0, -job.checked)
        job.bytes = job.checked = 0

    def _failed(self, job: _Job, exc: OSError) -> None:
        """This file didn't make it. The others go on - unless the drive is full."""
        item = job.item
        if job.target is not None:
            job.target.discard()
        self._take_back(job)
        job.copied = False
        item.error = str(exc) or exc.__class__.__name__
        if is_disk_full(exc):
            item.error = FULL_TEXT
            self._full = self._full or f"Stopped: the destination drive is full (while copying {item.rel}). " \
                                       "The files not copied yet are marked."
            self._no_more.set()
        item.state = FAILED

    # ==================================================================
    # 1. Copy (one thread, or several)
    # ==================================================================
    def _copy_some(self, jobs: List[_Job]) -> None:
        if len(jobs) > 1 and not self._no_more.is_set():   # (a thread with a few files that come over a network)
            for job in jobs:
                _open_ahead(job)
        for job in jobs:
            if self._no_more.is_set():
                _done_with(job)
                continue                                   # (they stay "not copied")
            try:
                self._copy(job)
            except Cancelled as exc:
                self._stop(exc)
            except OSError as exc:
                self._failed(job, exc)
            except BaseException as exc:  # noqa: BLE001  (a mistake of ours: everything stops, nothing half-done stays)
                log.exception("Copying %s failed", job.item.src)
                self._stop(exc)
            finally:
                _done_with(job)

    def _copy(self, job: _Job) -> None:
        item, t = job.item, self._t
        local = job.src_fs.is_local
        with job.coming.result() if job.coming else job.reader or job.src_fs.open_read(item.src) as reader:
            self._checkpoint()
            item.state, t.current, t.at = COPYING, item.rel, job.at
            target = job.target = self._target_for(item, job.src_fs, job.mark)
            if self._note is not None:
                self._note.add(os.path.dirname(target.write_to), job.group)
            hasher = new_hasher(t.algorithm) if t.verify else None
            st = job.seen = look_at(reader, item.src if local else "")
            ask = min(max(item.size, 0) + 1, CHUNK)        # (one more than it has: its end shows in the first answer)
            with target.open() as writer:
                while chunk := reader.read(ask):
                    writer.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
                    job.bytes += len(chunk)
                    if job.bytes > item.size:              # (it has grown since it was listed)
                        ask = CHUNK
                    self._count(len(chunk))
                    self._checkpoint()
                writer.flush()
                done = st is not None and self._date_and_permissions(job, st, writer)
        if done and not self._date_holds:                  # (is it still there, now that the file is closed?)
            done = self._date_holds = abs(os.stat(target.write_to).st_mtime_ns - st.st_mtime_ns) < 2_000_000_000
        if not done:                                       # (by name then)
            date = st.st_mtime_ns / 1e9 if st is not None else item.mtime
            if date:
                self._dst_fs.set_mtime(target.write_to, date)
        if job.bytes != item.size:                         # it changed since the folder was listed: the new size counts
            self._count(0, job.bytes - item.size)
        job.digest = hasher.digest() if hasher is not None else b""
        if t.verify:
            item.state = VERIFYING
        job.copied = True

    @staticmethod
    def _date_and_permissions(job: _Job, st, writer) -> bool:
        """Those of the original, given through the open file: no second look for it by name.
        False if the date has to be set by name, once the file is closed."""
        mode = stat_mod.S_IMODE(st.st_mode)
        try:
            number = writer.fileno()
        except (AttributeError, OSError, ValueError):
            job.mode = mode
            return False
        if IS_WINDOWS:                                     # there it only says "read-only" - which it gets last
            job.mode = None if mode & stat_mod.S_IWRITE else mode
        elif not mode & stat_mod.S_IRUSR:                  # (one its owner may not read: we still have to)
            job.mode = mode
        else:
            try:
                os.fchmod(number, mode)
            except OSError:
                pass
        return set_date(number, st.st_mtime_ns)

    # ==================================================================
    # 2. Flush, check, name (a thread of its own, which has others read for it)
    # ==================================================================
    def _check_groups(self) -> None:
        while True:
            group = self._groups.get()
            if group is None:
                return
            try:
                for task in group.tasks:
                    task.result()
                if not self._given_up:
                    self._finish_group([job for job in group.jobs if job.copied])
            except Cancelled as exc:
                self._stop(exc)
            except BaseException as exc:  # noqa: BLE001  (never leave the engine waiting)
                log.exception("Checking copies failed")
                self._stop(exc)
            finally:
                self._drop_unfinished(group)
                if self._note is not None:
                    self._note.finished(group.number)
                self._slots.release()

    def _finish_group(self, jobs: List[_Job]) -> None:
        if self._flushes and jobs:
            by_path = {job.target.write_to: job for job in jobs}
            before, began = bytes_written(self._dest), time.monotonic()
            size = sum(job.bytes for job in jobs)
            self._in_a_flush = True
            try:
                not_there = self._flusher.flush(list(by_path), size)
            finally:
                self._in_a_flush = False
            for path, exc in not_there.items():
                self._failed(by_path[path], exc)
            took = time.monotonic() - began
            self._slow_flushes = took > SLOW_FLUSH
            self._fit_to_the_disk(max(size, bytes_written(self._dest) - before), took)
            jobs = [job for job in jobs if job.copied]
        self._checkpoint()
        if self._t.verify:
            if self._checkers is None or len(jobs) < 2:
                for some in _packs(jobs):
                    self._check_some(some)
            else:
                tasks = [self._checkers.submit(self._check_some, jobs[n:n + PACK]) for n in range(0, len(jobs), PACK)]
                wait(tasks)                                # (all of them: no file is removed while it is being read)
                for task in tasks:
                    task.result()
            jobs = [job for job in jobs if job.copied]
        self._checkpoint()
        # (from here on it isn't interrupted: it takes a moment, and leaves each file either here or there)
        named = [job for job in jobs if self._give_name(job)]
        if self._move and named:
            self._remove_originals(named)

    def _fit_to_the_disk(self, size: int, seconds: float) -> None:
        """Groups of about a second's writing: on a slow stick the progress doesn't stand still for
        long, and a fast disk isn't interrupted for nothing. (``size``: all it wrote in that time,
        other programs' files too - a disk that is busy with those isn't a slow one.)"""
        if size >= GROUP_BYTES[0] // 4 and seconds > 0:
            self._bytes_ready = int(min(max(size / seconds, GROUP_BYTES[0]), GROUP_BYTES[1]))

    def _check_some(self, jobs: List[_Job]) -> None:
        """Open a few, say that they are needed, then read them one by one."""
        opened: List[tuple] = []
        try:
            for job in jobs:
                path = job.target.write_to
                try:
                    reader = open_from_disk(self._dst_fs, path) if self._from_disk else self._dst_fs.open_read(path)
                except OSError as exc:
                    self._failed(job, exc)
                    continue
                opened.append((job, reader))
                if len(jobs) > 1:
                    will_need(reader)
            for job, reader in opened:
                self._check(job, reader)
        finally:
            for _job, reader in opened:
                _close(reader)

    def _check(self, job: _Job, reader) -> None:
        """Read the copy back: is it what was read from the original? Otherwise it is thrown away."""
        self._checkpoint()
        check = new_hasher(self._t.algorithm)
        ask = min(job.bytes + 1, CHUNK)
        try:
            with reader:
                while chunk := reader.read(ask):
                    check.update(chunk)
                    job.checked += len(chunk)
                    self._count(0, 0, len(chunk))
                    self._checkpoint()
        except OSError as exc:
            self._failed(job, exc)
            return
        if check.digest() == job.digest:
            return
        item = job.item
        item.error = "The copy is different from the original (checksums differ), so " + \
                     ("the file that was there was kept" if job.target.replacing else "it was removed")
        job.target.discard()
        job.copied = False
        self._take_back(job)
        item.state = VERIFY_FAILED

    def _give_name(self, job: _Job) -> bool:
        item, target = job.item, job.target
        try:
            if job.mode is not None:
                try:
                    os.chmod(target.write_to, job.mode)
                except OSError:
                    pass
            target.commit()
        except OSError as exc:
            self._failed(job, exc)
            return False
        job.named = True
        if not target.replacing and target.path != item.dst:           # (its name was taken: "photo (2).jpg")
            item.arrived_as(target.path, self._dst_fs.basename(target.path))
        if not self._move:
            item.state = VERIFIED if self._t.verify else COPIED
        return True

    def _remove_originals(self, jobs: List[_Job]) -> None:
        not_safe = self._flusher.flush_names([job.target.path for job in jobs])
        for job in jobs:
            item = job.item
            try:
                if job.target.path in not_safe:
                    raise not_safe[job.target.path]
                remove_original(job.src_fs, item.src, job.seen, item.size, item.mtime)
                item.state = VERIFIED if self._t.verify else COPIED
            except OSError as exc:
                item.error = f"Copied, but the original couldn't be removed: {reason(exc)}"
                item.state = FAILED

    def _drop_unfinished(self, group: _Group) -> None:
        for job in group.jobs:
            if job.named or job.item.state in FINAL:
                continue
            if job.target is not None:
                job.target.discard()
            self._take_back(job)
            job.item.state = PENDING                       # (the transfer marks it "not copied" when it ends)


def _open_ahead(job: _Job) -> None:
    """Have the system read this file now, while others are being copied. If that doesn't work, it is
    opened when its turn comes - which then says what is wrong."""
    if not CAN_TELL or not job.src_fs.is_local or not _may_open.acquire(blocking=False):
        return
    try:
        job.reader = job.src_fs.open_read(job.item.src)
        will_need(job.reader)
    except Exception:  # noqa: BLE001
        _may_open.release()


def _done_with(job: _Job) -> None:
    if job.coming is not None:
        job.coming.cancel()
        job.coming = None                                  # (and what it read goes from memory)
    if job.reader is not None:
        _close(job.reader)
        job.reader = None
        _may_open.release()


def _packs(jobs: List[_Job]):
    """``jobs`` in pieces of CHECK_AHEAD files, or about half of AHEAD_BYTES."""
    pack: List[_Job] = []
    size = 0
    for job in jobs:
        pack.append(job)
        size += job.bytes
        if len(pack) >= CHECK_AHEAD or size >= AHEAD_BYTES // 2:
            yield pack
            pack, size = [], 0
    if pack:
        yield pack


def _close(reader) -> None:
    """(It was only read: if closing it fails, nothing is lost.)"""
    if reader is not None:
        try:
            reader.close()
        except Exception:  # noqa: BLE001
            pass


