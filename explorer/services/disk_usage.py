"""
disk_usage - what takes up the space under a folder (the Disk usage utility,
in the spirit of WizTree / WinDirStat). No Qt.

    scan = Scan("/home/me")
    scan.run(token, progress)       # blocking: run it in a worker thread
    scan = from_index(index, "/home/me")   # the same, from a search index (no reading)
    scan.root                       # Node: the folder, with every sub-folder below it
    scan.types()                    # [(extension, size, count)] biggest first
    scan.largest                    # [(size, folder node, file index)] biggest files

How it reads: several threads at once (disks answer faster when asked in
parallel), each listing one folder at a time with os.scandir. Links are not
followed (so nothing is counted twice and link loops can't happen), and by
default the scan stays on the drive it started on (other drives mounted inside
it - and /proc, /sys... - are left out). Each file is counted once, with its
size and, where the system says, the space it really takes on the disk.

Memory: folders are objects; the files of a folder are two compact lists (names
and sizes), so a few million files fit in a few hundred MB.

After a delete or a change, ``rescan(node)`` reads one folder again and fixes
the totals of every folder above it.

Shared with Search: the app reads folders for Disk usage through the search
indexes (services/index_manager.py) - a folder Search has indexed opens here
at once, and one read here can be searched at once. ``from_index`` turns an
index into the same tree a scan makes; ``Scan.run`` is the reading used when
sharing is off.
"""
from __future__ import annotations

import heapq
import os
import stat as stat_mod
import threading
import time
from array import array
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from ..core.fileinfo import ext_of
from ..core.formatting import human_size
from ..core.paths import name_of
from ..core.platform_info import IS_LINUX, IS_WINDOWS
from ..core.tasks import Cancelled
from .file_index import DIR, LINK, MOUNT, SPECIAL
from .walker import walk_folders

SKIP_ON_LINUX = {"/proc", "/sys", "/dev", "/run", "/snap"}
LARGEST = 1000                       # files kept in the "largest files" list


class Node:
    """One folder: its totals (it and everything below it), its sub-folders, and its own files."""
    __slots__ = ("name", "path", "parent", "size", "alloc", "files", "folders", "dirs", "fnames", "fsizes",
                 "fallocs", "error", "rows")

    def __init__(self, name: str, path: str, parent: Optional["Node"]) -> None:
        self.name = name
        self.path = path
        self.parent = parent
        self.size = 0                # bytes, everything below
        self.alloc = 0               # bytes taken on the disk (0 = the system doesn't say)
        self.files = 0               # files, everything below
        self.folders = 0             # folders, everything below
        self.dirs: List["Node"] = []
        self.fnames: List[str] = []
        self.fsizes = array("q")
        self.fallocs = array("q")
        self.error = ""              # why it couldn't be read, if it couldn't
        self.rows = None             # the interface's sorted rows (filled when first shown)

    def file_path(self, i: int) -> str:
        return os.path.join(self.path, self.fnames[i]) if "://" not in self.path else \
            self.path.rstrip("/") + "/" + self.fnames[i]

    def add_up(self) -> None:
        """Its totals, from its own files and its sub-folders' totals; the biggest sub-folder first."""
        self.size = sum(self.fsizes) + sum(d.size for d in self.dirs)
        self.alloc = sum(self.fallocs) + sum(d.alloc for d in self.dirs)
        self.files = len(self.fnames) + sum(d.files for d in self.dirs)
        self.folders = len(self.dirs) + sum(d.folders for d in self.dirs)
        self.dirs.sort(key=lambda d: d.size, reverse=True)
        self.rows = None

    def chain(self) -> List["Node"]:
        """This folder and every folder above it, top first."""
        out, node = [], self
        while node is not None:
            out.append(node)
            node = node.parent
        return out[::-1]

    def find(self, path: str) -> Optional["Node"]:
        """The folder ``path`` below (or at) this one."""
        if os.path.normcase(path.rstrip("/\\")) == os.path.normcase(self.path.rstrip("/\\")):
            return self
        for d in self.dirs:
            p = d.path.rstrip("/\\")
            if os.path.normcase(path).startswith(os.path.normcase(p + os.sep)) or \
                    os.path.normcase(path.rstrip("/\\")) == os.path.normcase(p):
                return d.find(path)
        return None


