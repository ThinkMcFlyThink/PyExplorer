"""
disk_usage - what takes up the space under a folder (the Disk usage utility,
in the spirit of WizTree / WinDirStat). No Qt.

    scan = Scan("/home/me")
    scan.run(token, progress)       # blocking: run it in a worker thread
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
"""
from __future__ import annotations

import heapq
import os
import stat as stat_mod
import threading
import time
from array import array
from collections import deque
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from ..core.platform_info import IS_LINUX, IS_WINDOWS
from ..core.tasks import Cancelled

SKIP_ON_LINUX = {"/proc", "/sys", "/dev", "/run", "/snap"}
LARGEST = 1000                       # files kept in the "largest files" list


def _ext(name: str) -> str:
    dot = name.rfind(".")
    return name[dot + 1:].lower() if dot > 0 else ""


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

    def own_size(self) -> int:
        return sum(self.fsizes)

    def file_path(self, i: int) -> str:
        return os.path.join(self.path, self.fnames[i]) if "://" not in self.path else \
            self.path.rstrip("/") + "/" + self.fnames[i]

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
        name = os.path.basename(root.rstrip("/\\")) or root
        self.root = Node(name, root, None)
        self.exts: Dict[str, List[int]] = {}
        self.largest: List[Tuple[int, Node, int]] = []
        self.files = self.folders = self.bytes = self.errors = 0
        self.current = ""
        self.started = self.ended = 0.0
        self.has_alloc = False
        self._lock = threading.Lock()
        self._root_dev = None

    # ==================================================================
    # Reading
    # ==================================================================
    def run(self, token=None, progress: Optional[Callable[["Scan"], None]] = None, every: float = 0.2) -> "Scan":
        self.started = time.time()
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

    def _walk(self, start: Node, token, progress, every: float) -> None:
        pending = deque([start])
        busy = [0]
        cond = threading.Condition()
        local_exts: List[Dict[str, List[int]]] = []
        local_heaps: List[list] = []
        failure: List[BaseException] = []
        last = [time.monotonic()]

        def worker() -> None:
            exts: Dict[str, List[int]] = {}
            heap: list = []
            local_exts.append(exts)
            local_heaps.append(heap)
            while True:
                with cond:
                    while not pending and busy[0]:
                        cond.wait(0.1)
                        if token is not None and getattr(token, "cancelled", False):
                            break
                    if (token is not None and getattr(token, "cancelled", False)) or failure:
                        cond.notify_all()
                        return
                    if not pending:
                        cond.notify_all()
                        return
                    node = pending.popleft()
                    busy[0] += 1
                try:
                    children = self._read(node, exts, heap)
                except BaseException as exc:          # noqa: BLE001 - reported once, the scan stops
                    failure.append(exc)
                    children = []
                with cond:
                    pending.extend(children)
                    busy[0] -= 1
                    cond.notify_all()
                if progress is not None and time.monotonic() - last[0] >= every:
                    last[0] = time.monotonic()
                    self.current = node.path
                    progress(self)

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, self.workers))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if failure:
            raise failure[0]
        if token is not None and getattr(token, "cancelled", False):
            raise Cancelled()
        for exts in local_exts:                          # every thread kept its own; put them together
            for ext, (size, count) in exts.items():
                total = self.exts.setdefault(ext, [0, 0])
                total[0] += size
                total[1] += count
        merged = self.largest + [item for heap in local_heaps for item in heap]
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
            ext = _ext(name)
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
                    out.append((de.name, True, 0, 0, st.st_dev, de.path))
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
            node.size = sum(node.fsizes) + sum(d.size for d in node.dirs)
            node.alloc = sum(node.fallocs) + sum(d.alloc for d in node.dirs)
            node.files = len(node.fnames) + sum(d.files for d in node.dirs)
            node.folders = len(node.dirs) + sum(d.folders for d in node.dirs)
            node.dirs.sort(key=lambda d: d.size, reverse=True)
            node.rows = None
        self.has_alloc = self.has_alloc or start.alloc > 0

    def _fix_up(self, node: Optional[Node]) -> None:
        """Totals of ``node`` and every folder above it, after something below changed."""
        while node is not None:
            node.size = sum(node.fsizes) + sum(d.size for d in node.dirs)
            node.alloc = sum(node.fallocs) + sum(d.alloc for d in node.dirs)
            node.files = len(node.fnames) + sum(d.files for d in node.dirs)
            node.folders = len(node.dirs) + sum(d.folders for d in node.dirs)
            node.dirs.sort(key=lambda d: d.size, reverse=True)
            node.rows = None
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
                slot = exts.setdefault(_ext(name), [0, 0])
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


def _below(node: Node, top: Node) -> bool:
    while node is not None:
        if node is top:
            return True
        node = node.parent
    return False
