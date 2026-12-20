"""
lineup - several folders side by side, item by item. No Qt.

    lined = line_up([Side(fs, "/home/me/Work"), Side(nas, "smb://nas/Work")], token)
    lined.top              an Entry for the folders themselves; below it one Entry for each item
    lined.unread           what couldn't be read: [(which folder, its path, why)]

    entry.versions         what each of the folders has at that place: a Version, or None
    entry.content_ids()    which of those are the same (by checksum, a sample, or size and date)

    read_checksums(jobs, token, progress)          to be sure of it
    check_unchanged(fs, entry, i)                  is a folder still what it was when it was read?

Merging copies of a folder (services/duplicates.py) and Sync (services/sync/) both start from this.
Each has its own kind of Entry, with what it wants to know about an item.

The folders are read at the same time, each by several threads (services/walker.py). Links are never
followed. What is neither a plain file nor a plain folder is listed with the reason in Version.odd, as
is a folder that couldn't be read: what is in it is unknown, which isn't the same as nothing.
"""
from __future__ import annotations

import os
import stat as stat_mod
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Container, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from ..core.cloud import state_from_stat
from ..core.platform_info import IS_MAC, IS_WINDOWS
from ..core.tasks import Cancelled, Pause
from ..vfs.local import is_link_entry
from . import hashing
from .disk_kind import AT_ONCE, SERVER, Disk, disk_of
from .walker import auto_workers, walk_folders

SAME_TIME = 2.0                          # seconds: FAT and some copy tools and servers keep times to 2 s
UNREADABLE = b"unreadable:"              # a "checksum" that equals no other

LINK, SPECIAL, MOUNTED = "It is a link", "It is neither a file nor a folder", "Another drive is mounted here"


class Side(NamedTuple):
    fs: object                           # its file system (vfs)
    root: str


class Version:
    """What one folder has at one place. (There can be a million of them: each is kept small.)"""
    __slots__ = ("base", "name", "size", "mtime", "inode", "digest", "sample", "odd", "cloud")

    def __init__(self, base: str, name: str = "", size: int = 0, mtime: float = 0.0, inode: Optional[int] = None,
                 odd: str = "", cloud: int = 0) -> None:
        self.base = base                 # its folder with a separator at the end, the same text for all in it
        self.name = name
        self.size = size
        self.mtime = mtime
        self.inode = inode               # device and number on the disk: two hard links are one file (inode_of)
        self.digest: Optional[bytes] = None      # the whole file's checksum
        self.sample: Optional[bytes] = None      # the first and last 64 KB
        self.odd = odd                   # why it isn't a plain file or folder that could be read ("")
        self.cloud = cloud               # (core/cloud.py) not on this computer: reading it would download it


    @property
    def path(self) -> str:
        return self.base + self.name


def inode_of(st) -> Optional[int]:
    """One number for a file on this computer: the device's above, the file's on it in the lower 64 bits."""
    return st.st_dev << 64 | st.st_ino if st.st_ino else None


class Entry:
    """A file or folder, and which of the folders have it."""
    __slots__ = ("rel", "name", "is_dir", "versions", "children", "parent", "left_out", "clash")

    def __init__(self, rel: str, name: str, is_dir: bool, versions: List[Optional[Version]],
                 parent: "Optional[Entry]" = None) -> None:
        self.rel = rel                   # the way to it from the folders lined up ("" = those themselves)
        self.name = name
        self.is_dir = is_dir
        self.versions = versions
        self.children: Sequence["Entry"] = [] if is_dir else ()
        self.parent = parent
        self.left_out = False            # on the list of what doesn't take part (not read, if a folder)
        self.clash = False               # its name can't be told from that of another item there

    @staticmethod
    def same_time(a: float, b: float) -> bool:
        return abs(a - b) <= SAME_TIME

    def has(self, i: int) -> bool:
        return self.versions[i] is not None

    @property
    def present(self) -> List[int]:
        return [i for i, v in enumerate(self.versions) if v is not None]

    def walk(self) -> Iterator["Entry"]:
        """This one and all below it, each folder before what it holds."""
        stack = [self]
        while stack:
            e = stack.pop()
            yield e
            stack.extend(reversed(e.children))

    # -- the same, or not? ---------------------------------------------------------------------
    def size_groups(self) -> List[List[int]]:
        """The folders that have this file, grouped by its size there (different sizes are never the same file)."""
        groups: Dict[int, List[int]] = {}
        for i in self.present:
            groups.setdefault(self.versions[i].size, []).append(i)
        return list(groups.values())

    @staticmethod
    def group_level(versions: Iterable[Version]) -> str:
        """How surely files of one size can be told apart: d (checksums) | q (samples) | s (size and date)."""
        versions = list(versions)
        if all(v.digest is not None for v in versions):
            return "d"
        if all(v.sample is not None for v in versions):
            return "q"
        return "s"

    def content_ids(self) -> List[Optional[tuple]]:
        """What each folder holds here, as surely as is known. Files of different sizes differ; among those
        of one size: the checksums when all are known, else the 64 KB samples, else the time (within 2 s).
        Empty files are all the same."""
        out: List[Optional[tuple]] = [None] * len(self.versions)
        for idx in self.size_groups():
            vs = [self.versions[i] for i in idx]
            if len(idx) == 1 or not vs[0].size:
                for i in idx:
                    out[i] = ("z", vs[0].size, idx[0])
                continue
            level = self.group_level(vs)
            firsts: List[float] = []
            for i, v in zip(idx, vs):
                if level == "d":
                    out[i] = ("d", v.digest)
                elif level == "q":
                    out[i] = ("q", v.size, v.sample)
                else:
                    when = next((t for t in firsts if self.same_time(t, v.mtime)), None)
                    if when is None:
                        firsts.append(v.mtime)
                        when = v.mtime
                    out[i] = ("s", v.size, when)
        return out