class Scan:
    def __init__(self, root: str, fs=None, same_drive: bool = True, workers: int = 0) -> None:
        self.root_path = root
        self.fs = fs                                 # None / a local file system: os.scandir
        self.local = fs is None or getattr(fs, "is_local", True)
        self.same_drive = same_drive
        self.workers = workers or (4 if self.local else 8)
        name = name_of(root)
        self.root = Node(name, root, None)
        self.exts: Dict[str, List[int]] = {}
        self.largest: List[Tuple[int, Node, int]] = []
        self.files = self.folders = self.bytes = self.errors = 0
        self.current = ""
        self.started = self.ended = 0.0
        self.source = "disk"                         # "disk": read now | "index": made from a search index
        self.as_of = 0.0                             # when the disk was read
        self.has_alloc = False
        self._lock = threading.Lock()
        self._root_dev = None

    # ==================================================================
    # Reading
    # ==================================================================
    def run(self, token=None, progress: Optional[Callable[["Scan"], None]] = None, every: float = 0.2) -> "Scan":
        self.started = self.as_of = time.time()
        if self.local:
            try:
                self._root_dev = os.stat(self.root_path).st_dev
            except OSError as exc:
                raise OSError(f"Can't read {self.root_path}: {exc.strerror or exc}") from exc
        self._walk(self.root, token, progress, every)
        self.finalize()
        self.ended = time.time()
        if progress is not None:
            progress(self)
        return self

    def _walk(self, start, token, progress, every: float) -> None:
        """Read ``start`` (a Node, or a list of them) and everything below it."""
        last = [time.monotonic()]

        def read(node: Node, own) -> List[Node]:
            children = self._read(node, *own)
            if progress is not None and time.monotonic() - last[0] >= every:
                last[0] = time.monotonic()
                self.current = node.path
                progress(self)
            return children

        own = walk_folders(start if isinstance(start, list) else [start], read, self.workers, token,
                           lambda: ({}, []), "px-usage")
        if token is not None and getattr(token, "cancelled", False):
            raise Cancelled()
        for exts, _heap in own:                          # every thread kept its own; put them together
            for ext, (size, count) in exts.items():
                total = self.exts.setdefault(ext, [0, 0])
                total[0] += size
                total[1] += count
        merged = self.largest + [item for _exts, heap in own for item in heap]
        self.largest = heapq.nlargest(LARGEST, merged, key=lambda item: item[0])

    def _read(self, node: Node, exts: Dict[str, List[int]], heap: list) -> List[Node]:
        """List one folder: its files go into the node, its sub-folders are returned (to read next)."""
        subdirs: List[Node] = []
        count = size_sum = 0
        try:
            entries = self._list(node.path)
        except OSError as exc:
            node.error = exc.strerror or str(exc)
            with self._lock:
                self.errors += 1
            return []
        for name, is_dir, size, alloc, dev, path in entries:
            if is_dir:
                if self.local and self.same_drive and dev is not None and dev != self._root_dev:
                    continue                             # another drive mounted here
                if IS_LINUX and path in SKIP_ON_LINUX and node.path != path:
                    continue
                child = Node(name, path, node)
                node.dirs.append(child)
                subdirs.append(child)
                continue
            node.fnames.append(name)
            node.fsizes.append(size)
            node.fallocs.append(alloc)
            count += 1
            size_sum += size
            ext = ext_of(name)
            slot = exts.get(ext)
            if slot is None:
                exts[ext] = [size, 1]
            else:
                slot[0] += size
                slot[1] += 1
            index = len(node.fnames) - 1
            if len(heap) < LARGEST:
                heapq.heappush(heap, (size, id(node), index, node))
            elif size > heap[0][0]:
                heapq.heapreplace(heap, (size, id(node), index, node))
        with self._lock:
            self.files += count
            self.folders += len(subdirs)
            self.bytes += size_sum
        return subdirs

    def _list(self, path: str) -> Iterable[tuple]:
        """(name, is folder, size, bytes on disk, device of a folder, path) for each item; links skipped."""
        if not self.local:
            out = []
            for e in self.fs.list_dir(path):
                if e.is_link:
                    continue
                out.append((e.name, e.is_dir, 0 if e.is_dir else e.size, 0, None, e.path))
            return out
        out = []
        with os.scandir(path) as it:
            for de in it:
                try:
                    if de.is_symlink():
                        continue                           # links: never followed, never counted
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if IS_WINDOWS and getattr(st, "st_reparse_tag", 0) in (0xA000000C, 0xA0000003):
                    continue                               # junctions too
                if stat_mod.S_ISDIR(st.st_mode):
                    # (Windows: os.scandir gives st_dev 0 - no use; drives mounted in a folder are
                    # junction-like reparse points, left out just above.)
                    out.append((de.name, True, 0, 0, None if IS_WINDOWS else st.st_dev, de.path))
                elif stat_mod.S_ISREG(st.st_mode):
                    blocks = getattr(st, "st_blocks", None)
                    alloc = blocks * 512 if blocks is not None else 0
                    out.append((de.name, False, st.st_size, alloc, None, de.path))
        return out

    # ==================================================================
    # Totals
    # ==================================================================
    def finalize(self, start: Optional[Node] = None) -> None:
        """Add up every folder from the bottom (iteratively: folders can be very deep)."""
        start = start or self.root
        order: List[Node] = []
        stack = [start]
        while stack:
            node = stack.pop()
            order.append(node)
            stack.extend(node.dirs)
        for node in reversed(order):                       # children before their parents
            node.add_up()
        self.has_alloc = self.has_alloc or start.alloc > 0

    def _fix_up(self, node: Optional[Node]) -> None:
        """Totals of ``node`` and every folder above it, after something below changed."""
        while node is not None:
            node.add_up()
            node = node.parent

    def rescan(self, node: Node, token=None) -> Node:
        """Read ``node``'s folder again (after files were deleted or added there)."""
        fresh = Node(node.name, node.path, node.parent)
        exts: Dict[str, List[int]] = {}
        saved = (self.exts, self.largest, self.files, self.folders, self.bytes)
        self.exts, self.largest = {}, []
        self._walk(fresh, token, None, 1.0)
        self.finalize(fresh)
        node.dirs, node.fnames, node.fsizes, node.fallocs, node.error = \
            fresh.dirs, fresh.fnames, fresh.fsizes, fresh.fallocs, fresh.error
        for d in node.dirs:
            d.parent = node
        exts, fresh_largest = self.exts, self.largest
        self.exts, self.largest = saved[0], saved[1]
        self._fix_up(node)
        self._recount()
        self.largest = heapq.nlargest(LARGEST, [it for it in self.largest if not _below(it[3], node)] +
                                      [(s, id(n), i, n) for s, _id, i, n in fresh_largest],
                                      key=lambda item: item[0])
        self._recount_types()
        del exts
        return node

    def remove(self, node: Node, index: Optional[int] = None) -> None:
        """Take a deleted file (``index`` in ``node``) or folder (``node``) out of the totals."""
        if index is not None:
            del node.fnames[index]
            del node.fsizes[index]
            del node.fallocs[index]
            self.largest = [(s, i_d, (i - 1 if n is node and i > index else i), n) for s, i_d, i, n in self.largest
                            if not (n is node and i == index)]
            self._fix_up(node)
        elif node.parent is not None:
            parent = node.parent
            parent.dirs = [d for d in parent.dirs if d is not node]
            self.largest = [it for it in self.largest if not _below(it[3], node)]
            self._fix_up(parent)
        self._recount()
        self._recount_types()

    def _recount(self) -> None:
        self.files, self.folders, self.bytes = self.root.files, self.root.folders, self.root.size

    def _recount_types(self) -> None:
        exts: Dict[str, List[int]] = {}
        stack = [self.root]
        while stack:
            node = stack.pop()
            stack.extend(node.dirs)
            for name, size in zip(node.fnames, node.fsizes):
                slot = exts.setdefault(ext_of(name), [0, 0])
                slot[0] += size
                slot[1] += 1
        self.exts = exts

    # ==================================================================
    # Views of the result
    # ==================================================================
    def types(self) -> List[Tuple[str, int, int]]:
        """[(extension, bytes, files)], biggest first ("" = files without an extension)."""
        return sorted(((ext, v[0], v[1]) for ext, v in self.exts.items()), key=lambda t: t[1], reverse=True)

    @property
    def seconds(self) -> float:
        return (self.ended or time.time()) - (self.started or time.time())


