"""
index_build - makes a search index (services/file_index.py) from the disk, and brings one up to date.

    build_local("/home/me", token=token)           reads everything below a folder
    build_from_entries(root, "/", walk)            the same through the app's file systems (SFTP, SMB...)
    patched(index, ["/home/me/Downloads"])         a new index in which these folders are as they are now

``build_local`` lists folder after folder (``os.scandir``, and one stat per entry for size and date) and puts each
listing at the end of what is there (``Builder``).

``patched`` reads just the folders that changed. Their listings go to the end too, and what was there of them is marked
as gone; sub-folders that are new are read completely, those that aren't there any more go with everything inside them,
and those with another date than before - something was added there, or taken away - are listed again too. All other
blocks are shared with the index before, which keeps serving searches until the new one is swapped in (see
services/index_manager.py): a changed folder takes about a millisecond, however large the index is.

Plain Python - no Qt.
"""
from __future__ import annotations

import os
import threading
import time
from array import array
from collections import defaultdict
from operator import itemgetter
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from ..core.fileinfo import FileEntry
from ..core.formatting import reason
from ..core.tasks import Cancelled
from .file_index import (BITS, BLOCK, DIR, GONE, HIDDEN, LINK, MOUNT, PLACE, SPECIAL, Block, FileIndex, Folders,
                         Names, packed)
from .walker import auto_workers, walk_folders

IS_WINDOWS = os.name == "nt"
HAS_ALLOC = not IS_WINDOWS             # st_blocks: the space a file takes on the disk
_WIN_HIDDEN = 0x2                      # FILE_ATTRIBUTE_HIDDEN
_WIN_LINK_TAGS = (0xA000000C, 0xA0000003)   # IO_REPARSE_TAG_SYMLINK, _MOUNT_POINT (junctions, mounted drives)
_MAX_TIME = 0xFFFFFFFF
_size_of = itemgetter(2)               # of a row

Row = Tuple[str, int, int, int, int, int]        # (name, flags, size, mtime, units on the disk, device)
Lister = Callable[..., List[Row]]                # lister(folder, its device): what is in it; raises OSError


class BuildStatus:
    """How far a build has got. The building thread updates it; others read it
    to show progress (e.g. Disk usage waiting for a Search that reads the same folder)."""
    __slots__ = ("entries", "folders", "bytes", "current")

    def __init__(self) -> None:
        self.entries = 0             # items read so far (files and folders)
        self.folders = 0
        self.bytes = 0               # size of the files read so far
        self.current = ""            # the folder being read


def seconds(t) -> int:
    """A modification time as the index keeps it: whole seconds, 1970..2106."""
    t = int(t)
    return 0 if t < 0 else t if t <= _MAX_TIME else _MAX_TIME


class Builder:
    """An index being made, a listing at a time - from nothing, or from one that is there."""

    def __init__(self, root: str, sep: str, old: Optional[FileIndex] = None) -> None:
        self.root, self.sep = root, sep
        self.blocks: List[Block] = list(old.blocks) if old else []
        self.folders = old.folders.copy() if old else Folders()
        self.unreadable: Dict[int, str] = dict(old.unreadable) if old else {}
        self.count = old.count if old else 0
        self._gone: Dict[int, List[Tuple[int, int]]] = defaultdict(list)     # number of a block -> (from, to)...
        # What doesn't fill a block yet, a list or array per field.
        self._names: List[str] = []
        self._parent, self._flags, self._mtime = array("I"), bytearray(), array("I")
        self._size: List[int] = []
        self._alloc: List[int] = []
        if self.blocks and len(self.blocks[-1]) < BLOCK:
            last = self.blocks.pop()                                         # (it goes on where that one ended)
            self._names = last.names.part(0, len(last))
            self._parent, self._flags, self._mtime = last.parent[:], bytearray(last.flags), last.mtime[:]
            self._size, self._alloc = list(last.size), list(last.alloc or [0] * len(last))

    def add(self, d: int, path: str, rows: List[Row], skip: Iterable[str] = (), known: Optional[Dict[str, int]] = None
            ) -> List[Tuple[int, str, int]]:
        """What is in the folder ``path`` (number ``d``). Returns its sub-folders to read next: (number, path, device) -
        not those in ``skip``, which stay listed but aren't entered. ``known``: the numbers of those that have one."""
        folders, found = self.folders, []
        base = path if path.endswith(self.sep) else path + self.sep
        folders.first[d], folders.many[d] = len(self.blocks) * BLOCK + len(self._names), len(rows)
        self.count += len(rows)
        for at in range(0, len(rows), BLOCK):
            names, flags, sizes, mtimes, allocs, devices = zip(*rows[at:at + BLOCK])
            here = len(self.blocks) * BLOCK + len(self._names)
            sizes = list(sizes)
            for k, f in enumerate(flags):
                if f & (DIR | LINK) == DIR:                                  # its size is its number
                    child = base + names[k]
                    number = known.get(names[k], 0) if known else 0
                    if number:
                        folders.entry[number] = here + k
                    elif os.path.normcase(child) not in skip:
                        number = folders.add(d, here + k, f & HIDDEN)
                        found.append((number, child, devices[k]))
                    sizes[k] = number
            self._names += names
            self._parent.extend([d] * len(names))
            self._flags.extend(flags)
            self._size += sizes
            self._mtime.extend(mtimes)
            self._alloc += allocs
            if len(self._names) >= BLOCK:
                self._fill()
        return found

    def _fill(self) -> None:
        """The first 2,048 (or all there are) become a block."""
        n = min(BLOCK, len(self._names))
        flags, alloc = bytes(self._flags[:n]), self._alloc[:n]
        self.blocks.append(Block(Names.of(self._names[:n]), self._parent[:n], flags, packed(self._size[:n]),
                                 self._mtime[:n], packed(alloc) if any(alloc) else None, max(flags) >= GONE))
        for field in (self._names, self._parent, self._flags, self._size, self._mtime, self._alloc):
            del field[:n]

    def drop(self, d: int) -> None:
        """What was in folder ``d`` is gone."""
        i, left = self.folders.first[d], self.folders.many[d]
        self.count -= left
        while left > 0:
            a = i & PLACE
            some = min(left, BLOCK - a)
            self._gone[i >> BITS].append((a, a + some))
            i, left = i + some, left - some
        self.folders.many[d] = 0
        self.unreadable.pop(d, None)

    def done(self, built_at: float) -> FileIndex:
        if self._names:
            self._fill()
        for n, runs in self._gone.items():
            self.blocks[n] = self.blocks[n].without(runs)
        return FileIndex(self.root, self.sep, self.blocks, self.folders, self.count, built_at, self.unreadable)


