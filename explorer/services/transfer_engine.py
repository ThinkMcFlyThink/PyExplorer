"""
TransferEngine - PyExplorer's own copy/move (the transfer window), in the
spirit of a simplified TeraCopy. EVERY copy of a file is made here: paste, drop,
"copy/move to other panel", Duplicate, Sync, Undo, and files fetched from a
server to open them.

    t = engine.start(["/a/photos"], "/mnt/backup", move=False)    # -> core.transfer_model.Transfer
    t = engine.start_plan("sync", "Work ⇄ NAS", folders, make)    # what goes where is worked out already
    engine.pause(t) / engine.resume(t) / engine.cancel(t)
    engine.set_order(t, "smallest")                               # what is left of it: core/transfer_order.py
    engine.copy_to(src, dst, job)                                 # one item, to exactly there, as part of other work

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
* A plan (services/plan.py) may also rename and remove. Removing comes last of all, and only if everything
  before it went well. Only what was compared is replaced, renamed or removed: not a file that
  changed since.

How files are copied
--------------------
Most of the time of a small file is waiting (for the disk to confirm it, for a server to answer),
so small ones share that wait. Which way they go depends on the destination (_route):
    a local disk          in groups: flushed together, checked together (services/group_copy.py)
    a network drive       several side by side, each all the way by itself (SideBySide, below)
    a server (sftp...)    one after the other, as are big files everywhere, and all of them if
                          Settings -> Utilities -> Transfers -> Small files is "one at a time"

Steps: plan (walk the sources, ask about name conflicts) -> put them in order -> space check ->
copy/verify each item -> tidy up (moves: remove emptied source folders) or
remove (plans) -> record in the History tab.

No Qt. It talks to the rest of the app only through the callbacks given to
__init__ (called from the worker thread; app.py hops them to the UI thread).
"""
from __future__ import annotations

import errno
import itertools
import logging
import os
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Deque, Dict, List, Optional, Tuple

from ..core.fileinfo import FileEntry
from ..core.formatting import human_size, plural, reason
from ..core.paths import is_inside, name_problem, safe_name
from ..core.platform_info import IS_LINUX, IS_WINDOWS
from ..core.tasks import Cancelled
from ..core.transfer_model import (BAD, CANCELLED, COPIED, COPIES, COPYING, DONE, ERROR, FAILED, GOOD, INSIDE_FAILED, MOVED,
                                   NO_SPACE, PAUSED, PENDING, PREPARING, REMOVED, RUNNING, SKIPPED, VERIFIED, VERIFY_FAILED,
                                   VERIFYING, FileItem, Transfer, TransferLog)
from ..core.transfer_order import AUTO, ORDERS, How, how_from, in_order
from .disk_io import Flusher, KeepUp, can_flush_together, is_disk_full, open_from_disk, read_whole
from .disk_kind import NETWORK, SERVER, SPINNING, STICK, Disk, at_once, disk_of
from .group_copy import FULL_TEXT, SMALL, DiskFull, GroupCopier
from .hashing import new_hasher
from .old_versions import IN_TRASH, NOWHERE, OldVersions
from .plan import Leg, Plan, arrived, what_was_done
from .safe_replace import (FILE, SafeTarget, as_expected, copy_link, in_the_way, is_real_folder, look_at,
                           move_into_place, remove_original, same_folder, unique_name, what_is_there)
from .unfinished import Note

log = logging.getLogger(__name__)

CHUNK = 4 * 1024 * 1024
SAMPLE_EVERY = 0.5                       # seconds between speed-plot points
SPEED_OVER = 4                           # ...each the average of this many (small files arrive in bursts)
BLOCK = 4096                             # files use whole blocks on disk: count them that way
BIG = 32 * 1024 * 1024                   # from here on the disk is made to keep up (disk_io.KeepUp)
RESERVE = 32 * 1024 * 1024               # never fill a drive to the last byte