# ======================================================================
# From a search index (shared with Search)
# ======================================================================
def from_index(idx, root: str, token=None, same_drive: bool = True, fs=None,
               progress: Optional[Callable[[Scan], None]] = None) -> Optional[Scan]:
    """The tree a scan of ``root`` makes, built from a search index that holds it
    (services/file_index.py) instead of reading the disk again. The same rules as a
    scan: links, other drives and /proc-like folders left out, files only. Folders the
    index left out (Settings -> Search -> Never index; /var/lib/docker...) are read now,
    so the totals are complete. None if the index doesn't hold ``root``. Raises Cancelled."""
    d0 = idx.folder_id(root)
    if d0 is None:
        return None
    scan = Scan(root, fs, same_drive)
    scan.started = time.time()
    scan.source, scan.as_of = "index", idx.built_at
    if scan.local and not IS_WINDOWS:
        try:
            scan._root_dev = os.stat(root).st_dev              # for folders read now
        except OSError:
            pass

    def cancelled() -> bool:
        return token is not None and getattr(token, "cancelled", False)

    dirs, dir_entry, parent, flags, sep = idx.dirs, idx.dir_entry, idx.parent, idx.flags, idx.sep
    # Every name at once is quickest for a whole index; for a folder deep inside a big
    # one (the whole computer), fetch just the names below it.
    named = idx.names().__getitem__ if d0 == 0 else idx.name
    nodes: List[Optional[Node]] = [None] * len(dirs)
    nodes[d0] = scan.root
    for d in range(d0 + 1, len(dirs)):                     # a folder's id is above its parent's
        i = dir_entry[d]
        if i < 0:
            continue                                       # gone since
        up = nodes[parent[i]]
        if up is None:
            continue                                       # not below root, or below a folder left out
        f = flags[i]
        if f & LINK or (same_drive and f & MOUNT):
            continue
        path = dirs[d]
        if IS_LINUX and path in SKIP_ON_LINUX:
            continue
        node = Node(named(i), path, up)
        up.dirs.append(node)
        nodes[d] = node
    if cancelled():
        raise Cancelled()

    entered = bytearray(idx.count)                         # entries that are folders the index read
    for i in dir_entry:
        if i >= 0:
            entered[i] = 1
    sizes, allocs, exts = idx.size, idx.alloc, scan.exts
    heap: list = []
    gaps: List[Node] = []
    not_a_file = DIR | LINK | SPECIAL
    for i, p in enumerate(parent):
        node = nodes[p]
        if node is None:
            continue
        f = flags[i]
        if f & not_a_file:
            if f & DIR and not f & LINK and not entered[i] and not (same_drive and f & MOUNT):
                name = named(i)
                path = (node.path if node.path.endswith(sep) else node.path + sep) + name
                if not (IS_LINUX and path in SKIP_ON_LINUX):
                    gap = Node(name, path, node)           # left out by the index: read it now
                    node.dirs.append(gap)
                    gaps.append(gap)
            continue
        name, size = named(i), sizes[i]
        node.fnames.append(name)
        node.fsizes.append(size)
        node.fallocs.append(allocs[i] if allocs is not None else 0)
        ext = ext_of(name)
        slot = exts.get(ext)
        if slot is None:
            exts[ext] = [size, 1]
        else:
            slot[0] += size
            slot[1] += 1
        if len(heap) < LARGEST:
            heapq.heappush(heap, (size, id(node), len(node.fnames) - 1, node))
        elif size > heap[0][0]:
            heapq.heapreplace(heap, (size, id(node), len(node.fnames) - 1, node))
    for d, why in idx.unreadable.items():
        node = nodes[d] if 0 <= d < len(nodes) else None
        if node is not None:
            node.error = why
            scan.errors += 1
    if cancelled():
        raise Cancelled()
    shown = [n for n in nodes if n is not None]
    scan.files = sum(len(n.fnames) for n in shown)
    scan.folders = len(shown) - 1
    scan.bytes = sum(sum(n.fsizes) for n in shown)
    scan.largest = heap
    if gaps:
        scan._walk(gaps, token, progress, 0.2)             # (adds their types and largest files)
    else:
        scan.largest = heapq.nlargest(LARGEST, heap, key=lambda item: item[0])
    scan.finalize()
    scan._recount()
    scan.ended = time.time()
    return scan