# ---------------------------------------------------------------------------
# From the disk
# ---------------------------------------------------------------------------
def _device(folder: str) -> int:
    """The drive (st_dev) a folder is on; -1 if unknown - and always on Windows, where
    os.scandir doesn't say and a drive mounted in a folder is a reparse point instead."""
    if IS_WINDOWS:
        return -1
    try:
        return os.stat(folder).st_dev
    except OSError:
        return -1


def list_local(folder: str, dev: Optional[int] = None) -> List[Row]:
    """One folder (raises OSError if unreadable). ``dev``: the folder's own drive (looked up if not given), to spot
    other drives mounted in it. Kept tight on purpose: it runs once per file on the whole disk."""
    if dev is None:
        dev = _device(folder)
    out = []
    append = out.append
    with os.scandir(folder) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = st.st_mode & 0o170000
            name = e.name
            alloc = 0
            if mode == 0o100000:                                 # a file
                f = 0
                if HAS_ALLOC:
                    alloc = st.st_blocks
            elif mode == 0o040000:                               # folder
                f = DIR
                if IS_WINDOWS:
                    if getattr(st, "st_reparse_tag", 0) in _WIN_LINK_TAGS:
                        f = DIR | LINK                           # a junction, or a drive mounted here
                elif dev >= 0 and st.st_dev != dev:
                    f = DIR | MOUNT                              # another drive mounted here
            elif mode == 0o120000:                               # symlink: to a folder counts as a folder
                try:
                    f = LINK | (DIR if e.is_dir() else 0)
                except OSError:
                    f = LINK
            else:
                f = SPECIAL                                      # a socket, a pipe, a device
            if name[0] == "." or (IS_WINDOWS and getattr(st, "st_file_attributes", 0) & _WIN_HIDDEN):
                f |= HIDDEN
            mt = int(st.st_mtime)
            append((name, f, 0 if f & DIR else st.st_size, mt if 0 <= mt <= _MAX_TIME else seconds(mt),
                    alloc, st.st_dev))
    return out


def _read_below(made: Builder, start: List[Tuple[int, str, int]], skip: Iterable[str], lister: Lister, workers: int = 1,
                token=None, progress: Optional[Callable[[BuildStatus], None]] = None,
                status: Optional[BuildStatus] = None) -> None:
    """Read the folders ``start`` - (number, path, device) - and everything below them."""
    skip = {os.path.normcase(s) for s in skip}
    status = status if status is not None else BuildStatus()
    lock = threading.Lock()
    last_report = [0, time.monotonic()]

    def read(folder: Tuple[int, str, int], _own) -> List[Tuple[int, str, int]]:
        d, path, device = folder
        why = ""
        try:
            rows = lister(path, device)
        except OSError as exc:
            rows, why = [], reason(exc)
        with lock:
            found = made.add(d, path, rows, skip)
            if why:
                made.unreadable[d] = why
            status.entries += len(rows)
            status.folders += len(found)
            status.bytes += sum(map(_size_of, rows))
            status.current = path
        if progress is not None and (status.entries - last_report[0] >= 20000 or
                                     time.monotonic() - last_report[1] >= 0.25):
            last_report[0], last_report[1] = status.entries, time.monotonic()
            progress(status)
        return found

    if start:
        walk_folders(start, read, workers, token, name="px-index")
    if token is not None and token.cancelled:
        raise Cancelled()