class Conflict:
    OVERWRITE = "overwrite"
    SKIP = "skip"
    RENAME = "rename"        # keep both
    CANCEL = "cancel"


def resolve_conflict(dst_fs, dest_dir: str, entry: FileEntry, target: str, policy: dict,
                     ask: Callable) -> Tuple[Optional[str], bool]:
    """Where to put ``entry`` when ``target`` may already exist -> (path, replace).
    path: ``target`` (free, a folder to merge into, or a file to replace), a free name next to it
    (keep both), or None (skip). replace: the user said that the file there may go - without it,
    nothing that turns up under that name later is replaced (services/safe_replace.py).
    ``ask(entry, existing) -> (choice, apply_all)`` is asked unless ``policy["choice"]``
    already holds an answer for all. May raise Cancelled."""
    try:
        existing = dst_fs.stat(target)
    except OSError:
        return target, False                          # no conflict
    if existing.is_dir and entry.is_dir and not entry.is_link:
        return target, False                          # folders merge; files inside may conflict
    choice = policy["choice"]
    if choice is None:
        choice, apply_all = ask(entry, existing)
        if apply_all:
            policy["choice"] = choice
    if choice == Conflict.CANCEL:
        raise Cancelled()
    if choice == Conflict.SKIP:
        return None, False
    if choice == Conflict.RENAME:
        return dst_fs.join(dest_dir, unique_name(dst_fs, dest_dir, entry.name, entry.is_dir)), False
    return target, True                               # overwrite


