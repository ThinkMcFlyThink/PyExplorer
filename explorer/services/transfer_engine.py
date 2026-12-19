"""
TransferEngine - PyExplorer's own copy/move (the transfer window), in the
spirit of a simplified TeraCopy. Every paste, drop and "copy/move to other
panel" comes here (unless Settings -> Transfers -> engine is "simple",
which uses the older FileOperations.transfer).

    t = engine.start(["/a/photos"], "/mnt/backup", move=False)    # -> core.transfer_model.Transfer
    engine.pause(t) / engine.resume(t) / engine.cancel(t)

What it promises
----------------
* Verify by default: each file is hashed WHILE it is copied, then the copy is
  read back and hashed again. (Local copies are flushed to disk first and read
  back past the system's memory, so the check really reads the disk.)
* One bad file never stops the transfer: it is marked failed (with the reason)
  and the next one starts. Only a FULL DRIVE stops it - continuing would just
  fail every remaining file.
* Checks the space first: a transfer that would fill the destination drive
  does not start; the user is told how much is needed and how much is free.
* Moves delete an original only after its copy is verified. Moves within one
  drive are a rename: instant, nothing to verify.
* Never leaves half-written files: a failed or cancelled file is removed.
* Replacing a file never risks the old one: the new version is written beside it, verified, and
  then takes its place in one step (services/safe_replace.py). Until then the old one is there.
* Only a file you said may be replaced is replaced. If anything else has the name by the time a
  file arrives, both are kept ("photo (2).jpg").
* A folder moved onto one of the same name is MERGED with it, item by item, asking about files
  that exist in both. Nothing that was there is removed. A file never replaces a folder.

How files are copied
--------------------
Most of the time of a small file is waiting (for the disk to confirm it, for a server to answer),
so small ones share that wait. Which way they go depends on the destination (_route):
    a local disk          in groups: flushed together, checked together (services/group_copy.py)
    a network drive       several side by side, each all the way by itself (SideBySide, below)
    a server (sftp...)    one after the other, as are big files everywhere, and all of them if
                          Settings -> Transfers -> Small files is "one at a time"

Steps: plan (walk the sources, ask about name conflicts) -> space check ->
copy/verify each item -> tidy up (moves: remove emptied source folders) ->
record in the History tab.

No Qt. It talks to the rest of the app only through the callbacks given to
__init__ (called from the worker thread; app.py hops them to the UI thread).
"""
from __future__ import annotations

import errno
import hashlib
import itertools
import logging
import os
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Deque, Dict, List, Optional, Tuple

from ..core.tasks import Cancelled
from ..core.transfer_model import (BAD, CANCELLED, COPIED, COPYING, DONE, ERROR, FAILED, GOOD, MOVED, NO_SPACE,
                                   PAUSED, PENDING, RUNNING, SKIPPED, VERIFIED, VERIFY_FAILED, VERIFYING,
                                   FileItem, Transfer, TransferLog)
from ..core.formatting import human_size
from ..core.paths import is_inside, name_problem, safe_name
from ..core.platform_info import IS_LINUX, IS_WINDOWS
from .disk_io import Flusher, can_flush_together, open_from_disk, read_whole
from .disk_kind import NETWORK, SERVER, SPINNING, STICK, Disk, at_once, disk_of
from .fileops import resolve_conflict, unique_name
from .group_copy import FULL_TEXT, SMALL, DiskFull, GroupCopier
from .safe_replace import (FILE, SafeTarget, copy_link, in_the_way, is_real_folder, look_at, move_into_place,
                           remove_original, same_folder, what_is_there)
from .unfinished import Note

log = logging.getLogger(__name__)

CHUNK = 4 * 1024 * 1024
SAMPLE_EVERY = 0.5                       # seconds between speed-plot points
SPEED_OVER = 4                           # ...each the average of this many (small files arrive in bursts)
BLOCK = 4096                             # files use whole blocks on disk: count them that way
RESERVE = 32 * 1024 * 1024               # never fill a drive to the last byte
DISK_FULL_WINERRORS = {39, 112}          # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL


def new_hasher(name: str):
    if name == "xxh3":
        try:
            import xxhash
            return xxhash.xxh3_128()
        except ImportError:
            name = "blake2b"
    try:
        return hashlib.new(name)
    except (ValueError, TypeError):
        return hashlib.blake2b()


def is_disk_full(exc: BaseException) -> bool:
    if getattr(exc, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
        return True
    if getattr(exc, "winerror", None) in DISK_FULL_WINERRORS:
        return True
    text = str(exc).lower()
    return "no space left" in text or "disk full" in text or "quota exceeded" in text


def space_needed(files: List[FileItem]) -> int:
    """Bytes the copies will take on disk (whole blocks; renames take nothing)."""
    total = 0
    for f in files:
        if f.state != PENDING or f.action == "rename":
            continue
        total += BLOCK if f.is_dir else -(-max(f.size, 1) // BLOCK) * BLOCK
    return total


class SideBySide:
    """Small files, several at once, each copied, flushed and read back by itself: ``work(item,
    src_fs, at, reader)``. For network drives, where a file spends its time waiting for answers, and
    flushing one flushes no other. (add / drain / finish / abandon: as GroupCopier.)"""
    READ_AHEAD = 4 * 1024 * 1024

    def __init__(self, work: Callable, threads: int, one_reader: bool) -> None:
        """``one_reader``: the originals are on a disk that wants to be read one file at a time."""
        self._work, self._one_reader = work, one_reader
        self._pool = ThreadPoolExecutor(threads, thread_name_prefix="px-copy")
        self._on_their_way: Deque[Future] = deque()
        self._most = threads * 2
        self._stopped: Optional[BaseException] = None

    def add(self, item, src_fs, at: int = -1) -> None:
        self._wait(self._most - 1)
        reader = None
        if self._one_reader and item.size <= self.READ_AHEAD:
            try:
                reader = read_whole(src_fs, item.src)
            except (AttributeError, OSError, ValueError):
                reader = None                              # (the thread opens it, and says what is wrong)
        self._on_their_way.append(self._pool.submit(self._one, item, src_fs, at, reader))

    def _one(self, item, src_fs, at: int, reader) -> None:
        if self._stopped is None:
            self._work(item, src_fs, at, reader)

    def _wait(self, left: int) -> None:
        """Until at most ``left`` are on their way. Raises what stopped one of them (Cancelled, DiskFull...)."""
        while len(self._on_their_way) > left:
            try:
                self._on_their_way.popleft().result()
            except BaseException as exc:  # noqa: BLE001
                self._stopped = self._stopped or exc
        if self._stopped is not None:
            raise self._stopped

    def drain(self) -> None:
        self._wait(0)

    def finish(self) -> None:
        try:
            self._wait(0)
        finally:
            self._pool.shutdown()

    def abandon(self) -> None:
        self._stopped = self._stopped or Cancelled()
        self._pool.shutdown()                              # (each removes its own unfinished file)


class TransferEngine:
    def __init__(self, vfs, runner, jobs, transfers: TransferLog, options: Callable[[], dict],
                 ask_conflict: Callable, publish_changed: Callable[[List[str]], None],
                 record_history: Callable[[str, List[dict]], None],
                 on_event: Callable[[str, Transfer], None], notes: str = "") -> None:
        """``options()`` -> {"verify": bool, "algorithm": str, "verify_from_disk": bool,
        "small_files": "auto" | "one" (at a time)}.
        ``on_event(event, transfer)`` with event = started | planned | no_space | finished.
        ``notes``: the folder for services/unfinished.py ("" = leave no notes)."""
        self._vfs = vfs
        self._runner = runner
        self._jobs = jobs
        self.log = transfers
        self._options = options
        self._ask_conflict = ask_conflict
        self._publish_changed = publish_changed
        self._record = record_history
        self._on_event = on_event
        self._notes = notes
        self._running: Dict[str, threading.Event] = {}     # transfer id -> set while NOT paused
        self._clock: Dict[str, Deque[Tuple[float, int]]] = {}        # transfer id -> the last (time, bytes done)
        self._counting = threading.Lock()                  # (several threads copy for one transfer)
        self._numbers = itertools.count(1)                 # in temporary names

    # ==================================================================
    # Control (UI thread)
    # ==================================================================
    def start(self, sources: List[str], dest: str, move: bool) -> Transfer:
        opts = self._options()
        t = Transfer("move" if move else "copy", sources, dest, bool(opts.get("verify", True)),
                     opts.get("algorithm") or "blake2b")
        n = len(sources)
        t.job = self._jobs.start(f"{'Moving' if move else 'Copying'} {n} item{'s' if n != 1 else ''}")
        t.job.kind = "transfer"                  # the Activity tab offers to show it in the transfer window
        run = threading.Event()
        run.set()
        self._running[t.id] = run
        self.log.add(t)
        self._on_event("started", t)             # (before the work: a quick one said "finished" first)
        self._runner.submit(self._run, t, dict(opts), pool="transfer", on_error=lambda exc: None)
        return t

    def pause(self, t: Transfer) -> None:
        run = self._running.get(t.id)
        if run is not None and t.state == RUNNING:
            run.clear()
            t.state = PAUSED

    def resume(self, t: Transfer) -> None:
        run = self._running.get(t.id)
        if run is not None and t.state == PAUSED:
            t.state = RUNNING
            run.set()

    def cancel(self, t: Transfer) -> None:
        if t.job is not None:
            t.job.token.cancel()
        run = self._running.get(t.id)
        if run is not None:
            run.set()                                   # a paused transfer must wake up to stop

    # ==================================================================
    # The work (worker thread)
    # ==================================================================
    def _run(self, t: Transfer, opts: dict) -> None:
        move = t.kind == "move"
        changed = {t.dest}
        tops: List[dict] = []
        try:
            dst_fs = self._vfs.resolve(t.dest)
            self._plan(t, dst_fs, move, tops, changed)
            self._on_event("planned", t)
            need = space_needed(t.files)
            usage = self._disk_usage(dst_fs, t.dest) if need else None
            if usage is not None and need > usage[2] - RESERVE:
                t.finish(NO_SPACE, f"Not enough space: this needs {human_size(need)}, "
                                   f"but only {human_size(max(0, usage[2]))} is free on the destination drive. "
                                   "Nothing was copied.")
                self._on_event("no_space", t)
                return
            t.state = RUNNING
            self._clock[t.id] = deque([(time.monotonic(), 0)], SPEED_OVER + 1)
            try:
                self._execute(t, dst_fs, move, opts)
            except DiskFull as full:
                t.finish(NO_SPACE, str(full))
                self._on_event("no_space", t)
                return
            if move:
                self._remove_moved_folders(t)
            self._mark_folders(t)
            t.finish(DONE)
        except Cancelled:
            t.finish(CANCELLED, "Cancelled")
        except Exception as exc:  # noqa: BLE001  (never leave a transfer "running" forever)
            log.exception("Transfer failed")
            t.finish(ERROR, str(exc))
        finally:
            self._running.pop(t.id, None)
            self._clock.pop(t.id, None)
            if t.job is not None:
                bad = t.failed
                self._jobs.finish(t.job, t.message if t.state not in (DONE,) else
                                  (f"{bad} file{'s' if bad != 1 else ''} failed" if bad else None))
            self._publish_changed(sorted(changed))
            self._record_history(t, tops)
            self._on_event("finished", t)

    # -- 1. plan --------------------------------------------------------------------
    def _plan(self, t: Transfer, dst_fs, move: bool, tops: List[dict], changed: set) -> None:
        policy = {"choice": None}
        here: Dict[str, bool] = {}                               # source folder -> is it the destination itself?
        free = _FreeNames(dst_fs, t.dest, len(t.sources))
        for top, src in enumerate(t.sources):
            self._checkpoint(t)
            src_fs = self._vfs.resolve(src)
            name = src_fs.basename(src)
            try:
                entry = src_fs.stat(src)
            except OSError as exc:
                t.files.append(FileItem(src, "", name, top=top, state=FAILED, error=str(exc)))
                continue
            if entry.is_dir and is_inside(t.dest, src):
                t.files.append(FileItem(src, "", name, is_dir=True, top=top, state=FAILED,
                                        error="Can't put a folder inside itself"))
                continue
            problem = name_problem(name, windows=IS_WINDOWS and dst_fs.is_local)
            if problem:
                t.files.append(FileItem(src, "", name, entry.size, entry.is_dir, top=top, state=FAILED,
                                        error=f"Can't be made here: {problem}"))
                continue
            parent = src_fs.parent(src)
            if parent:
                changed.add(parent)
                if parent not in here:
                    here[parent] = same_folder(src_fs, parent, dst_fs, t.dest)
            here_already = here.get(parent or "", False)
            if here_already and move:
                continue                                         # moving onto itself: nothing to do
            target, replace = dst_fs.join(t.dest, name), False
            if here_already:                                     # copy into its own folder = duplicate
                target = dst_fs.join(t.dest, unique_name(dst_fs, t.dest, name, entry.is_dir))
            elif not free.surely(name):
                target, replace = resolve_conflict(dst_fs, t.dest, entry, target, policy, self._ask_conflict)
                if target is None:
                    t.files.append(FileItem(src, dst_fs.join(t.dest, name), name, entry.size, entry.is_dir,
                                            top=top, state=SKIPPED, error="Skipped: the name already exists"))
                    continue
            info = {"src": src, "dst": target, "dir": entry.is_dir, "top": top}
            if entry.is_dir and not entry.is_link and dst_fs.exists(target):
                info["blocked"] = "Merged into a folder that already existed"
            elif replace and not move:
                info["blocked"] = "Replaced an existing file, which can't be brought back"
            tops.append(info)
            if move and src_fs is dst_fs and src_fs.same_volume(src, t.dest):
                self._expand_move(t, src_fs, entry, target, dst_fs.basename(target), top, policy, replace)
                continue
            self._expand(t, src_fs, dst_fs, entry, target, dst_fs.basename(target), top, policy, replace)

    def _expand_move(self, t: Transfer, fs, entry, target: str, rel: str, top: int, policy: dict,
                     replace: bool) -> None:
        """A move within one drive: ONE rename - unless it is a folder and one of that name is there.
        Then what is in it moves item by item into that folder (which keeps everything it had)."""
        stack = [iter([(entry, target, rel, replace)])]
        while stack:
            item = next(stack[-1], None)
            if item is None:
                stack.pop()
                continue
            entry, target, rel, replace = item
            if not (is_real_folder(fs, entry) and fs.is_dir(target)):
                t.files.append(FileItem(entry.path, target, rel, entry.size, entry.is_dir, action="rename", top=top,
                                        replace=replace))
                continue
            if not fs.same_volume(entry.path, target):           # (a drive mounted there, or a link to one)
                self._expand(t, fs, fs, entry, target, rel, top, policy, False)
                continue
            t.files.append(FileItem(entry.path, target, rel, 0, True, action="mkdir", top=top))
            try:
                children = list(fs.list_dir(entry.path))
            except OSError as exc:
                t.files[-1].state = FAILED
                t.files[-1].error = f"Couldn't read this folder: {exc}"
                continue
            stack.append(self._children(t, fs, children, target, rel, top, policy, True))

    def _expand(self, t: Transfer, src_fs, dst_fs, entry, target: str, rel: str, top: int, policy: dict,
                replace: bool) -> None:
        """Every file and folder of ``entry`` as FileItems, each folder before what it holds.
        A loop, not recursion: folders can nest deeper than Python's recursion goes."""
        both_local = src_fs.is_local and dst_fs.is_local
        list_dir = self._lister(src_fs, entry)
        stack = [(iter([(entry, target, rel, replace)]), True)]
        while stack:
            items, there = stack[-1]                             # (there: the folder they go into exists already)
            item = next(items, None)
            if item is None:
                stack.pop()
                continue
            entry, target, rel, replace = item
            if entry.is_link and both_local:
                t.files.append(FileItem(entry.path, target, rel, 0, False, action="link", top=top, replace=replace))
                continue
            if not entry.is_dir or entry.is_link:
                t.files.append(FileItem(entry.path, target, rel, entry.size, False, top=top, replace=replace,
                                        mtime=entry.mtime))
                t.total_bytes += entry.size
                if len(t.files) % 500 == 0:
                    t.current = f"Looking for files… {len(t.files):,} found"
                continue
            t.files.append(FileItem(entry.path, target, rel, 0, True, action="mkdir", top=top))
            merging = there and dst_fs.exists(target)
            try:
                children = list(list_dir(entry.path))
            except OSError as exc:
                t.files[-1].state = FAILED
                t.files[-1].error = f"Couldn't read this folder: {exc}"
                continue
            stack.append((self._children(t, dst_fs, children, target, rel, top, policy, merging), merging))

    @staticmethod
    def _lister(src_fs, entry) -> Callable:
        """How to list the folders of ``entry``. On a spinning disk: in the order the files lie on it
        (as far as their numbers tell), so that its head moves on instead of to and fro - the order
        Linux lists a big folder in is as good as random."""
        if IS_LINUX and src_fs.is_local and entry.is_dir and disk_of(entry.path).kind == SPINNING:
            return lambda path: src_fs.list_dir(path, by_place=True)
        return src_fs.list_dir

    def _children(self, t: Transfer, dst_fs, children, target: str, rel: str, top: int, policy: dict,
                  merging: bool):
        """(child, its target, its rel, replace what is there?) for each child that goes ahead; the
        others are added as SKIPPED (a name conflict, the user's choice) or FAILED (a name that
        can't be made here)."""
        free = _FreeNames(dst_fs, target, len(children)) if merging else None
        for child in children:
            self._checkpoint(t)
            problem = name_problem(child.name, windows=IS_WINDOWS and dst_fs.is_local)
            if problem:                         # a server's "../../x": never joined to a real folder
                t.files.append(FileItem(child.path, dst_fs.join(target, safe_name(child.name)),
                                        f"{rel}/{child.name}", child.size, child.is_dir and not child.is_link,
                                        top=top, state=FAILED, error=f"Can't be made here: {problem}"))
                continue
            child_target, replace = dst_fs.join(target, child.name), False
            if merging and not free.surely(child.name):       # (two folders of one name: no question, they are merged)
                resolved, replace = resolve_conflict(dst_fs, target, child, child_target, policy, self._ask_conflict)
                if resolved is None:
                    t.files.append(FileItem(child.path, child_target, f"{rel}/{child.name}", child.size,
                                            child.is_dir and not child.is_link, top=top, state=SKIPPED,
                                            error="Skipped: the name already exists"))
                    continue
                child_target = resolved
            yield child, child_target, f"{rel}/{dst_fs.basename(child_target)}", replace

    @staticmethod
    def _disk_usage(fs, path: str):
        try:
            return fs.disk_usage(path)
        except Exception:  # noqa: BLE001  (servers that can't tell: no check)
            return None

    # -- 2. copy / verify -------------------------------------------------------------
    def _execute(self, t: Transfer, dst_fs, move: bool, opts: dict) -> None:
        route = None                                             # how the small files go, once there is one
        failed_dirs, made = set(), _Made(dst_fs)
        note = Note(self._notes, t.id) if self._notes and dst_fs.is_local else None
        try:
            try:
                for n, f in enumerate(t.files):
                    if f.state != PENDING:
                        if f.is_dir and f.state in BAD:
                            failed_dirs.add(f.dst)
                        continue
                    self._checkpoint(t)
                    if dst_fs.parent(f.dst) in failed_dirs:
                        f.state, f.error = FAILED, "Its folder could not be created"
                        if f.is_dir:
                            failed_dirs.add(f.dst)
                        continue
                    src_fs = self._vfs.resolve(f.src)
                    if f.action == "file":
                        if f.size <= SMALL:
                            if route is None:
                                route = self._route(t, dst_fs, move, opts, note) or False
                            if route:
                                route.add(f, src_fs, n)
                                continue
                        elif route:
                            route.drain()                        # (a big file has the disk to itself)
                    self._one_item(t, f, src_fs, dst_fs, move, opts, n, made, note=note)
                    if f.is_dir and f.state in BAD:
                        failed_dirs.add(f.dst)
            except DiskFull:
                if route:
                    route.finish()                               # (what did fit is still checked)
                raise
            if route:
                route.finish()
        except BaseException:
            if route:
                route.abandon()
            raise
        finally:
            if note is not None:
                note.close()

    def _route(self, t: Transfer, dst_fs, move: bool, opts: dict, note: Optional[Note]):
        """The way small files go to this destination, or None: one after the other, as the big ones."""
        if opts.get("small_files", "auto") == "one" or not dst_fs.is_local:
            return None
        flusher = Flusher()
        dest = flusher.disk(t.dest)
        folders = {}                                             # (each disk is asked about once, not for each source)
        for src in t.sources:
            fs = self._vfs.resolve(src)
            folders.setdefault((fs.parent(src) or src) if fs.is_local else fs, fs)
        sources = [flusher.disk(where) if fs.is_local else Disk(SERVER, str(id(fs))) for where, fs in folders.items()]
        if can_flush_together(dest):
            return GroupCopier(t, dst_fs, move, bool(opts.get("verify_from_disk", True)), sources, dest,
                               lambda: self._checkpoint(t), lambda done, total=0: self._count(t, done, total),
                               new_hasher, is_disk_full, flusher, note)
        one_reader = any(d.kind in (SPINNING, STICK) for d in sources)
        threads = at_once([dest] + [d for d in sources if d.kind not in (SPINNING, STICK)])
        if threads < 2:
            return None
        return SideBySide(lambda f, src_fs, at, reader: self._one_item(t, f, src_fs, dst_fs, move, opts, at, None, reader,
                                                                       note), threads, one_reader)

    def _one_item(self, t: Transfer, f: FileItem, src_fs, dst_fs, move: bool, opts: dict, at: int,
                  made: "Optional[_Made]" = None, reader=None, note: Optional[Note] = None) -> None:
        """One file, folder, link or rename, all the way. A failure is noted in ``f``, and only a full
        drive is raised (or Cancelled)."""
        t.current, t.at = f.rel, at
        seen = None
        try:
            if f.action == "mkdir":
                there = what_is_there(dst_fs, f.dst)
                if there == FILE:
                    raise in_the_way(dst_fs, f.dst, FILE)
                if there is None:
                    dst_fs.mkdir(f.dst)
                    if made is not None:
                        made.add(f.dst)
                f.state = VERIFIED if t.verify else COPIED
            elif f.action == "rename":
                self._named(f, dst_fs, move_into_place(dst_fs, f.src, f.dst, f.replace))
                f.state = MOVED
            elif f.action == "link":
                self._named(f, dst_fs, copy_link(dst_fs, f.src, f.dst, f.replace))
                f.state = COPIED
            else:
                seen = self._copy_file(t, f, src_fs, dst_fs, opts, reader,
                                       made is not None and made.is_free(f.dst), note)
            if move and f.state in GOOD and f.action in ("file", "link"):
                try:
                    remove_original(src_fs, f.src, seen, f.size, f.mtime)
                except OSError as exc:
                    f.state = FAILED
                    f.error = f"Copied, but the original couldn't be removed: {exc.strerror or exc}"
        except Cancelled:
            raise
        except OSError as exc:
            f.state, f.error = FAILED, str(exc) or exc.__class__.__name__
            if is_disk_full(exc):
                f.error = FULL_TEXT
                raise DiskFull(f"Stopped: the destination drive is full (while copying {f.rel}). "
                               "The files not copied yet are marked.") from exc
        self._tick(t)

    @staticmethod
    def _named(f: FileItem, dst_fs, path: str) -> None:
        if path != f.dst:
            f.arrived_as(path, dst_fs.basename(path))

    def _copy_file(self, t: Transfer, f: FileItem, src_fs, dst_fs, opts: dict, reader=None, free: bool = False,
                   note: Optional[Note] = None):
        """Returns what the original was like (look_at). ``reader``: the original, read already.
        ``free``: nothing can have its name there."""
        f.state = COPYING
        hasher = new_hasher(t.algorithm) if t.verify else None
        from_disk = t.verify and dst_fs.is_local and opts.get("verify_from_disk", True)
        written = 0
        # (a new file grows under its own name, where you can see it; one that replaces another, beside it)
        target = SafeTarget(dst_fs, f.dst, f.src if src_fs.is_local else "", f.replace, free=free,
                            mark=f"{t.id}-r{next(self._numbers):x}" if f.replace else "")
        if note is not None and target.write_to != target.path:
            note.add(os.path.dirname(target.write_to))
        try:
            with reader or src_fs.open_read(f.src) as reader, target.open() as writer:
                seen = look_at(reader, f.src if src_fs.is_local else "")
                while True:
                    self._checkpoint(t)
                    chunk = reader.read(CHUNK if written > f.size else min(CHUNK, max(f.size, 0) + 1))
                    if not chunk:
                        break
                    writer.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
                    written += len(chunk)
                    self._count(t, len(chunk))
                if from_disk or t.kind == "move" and dst_fs.is_local:     # (its original will go: not before this is safe)
                    writer.flush()
                    os.fsync(writer.fileno())
            if written != f.size:                            # it changed while we copied: the new size counts
                self._count(t, 0, written - f.size)
            self._copy_metadata(src_fs, dst_fs, f, target.write_to)
            good = hasher is None or self._verify(t, f, dst_fs, target.write_to, hasher, from_disk)
            if good:
                target.commit()
        except BaseException:
            self._count(t, -written)                         # (it will be counted as not copied)
            target.discard()                                 # never leave a half-written file
            raise
        if good:
            if not target.replacing:
                self._named(f, dst_fs, target.path)
            f.state = COPIED if hasher is None else VERIFIED
            return seen
        target.discard()
        f.error = "The copy is different from the original (checksums differ), so " + \
                  ("the file that was there was kept" if target.replacing else "it was removed")
        f.state = VERIFY_FAILED
        return seen

    def _verify(self, t: Transfer, f: FileItem, dst_fs, path: str, hasher, from_disk: bool) -> bool:
        """Read the copy back: is it what was read from the original?"""
        f.state = VERIFYING
        check = new_hasher(t.algorithm)
        # (Windows: from memory, as it always was. From a hard disk, a big file would take twice as long.)
        with open_from_disk(dst_fs, path) if from_disk and not IS_WINDOWS else dst_fs.open_read(path) as reader:
            while True:
                self._checkpoint(t)
                chunk = reader.read(min(CHUNK, max(f.size, 0) + 1))
                if not chunk:
                    break
                check.update(chunk)
        return check.digest() == hasher.digest()

    @staticmethod
    def _copy_metadata(src_fs, dst_fs, f: FileItem, copy: str) -> None:
        """The original's date and permissions, for ``copy`` (f.dst, or the file written beside it)."""
        try:
            mtime = f.mtime if not src_fs.is_local and f.mtime else src_fs.stat(f.src).mtime
            if mtime:
                dst_fs.set_mtime(copy, mtime)
        except OSError:
            pass
        if src_fs.is_local and dst_fs.is_local:
            try:
                import shutil
                shutil.copymode(f.src, copy)
            except OSError:
                pass

    def _checkpoint(self, t: Transfer) -> None:
        """Stop here if cancelled; wait here while paused."""
        if t.job is not None:
            t.job.token.check()
        run = self._running.get(t.id)
        if run is not None and not run.is_set():
            run.wait()
            clock = self._clock.get(t.id)
            if clock is not None:                            # the pause doesn't count as slow copying
                with self._counting:
                    clock.append((time.monotonic(), t.done_bytes))
                    while len(clock) > 1:                    # (never empty: other threads look at it)
                        clock.popleft()
            if t.job is not None:
                t.job.token.check()

    def _count(self, t: Transfer, done: int, total: int = 0) -> None:
        """``done`` more bytes are copied (fewer, if negative), and ``total`` more are to be."""
        if done or total:
            with self._counting:
                t.done_bytes += done
                t.total_bytes += total
        self._tick(t)

    def _tick(self, t: Transfer) -> None:
        clock = self._clock.get(t.id)
        now = time.monotonic()
        if clock is None or now - clock[-1][0] < SAMPLE_EVERY:
            return
        with self._counting:
            dt = now - clock[-1][0]
            if dt < SAMPLE_EVERY:                            # (another thread was here first)
                return
            t.active_seconds += dt
            clock.append((now, t.done_bytes))
            since, then = clock[0]
            t.add_sample((t.done_bytes - then) / (now - since))
        if t.job is not None:
            self._jobs.update(t.job, t.progress, t.current)

    # -- 3. tidy up ---------------------------------------------------------------------
    def _remove_moved_folders(self, t: Transfer) -> None:
        """A move copied folder by folder: remove the originals that are now empty."""
        for f in reversed(t.files):
            if f.is_dir and f.action == "mkdir" and f.state in GOOD:
                try:
                    self._vfs.resolve(f.src).remove_dir(f.src)
                except OSError:
                    pass                                     # something in it failed: it stays, with that file

    def _mark_folders(self, t: Transfer) -> None:
        """A folder whose contents failed is not a green tick: say how many failed inside."""
        bad_under: Dict[str, int] = defaultdict(int)
        for f in reversed(t.files):
            n = 0
            if f.is_dir:
                n = bad_under.get(f.dst, 0)
                if n and f.state in GOOD:
                    f.state = FAILED
                    f.error = f"{n:,} item{'s' if n != 1 else ''} inside could not be copied"
            elif f.state in BAD:
                n = 1
            if n and f.dst:
                parent = os.path.dirname(f.dst.rstrip("/\\")) if "://" not in f.dst else f.dst.rsplit("/", 1)[0]
                bad_under[parent] += n

    def _record_history(self, t: Transfer, tops: List[dict]) -> None:
        """Tell the History tab about every source that arrived completely."""
        by_top: Dict[int, bool] = {}
        name: Dict[int, str] = {}
        for f in t.files:
            ok = f.state in GOOD
            by_top[f.top] = by_top.get(f.top, True) and ok
            if "/" not in f.rel:
                name[f.top] = f.dst                          # ("photo (2).jpg", if its name was taken by then)
        items = []
        for info in tops:
            if by_top.get(info["top"]):
                items.append({**{k: v for k, v in info.items() if k != "top"}, "dst": name.get(info["top"], info["dst"])})
        if items:
            self._record(t.kind, items)


class _FreeNames:
    """Which names are surely free in a folder that many items go into. On a network, where asking
    about each takes a round trip, the folder is listed once instead."""

    def __init__(self, fs, folder: str, items: int) -> None:
        self._there = None
        if items > 8 and (not fs.is_local or disk_of(folder).kind == NETWORK):
            try:
                self._there = {entry.name.lower() for entry in fs.list_dir(folder)}
            except OSError:
                pass

    def surely(self, name: str) -> bool:
        """False: look. (Servers may not tell capitals or accents apart, and Windows has short names
        like "PROGRA~1" - so only plain names are answered from the list.)"""
        return self._there is not None and name.isascii() and "~" not in name and name.lower() not in self._there


class _Made:
    """The folders a transfer made on a server, where nothing else can be yet: no need to ask about
    each file that goes into one (FTP answers that with a list of the whole folder, every time)."""

    def __init__(self, fs) -> None:
        self._fs = fs
        self._names: Dict[str, set] = {}                         # folder -> what went into it

    def add(self, folder: str) -> None:
        if not self._fs.is_local:
            self._names[folder] = set()

    def is_free(self, path: str) -> bool:
        """Asked once for each file. (Two names that differ only in capitals can be one on a server.)"""
        names = self._names.get(self._fs.parent(path) or "")
        name = self._fs.basename(path).casefold()
        if names is None or name in names:
            return False
        names.add(name)
        return True