def _below(node: Node, top: Node) -> bool:
    while node is not None:
        if node is top:
            return True
        node = node.parent
    return False


def load_tree(fs, root: str, token, indexes=None, report: Callable[[str], None] = lambda text: None,
              fresh: bool = False, updating: bool = False) -> Tuple[Scan, bool]:
    """(the folder tree of ``root``, whether it is older than Settings allows): for every utility that
    looks at whole folders. ``indexes``: the search indexes (services/index_manager.IndexManager), to
    share what is read with Search - then it comes from an index that holds the folder, without
    reading the disk, and what has to be read becomes an index Search uses. Without it the disk is
    read for this alone. ``fresh``: read the disk now. ``updating``: it is on show already.
    ``report(text)``: progress. Blocking: run it in a worker. Raises Cancelled / OSError."""
    remote = None if fs.is_local else fs
    lead = ["Reading the disk again · " if updating else "Read "]

    def tell(files: int, folders: int, size: int, current: str) -> None:
        report(f"{lead[0]}{files:,} files in {folders:,} folders ({human_size(size)}) · {current}")

    def scanning(s: Scan) -> None:
        tell(s.files, s.folders, s.bytes, s.current)

    began = time.time()
    if indexes is None:
        return Scan(root, remote).run(token, scanning), False
    if remote is None:
        try:
            os.stat(root)
        except OSError as exc:
            raise OSError(f"Can't read {root}: {exc.strerror or exc}") from exc
    if not indexes.ensure_loaded(lambda: token.cancelled):
        raise Cancelled()
    if not fresh:
        idx = indexes.index_for(root)
        if idx is not None:
            scan = from_index(idx, root, token, fs=remote, progress=scanning)
            if scan is not None:
                return scan, indexes.is_stale(idx)
    if indexes.building(root):
        lead[0] = "Search is reading this folder - sharing it · "
    idx = indexes.build(root, token, lambda st: tell(max(0, st.entries - st.folders), st.folders, st.bytes, st.current))
    indexes.announce(root)                          # open Search tabs: a new index is there
    scan = from_index(idx, root, token, fs=remote, progress=scanning)
    if scan is None:                                # (not something an index can hold)
        return Scan(root, remote).run(token, scanning), False
    scan.source, scan.started = "disk", began
    return scan, False