class Lined(NamedTuple):
    top: Entry
    unread: List[Tuple[int, str, str]]   # (which folder, its path, why)


def line_up(sides: Sequence[Side], token=None, make: Callable[..., Entry] = Entry,
            key: Callable[[str], str] = os.path.normcase, sep: str = os.sep,
            leave_out: Optional[Callable[[str, str, bool], bool]] = None, unseen: Callable[[str], bool] = lambda name: False,
            same_drive: bool = False, report: Optional[Callable[[int, str], None]] = None,
            sort_key: Callable[[str], object] = str.lower) -> Lined:
    """Read ``sides`` and put what they hold side by side. ``make(rel, name, is_dir, versions, parent)``: the
    kind of Entry. ``key(name)``: items of one folder with the same key are the same item. ``sep``: between
    the parts of Entry.rel. ``leave_out(rel, name, is_dir)``: True = listed as ``left_out``, not entered.
    ``unseen(name)``: True = not listed at all (files of our own).
    ``same_drive``: don't enter other drives mounted inside. ``report(items so far, folder)`` is called from
    several threads. Raises Cancelled, and OSError if one of ``sides`` itself can't be read."""
    count = len(sides)
    top = make("", sides[0].fs.basename(sides[0].root) or sides[0].root, True, [None] * count, None)
    unread: List[Tuple[int, str, str]] = []
    lock = threading.Lock()
    found: Dict[int, Dict[Tuple[str, bool], Entry]] = {}         # id(folder's Entry) -> what is in it, by key
    seen = [0]

    def read_side(i: int) -> None:
        fs, root = sides[i]
        here = fs.stat(root)
        if not here.is_dir:
            raise NotADirectoryError(f"{root} isn't a folder")
        top.versions[i] = Version(root, mtime=here.mtime)
        device = _device(root) if fs.is_local and same_drive else None

        def read(job: Tuple[Entry, str], _own) -> List[Tuple[Entry, str]]:
            folder, path = job
            try:
                items = list(_list(fs, path, device))
            except OSError as exc:
                if folder is top:
                    raise
                why = exc.strerror or str(exc) or exc.__class__.__name__
                with lock:
                    folder.versions[i].odd = f"Couldn't be read: {why}"
                    unread.append((i, path, why))
                return []
            deeper = []
            with lock:
                index = found.setdefault(id(folder), {})
                for name, is_dir, version in items:
                    if unseen(name):
                        continue
                    known = index.get((key(name), is_dir))
                    if known is None or known.versions[i] is not None:
                        child = make(f"{folder.rel}{sep}{name}" if folder.rel else name, name, is_dir, [None] * count, folder)
                        folder.children.append(child)
                        if known is None:
                            index[(key(name), is_dir)] = child
                        else:                                    # two names that can't be told apart
                            known.clash = child.clash = True
                        if leave_out is not None and leave_out(child.rel, name, is_dir):
                            child.left_out = True
                        known = child
                    other = index.get((key(name), not is_dir))
                    if other is not None:                        # a file here, a folder of that name there
                        known.clash = other.clash = True
                    known.versions[i] = version
                    if version.name == known.name:
                        version.name = known.name                # (one text for both)
                    if is_dir and not version.odd and not known.left_out:
                        deeper.append((known, version.path))
                seen[0] += len(items)
            if report is not None:
                report(seen[0], path)
            return deeper

        walk_folders([(top, root)], read, auto_workers(fs), token, name=f"px-side{i}")

    with ThreadPoolExecutor(count, thread_name_prefix="px-side") as pool:
        for future in [pool.submit(read_side, i) for i in range(count)]:
            future.result()
    if token is not None and token.cancelled:
        raise Cancelled()
    for entry in top.walk():
        if entry.children:
            entry.children.sort(key=lambda c: (not c.is_dir, sort_key(c.name)))
    return Lined(top, unread)


def _device(path: str) -> Optional[int]:
    """(Windows doesn't say in a listing; there a drive mounted in a folder looks like a link.)"""
    return None if IS_WINDOWS else os.stat(path).st_dev