def build_local(root: str, skip: Iterable[str] = (), workers: int = 0, token=None,
                progress: Optional[Callable[[BuildStatus], None]] = None, now: float = 0.0,
                status: Optional[BuildStatus] = None) -> FileIndex:
    """Read everything under ``root`` from the local disk (blocking; run in a
    worker thread). ``skip``: folders not to enter (e.g. /proc, network mounts).
    ``status`` is kept up to date, and ``progress(status)`` is called a few times a
    second. Raises Cancelled."""
    made = Builder(root, "\\" if IS_WINDOWS else "/")
    _read_below(made, [(0, root, _device(root))], skip, list_local, workers or auto_workers(), token, progress, status)
    return made.done(now or time.time())


def build_from_entries(root: str, sep: str, walk: Callable[[Callable[[List[FileEntry]], None]], None],
                       now: float = 0.0) -> FileIndex:
    """Build an index from the app's own folder walker (for SFTP/SMB/FTP...).
    ``walk(emit)`` must call ``emit(batch_of_FileEntry)`` for everything below ``root``."""
    listed: Dict[str, List[Row]] = defaultdict(list)          # folder -> what is in it (they come in any order)
    lock = threading.Lock()

    def emit(batch: List[FileEntry]) -> None:
        with lock:
            for e in batch:
                listed[e.parent.rstrip(sep)].append(row_of(e))

    walk(emit)
    made = Builder(root, sep)
    todo = [(0, root, 0)]
    while todo:                                               # from the top down
        d, path, _dev = todo.pop()
        todo += made.add(d, path, listed.pop(path.rstrip(sep), []))
    return made.done(now or time.time())


def row_of(e: FileEntry) -> Row:
    f = (DIR if e.is_dir else 0) | (LINK if e.is_link else 0) | (HIDDEN if e.hidden or e.name.startswith(".") else 0)
    return e.name, f, 0 if e.is_dir else max(0, int(e.size or 0)), seconds(e.mtime or 0), 0, 0


# ---------------------------------------------------------------------------
# Keeping it current
# ---------------------------------------------------------------------------
def patched(old: FileIndex, changed: Iterable[str], skip: Iterable[str] = (), now: float = 0.0,
            lister: Lister = list_local) -> FileIndex:
    """``old`` with the folders ``changed`` as they are now: their direct
    contents are replaced; NEW sub-folders are read completely; REMOVED
    sub-folders disappear with everything inside them; unchanged
    sub-folders keep their (already indexed) contents."""
    skip = {os.path.normcase(s) for s in skip}
    listed: Dict[int, List[Row]] = {}                        # number of a folder -> what is in it now
    kept: Dict[int, Dict[str, int]] = {}                     # ...and its sub-folders that are still there
    failed: Dict[int, str] = {}                              # folders that are there but can't be read now
    todo = [d for d in map(old.folder_id, changed) if d is not None]
    while todo:
        d = todo.pop()
        if d in listed:
            continue
        rows: List[Row] = []
        folder = old.folder(d)
        try:
            rows = lister(folder)
        except (FileNotFoundError, NotADirectoryError):
            if d:
                todo.append(old.folders.up[d])               # gone: the one it was in says so
        except OSError as exc:
            failed[d] = reason(exc)
        base = folder if folder.endswith(old.sep) else folder + old.sep
        there = {row[0]: row for row in rows if row[1] & (DIR | LINK) == DIR}
        listed[d], kept[d] = rows, {}
        for name, f, number, mtime, _alloc in old.rows(d):
            if f & DIR and number and name in there and (there[name][1] ^ f) & HIDDEN == 0 and \
                    os.path.normcase(base + name) not in skip:           # (a network folder is mounted there now)
                kept[d][name] = number
                if there[name][3] != mtime:
                    todo.append(number)
    made = Builder(old.root, old.sep, old)
    fresh: List[Tuple[int, str, int]] = []
    for d in sorted(listed):                                 # (a folder comes after the one it is in)
        if d and made.folders.entry[d] < 0:
            continue                                         # that one says it's gone
        still = set(kept[d].values())
        for _name, f, number, *_ in old.rows(d):
            if f & DIR and number and number not in still:
                _drop_all(made, old, number)
        made.drop(d)
        fresh += made.add(d, old.folder(d), listed[d], skip, kept[d])
        if d in failed:
            made.unreadable[d] = failed[d]
    _read_below(made, fresh, skip, lister)
    return made.done(now or time.time())


def _drop_all(made: Builder, old: FileIndex, d: int) -> None:
    """The folder ``d`` isn't there any more, nor is what was below it."""
    todo = [d]
    while todo:
        d = todo.pop()
        todo += [number for _name, f, number, *_ in old.rows(d) if f & DIR and number]
        made.drop(d)
        made.folders.entry[d] = -1