def space_needed(files: List[FileItem]) -> int:
    """Bytes the copies will take on disk (whole blocks; renames and removals take nothing)."""
    total = 0
    for f in files:
        if f.state != PENDING or f.action in ("rename", "remove"):
            continue
        total += BLOCK if f.is_dir else -(-max(f.size, 1) // BLOCK) * BLOCK
    return total


class _Way:
    """How the files of one leg go: what copying each of them needs to know."""

    def __init__(self, t: Transfer, leg: Leg, resolve: Callable, move: bool, opts: dict,
                 old: Optional[OldVersions], note: Optional[Note]) -> None:
        self.t, self.leg, self.move, self.opts, self.old, self.note = t, leg, move, opts, old, note
        self.dst_fs = resolve(leg.dest)
        self.verify_from_disk = bool(opts.get("verify_from_disk", True))
        self.from_disk = t.verify and self.dst_fs.is_local and self.verify_from_disk
        self.flushes = self.from_disk or move and self.dst_fs.is_local      # (a move: its original goes, not before this is safe)
        self.made = _Made(self.dst_fs)
        self.flusher = Flusher()
        self._resolve = resolve
        self._disks: Optional[Tuple[List[Disk], Disk]] = None

    @property
    def disks(self) -> Tuple[List[Disk], Disk]:
        """(those the files come from, the one they go to: a local one). Each is asked about once."""
        if self._disks is None:
            dest, folders = self.flusher.disk(self.leg.dest), {}
            for src in self.leg.sources:
                fs = self._resolve(src)
                folders.setdefault((fs.parent(src) or src) if fs.is_local else fs, fs)
            self._disks = [self.flusher.disk(where) if fs.is_local else Disk(SERVER, str(id(fs)))
                           for where, fs in folders.items()], dest
        return self._disks

    @property
    def one_head(self) -> bool:
        """Are the files read from the spinning disk they are written to?"""
        sources, dest = self.disks
        return dest.kind in (SPINNING, STICK) and any(not d.id or not dest.id or d.id == dest.id for d in sources)

    def target(self, f: FileItem, src_fs, mark: str = "", free: bool = False) -> SafeTarget:
        """How the new version of a file gets to its place."""
        def keep(path: str) -> None:
            f.kept = self.old.put(self.dst_fs, path, self.leg.dest, replaced=True)
        return SafeTarget(self.dst_fs, f.dst, f.src if src_fs.is_local else "", f.replace, mark, free, f.exact,
                          f.expect, keep if self.old is not None else None)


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
                 record_history: Callable[..., None],
                 on_event: Callable[[str, Transfer], None], notes: str = "") -> None:
        """``options()`` -> {"verify": bool, "algorithm": str, "verify_from_disk": bool,
        "small_files": "auto" | "one" (at a time), "order"... (core/transfer_order.how_from)}. ``record_history(kind, items)``, for what a plan did also
        ``(…, its title, about)``: for the History tab (core/file_history.py).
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
        self._clock: Dict[str, Deque[Tuple[float, int, int, int]]] = {}  # transfer id -> the last (time, bytes done, checked, at)
        self._counting = threading.Lock()                  # (several threads copy for one transfer)
        self._plans: Dict[str, Tuple[Plan, How]] = {}      # transfer id -> what it does, while it does
        self._ordering = threading.Lock()                  # (one is put in order at a time)
        self._numbers = itertools.count(1)                 # in temporary names

    # ==================================================================
    # Control (UI thread)
    # ==================================================================
    def start(self, sources: List[str], dest: str, move: bool, order: str = "") -> Transfer:
        """``order``: one of transfer_order.ORDERS instead of what the settings say. (start_plan too.)"""
        opts = self._options()
        t = Transfer("move" if move else "copy", sources, dest, bool(opts.get("verify", True)),
                     opts.get("algorithm") or "blake2b")
        t.order = order if order in ORDERS else how_from(opts).by
        return self._begin(t, opts, f"{t.verb} {plural(len(sources), 'item')}", None)

    def start_plan(self, kind: str, title: str, folders: List[str], make: Callable[[Transfer], Plan],
                   verify: Optional[bool] = None, order: str = "") -> Transfer:
        """A sync of ``folders``, a merge, an extraction... (``kind``: one of transfer_model.KINDS). ``make(transfer)``,
        called in the worker thread, says what is to be done. ``verify``: instead of what the settings say."""
        opts = self._options()
        t = Transfer(kind, folders, folders[0], bool(opts.get("verify", True)) if verify is None else verify,
                     opts.get("algorithm") or "blake2b", title)
        if kind in COPIES:                               # (the others have an order of their own)
            t.order = order if order in ORDERS else how_from(opts).by
        return self._begin(t, opts, f"{t.verb} {title}", make)

    def _begin(self, t: Transfer, opts: dict, title: str, make: Optional[Callable[[Transfer], Plan]]) -> Transfer:
        t.job = self._jobs.start(title)
        t.job.kind = "transfer"                  # the Activity tab offers to show it in the transfer window
        run = threading.Event()
        run.set()
        self._running[t.id] = run
        self.log.add(t)
        self._on_event("started", t)             # (before the work: a quick one said "finished" first)
        self._runner.submit(self._run, t, dict(opts), make, pool="transfer", on_error=lambda exc: None)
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

    def set_order(self, t: Transfer, order: str) -> None:
        """What is left of it goes in another order from now on. (What was begun, or read ahead, stays where it is.)"""
        if t.active and order in ORDERS and order != t.order:
            t.order = order
            self._runner.submit(self._put_in_order, t, pool="misc", on_error=lambda exc: None)

    def cancel(self, t: Transfer) -> None:
        if t.job is not None:
            t.job.token.cancel()
        run = self._running.get(t.id)
        if run is not None:
            run.set()                                   # a paused transfer must wake up to stop

    # ==================================================================
    # One item, for other parts of the program (in their worker thread)
    # ==================================================================
    def copy_to(self, src: str, dst: str, job=None, move: bool = False, replace: bool = False,
                verify: Optional[bool] = None) -> str:
        """Copy (or move) a file or a whole folder to exactly ``dst``, now, as a step of other work:
        ``job`` shows its progress and cancels it. Nothing about it is listed, recorded or asked.
        ``replace``: a file that is there goes. Returns ``dst``. Raises OSError (the first thing that
        went wrong; what could be copied is there then) or Cancelled."""
        opts = dict(self._options())
        src_fs, dst_fs = self._vfs.resolve(src), self._vfs.resolve(dst)
        folder = dst_fs.parent(dst) or dst
        t = Transfer("move" if move else "copy", [src], folder,
                     bool(opts.get("verify", True)) if verify is None else verify, opts.get("algorithm") or "blake2b")
        t.job = job
        self._expand(t, src_fs, dst_fs, src_fs.stat(src), dst, dst_fs.basename(dst), 0, {"choice": Conflict.CANCEL}, replace)
        for f in t.files:
            f.exact = True
        t.state = RUNNING
        self._start_clock(t)
        try:
            self._execute(t, Leg(folder, [src], t.files), move, opts)
            if move:
                self._remove_moved_folders(t)
        except DiskFull as full:
            raise OSError(errno.ENOSPC, str(full)) from None
        finally:
            self._clock.pop(t.id, None)
            t.finish(DONE)
        bad = [f for f in t.files if f.state in BAD or f.state == SKIPPED]
        if bad:
            raise OSError(f"{bad[0].rel}: {bad[0].error}" + (f" (and {plural(len(bad) - 1, 'other')})" if bad[1:] else ""))
        return dst

    # ==================================================================
    # The work (worker thread)
    # ==================================================================
    def _run(self, t: Transfer, opts: dict, make: Optional[Callable[[Transfer], Plan]]) -> None:
        move = t.kind == "move"
        changed = {t.dest}
        tops: List[dict] = []
        plan: Optional[Plan] = None
        try:
            if make is None:
                self._plan(t, self._vfs.resolve(t.dest), move, tops, changed)
                plan = Plan([Leg(t.dest, t.sources, t.files)])
                how = how_from(opts)
                self._plans[t.id] = plan, how
                if t.order != AUTO or how.folders_first:     # (else they are found in the order they are copied in)
                    self._put_in_order(t)
            else:
                t.current = "Working out what to do…"
                plan = make(t)
                self._take_in(t, plan)
                self._plans[t.id] = plan, how_from(opts)
                self._put_in_order(t)
                if plan.listed is not None:
                    plan.listed(t.files)
                changed.update(plan.changed)
            self._on_event("planned", t)
            problem = self._no_room(plan)
            if problem:
                t.finish(NO_SPACE, problem)
                self._on_event("no_space", t)
                return
            t.state = RUNNING
            self._start_clock(t)
            try:
                if plan.own is not None:
                    plan.own(t)
                for leg in plan.legs:
                    self._execute(t, leg, move, opts, plan.old)
            except DiskFull as full:
                self._remove_unneeded_folders(t)
                t.finish(NO_SPACE, str(full))
                self._on_event("no_space", t)
                return
            if move:
                self._remove_moved_folders(t)
            self._remove(t, plan)
            self._mark_folders(t)
            t.finish(DONE)
        except Cancelled:
            self._remove_unneeded_folders(t)
            t.finish(CANCELLED, "Cancelled")
        except Exception as exc:  # noqa: BLE001  (never leave a transfer "running" forever)
            log.exception("Transfer failed")
            t.finish(ERROR, str(exc))
        finally:
            self._running.pop(t.id, None)
            self._plans.pop(t.id, None)
            self._clock.pop(t.id, None)
            if t.job is not None:
                bad = t.failed
                self._jobs.finish(t.job, t.message if t.state not in (DONE,) else
                                  (f"{plural(bad, 'file')} failed" if bad else None))
            self._publish_changed(sorted(changed))
            if make is None:
                self._record_history(t, tops)
            elif plan is not None:
                self._record_plan(t, plan)
            self._on_event("finished", t)

    @staticmethod
    def _take_in(t: Transfer, plan: Plan) -> None:
        """The plan's files, in the order they are done, are what the window lists."""
        first = len(plan.own_files)
        for leg in plan.legs:
            leg.first = first
            first += len(leg.files)
        t.files.extend(plan.files())
        t.total_bytes = sum(f.size for f in t.files if f.action == "file" and f.state == PENDING)

    def _put_in_order(self, t: Transfer) -> None:
        """What is left of it. (Its own thread before the first file, another one when somebody chooses an order later.)"""
        with self._ordering:
            plan, how = self._plans.get(t.id) or (None, None)
            if plan is None or not plan.legs or t.state not in (PREPARING, RUNNING, PAUSED):
                return                                       # (not there yet: it is put in this order when it is)
            how = how._replace(by=t.order)
            for leg in plan.legs:
                parent = self._vfs.resolve(leg.dest).parent
                leg.put_in_order(lambda files: in_order(files, how, parent, t.job.token.check))
            t.files = plan.files()                           # (a new list: that is how those who show it can tell)

    def _start_clock(self, t: Transfer) -> None:
        self._clock[t.id] = deque([(time.monotonic(), 0, 0, 0)], SPEED_OVER + 1)

    def _no_room(self, plan: Plan) -> str:
        """Why the copies don't fit, or "". (Legs that go to one disk need their room together.)"""
        disks: Dict[tuple, List[int]] = {}
        for dest, need in [(leg.dest, space_needed(leg.files)) for leg in plan.legs] + [plan.own_needs]:
            usage = self._disk_usage(self._vfs.resolve(dest), dest) if need else None
            if usage is not None:
                disks.setdefault((usage[0], usage[2] // (64 * 1024 * 1024)), [0, usage[2]])[0] += need
        for need, free in disks.values():
            if need > free - RESERVE:
                return (f"Not enough space: this needs {human_size(need)}, but only {human_size(max(0, free))} is free "
                        "on the destination drive. Nothing was copied.")
        return ""

    # -- 1. plan --------------------------------------------------------------------
    def _plan(self, t: Transfer, dst_fs, move: bool, tops: List[dict], changed: set) -> None:
        chosen = self._options().get("conflicts")                # (Settings -> Utilities -> Transfers; else each is asked about)
        policy = {"choice": chosen if chosen in (Conflict.OVERWRITE, Conflict.SKIP, Conflict.RENAME) else None}
        here: Dict[str, bool] = {}                               # source folder -> is it the destination itself?
        free = _FreeNames(dst_fs, t.dest, len(t.sources))
        for top, src in enumerate(t.sources):
            self.checkpoint(t)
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
            children = self._folder(t, fs.list_dir, entry.path, target, rel, top)
            if children is not None:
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
            merging = there and dst_fs.exists(target)
            children = self._folder(t, list_dir, entry.path, target, rel, top)
            if children is not None:
                stack.append((self._children(t, dst_fs, children, target, rel, top, policy, merging), merging))

    @staticmethod
    def _folder(t: Transfer, list_dir: Callable, path: str, target: str, rel: str, top: int) -> Optional[list]:
        """Add a folder to be made. What is in it; None if it can't be read (its row says why)."""
        item = FileItem(path, target, rel, 0, True, action="mkdir", top=top)
        t.files.append(item)
        try:
            return list(list_dir(path))
        except OSError as exc:
            item.state, item.error = FAILED, f"Couldn't read this folder: {exc}"
            return None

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
            self.checkpoint(t)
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
    def _execute(self, t: Transfer, leg: Leg, move: bool, opts: dict, old: Optional[OldVersions] = None) -> None:
        note = Note(self._notes, t.id) if self._notes and self._vfs.resolve(leg.dest).is_local else None
        way = _Way(t, leg, self._vfs.resolve, move, opts, old, note)
        route = None                                             # how the small files go, once there is one
        failed_dirs: set = set()
        try:
            try:
                for n, f in leg.one_by_one():
                    if f.state != PENDING:
                        if f.is_dir and f.state in BAD:
                            failed_dirs.add(f.dst)
                        continue
                    self.checkpoint(t)
                    if way.dst_fs.parent(f.dst) in failed_dirs:
                        f.state, f.error = FAILED, "Its folder could not be created"
                        if f.is_dir:
                            failed_dirs.add(f.dst)
                        continue
                    src_fs = self._vfs.resolve(f.src)
                    if f.action == "file":
                        if f.size <= SMALL:
                            if route is None:
                                route = self._route(way) or False
                            if route:
                                route.add(f, src_fs, n)
                                continue
                        elif route:
                            route.drain()                        # (a big file has the disk to itself)
                    self._one_item(way, f, src_fs, n)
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

    def _route(self, way: _Way):
        """The way small files go to this destination, or None: one after the other, as the big ones."""
        t = way.t
        if way.opts.get("small_files", "auto") == "one" or not way.dst_fs.is_local:
            return None
        sources, dest = way.disks
        if can_flush_together(dest):
            return GroupCopier(t, way.dst_fs, way.target, way.move, way.verify_from_disk, sources, dest,
                               lambda: self.checkpoint(t), lambda *n: self.count(t, *n), way.flusher, way.note)
        one_reader = any(d.kind in (SPINNING, STICK) for d in sources)
        threads = at_once([dest] + [d for d in sources if d.kind not in (SPINNING, STICK)])
        if threads < 2:
            return None
        return SideBySide(lambda f, src_fs, at, reader: self._one_item(way, f, src_fs, at, reader), threads, one_reader)

    def _one_item(self, way: _Way, f: FileItem, src_fs, at: int, reader=None) -> None:
        """One file, folder, link or rename, all the way. A failure is noted in ``f``, and only a full
        drive is raised (or Cancelled)."""
        t, dst_fs = way.t, way.dst_fs
        t.current, t.at = f.rel, at
        seen = None
        try:
            if f.action == "mkdir":
                there = what_is_there(dst_fs, f.dst)
                if there == FILE:
                    raise in_the_way(dst_fs, f.dst, FILE)
                if there is None:
                    dst_fs.mkdir(f.dst)
                    way.made.add(f.dst)
                    way.leg.made.append(f)
                f.state = VERIFIED if t.verify else COPIED
            elif f.action == "rename":
                f.state = COPYING
                as_expected(src_fs, f.src, f.expect)
                self._named(f, dst_fs, move_into_place(dst_fs, f.src, f.dst, f.replace, f.exact))
                f.state = MOVED
            elif f.action == "link":
                self._named(f, dst_fs, copy_link(dst_fs, f.src, f.dst, f.replace))
                f.state = COPIED
            else:
                free = way.made.is_free(f.dst)                   # (nothing can have its name there)
                # (a new file grows under its own name, where you can see it; one that replaces another, beside it)
                mark = f"{t.id}-r{next(self._numbers):x}" if f.replace else ""
                seen = self._copy_file(way, f, src_fs, way.target(f, src_fs, mark, free), reader)
            if way.move and f.state in GOOD and f.action in ("file", "link"):
                try:
                    remove_original(src_fs, f.src, seen, f.size, f.mtime)
                except OSError as exc:
                    f.state = FAILED
                    f.error = f"Copied, but the original couldn't be removed: {reason(exc)}"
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

    def _copy_file(self, way: _Way, f: FileItem, src_fs, target: SafeTarget, reader=None):
        """Returns what the original was like (look_at). ``reader``: the original, read already."""
        t = way.t
        f.state = COPYING
        hasher = new_hasher(t.algorithm) if t.verify else None
        written = 0
        if way.note is not None and target.write_to != target.path:
            way.note.add(os.path.dirname(target.write_to))
        try:
            with reader or src_fs.open_read(f.src) as reader, target.open() as writer:
                seen = look_at(reader, f.src if src_fs.is_local else "")
                keep_up = KeepUp(writer.fileno(), way.one_head) if way.flushes and f.size > BIG else None
                while True:
                    self.checkpoint(t)
                    chunk = reader.read(CHUNK if written > f.size else min(CHUNK, max(f.size, 0) + 1))
                    if not chunk:
                        break
                    writer.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
                    if keep_up is not None:
                        keep_up.wrote(len(chunk))
                    written = f.done = written + len(chunk)
                    self.count(t, len(chunk))
                if way.flushes:
                    writer.flush()
                    os.fsync(writer.fileno())
            if written != f.size:                            # it changed while we copied: the new size counts
                self.count(t, 0, written - f.size)
            self._copy_metadata(src_fs, way.dst_fs, f, target.write_to)
            good = hasher is None or self._verify(way, f, target.write_to, hasher)
            if good:
                target.commit()
        except BaseException:
            self.count(t, -written, 0, -f.done if f.state == VERIFYING else 0)      # (it will be counted as not copied)
            target.discard()                                 # never leave a half-written file
            raise
        if good:
            if not target.replacing:
                self._named(f, way.dst_fs, target.path)
            f.state = COPIED if hasher is None else VERIFIED
            return seen
        target.discard()
        self.count(t, -written, 0, -f.done)
        f.error = "The copy is different from the original (checksums differ), so " + \
                  ("the file that was there was kept" if target.replacing else "it was removed")
        f.state = VERIFY_FAILED
        return seen

    def _verify(self, way: _Way, f: FileItem, path: str, hasher) -> bool:
        """Read the copy back: is it what was read from the original?"""
        t = way.t
        f.done, f.state = 0, VERIFYING
        check = new_hasher(t.algorithm)
        # (Windows: from memory, as it always was. From a hard disk, a big file would take twice as long.)
        with open_from_disk(way.dst_fs, path) if way.from_disk and not IS_WINDOWS else way.dst_fs.open_read(path) as reader:
            while True:
                self.checkpoint(t)
                chunk = reader.read(min(CHUNK, max(f.size, 0) + 1))
                if not chunk:
                    break
                check.update(chunk)
                f.done += len(chunk)
                self.count(t, 0, 0, len(chunk))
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

    def checkpoint(self, t: Transfer) -> None:
        """Stop here if cancelled; wait here while paused."""
        if t.job is not None:
            t.job.token.check()
        run = self._running.get(t.id)
        if run is not None and not run.is_set():
            run.wait()
            clock = self._clock.get(t.id)
            if clock is not None:                            # the pause doesn't count as slow copying
                with self._counting:
                    clock.append((time.monotonic(), t.done_bytes, t.checked_bytes, t.at))
                    while len(clock) > 1:                    # (never empty: other threads look at it)
                        clock.popleft()
            if t.job is not None:
                t.job.token.check()

    def count(self, t: Transfer, done: int, total: int = 0, checked: int = 0) -> None:
        """``done`` more bytes are copied (fewer, if negative), ``total`` more are to be, and ``checked``
        more were read back."""
        if done or total or checked:
            with self._counting:
                t.done_bytes += done
                t.total_bytes += total
                t.checked_bytes += checked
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
            _then, done, checked, at = clock[-1]
            t.forecast.add(dt, t.done_bytes - done + t.checked_bytes - checked, t.at - at)
            clock.append((now, t.done_bytes, t.checked_bytes, t.at))
            since, done, checked, _at = clock[0]
            t.add_sample((t.done_bytes - done) / (now - since), (t.checked_bytes - checked) / (now - since))
        if t.job is not None:
            self._jobs.update(t.job, t.progress, t.current)

    # -- 3. tidy up ---------------------------------------------------------------------
    def _remove(self, t: Transfer, plan: Plan) -> None:
        """What a sync deletes: last of all, and only if everything else went well. (A file that was
        moved to another folder is "new here, gone there": if the new one couldn't be made, the other
        one stays as well.)"""
        if not plan.removals:
            return
        failed = sum(1 for f in t.files if f.state in BAD)
        old = plan.old or OldVersions(self._vfs, "none")
        kept: set = set()                                    # folders that something was left in
        for n, (root, f) in enumerate(plan.removals, len(t.files) - len(plan.removals)):
            self.checkpoint(t)
            if failed:
                f.state, f.error = SKIPPED, f"Not deleted this time, because {plural(failed, 'item')} couldn't be copied"
                continue
            t.current, t.at = f.rel, n
            fs = self._vfs.resolve(f.src)
            try:
                if f.is_dir and f.action == "mkdir":         # (a folder that is empty by now)
                    if f.src in kept:
                        raise OSError("Something in it was left alone")
                    fs.remove_dir(f.src)
                else:
                    if not f.is_dir:
                        as_expected(fs, f.src, f.expect)
                    elif plan.whole is not None:
                        plan.whole(f)
                    f.kept = old.put(fs, f.src, root)
                    f.dst = "" if f.kept.startswith(IN_TRASH) else f.kept
                f.state = REMOVED
            except OSError as exc:
                f.state, f.error = FAILED, reason(exc)
                up = fs.parent(f.src)
                while up and up not in kept:
                    kept.add(up)
                    up = fs.parent(up)
            self._tick(t)

    def _remove_moved_folders(self, t: Transfer) -> None:
        """A move copied folder by folder: remove the originals that are now empty."""
        for f in reversed(t.files):
            if f.is_dir and f.action == "mkdir" and f.state in GOOD:
                try:
                    self._vfs.resolve(f.src).remove_dir(f.src)
                except OSError:
                    pass                                     # something in it failed: it stays, with that file

    def _remove_unneeded_folders(self, t: Transfer) -> None:
        """It was stopped. Small files are read a few hundred ahead, and their folders are made by then: those that nothing
        arrived in go again, so that what is missing can be seen. (Not if all folders were to be there first.)"""
        plan, how = self._plans.get(t.id) or (None, None)
        if plan is None or how.folders_first:
            return
        for leg in plan.legs:
            if not leg.made:
                continue
            fs, awaited, inside = self._vfs.resolve(leg.dest), set(), defaultdict(int)
            for f in leg.files:
                if f.dst and f.state in GOOD:
                    inside[fs.parent(f.dst)] += 1
                elif f.dst:
                    awaited.add(fs.parent(f.dst))
            for f in reversed(leg.made):
                if f.dst in awaited and not inside[f.dst]:   # (one that was empty from the start isn't waiting for anything)
                    try:
                        fs.remove_dir(f.dst)                 # (nor does one go that something else is in by now)
                    except Exception:  # noqa: BLE001  (a server that is gone: then it stays)
                        continue
                    f.state = PENDING
                    inside[fs.parent(f.dst)] -= 1
                    awaited.add(fs.parent(f.dst))

    def _mark_folders(self, t: Transfer) -> None:
        """A folder whose contents failed is not a green tick: say how many failed inside."""
        bad_under: Dict[str, int] = defaultdict(int)
        for f in reversed(t.files):
            n = 0
            if f.is_dir:
                n = bad_under.get(f.dst, 0)
                if n and f.state in GOOD:
                    f.state = INSIDE_FAILED
                    f.error = f"{plural(n, 'item')} inside could not be copied"
            if f.state in (FAILED, VERIFY_FAILED):           # (a folder too: one that can't be read or made)
                n += 1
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

    def _record_plan(self, t: Transfer, plan: Plan) -> None:
        """What a plan did: for whoever made it (a sync remembers it), and for History."""
        there: dict = {}
        try:
            asked = plan.finished is not None                # (somebody wants to know that of renamed files too)
            there = arrived((f for f in t.files if asked or f.action != "rename"), self._vfs.resolve)
            if plan.finished is not None:
                plan.finished(t, there)
        except Exception:  # noqa: BLE001
            log.exception("What was done couldn't be noted down")
        items = what_was_done(t.files, there, plan.old is not None and plan.old.how != NOWHERE, plan.note)
        if items:
            self._record(t.kind, items, t.title, {**plan.about, "transfer": t.id})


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