def _list(fs, path: str, device: Optional[int]) -> Iterator[Tuple[str, bool, Version]]:
    """(name, is it a folder?, Version) for each item of a folder."""
    if not fs.is_local:
        base = fs.join(path, "x")[:-1]
        for e in fs.list_dir(path):
            yield e.name, e.is_dir and not e.is_link, Version(base, e.name, 0 if e.is_dir else e.size, e.mtime,
                                                              odd=LINK if e.is_link else "", cloud=e.cloud)
        return
    base = os.path.join(path, "")
    with os.scandir(path) as it:
        for de in it:
            try:
                st = de.stat(follow_symlinks=False)
                link = is_link_entry(de)
            except FileNotFoundError:
                continue                                         # (gone while we were listing)
            except OSError as exc:
                yield de.name, False, Version(base, de.name, odd=f"Couldn't be read: {exc.strerror or exc}")
                continue
            if link:
                yield de.name, False, Version(base, de.name, 0, st.st_mtime, odd=LINK)
            elif stat_mod.S_ISDIR(st.st_mode):
                odd = MOUNTED if device is not None and st.st_dev != device else ""
                yield de.name, True, Version(base, de.name, 0, st.st_mtime, None, odd)
            elif stat_mod.S_ISREG(st.st_mode):
                yield de.name, False, Version(base, de.name, st.st_size, st.st_mtime, inode_of(st),
                                              cloud=state_from_stat(st) if IS_WINDOWS or IS_MAC else 0)
            else:
                yield de.name, False, Version(base, de.name, 0, st.st_mtime, odd=SPECIAL)


def check_unchanged(fs, entry: Entry, i: int, also: Container[str] = (), unseen: Callable[[str], bool] = lambda name: False) -> None:
    """OSError if the folder ``entry`` holds, in the folder number ``i``, anything that wasn't there when it was
    read, that was different, or that doesn't take part. (Asked before it goes with all that is in it.)
    ``also``: paths that are known to be there, though they aren't among its items. ``unseen``: as for line_up."""
    stack = [entry]
    while stack:
        folder = stack.pop()
        known = {c.versions[i].path: c for c in folder.children if c.versions[i] is not None}
        for name, is_dir, now in _list(fs, folder.versions[i].path, None):
            c = known.get(now.path)
            was = c.versions[i] if c is not None else None
            if was is None and (now.path in also or unseen(name)):
                continue
            if was is None or was.odd != now.odd or c.is_dir != is_dir or \
                    not is_dir and (was.size != now.size or not c.same_time(was.mtime, now.mtime)):
                raise OSError(f"“{name}” in it is new, or was changed in the meantime. The folder was left as it is")
            if is_dir:
                stack.append(c)


def read_checksums(jobs: Iterable[Tuple[Side, Version]], token=None,
                   progress: Optional[Callable[[int, int], None]] = None, pause: Optional[Pause] = None,
                   errors: Optional[List[str]] = None) -> int:
    """The checksum of each of those files into ``Version.digest``. Every disk is read at the same time
    as the others, and from each as many files at once as it likes (disk_kind.py). One found earlier
    this session isn't read again, and hard links are one file. ``jobs``: (the folder it is from, the
    file). A file that can't be read gets a checksum that equals no other, and a line in ``errors``.
    Returns the bytes that were read. ``progress(bytes done, bytes in all)`` is called from several
    threads. Raises Cancelled."""
    same: Dict[tuple, List[Version]] = defaultdict(list)
    by_disk: Dict[str, List[Tuple[object, Version]]] = defaultdict(list)
    disks: Dict[str, Disk] = {}
    for side, v in jobs:
        known = same[v.inode or ("path", v.path)]
        known.append(v)
        if len(known) > 1:
            continue
        if side.root not in disks:
            disks[side.root] = disk_of(side.root) if side.fs.is_local else Disk(SERVER, f"server {id(side.fs)}")
        by_disk[disks[side.root].id or side.root].append((side.fs, v))
    kinds = {disk.id or root: disk.kind for root, disk in disks.items()}
    total = sum(vs[0].size for vs in same.values()) or 1
    lock = threading.Lock()
    done, reads = [0], [0]

    def read(n: int) -> None:
        with lock:
            done[0] += n
        if progress is not None:
            progress(done[0], total)

    def one(fs, v: Version) -> None:
        remote = None if fs.is_local else (fs.open_read, v.size, v.mtime)
        try:
            v.digest = hashing.checksum(v.path, token, read, pause, reads, remote)
        except OSError as exc:
            if errors is not None:
                errors.append(f"{v.path}: {exc.strerror or exc}")
            v.digest = UNREADABLE + v.path.encode("utf-8", "replace")

    pools = {disk: ThreadPoolExecutor(AT_ONCE[kinds[disk]], thread_name_prefix="px-checksum") for disk in by_disk}
    try:
        for future in [pools[disk].submit(one, fs, v) for disk, files in by_disk.items() for fs, v in files]:
            future.result()
    finally:
        for pool in pools.values():
            pool.shutdown(cancel_futures=True)
    for vs in same.values():
        for v in vs[1:]:
            v.digest = vs[0].digest
    return reads[0]
